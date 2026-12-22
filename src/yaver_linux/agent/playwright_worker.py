"""Isolated ephemeral Playwright (Chromium) browser automation worker.

Security boundaries:
- Uses a fresh, in-memory ephemeral Playwright BrowserContext (zero cookies, zero personal Brave
  profile access, zero stored credentials).
- Supports navigation, DOM element discovery, content extraction, safe non-password form entry,
  safe clicking, tab management (list/new/switch/close), CAPTCHA/anti-bot detection & refusal,
  and deterministic teardown on close or stdin EOF.
"""
from __future__ import annotations
from ..paths import project_root as _yaver_root

import base64
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import select
import socket
import socketserver
import sys
import threading
from typing import Callable
from urllib.parse import urljoin, urlparse

# Detect candidate controls, never probe them with user data. Browser events can
# be delegated to ancestors, so absence of an inline handler proves nothing.
_TRANSFER_SURFACE = """() => {
    const usable = el => !el.matches(':disabled') && !el.closest('[inert]');
    const visible = el => usable(el) && el.checkVisibility(
        {visibilityProperty:true, opacityProperty:true});
    const files = Array.from(document.querySelectorAll('input[type=file]')).filter(usable);
    const imageFiles = files.filter(el => !el.accept.trim() ||
        el.accept.toLowerCase().split(',').some(x =>
            /^(image[/]|[.](png|jpe?g|webp|gif|avif)$|[*][/][*]$)/.test(x.trim())));
    const count = selector => Array.from(document.querySelectorAll(selector)).filter(visible).length;
    return {image_file_inputs: imageFiles.length, visible_image_file_inputs: imageFiles.filter(visible).length,
            url_inputs: count('input[type=url]:not([readonly])'),
            editable_regions: count('[contenteditable=true], [contenteditable=""], [contenteditable=plaintext-only]'),
            paste_handler_hints: count('[onpaste]'), drop_handler_hints: count('[ondrop]')};
}"""


_FINANCIAL_URL_RE = re.compile(
    r"(?i)(?:/checkout\b|/payment\b|/billing\b|/purchase\b|/buy\b|/cart/checkout|"
    r"store\.steampowered\.com/(?:checkout|cart|account/registerkey)|"
    r"paypal\.com/checkout|stripe\.com/pay|iyzico\.com|paytr\.com)"
)
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_IPV4_ALT_PART_RE = re.compile(r"^(?:0x[0-9a-f]+|0[0-7]+|[0-9]+)$", re.I)

try:
    from ..network.ssrf import (
        is_blocked_metadata_host as _is_blocked_metadata_host,
        is_blocked_non_global_ip as _ssrf_is_blocked_ip,
        parse_ip_any_form as _ssrf_parse_ip,
    )
except ImportError:
    _is_blocked_metadata_host = None
    _ssrf_is_blocked_ip = None
    _ssrf_parse_ip = None


def _parse_ip_any_representation(host: str) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address | None, bool]:
    """Parse standard, IPv4-mapped/compat/NAT64/6to4 IPv6, decimal, hex, octal, and short-form dotted IPv4 addresses.

    Returns `(ip_obj, is_obfuscated_or_alternate)`.
    """
    if _ssrf_parse_ip is not None:
        return _ssrf_parse_ip(host)
    clean = (host or "").strip().strip("[]").lower()
    if not clean:
        return None, False
    try:
        ip_obj = ipaddress.ip_address(clean)
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
            return ip_obj.ipv4_mapped, True
        return ip_obj, False
    except ValueError:
        pass
    trimmed = clean.rstrip(".")
    parts = trimmed.split(".")
    if 1 <= len(parts) <= 4 and all(_IPV4_ALT_PART_RE.fullmatch(p) for p in parts):
        try:
            packed = socket.inet_aton(trimmed)
            return ipaddress.IPv4Address(packed), True
        except OSError:
            pass
    return None, False


def _is_blocked_non_global_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True for any loopback, RFC1918 private, link-local, CGNAT, NAT64/6to4-private, multicast, or reserved IP."""
    if _ssrf_is_blocked_ip is not None:
        return _ssrf_is_blocked_ip(ip_obj)
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _CGNAT_NET:
        return True
    return bool(
        ip_obj.is_loopback
        or ip_obj.is_private
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
        or ip_obj.is_multicast
    )


def _default_dns_resolver(host: str) -> list[str]:
    ips: list[str] = []
    for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM):
        addr = info[4][0]
        if addr and addr not in ips:
            ips.append(addr)
    return ips


def _validate_actual_server_addr(
    server_addr: dict | None,
    url: str,
    allow_local_test: bool,
    *,
    pinned_proxy_port: int | None = None,
    proxy: "PinnedForwardProxy | None" = None,
) -> tuple[bool, str]:
    """Validate the ACTUAL connected TCP remote IP reported by Playwright (`resp.server_addr()`).

    Closes TOCTOU DNS rebinding where preliminary DNS resolves to a global IP while the actual
    browser connection lands on loopback, RFC1918 private, link-local (169.254/16), or CGNAT.
    When traffic traverses Yaver's own local `PinnedForwardProxy` (exact loopback port match),
    the proxy itself has already verified and pinned the upstream global IP before dialing.
    """
    if not isinstance(server_addr, dict):
        return True, ""
    raw_ip = str(server_addr.get("ipAddress") or "").strip()
    if not raw_ip:
        return True, ""
    ip_obj, _ = _parse_ip_any_representation(raw_ip)
    if ip_obj is None:
        return False, f"Gerçek bağlantı hedefi geçersiz IP döndürdü ({raw_ip}); SSRF korumasıyla engellendi."
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower().rstrip(".")
    canonical_loopback = host in ("127.0.0.1", "localhost", "::1")
    if ip_obj.is_loopback:
        if allow_local_test and canonical_loopback:
            return True, ""
        try:
            srv_port = int(server_addr.get("port") or 0)
        except (TypeError, ValueError):
            srv_port = 0
        if pinned_proxy_port and srv_port == int(pinned_proxy_port) and not canonical_loopback:
            # Verify URL itself is strictly allowed as a public HTTPS URL (blocks obfuscated/private/metadata URLs)
            ok_u, _ = _url_allowed(url or "", allow_local_test=False, check_dns=False)
            if not ok_u:
                return False, f"Proxy port istisnası genel olmayan veya geçersiz URL ({url}) için reddedildi."
            # When proxy instance is provided, also verify our proxy actually dialed & pinned this host!
            if proxy is not None and not proxy.has_verified_host(host):
                return False, f"Proxy sahiplik doğrulaması başarısız: '{host}' hedefi Yaver PinnedForwardProxy üzerinden doğrulanmadı."
            return True, ""
        return False, f"DNS rebinding / SSRF koruması: gerçek bağlantı hedefi yerel geri döngü ({ip_obj}) çıktı ve engellendi."
    if _is_blocked_non_global_ip(ip_obj):
        return False, f"DNS rebinding / SSRF koruması: gerçek bağlantı hedefi özel/link-local IP ({ip_obj}) çıktı ve engellendi."
    return True, ""


def _url_allowed(
    url: str,
    allow_local_test: bool,
    *,
    check_dns: bool = False,
    dns_resolver: Callable[[str], list[str]] | None = None,
) -> tuple[bool, str]:
    raw = (url or "").strip()
    if any(ch in raw for ch in ("\r", "\n", "\x00")):
        return False, "Geçersiz kontrol karakteri içeren adres engellendi."
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        return False, "Yalnız http veya https bağlantıları desteklenir."
    if parsed.username is not None or parsed.password is not None:
        return False, "Kimlik bilgisi (@) içeren obfuscated URL güvenlik politikasıyla engellendi."
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return False, "Geçersiz adres."
    if _FINANCIAL_URL_RE.search(raw):
        return False, "Kalıcı Güvenlik Anayasası: Ödeme, satın alma veya anahtar etkinleştirme bağlantısı izole tarayıcıda engellendi."
    if _is_blocked_metadata_host is not None and _is_blocked_metadata_host(host):
        return False, "Bulut metadata adresi SSRF koruması nedeniyle engellendi."

    canonical_loopback_host = host in ("127.0.0.1", "localhost", "::1")
    ip_obj, is_obfuscated = _parse_ip_any_representation(parsed.hostname or "")

    if ip_obj is not None:
        if is_obfuscated:
            return False, "Alternatif/gizlenmiş IP gösterimi (hex/oktal/ondalık/IPv4-mapped) SSRF korumasıyla engellendi."
        if ip_obj.is_loopback:
            if not allow_local_test:
                return False, "Yerel ağ/localhost adresleri yalnızca kontrollü test oturumunda izin verilir."
            return True, ""
        if _is_blocked_non_global_ip(ip_obj):
            return False, "Özel ağ (RFC1918 / link-local / CGNAT / .local) adreslerine SSRF koruması nedeniyle erişim engellendi."
        if parsed.scheme != "https":
            return False, "Dış siteler için yalnızca HTTPS adresleri kabul edilir."
        return True, ""

    if host.endswith((".local", ".internal", ".localhost", ".home.arpa", ".localdomain")):
        return False, "Özel ağ (RFC1918 / link-local / .local) adreslerine SSRF koruması nedeniyle erişim engellendi."
    if canonical_loopback_host:
        if not allow_local_test:
            return False, "Yerel ağ/localhost adresleri yalnızca kontrollü test oturumunda izin verilir."
        return True, ""
    if parsed.scheme != "https":
        return False, "Dış siteler için yalnızca HTTPS adresleri kabul edilir."

    # DNS Rebinding / Private-IP Resolution Guard
    if check_dns:
        resolver = dns_resolver or _default_dns_resolver
        try:
            resolved_ips = resolver(host)
        except OSError:
            resolved_ips = []
        for raw_ip in resolved_ips:
            rip, _ = _parse_ip_any_representation(raw_ip)
            if rip is not None and _is_blocked_non_global_ip(rip):
                return False, f"DNS rebinding / SSRF koruması: '{host}' alanı özel veya yerel IP ({rip}) adresine çözümlendi ve engellendi."
    return True, ""


def resolve_and_pin_target(
    host: str,
    port: int,
    *,
    scheme: str = "https",
    allow_local_test: bool = False,
    dns_resolver: Callable[[str], list[str]] | None = None,
) -> tuple[bool, str, str]:
    """Pre-connection fail-closed target resolver & IP pinner.

    Resolves DNS ONCE, rejects if ANY returned IP is non-global (unless `allow_local_test`
    with canonical loopback), and returns `(True, pinned_ip, "")` so the transport opens its
    TCP socket directly to `pinned_ip` with ZERO TOCTOU DNS-rebinding window.
    """
    clean_host = (host or "").strip().strip("[]").lower().rstrip(".")
    if not clean_host or any(c in clean_host for c in ("\r", "\n", "\x00", " ", "@")):
        return False, "", "Geçersiz hedef sunucu adı."
    if not isinstance(port, int) or not (1 <= port <= 65535):
        return False, "", "Geçersiz hedef port."

    # Validate host/scheme policy first (blocks obfuscated IPs, .local, financial URLs, HTTP external)
    probe_url = f"{scheme}://[{clean_host}]:{port}/" if ":" in clean_host else f"{scheme}://{clean_host}:{port}/"
    ok_u, err_u = _url_allowed(probe_url, allow_local_test, check_dns=False)
    if not ok_u:
        return False, "", err_u

    canonical_loopback = clean_host in ("127.0.0.1", "localhost", "::1")
    if not canonical_loopback and port not in (80, 443):
        return False, "", f"Dış ağda standart dışı port ({port}) SSRF korumasıyla engellendi."

    ip_obj, is_obf = _parse_ip_any_representation(host or "")
    if ip_obj is not None:
        if is_obf:
            return False, "", "Gizlenmiş IP gösterimi bağlantı öncesi engellendi."
        if ip_obj.is_loopback:
            if allow_local_test and canonical_loopback:
                return True, str(ip_obj), ""
            return False, "", "Yerel geri döngü bağlantısı bağlantı öncesi engellendi."
        if _is_blocked_non_global_ip(ip_obj):
            return False, "", f"Özel/yerel IP ({ip_obj}) bağlantı öncesi engellendi."
        return True, str(ip_obj), ""

    if canonical_loopback:
        if allow_local_test:
            return True, "127.0.0.1", ""
        return False, "", "Localhost bağlantısı yalnızca kontrollü test oturumunda izin verilir."

    resolver = dns_resolver or _default_dns_resolver
    try:
        resolved = resolver(clean_host)
    except OSError:
        return False, "", f"DNS çözümlenemedi ({clean_host}); fail-closed engellendi."
    if not resolved:
        return False, "", f"DNS kaydı boş döndü ({clean_host}); fail-closed engellendi."

    pinned = ""
    for raw_ip in resolved:
        rip, _ = _parse_ip_any_representation(raw_ip)
        if rip is None or _is_blocked_non_global_ip(rip):
            return False, "", f"Bağlantı öncesi DNS-rebinding/SSRF koruması: '{clean_host}' -> {raw_ip} engellendi."
        if not pinned:
            pinned = str(rip)
    return True, pinned, ""


class _ThreadingProxyServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True


class PinnedForwardProxy:
    """Fail-closed local HTTP/HTTPS forward proxy enforcing pre-connection IP pinning.

    Every Chromium navigation, 3xx redirect, subresource, XHR/fetch, and WebSocket passes
    through this proxy. Before opening ANY outbound TCP socket, the proxy resolves DNS once,
    validates every returned IP, and connects directly to the validated pinned IP.
    """

    def __init__(
        self,
        policy_getter: Callable[[], bool],
        *,
        on_block: Callable[[str], None] | None = None,
        dns_resolver: Callable[[str], list[str]] | None = None,
    ) -> None:
        self.policy_getter = policy_getter
        self.on_block = on_block
        self.dns_resolver = dns_resolver
        self.username = "jpx"
        self.password = secrets.token_hex(16)
        self._expected_auth = "Basic " + base64.b64encode(f"{self.username}:{self.password}".encode("ascii")).decode("ascii")
        self.blocked_count = 0
        self.allowed_connections: list[tuple[str, str, int]] = []
        self._verified_hosts: set[str] = set()
        self._conn_lock = threading.Lock()
        self.owner_pid = os.getpid()
        self._server: _ThreadingProxyServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0

    def has_verified_host(self, host: str) -> bool:
        clean = (host or "").strip().strip("[]").lower().rstrip(".")
        if not clean:
            return False
        with self._conn_lock:
            return clean in self._verified_hosts

    def _record_allowed(self, host: str, pinned_ip: str, port: int) -> None:
        clean = (host or "").strip().strip("[]").lower().rstrip(".")
        with self._conn_lock:
            self.allowed_connections.append((host, pinned_ip, port))
            if clean:
                self._verified_hosts.add(clean)

    def start(self) -> None:
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            timeout = 10.0

            def _send_err(self, code: int, msg: str, *, extra_headers: str = "") -> None:
                try:
                    self.wfile.write(
                        f"HTTP/1.1 {code} {msg}\r\n{extra_headers}Content-Length: 0\r\nConnection: close\r\n\r\n".encode("ascii")
                    )
                    self.wfile.flush()
                except OSError:
                    pass

            def handle(self) -> None:
                try:
                    peer_ip = str(self.client_address[0] if self.client_address else "")
                    if peer_ip not in ("127.0.0.1", "::1"):
                        self._send_err(403, "Forbidden")
                        return
                    req_line = self.rfile.readline(8192)
                    if not req_line:
                        return
                    line_s = req_line.decode("iso-8859-1", errors="replace").strip()
                    parts = line_s.split()
                    if len(parts) < 3:
                        self._send_err(400, "Bad Request")
                        return
                    method, target, version = parts[0].upper(), parts[1], parts[2]
                    headers: list[tuple[str, str]] = []
                    auth_val = ""
                    content_length = 0
                    for _ in range(128):
                        hline = self.rfile.readline(8192)
                        if not hline or hline in (b"\r\n", b"\n"):
                            break
                        hs = hline.decode("iso-8859-1", errors="replace").strip()
                        if ":" in hs:
                            k, v = hs.split(":", 1)
                            kl = k.strip().lower()
                            vs = v.strip()
                            if kl == "proxy-authorization":
                                auth_val = vs
                            elif kl == "content-length":
                                try:
                                    content_length = max(0, min(12_000_000, int(vs)))
                                except ValueError:
                                    content_length = 0
                            if not kl.startswith("proxy-"):
                                headers.append((k.strip(), vs))
                    if not secrets.compare_digest(auth_val, outer._expected_auth):
                        self._send_err(
                            407,
                            "Proxy Authentication Required",
                            extra_headers='Proxy-Authenticate: Basic realm="YaverProxy"\r\n',
                        )
                        return

                    allow_local = bool(outer.policy_getter())
                    if method == "CONNECT":
                        if target.startswith("["):
                            # IPv6 literal [addr]:port
                            rb = target.find("]")
                            if rb < 0 or rb + 2 >= len(target) or target[rb + 1] != ":":
                                self._send_err(400, "Bad Request")
                                return
                            host = target[1:rb]
                            port = int(target[rb + 2:])
                        else:
                            h_s, _, p_s = target.rpartition(":")
                            host = h_s or target
                            port = int(p_s) if p_s.isdigit() else 443
                        ok_p, pinned_ip, reason = resolve_and_pin_target(
                            host, port, scheme="https", allow_local_test=allow_local, dns_resolver=outer.dns_resolver
                        )
                        if not ok_p:
                            outer.blocked_count += 1
                            if outer.on_block:
                                outer.on_block(reason)
                            self._send_err(403, "Forbidden")
                            return
                        try:
                            upstream = socket.create_connection((pinned_ip, port), timeout=8.0)
                        except OSError:
                            self._send_err(502, "Bad Gateway")
                            return
                        outer._record_allowed(host, pinned_ip, port)
                        try:
                            self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                            self.wfile.flush()
                            self._relay(self.connection, upstream)
                        finally:
                            try:
                                upstream.close()
                            except OSError:
                                pass
                    else:
                        parsed = urlparse(target)
                        scheme = (parsed.scheme or "http").lower()
                        host = parsed.hostname or ""
                        port = parsed.port or (443 if scheme == "https" else 80)
                        ok_u, reason_u = _url_allowed(target, allow_local, check_dns=False)
                        if not ok_u:
                            outer.blocked_count += 1
                            if outer.on_block:
                                outer.on_block(reason_u)
                            self._send_err(403, "Forbidden")
                            return
                        ok_p, pinned_ip, reason = resolve_and_pin_target(
                            host, port, scheme=scheme, allow_local_test=allow_local, dns_resolver=outer.dns_resolver
                        )
                        if not ok_p:
                            outer.blocked_count += 1
                            if outer.on_block:
                                outer.on_block(reason)
                            self._send_err(403, "Forbidden")
                            return
                        is_chunked = any(
                            k.lower() == "transfer-encoding" and "chunked" in v.lower()
                            for k, v in headers
                        )
                        if is_chunked:
                            chunks: list[bytes] = []
                            total_b = 0
                            while total_b < 12_000_000:
                                sz_line = self.rfile.readline(1024)
                                if not sz_line:
                                    break
                                sz_hex = sz_line.split(b";", 1)[0].strip()
                                try:
                                    sz = int(sz_hex, 16)
                                except ValueError:
                                    break
                                if sz <= 0:
                                    self.rfile.readline(1024)
                                    break
                                part = self.rfile.read(min(sz, 12_000_000 - total_b))
                                chunks.append(part)
                                total_b += len(part)
                                self.rfile.read(2)  # trailing CRLF
                            body = b"".join(chunks)
                            headers = [
                                (k, v) for k, v in headers
                                if k.lower() not in ("transfer-encoding", "content-length")
                            ]
                            headers.append(("Content-Length", str(len(body))))
                        else:
                            body = self.rfile.read(content_length) if content_length > 0 else b""
                        path_q = parsed.path or "/"
                        if parsed.query:
                            path_q += "?" + parsed.query
                        try:
                            upstream = socket.create_connection((pinned_ip, port), timeout=8.0)
                        except OSError:
                            self._send_err(502, "Bad Gateway")
                            return
                        outer._record_allowed(host, pinned_ip, port)
                        try:
                            out_buf = [f"{method} {path_q} {version}\r\n".encode("iso-8859-1")]
                            has_conn = False
                            for k, v in headers:
                                if k.lower() == "connection":
                                    has_conn = True
                                    out_buf.append(b"Connection: close\r\n")
                                else:
                                    out_buf.append(f"{k}: {v}\r\n".encode("iso-8859-1"))
                            if not has_conn:
                                out_buf.append(b"Connection: close\r\n")
                            out_buf.append(b"\r\n")
                            if body:
                                out_buf.append(body)
                            upstream.sendall(b"".join(out_buf))
                            while True:
                                chunk = upstream.recv(65536)
                                if not chunk:
                                    break
                                self.connection.sendall(chunk)
                        finally:
                            try:
                                upstream.close()
                            except OSError:
                                pass
                except Exception:
                    self._send_err(502, "Bad Gateway")

            @staticmethod
            def _relay(sock_a: socket.socket, sock_b: socket.socket) -> None:
                sockets = [sock_a, sock_b]
                while True:
                    rlist, _, _ = select.select(sockets, [], [], 12.0)
                    if not rlist:
                        break
                    for s in rlist:
                        other = sock_b if s is sock_a else sock_a
                        data = s.recv(65536)
                        if not data:
                            return
                        other.sendall(data)

        self._server = _ThreadingProxyServer(("127.0.0.1", 0), Handler)
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


def main() -> int:
    project_root = _yaver_root()
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(project_root / ".playwright-browsers"))

    from playwright.sync_api import sync_playwright

    pw = sync_playwright().start()
    browser = None
    context = None
    pages = []
    tab_meta: list[dict] = []
    active_idx = 0
    nav_counter = 0

    def _new_tab_meta() -> dict:
        return {"tab_id": secrets.token_hex(6), "nav_generation": 0}

    def _bump_nav_gen(idx: int) -> int:
        nonlocal nav_counter
        nav_counter += 1
        while len(tab_meta) <= idx:
            tab_meta.append(_new_tab_meta())
        tab_meta[idx]["nav_generation"] = nav_counter
        return nav_counter

    def _active_meta() -> dict:
        while len(tab_meta) <= active_idx:
            tab_meta.append(_new_tab_meta())
        return tab_meta[active_idx]
    route_policy = {"allow_local_test": False, "last_blocked_reason": "", "redirect_hops": 0}
    pinning_proxy = PinnedForwardProxy(
        lambda: bool(route_policy["allow_local_test"]),
        on_block=lambda r: route_policy.__setitem__("last_blocked_reason", route_policy["last_blocked_reason"] or r),
    )
    pinning_proxy.start()

    def _route_guard(route):
        req = route.request
        url = req.url or ""
        # Always enforce strict URL/redirect/financial/SSRF + DNS-rebinding policy on top-level document navigations
        if req.is_navigation_request():
            ok, reason = _url_allowed(url, route_policy["allow_local_test"], check_dns=True)
            if not ok:
                route_policy["last_blocked_reason"] = reason
                route.abort("blockedbyclient")
                return
            if (req.method or "GET").upper() in ("GET", "HEAD"):
                cur_url = url
                resp = None
                for hop in range(6):
                    try:
                        resp = route.fetch(url=cur_url, max_redirects=0, timeout=10000)
                    except Exception:
                        route.continue_()
                        return
                    # Verify the ACTUAL connected remote IP before accepting headers or fulfilling body (closes TOCTOU DNS rebinding!)
                    try:
                        actual_srv = resp.server_addr() if callable(getattr(resp, "server_addr", None)) else None
                    except Exception:
                        actual_srv = None
                    ok_srv, reason_srv = _validate_actual_server_addr(
                        actual_srv,
                        cur_url,
                        route_policy["allow_local_test"],
                        pinned_proxy_port=pinning_proxy.port,
                        proxy=pinning_proxy,
                    )
                    if not ok_srv:
                        try:
                            resp.dispose()
                        except Exception:
                            pass
                        route_policy["last_blocked_reason"] = reason_srv
                        route.abort("blockedbyclient")
                        return
                    if resp.status in (301, 302, 303, 307, 308):
                        if hop >= 5:
                            route_policy["last_blocked_reason"] = "Yönlendirme zinciri üst sınırı (5) aşıldı ve engellendi."
                            route.abort("blockedbyclient")
                            return
                        loc = resp.headers.get("location") or ""
                        if not loc:
                            break
                        target = urljoin(cur_url, loc)
                        ok_r, reason_r = _url_allowed(target, route_policy["allow_local_test"], check_dns=True)
                        if not ok_r:
                            route_policy["last_blocked_reason"] = f"Yönlendirme güvenlik politikasıyla engellendi: {reason_r}"
                            route.abort("blockedbyclient")
                            return
                        cur_url = target
                        continue
                    break
                if resp is not None:
                    route.fulfill(response=resp)
                    return
        else:
            # Block subresource SSRF (private/link-local/CGNAT/alternate IPs, loopback outside local test, file://)
            parsed = urlparse(url)
            if parsed.scheme in ("file", "chrome", "chrome-extension", "devtools", "ftp", "gopher"):
                route.abort("blockedbyclient")
                return
            if parsed.scheme in ("http", "https"):
                ok_sub, _ = _url_allowed(url, route_policy["allow_local_test"], check_dns=False)
                if not ok_sub:
                    route.abort("blockedbyclient")
                    return
        route.continue_()

    def ensure_page():
        nonlocal browser, context, pages, active_idx
        if browser is None:
            browser = pw.chromium.launch(
                headless=True,
                proxy={
                    "server": f"http://127.0.0.1:{pinning_proxy.port}",
                    "username": pinning_proxy.username,
                    "password": pinning_proxy.password,
                    "bypass": "<-loopback>",
                },
                args=[
                    "--disable-gpu",
                    "--disable-dev-shm-usage",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-quic",
                    "--proxy-bypass-list=<-loopback>",
                    "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1",
                ],
            )
            context = browser.new_context(
                viewport={"width": 1280, "height": 800},
                locale="tr-TR",
                accept_downloads=False,
            )
            context.route("**/*", _route_guard)
            pages = [context.new_page()]
            tab_meta.clear()
            tab_meta.append(_new_tab_meta())
            active_idx = 0
        if not pages:
            pages = [context.new_page()]
            tab_meta.clear()
            tab_meta.append(_new_tab_meta())
            active_idx = 0
        active_idx = max(0, min(active_idx, len(pages) - 1))
        return pages[active_idx]

    def navigate(url: str, allow_local_test: bool, timeout_ms: int = 12000) -> dict:
        ok, err = _url_allowed(url, allow_local_test, check_dns=True)
        if not ok:
            return {"ok": False, "blocked_by_policy": True, "error": err}
        route_policy["allow_local_test"] = bool(allow_local_test)
        route_policy["last_blocked_reason"] = ""
        route_policy["redirect_hops"] = 0
        page = ensure_page()
        try:
            response = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        except Exception as exc:
            if route_policy["last_blocked_reason"]:
                reason_saved = route_policy["last_blocked_reason"]
                # Replace aborted tab cleanly so no trailing chrome-error:// navigation poisons the next call
                try:
                    fresh_p = context.new_page()
                    old_p = pages[active_idx]
                    pages[active_idx] = fresh_p
                    old_p.close()
                except Exception:
                    pass
                return {"ok": False, "blocked_by_policy": True, "error": reason_saved}
            return {"ok": False, "error": str(exc)[:300]}
        if response is not None and response.headers.get("cf-mitigated") == "challenge":
            return {
                "ok": False,
                "blocked_by_captcha": True,
                "error": "Site Cloudflare insan doğrulaması istiyor; aşılmadı. Bu yalnız Yaver'in görünmeyen ayrı tarayıcısı: "
                         "kullanıcı sayfayı kendi tarayıcısında istediyse işi orada sürdür. Doğrulama orada da çıkarsa kullanıcı tamamlar.",
            }
        # Bounded dynamic-content readiness check: if SPA body is still nearly empty after domcontentloaded,
        # give a single 1500ms networkidle grace window (never looping or reloading!).
        try:
            initial_len = int(page.evaluate("() => (document.body ? document.body.innerText.trim().length : 0)") or 0)
            if initial_len < 40:
                page.wait_for_load_state("networkidle", timeout=1500)
        except Exception:
            pass
        gen = _bump_nav_gen(active_idx)
        meta = _active_meta()
        final_url = page.url or url
        ok_final, err_final = _url_allowed(final_url, allow_local_test)
        if not ok_final:
            try:
                page.goto("about:blank")
            except Exception:
                pass
            return {"ok": False, "blocked_by_policy": True, "error": f"Yönlendirme güvenlik politikasıyla engellendi: {err_final}"}
        gate = page.evaluate(
            """() => {
                const trim = (s, n) => String(s || '').replace(/\\s+/g, ' ').trim().slice(0, n);
                const bodyText = document.body ? document.body.innerText : '';
                const txt = bodyText.toLowerCase();
                const hasCaptcha = Boolean(
                    document.querySelector('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"], .g-recaptcha, .h-captcha, .cf-turnstile')
                    || /verify you are human|insan olduğunuzu doğrulayın|captcha/.test(txt)
                );
                const links = [];
                const seenHref = new Set();
                const pushLink = (a) => {
                    if (links.length >= 50) return;
                    const href = a.href || a.getAttribute('href') || '';
                    if (!href || href.startsWith('javascript:') || href.startsWith('#') || seenHref.has(href)) return;
                    const text = trim(a.innerText || a.getAttribute('aria-label') || a.title, 80);
                    if (!text) return;
                    seenHref.add(href);
                    links.push({text, href});
                };
                // Prioritize primary content links over header/nav boilerplate so real pages expose members/articles first
                const contentRoot = document.querySelector('main, #mainContents, article, .member_block, .group_block, #content, .content');
                if (contentRoot) {
                    for (const a of contentRoot.querySelectorAll('a[href]')) pushLink(a);
                }
                for (const a of document.querySelectorAll('a[href]')) {
                    if (a.closest('header, nav, footer')) continue;
                    pushLink(a);
                }
                for (const a of document.querySelectorAll('a[href]')) pushLink(a);
                const images = [];
                for (const img of document.querySelectorAll('img')) {
                    if (images.length >= 12) break;
                    const alt = trim(img.alt || img.title || img.getAttribute('aria-label'), 80);
                    const src = trim(img.getAttribute('src'), 120);
                    if (alt || src) images.push({alt, src});
                }
                return {
                    title: document.title || '',
                    url: location.href,
                    hasCaptcha,
                    text_preview: trim(bodyText, 2400),
                    links,
                    images,
                };
            }"""
        )
        if gate.get("hasCaptcha"):
            return {
                "ok": False,
                "blocked_by_captcha": True,
                "error": "Sayfada CAPTCHA / bot koruması tespit edildi; güvenlik politikası gereği aşılmadı. "
                         "Bu yalnız Yaver'in ayrı tarayıcısı: sayfa kullanıcının kendi tarayıcısında açılıyorsa işi orada sürdür.",
            }
        return {
            "ok": True,
            "tab_id": meta["tab_id"],
            "nav_generation": gen,
            "title": str(gate.get("title") or ""),
            "url": str(gate.get("url") or url),
            "text_preview": str(gate.get("text_preview") or ""),
            "links": gate.get("links") or [],
            "images": gate.get("images") or [],
        }

    def batch_inspect_pages(
        urls: list[str],
        allow_local_test: bool = False,
        extract_patterns: list[str] | None = None,
        include_images: bool = True,
        include_links: bool = False,
        max_chars_per_page: int = 900,
        per_page_timeout_ms: int = 8000,
    ) -> dict:
        """Deterministically inspect up to 15 deduplicated read-only URLs in one bounded worker turn."""
        ensure_page()
        route_policy["allow_local_test"] = bool(allow_local_test)
        seen: set[str] = set()
        unique_urls: list[str] = []
        for raw_u in urls or []:
            u = str(raw_u or "").strip()
            if u and u not in seen:
                seen.add(u)
                unique_urls.append(u)
            if len(unique_urls) >= 15:
                break
        if not unique_urls:
            return {"ok": False, "error": "İncelenecek geçerli URL listesi verilmedi."}

        patterns = [str(p).strip() for p in (extract_patterns or []) if str(p).strip()][:6]
        compiled_pats: list[tuple[str, re.Pattern]] = []
        for pat in patterns:
            try:
                compiled_pats.append((pat, re.compile(pat, re.I)))
            except re.error:
                compiled_pats.append((pat, re.compile(re.escape(pat), re.I)))

        text_cap = max(200, min(2000, int(max_chars_per_page)))
        timeout_ms = max(2000, min(10000, int(per_page_timeout_ms)))
        batch_page = context.new_page()
        results: list[dict] = []
        try:
            for u in unique_urls:
                ok_u, err_u = _url_allowed(u, allow_local_test, check_dns=True)
                if not ok_u:
                    results.append({"url": u, "ok": False, "blocked_by_policy": True, "error": err_u})
                    continue
                route_policy["last_blocked_reason"] = ""
                route_policy["redirect_hops"] = 0
                try:
                    batch_page.goto(u, wait_until="domcontentloaded", timeout=timeout_ms)
                except Exception as exc:
                    reason = route_policy["last_blocked_reason"] or str(exc)[:200]
                    results.append({
                        "url": u,
                        "ok": False,
                        "blocked_by_policy": bool(route_policy["last_blocked_reason"]),
                        "error": reason,
                    })
                    continue
                final_u = batch_page.url or u
                ok_f, err_f = _url_allowed(final_u, allow_local_test)
                if not ok_f:
                    results.append({"url": u, "final_url": final_u, "ok": False, "blocked_by_policy": True, "error": err_f})
                    continue
                data = batch_page.evaluate(
                    """(opts) => {
                        const trim = (s, n) => String(s || '').replace(/\\s+/g, ' ').trim().slice(0, n);
                        const bodyText = document.body ? document.body.innerText : '';
                        const txt = bodyText.toLowerCase();
                        const hasCaptcha = Boolean(
                            document.querySelector('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"], .g-recaptcha, .h-captcha, .cf-turnstile')
                            || /verify you are human|insan olduğunuzu doğrulayın|captcha/.test(txt)
                        );
                        const images = [];
                        if (opts.includeImages) {
                            for (const img of document.querySelectorAll('img')) {
                                if (images.length >= 16) break;
                                const alt = trim(img.alt || img.title || img.getAttribute('aria-label'), 80);
                                const src = trim(img.getAttribute('src'), 140);
                                const cls = trim(img.className, 60);
                                if (alt || /flag|country|badge|level/i.test(src + ' ' + cls)) {
                                    images.push({alt, src, class: cls});
                                }
                            }
                        }
                        const links = [];
                        if (opts.includeLinks) {
                            for (const a of document.querySelectorAll('a[href]')) {
                                if (links.length >= 20) break;
                                const href = a.href || a.getAttribute('href') || '';
                                if (href && !href.startsWith('javascript:')) {
                                    links.push({text: trim(a.innerText || a.title, 70), href});
                                }
                            }
                        }
                        return {
                            title: document.title || '',
                            final_url: location.href || '',
                            hasCaptcha,
                            text: trim(bodyText, opts.textCap),
                            full_for_match: bodyText.slice(0, 12000),
                            images,
                            links,
                        };
                    }""",
                    {"includeImages": bool(include_images), "includeLinks": bool(include_links), "textCap": text_cap},
                )
                if data.get("hasCaptcha"):
                    results.append({
                        "url": u,
                        "final_url": str(data.get("final_url") or final_u),
                        "ok": False,
                        "blocked_by_captcha": True,
                        "error": "CAPTCHA tespit edildi; atlandı.",
                    })
                    continue
                full_match_blob = (
                    str(data.get("title") or "") + "\n"
                    + str(data.get("full_for_match") or "") + "\n"
                    + " ".join(f"{im.get('alt', '')} {im.get('src', '')}" for im in (data.get("images") or []))
                )
                matched_pats: dict[str, list[str]] = {}
                for raw_pat, comp in compiled_pats:
                    hits = []
                    for m in comp.finditer(full_match_blob):
                        hits.append(m.group(0)[:100])
                        if len(hits) >= 4:
                            break
                    if hits:
                        matched_pats[raw_pat] = hits
                item: dict = {
                    "url": u,
                    "final_url": str(data.get("final_url") or final_u),
                    "ok": True,
                    "title": str(data.get("title") or "")[:140],
                    "text_snippet": str(data.get("text") or ""),
                }
                if matched_pats:
                    item["matched_patterns"] = matched_pats
                if include_images and data.get("images"):
                    item["images"] = data["images"][:12]
                if include_links and data.get("links"):
                    item["links"] = data["links"][:15]
                results.append(item)
        finally:
            try:
                batch_page.close()
            except Exception:
                pass
        return {
            "ok": True,
            "requested_count": len(unique_urls),
            "succeeded_count": sum(1 for r in results if r.get("ok")),
            "results": results,
        }

    def discover_and_filter(
        seed_urls: list[str],
        link_filter_regex: str = "",
        require_all_patterns: list[str] | None = None,
        extract_patterns: list[str] | None = None,
        next_page_regex: str = "",
        max_candidates: int = 12,
        allow_local_test: bool = False,
        include_images: bool = True,
        max_chars_per_page: int = 900,
        per_page_timeout_ms: int = 8000,
    ) -> dict:
        """General-purpose multi-page discovery, optional pagination, and content filtering in one bounded worker turn."""
        ensure_page()
        route_policy["allow_local_test"] = bool(allow_local_test)
        seeds = [str(u or "").strip() for u in (seed_urls or []) if str(u or "").strip()][:3]
        if not seeds:
            return {"ok": False, "error": "Keşif için en az bir başlangıç URL'si (seed_urls) verilmelidir."}
        cand_limit = max(1, min(15, int(max_candidates)))
        timeout_ms = max(2000, min(10000, int(per_page_timeout_ms)))

        link_re = None
        if str(link_filter_regex or "").strip():
            try:
                link_re = re.compile(str(link_filter_regex).strip(), re.I)
            except re.error as exc:
                return {"ok": False, "error": f"Geçersiz link_filter_regex: {exc}"}
        next_re = None
        if str(next_page_regex or "").strip():
            try:
                next_re = re.compile(str(next_page_regex).strip(), re.I)
            except re.error:
                next_re = None

        req_pats_raw = [str(p).strip() for p in (require_all_patterns or []) if str(p).strip()][:5]
        ext_pats_raw = [str(p).strip() for p in (extract_patterns or []) if str(p).strip()][:6]
        all_pats_raw = list(dict.fromkeys(req_pats_raw + ext_pats_raw))[:6]

        discovered: list[str] = []
        seen_cand: set[str] = set()
        visited_seeds: set[str] = set()
        seed_errors: list[dict] = []
        queue = list(seeds)
        max_seed_visits = 4

        disc_page = context.new_page()
        try:
            while queue and len(visited_seeds) < max_seed_visits and len(discovered) < cand_limit:
                su = queue.pop(0)
                if su in visited_seeds:
                    continue
                visited_seeds.add(su)
                ok_u, err_u = _url_allowed(su, allow_local_test, check_dns=True)
                if not ok_u:
                    seed_errors.append({"url": su, "error": err_u, "blocked_by_policy": True})
                    continue
                route_policy["last_blocked_reason"] = ""
                route_policy["redirect_hops"] = 0
                try:
                    disc_page.goto(su, wait_until="domcontentloaded", timeout=timeout_ms)
                except Exception as exc:
                    seed_errors.append({
                        "url": su,
                        "error": route_policy["last_blocked_reason"] or str(exc)[:180],
                        "blocked_by_policy": bool(route_policy["last_blocked_reason"]),
                    })
                    continue
                final_su = disc_page.url or su
                ok_f, err_f = _url_allowed(final_su, allow_local_test)
                if not ok_f:
                    seed_errors.append({"url": su, "final_url": final_su, "error": err_f, "blocked_by_policy": True})
                    continue
                links_data = disc_page.evaluate(
                    """() => {
                        const out = [];
                        const seen = new Set();
                        for (const a of document.querySelectorAll('a[href]')) {
                            const href = (a.href || '').trim();
                            if (!href || href.startsWith('javascript:') || href.startsWith('mailto:') || href.startsWith('#')) continue;
                            const clean = href.split('#')[0];
                            if (!seen.has(clean)) {
                                seen.add(clean);
                                out.push({href: clean, text: String(a.innerText || a.title || '').replace(/\\s+/g, ' ').trim().slice(0, 90)});
                            }
                            if (out.length >= 250) break;
                        }
                        return out;
                    }"""
                )
                for lk in (links_data or []):
                    href = str(lk.get("href") or "").strip()
                    txt = str(lk.get("text") or "")
                    if not href:
                        continue
                    is_next = bool(next_re and (next_re.search(href) or next_re.search(txt)))
                    if is_next and len(visited_seeds) + len(queue) < max_seed_visits:
                        if href not in visited_seeds and href not in queue:
                            queue.append(href)
                        continue
                    # Skip pure pagination query links (?page=2, ?p=3) unless explicitly targeted by link_filter_regex
                    if link_re is None and re.search(r"[?&](?:page|p)=\d+$", href, re.I):
                        continue
                    if link_re is None or link_re.search(href):
                        if href not in seen_cand and href not in visited_seeds:
                            seen_cand.add(href)
                            discovered.append(href)
                            if len(discovered) >= cand_limit:
                                break
        finally:
            try:
                disc_page.close()
            except Exception:
                pass

        if not discovered:
            return {
                "ok": True,
                "seed_urls_visited": list(visited_seeds),
                "seed_errors": seed_errors,
                "discovered_links_count": 0,
                "inspected_count": 0,
                "matched_candidates": [],
                "non_matching_count": 0,
                "skipped_errors": [],
            }

        batch_res = batch_inspect_pages(
            discovered,
            allow_local_test=allow_local_test,
            extract_patterns=all_pats_raw,
            include_images=include_images,
            include_links=False,
            max_chars_per_page=max_chars_per_page,
            per_page_timeout_ms=timeout_ms,
        )
        if not batch_res.get("ok"):
            return batch_res

        matched_candidates: list[dict] = []
        non_matching_count = 0
        skipped_errors: list[dict] = []
        for item in (batch_res.get("results") or []):
            if not item.get("ok"):
                skipped_errors.append({
                    "url": item.get("url", ""),
                    "error": item.get("error", ""),
                    "blocked_by_policy": bool(item.get("blocked_by_policy", False)),
                    "blocked_by_captcha": bool(item.get("blocked_by_captcha", False)),
                })
                continue
            mp = item.get("matched_patterns") or {}
            if not req_pats_raw or all(bool(mp.get(rp)) for rp in req_pats_raw):
                matched_candidates.append(item)
            else:
                non_matching_count += 1

        return {
            "ok": True,
            "seed_urls_visited": list(visited_seeds),
            "seed_errors": seed_errors,
            "discovered_links_count": len(discovered),
            "discovered_sample_urls": discovered[:8],
            "inspected_count": int(batch_res.get("succeeded_count", 0)),
            "matched_candidates": matched_candidates,
            "non_matching_count": non_matching_count,
            "skipped_errors": skipped_errors,
        }

    def discover_elements() -> dict:
        page = ensure_page()
        meta = _active_meta()
        items = page.evaluate(
            """() => {
                const out = [];
                const trim = (s, n) => String(s || '').replace(/\\s+/g, ' ').trim().slice(0, n);
                const nodes = document.querySelectorAll('a, button, input, textarea, select, [contenteditable="true"], h1, h2, h3, form');
                const buildSel = (el) => {
                    const tag = el.tagName.toLowerCase();
                    if (el.id) return '#' + CSS.escape(el.id);
                    const name = el.getAttribute('name') || '';
                    if (name) {
                        const cand = tag + '[name="' + name.replace(/"/g, '\\\\"') + '"]';
                        if (document.querySelectorAll(cand).length === 1) return cand;
                    }
                    const href = tag === 'a' ? (el.getAttribute('href') || '') : '';
                    if (href && href.length <= 120 && !href.startsWith('javascript:')) {
                        const cand = 'a[href="' + href.replace(/"/g, '\\\\"') + '"]';
                        if (document.querySelectorAll(cand).length === 1) return cand;
                    }
                    const parts = [];
                    let cur = el;
                    for (let depth = 0; cur && cur.nodeType === 1 && depth < 4; depth++) {
                        const t = cur.tagName.toLowerCase();
                        if (cur.id) { parts.unshift('#' + CSS.escape(cur.id)); break; }
                        let nth = 1;
                        let sib = cur.previousElementSibling;
                        while (sib) { if (sib.tagName === cur.tagName) nth++; sib = sib.previousElementSibling; }
                        parts.unshift(t + ':nth-of-type(' + nth + ')');
                        cur = cur.parentElement;
                    }
                    return parts.join(' > ');
                };
                for (const el of nodes) {
                    if (out.length >= 60) break;
                    const tag = el.tagName.toLowerCase();
                    const type = (el.getAttribute('type') || '').toLowerCase();
                    const id = el.id || '';
                    const name = el.getAttribute('name') || '';
                    const forLabel = id ? document.querySelector('label[for="' + id.replace(/"/g, '\\\\"') + '"]') : null;
                    const label = trim(
                        el.getAttribute('aria-label') || (forLabel ? forLabel.innerText : '') ||
                        el.getAttribute('placeholder') || el.innerText || el.value || '', 80
                    );
                    const item = {
                        tag, type, id, name, label,
                        selector: buildSel(el),
                        blocked: type === 'password',
                    };
                    if (tag === 'a') {
                        const href = el.getAttribute('href') || '';
                        if (href) item.href = href.slice(0, 180);
                    }
                    if (tag === 'select') {
                        item.options = Array.from(el.options || []).slice(0, 20).map(o => ({
                            value: String(o.value || ''),
                            text: trim(o.text, 60),
                        }));
                    }
                    if (type === 'file') {
                        item.accept = String(el.getAttribute('accept') || '').slice(0, 80);
                    }
                    if (el.isContentEditable) item.contenteditable = true;
                    out.push(item);
                }
                return out;
            }"""
        )
        return {
            "ok": True,
            "tab_id": meta["tab_id"],
            "nav_generation": meta["nav_generation"],
            "url": page.url or "",
            "elements": items if isinstance(items, list) else [],
        }

    def read_content(max_chars: int = 12000) -> dict:
        page = ensure_page()
        meta = _active_meta()
        data = page.evaluate(
            """(limit) => ({
                title: document.title || '',
                url: location.href || '',
                text: (document.body ? document.body.innerText : '').trim().slice(0, limit)
            })""",
            int(max_chars),
        )
        return {
            "ok": True,
            "tab_id": meta["tab_id"],
            "nav_generation": meta["nav_generation"],
            "title": str(data.get("title") or ""),
            "url": str(data.get("url") or ""),
            "text": str(data.get("text") or ""),
        }

    def aria_snapshot(max_chars: int = 10000) -> dict:
        page = ensure_page()
        meta = _active_meta()
        try:
            snap = page.locator("body").aria_snapshot(timeout=5000)
        except Exception:
            snap = ""
        return {
            "ok": True,
            "tab_id": meta["tab_id"],
            "nav_generation": meta["nav_generation"],
            "title": page.title() or "",
            "url": page.url or "",
            "transfer_candidates": page.evaluate(_TRANSFER_SURFACE),
            "snapshot": str(snap or "")[: max(500, min(16000, int(max_chars)))],
        }

    def extract_structured(max_items: int = 60) -> dict:
        page = ensure_page()
        data = page.evaluate(
            """(cap) => {
                const trim = (s, n) => String(s || '').replace(/\\s+/g, ' ').trim().slice(0, n);
                const links = [];
                for (const a of document.querySelectorAll('a[href]')) {
                    if (links.length >= cap) break;
                    const text = trim(a.innerText || a.getAttribute('aria-label') || a.title, 120);
                    const href = a.href || a.getAttribute('href') || '';
                    if (href && !href.startsWith('javascript:')) {
                        links.push({text, href});
                    }
                }
                const images = [];
                for (const img of document.querySelectorAll('img')) {
                    if (images.length >= cap) break;
                    const alt = trim(img.alt || img.title || img.getAttribute('aria-label'), 100);
                    const src = trim(img.getAttribute('src'), 160);
                    const cls = trim(img.className, 80);
                    if (alt || src || cls) images.push({alt, src, class: cls});
                }
                const tables = [];
                for (const tbl of document.querySelectorAll('table')) {
                    if (tables.length >= 6) break;
                    const rows = [];
                    for (const tr of tbl.querySelectorAll('tr')) {
                        if (rows.length >= 40) break;
                        const cells = Array.from(tr.querySelectorAll('th, td')).map(c => trim(c.innerText, 120));
                        if (cells.some(Boolean)) rows.push(cells);
                    }
                    if (rows.length) tables.push(rows);
                }
                const headings = Array.from(document.querySelectorAll('h1, h2, h3')).slice(0, 25).map(h => ({
                    level: h.tagName.toLowerCase(),
                    text: trim(h.innerText, 140),
                }));
                const meta = {};
                for (const el of document.querySelectorAll('[data-level], [data-country], [data-flag], [data-status], [data-profile-privacy]')) {
                    const key = el.id || el.className || el.tagName.toLowerCase();
                    meta[String(key).slice(0, 50)] = Object.assign({}, el.dataset);
                }
                return {
                    title: document.title || '',
                    url: location.href || '',
                    headings,
                    links,
                    images,
                    tables,
                    meta,
                    text_preview: trim(document.body ? document.body.innerText : '', 6000),
                };
            }""",
            max(10, min(100, int(max_items))),
        )
        return {"ok": True, **(data if isinstance(data, dict) else {})}

    def capture_screenshot() -> dict:
        import base64
        page = ensure_page()
        raw_png = page.screenshot(type="png", full_page=False, timeout=8000)
        return {
            "ok": True,
            "title": page.title() or "",
            "url": page.url or "",
            "png_b64": base64.b64encode(raw_png).decode("ascii"),
            "bytes": len(raw_png),
        }

    def set_content(html: str, timeout_ms: int = 15000) -> dict:
        # A local draft preview loaded as content (origin about:blank): no file:// access, and every
        # remote image still passes _route_guard's SSRF policy.
        route_policy["allow_local_test"] = False
        route_policy["last_blocked_reason"] = ""
        route_policy["redirect_hops"] = 0
        page = ensure_page()
        try:
            page.set_content(str(html or ""), wait_until="load", timeout=timeout_ms)
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:300]}
        gen = _bump_nav_gen(active_idx)
        meta = _active_meta()
        try:
            info = page.evaluate("() => ({title: document.title || '', images: document.images.length})")
        except Exception:
            info = {"title": "", "images": 0}
        return {"ok": True, "title": str(info.get("title") or ""), "image_count": int(info.get("images") or 0),
                "nav_generation": gen, "tab_id": meta.get("tab_id", "")}

    def verify_preview_images(selector: str, expected_count: int, checks: list[str]) -> dict:
        page = ensure_page()
        result = page.evaluate(
            r"""({selector, expectedCount, checks}) => {
                const matches = document.querySelectorAll(selector);
                const root = matches.length === 1 ? matches[0] : null;
                if (!root || !root.checkVisibility({visibilityProperty: true, opacityProperty: true})
                    || root.closest('textarea, input, [contenteditable="true"]')) {
                    return {verified: false, preview_visible: false};
                }
                const images = root.querySelectorAll('img');
                const loaded = [], failed = [];
                const sizes = [], sources = new Set();
                for (let i = 0; i < Math.min(images.length, 40); i++) {
                    const img = images[i];
                    const box = img.getBoundingClientRect();
                    const visible = img.checkVisibility({visibilityProperty: true, opacityProperty: true})
                        && box.width > 0 && box.height > 0;
                    const ready = visible && img.complete && img.naturalWidth > 0 && img.naturalHeight > 0;
                    (ready ? loaded : failed).push(i + 1);
                    if (ready) {
                        sizes.push([box.width, box.height]);
                        sources.add(img.currentSrc);
                    }
                }
                const imagesReady = images.length === expectedCount && loaded.length === expectedCount;
                const quality = {};
                if (checks.includes('equal_size')) {
                    quality.equal_size = imagesReady && sizes.every(([w, h]) =>
                        Math.abs(w - sizes[0][0]) < 1 && Math.abs(h - sizes[0][1]) < 1);
                }
                if (checks.includes('different_sources')) {
                    quality.different_sources = imagesReady && sources.size === expectedCount;
                }
                if (checks.includes('no_emoji')) {
                    quality.no_emoji = !/[\uFE0F\u20E3]|\p{Emoji_Presentation}|\p{Extended_Pictographic}/u.test(root.innerText);
                }
                if (checks.includes('colored_headings')) {
                    const base = getComputedStyle(root).color;
                    const headings = [...root.querySelectorAll('h1,h2,h3,h4,h5,h6,[role=heading],strong,b')]
                        .filter(el => el.innerText.trim() && el.checkVisibility({opacityProperty: true, visibilityProperty: true}));
                    quality.colored_headings = headings.some(el =>
                        [el, ...el.querySelectorAll('span,font')].some(part => getComputedStyle(part).color !== base));
                }
                return {
                    preview_visible: true, image_count: images.length,
                    loaded_indexes: loaded, unverified_indexes: failed,
                    quality_checks: quality,
                    verified: imagesReady && Object.values(quality).every(Boolean),
                };
            }""",
            {"selector": selector, "expectedCount": expected_count, "checks": checks},
        )
        return {"ok": True, **_active_meta(), **result, "url": page.url}

    def wait_for(selector: str = "", text: str = "", timeout_ms: int = 5000) -> dict:
        page = ensure_page()
        ms = max(200, min(12000, int(timeout_ms)))
        if selector:
            page.locator(selector).first.wait_for(state="visible", timeout=ms)
            return {"ok": True, "matched": selector, "url": page.url or ""}
        if text:
            page.get_by_text(text).first.wait_for(state="visible", timeout=ms)
            return {"ok": True, "matched": text, "url": page.url or ""}
        page.wait_for_load_state("domcontentloaded", timeout=ms)
        return {"ok": True, "matched": "domcontentloaded", "url": page.url or ""}

    def fill_input(selector: str, value: str, expected_nav_generation: int | None = None) -> dict:
        page = ensure_page()
        meta = _active_meta()
        if expected_nav_generation is not None and int(expected_nav_generation) != meta["nav_generation"]:
            return {
                "ok": False,
                "stale_element": True,
                "nav_generation": meta["nav_generation"],
                "error": "Sayfa değiştiği için önceki DOM/seçici referansı bayatladı; ögeleri yeniden keşfet.",
            }
        check = page.evaluate(
            """(sel) => {
                const el = document.querySelector(sel);
                if (!el) return {ok: false, error: 'Öge bulunamadı'};
                const tag = el.tagName.toLowerCase();
                const type = (el.getAttribute('type') || '').toLowerCase();
                const hint = ((el.name || '') + ' ' + (el.id || '') + ' ' + (el.getAttribute('autocomplete') || '')).toLowerCase();
                if (type === 'password' || /password|passwd|otp|cvv|card|token|secret/.test(hint)) {
                    return {ok: false, error: 'Parola veya hassas kimlik alanlarına otomatik yazılamaz.'};
                }
                if (type === 'file') {
                    return {ok: false, error: 'Dosya yükleme alanı için browser.upload_file aracını kullan.'};
                }
                if (!['input', 'textarea', 'select'].includes(tag) && !el.isContentEditable) {
                    return {ok: false, error: 'Hedef bir form girdi alanı değil.'};
                }
                const opts = tag === 'select'
                    ? Array.from(el.options || []).map(o => ({value: String(o.value || ''), text: String(o.text || '').trim()}))
                    : [];
                return {ok: true, tag, type, contenteditable: !!el.isContentEditable, options: opts};
            }""",
            selector,
        )
        if not check.get("ok"):
            return check
        tag = str(check.get("tag") or "")
        itype = str(check.get("type") or "")
        loc = page.locator(selector).first
        if tag == "select":
            chosen = ""
            try:
                res_sel = loc.select_option(value=value, timeout=5000)
                chosen = res_sel[0] if res_sel else ""
            except Exception:
                try:
                    res_sel = loc.select_option(label=value, timeout=5000)
                    chosen = res_sel[0] if res_sel else ""
                except Exception:
                    vlow = str(value or "").strip().casefold()
                    match_opt = next(
                        (
                            o["value"] for o in (check.get("options") or [])
                            if vlow and (vlow == o["value"].casefold() or vlow == o["text"].casefold() or vlow in o["text"].casefold())
                        ),
                        None,
                    )
                    if match_opt is None:
                        avail = ", ".join(f"{o['text']} ({o['value']})" for o in (check.get("options") or [])[:12])
                        return {"ok": False, "error": f"Seçenek bulunamadı: '{value}'. Mevcut seçenekler: {avail}"}
                    res_sel = loc.select_option(value=match_opt, timeout=5000)
                    chosen = res_sel[0] if res_sel else str(match_opt)
            observed_info = page.evaluate(
                """(sel) => {
                    const el = document.querySelector(sel);
                    if (!el) return {value: '', label: ''};
                    const opt = el.options && el.selectedIndex >= 0 ? el.options[el.selectedIndex] : null;
                    return {value: String(el.value || ''), label: opt ? String(opt.text || '').trim() : ''};
                }""",
                selector,
            )
            return {
                "ok": True,
                "kind": "select",
                "value": str((observed_info or {}).get("value") or chosen),
                "selected_label": str((observed_info or {}).get("label") or ""),
                "matched": bool((observed_info or {}).get("value") == chosen or (observed_info or {}).get("label")),
                "tab_id": meta["tab_id"],
                "nav_generation": meta["nav_generation"],
                "url": page.url or "",
            }
        if itype in ("checkbox", "radio"):
            want = str(value or "").strip().casefold() in ("true", "1", "yes", "evet", "on", "checked", "açık")
            loc.set_checked(want, timeout=5000)
            actual = bool(loc.is_checked(timeout=3000))
            return {
                "ok": True,
                "kind": itype,
                "value": "true" if actual else "false",
                "matched": actual == want,
                "tab_id": meta["tab_id"],
                "nav_generation": meta["nav_generation"],
                "url": page.url or "",
            }
        if check.get("contenteditable"):
            loc.click(timeout=5000)
            loc.fill(value, timeout=5000)
            observed = str(loc.inner_text(timeout=3000) or "").strip()
            return {
                "ok": True,
                "kind": "contenteditable",
                "value": observed,
                "matched": value.strip() in observed,
                "tab_id": meta["tab_id"],
                "nav_generation": meta["nav_generation"],
                "url": page.url or "",
            }
        loc.fill(value, timeout=5000)
        observed = loc.input_value(timeout=3000)
        return {
            "ok": True,
            "kind": "text",
            "value": observed,
            "matched": observed == value,
            "tab_id": meta["tab_id"],
            "nav_generation": meta["nav_generation"],
            "url": page.url or "",
        }

    def upload_file(selector: str, file_path: str, expected_nav_generation: int | None = None) -> dict:
        page = ensure_page()
        meta = _active_meta()
        if expected_nav_generation is not None and int(expected_nav_generation) != meta["nav_generation"]:
            return {
                "ok": False,
                "stale_element": True,
                "nav_generation": meta["nav_generation"],
                "error": "Sayfa değiştiği için önceki DOM/seçici referansı bayatladı; ögeleri yeniden keşfet.",
            }
        check = page.evaluate(
            """(sel) => {
                const el = document.querySelector(sel);
                if (!el) return {ok: false, error: 'Dosya yükleme ögesi bulunamadı'};
                const tag = el.tagName.toLowerCase();
                const type = (el.getAttribute('type') || '').toLowerCase();
                if (tag !== 'input' || type !== 'file') {
                    return {ok: false, error: 'Hedef öge bir dosya yükleme (<input type="file">) alanı değil.'};
                }
                return {ok: true};
            }""",
            selector,
        )
        if not check.get("ok"):
            return check
        page.locator(selector).first.set_input_files(file_path, timeout=6000)
        attached = page.evaluate(
            """(sel) => {
                const el = document.querySelector(sel);
                if (!el || !el.files) return [];
                return Array.from(el.files).map(f => ({name: String(f.name || ''), size: Number(f.size || 0), type: String(f.type || '')}));
            }""",
            selector,
        )
        expected_name = Path(file_path).name
        files_list = attached if isinstance(attached, list) else []
        verified = any(f.get("name") == expected_name and int(f.get("size") or 0) > 0 for f in files_list)
        return {
            "ok": verified,
            "verified": verified,
            "files": files_list,
            "tab_id": meta["tab_id"],
            "nav_generation": meta["nav_generation"],
            "url": page.url or "",
            **({} if verified else {"error": "Dosya tarayıcı dosya girdi alanına eklenemedi."}),
        }

    def describe_element(selector: str) -> dict:
        if not pages:
            return {"ok": False}
        page = ensure_page()
        loc = page.get_by_text(selector[5:].strip()) if selector.startswith("text=") else page.locator(selector)
        if not loc.count():
            return {"ok": False}
        return loc.first.evaluate(
            """(el) => {
                const b = el.closest('button, a, input, [role=button], [onclick]') || el;
                const f = b.form || null;
                const send = !!f && (b.type === 'submit' || b.type === 'image');
                const typed = !!f && [...f.elements].some(e => e.value && (e.tagName === 'TEXTAREA' ||
                    ['text', 'email', 'tel', 'password', 'number', 'date'].includes(e.type)));
                const written = [...document.querySelectorAll('input, textarea, [contenteditable=""], [contenteditable=true]')].filter(e =>
                    e.isContentEditable ? e.innerText.trim() : e.value && e.value !== e.defaultValue && (e.tagName === 'TEXTAREA' ||
                    ['text', 'email', 'tel', 'password', 'number', 'date', 'url'].includes(e.type)) && !/^(q|s|query|search)$/i.test(e.name) &&
                    !e.closest('[role=search]'));
                const chooses = b.closest('label, summary, select, textarea, [role=tab], [role=option], [role=checkbox], [role=radio], [role=menuitem]');
                const goes = b.tagName === 'A' && !/^(#|javascript:|$)/i.test((b.getAttribute('href') || '').trim());
                const button = b.tagName === 'BUTTON' || b.getAttribute('role') === 'button' ||
                    (b.tagName === 'INPUT' ? ['submit', 'image', 'button'].includes(b.type) :
                     !chooses && !b.isContentEditable && (b.hasAttribute('onclick') || !goes && getComputedStyle(b).cursor === 'pointer'));
                const said = [b.innerText, b.tagName === 'INPUT' ? b.value : '', b.getAttribute('aria-label'), b.title]
                    .map(t => (t || '').replace(/\\s+/g, ' ').trim()).filter(Boolean);
                const names = said.filter((t, i) => !said.some((o, j) => j !== i && o.includes(t) && (o !== t || j < i)));
                return {ok: true, button, typed: written.length > 0, submits: send && typed && f.method === 'post',
                        secret: written.some(e => e.type === 'password'),
                        written: written.filter(e => e.type !== 'password').map(e => e.isContentEditable ? e.innerText : e.value).join('\\n').slice(0, 4000),
                        label: names.join(' ').slice(0, 160)};
            }""", timeout=2000)

    def click_element(selector: str, expected_nav_generation: int | None = None) -> dict:
        page = ensure_page()
        meta = _active_meta()
        if expected_nav_generation is not None and int(expected_nav_generation) != meta["nav_generation"]:
            return {
                "ok": False,
                "stale_element": True,
                "nav_generation": meta["nav_generation"],
                "error": "Sayfa değiştiği için önceki DOM/seçici referansı bayatladı; ögeleri yeniden keşfet.",
            }
        if selector.startswith("text="):
            raw_txt = selector[5:].strip()
            if re.search(r"(?i)captcha|recaptcha|turnstile|hcaptcha|verify you are human", raw_txt):
                return {"ok": False, "error": "CAPTCHA/bot doğrulama ögesine tıklanmaz."}
            check = {"ok": True, "text": raw_txt[:80]}
            loc = page.get_by_text(raw_txt).first
        else:
            check = page.evaluate(
                """(sel) => {
                    const el = document.querySelector(sel);
                    if (!el) return {ok: false, error: 'Tıklanacak öge bulunamadı'};
                    const txt = ((el.innerText || '') + ' ' + (el.id || '') + ' ' + (el.className || '')).toLowerCase();
                    if (/captcha|recaptcha|turnstile|hcaptcha|verify you are human/.test(txt)) {
                        return {ok: false, error: 'CAPTCHA/bot doğrulama ögesine tıklanmaz.'};
                    }
                    return {ok: true, text: (el.innerText || el.value || '').trim().slice(0, 80)};
                }""",
                selector,
            )
            if not check.get("ok"):
                return check
            loc = page.locator(selector).first
        before_url = page.url or ""
        loc.click(timeout=5000)
        try:
            page.wait_for_load_state("domcontentloaded", timeout=3500)
        except Exception:
            pass
        after_url = page.url or ""
        if after_url != before_url:
            _bump_nav_gen(active_idx)
        try:
            preview = str(page.evaluate("() => (document.body ? document.body.innerText : '').trim().slice(0, 900)") or "")
        except Exception:
            preview = ""
        return {
            "ok": True,
            "text": check.get("text", ""),
            "tab_id": meta["tab_id"],
            "nav_generation": meta["nav_generation"],
            "url": after_url,
            "title": page.title() or "",
            "navigated": after_url != before_url,
            "text_preview": preview,
        }

    def manage_tabs(action: str, index: int = 0) -> dict:
        nonlocal pages, active_idx
        ensure_page()
        while len(tab_meta) < len(pages):
            tab_meta.append(_new_tab_meta())
        if action == "list":
            tabs = [
                {
                    "index": i,
                    "tab_id": tab_meta[i]["tab_id"],
                    "nav_generation": tab_meta[i]["nav_generation"],
                    "title": p.title(),
                    "url": p.url,
                    "active": i == active_idx,
                }
                for i, p in enumerate(pages)
            ]
            return {"ok": True, "tabs": tabs}
        if action == "new":
            if len(pages) >= 6:
                return {"ok": False, "error": "İzole tarayıcıda en fazla 6 sekme açılabilir."}
            pages.append(context.new_page())
            tab_meta.append(_new_tab_meta())
            active_idx = len(pages) - 1
            return {
                "ok": True,
                "active_index": active_idx,
                "tab_id": tab_meta[active_idx]["tab_id"],
                "count": len(pages),
            }
        if action == "switch":
            if not 0 <= index < len(pages):
                return {"ok": False, "error": "Geçersiz sekme dizini."}
            active_idx = index
            return {
                "ok": True,
                "active_index": active_idx,
                "tab_id": tab_meta[active_idx]["tab_id"],
                "nav_generation": tab_meta[active_idx]["nav_generation"],
                "url": pages[active_idx].url,
            }
        if action == "close":
            if len(pages) <= 1:
                return {"ok": False, "error": "Son kalan sekme kapatılamaz; oturumu kapatmayı kullan."}
            target = index if 0 <= index < len(pages) else active_idx
            pages[target].close()
            pages.pop(target)
            if target < len(tab_meta):
                tab_meta.pop(target)
            active_idx = max(0, min(active_idx, len(pages) - 1))
            return {
                "ok": True,
                "active_index": active_idx,
                "tab_id": tab_meta[active_idx]["tab_id"],
                "count": len(pages),
            }
        return {"ok": False, "error": f"Bilinmeyen sekme işlemi: {action}"}

    try:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            req_id = ""
            try:
                req = json.loads(line)
                req_id = str(req.get("id") or "")
                op = str(req.get("op") or "")
                params = req.get("params") or {}
                if op == "close":
                    print(json.dumps({"id": req_id, "ok": True}, ensure_ascii=False), flush=True)
                    break
                elif op == "navigate":
                    out = navigate(
                        str(params.get("url", "")),
                        bool(params.get("allow_local_test", False)),
                        int(params.get("timeout_ms", 12000)),
                    )
                elif op == "batch_inspect_pages":
                    out = batch_inspect_pages(
                        list(params.get("urls") or []),
                        bool(params.get("allow_local_test", False)),
                        list(params.get("extract_patterns") or []),
                        bool(params.get("include_images", True)),
                        bool(params.get("include_links", False)),
                        int(params.get("max_chars_per_page", 900)),
                        int(params.get("per_page_timeout_ms", 8000)),
                    )
                elif op == "discover_and_filter":
                    out = discover_and_filter(
                        list(params.get("seed_urls") or []),
                        str(params.get("link_filter_regex", "")),
                        list(params.get("require_all_patterns") or []),
                        list(params.get("extract_patterns") or []),
                        str(params.get("next_page_regex", "")),
                        int(params.get("max_candidates", 12)),
                        bool(params.get("allow_local_test", False)),
                        bool(params.get("include_images", True)),
                        int(params.get("max_chars_per_page", 900)),
                        int(params.get("per_page_timeout_ms", 8000)),
                    )
                elif op == "discover_elements":
                    out = discover_elements()
                elif op == "read_content":
                    out = read_content(int(params.get("max_chars", 12000)))
                elif op == "aria_snapshot":
                    out = aria_snapshot(int(params.get("max_chars", 10000)))
                elif op == "extract_structured":
                    out = extract_structured(int(params.get("max_items", 60)))
                elif op == "screenshot":
                    out = capture_screenshot()
                elif op == "set_content":
                    out = set_content(str(params.get("html", "")), int(params.get("timeout_ms", 15000)))
                elif op == "verify_preview_images":
                    out = verify_preview_images(
                        str(params["selector"]), int(params["expected_count"]), list(params.get("checks") or []),
                    )
                elif op == "wait_for":
                    out = wait_for(
                        str(params.get("selector", "")),
                        str(params.get("text", "")),
                        int(params.get("timeout_ms", 5000)),
                    )
                elif op == "fill_input":
                    out = fill_input(
                        str(params.get("selector", "")),
                        str(params.get("value", "")),
                        params.get("expected_nav_generation"),
                    )
                elif op == "upload_file":
                    out = upload_file(
                        str(params.get("selector", "")),
                        str(params.get("file_path", "")),
                        params.get("expected_nav_generation"),
                    )
                elif op == "describe_element":
                    out = describe_element(str(params.get("selector", "")))
                elif op == "click_element":
                    out = click_element(
                        str(params.get("selector", "")),
                        params.get("expected_nav_generation"),
                    )
                elif op == "tabs":
                    out = manage_tabs(str(params.get("action", "list")), int(params.get("index", 0)))
                else:
                    out = {"ok": False, "error": f"Bilinmeyen tarayıcı işlemi: {op}"}
                out["id"] = req_id
            except Exception as exc:
                out = {"id": req_id, "ok": False, "error": str(exc)[:300]}
            print(json.dumps(out, ensure_ascii=False), flush=True)
    finally:
        try:
            if context is not None:
                context.close()
        except Exception:
            pass
        try:
            if browser is not None:
                browser.close()
        except Exception:
            pass
        try:
            pw.stop()
        except Exception:
            pass
        try:
            pinning_proxy.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

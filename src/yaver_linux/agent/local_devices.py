"""Validation for opening a local network device (router/modem/NAS admin page) in the user's own browser.

Yaver's fetchers (web.read_page, Playwright browser.*) keep blocking non-global addresses (SSRF). This module
only decides whether an address may be *handed to the user's browser*: it must be the current default gateway,
or a neighbour that the kernel has actually seen on a directly connected private subnet. Loopback, cloud
metadata, multicast and public addresses are refused; credentials in the URL are refused.
"""
from __future__ import annotations

import ipaddress
import json
import re
import subprocess
from typing import Any, Callable
from urllib.parse import urlsplit

from ..security import PolicyError

_METADATA = {ipaddress.ip_address("169.254.169.254"), ipaddress.ip_address("169.254.170.2"),
             ipaddress.ip_address("100.100.100.200")}
_PATH_RE = re.compile(r"^/[A-Za-z0-9._~!$&'()*+,;=:@%/-]{0,200}$")

Runner = Callable[[list[str]], str]


def _run(argv: list[str]) -> str:
    try:
        cp = subprocess.run(argv, capture_output=True, text=True, timeout=3, check=False,
                            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return ""
    return cp.stdout if cp.returncode == 0 else ""


def _json(text: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(text or "[]")
    except ValueError:
        return []
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def network_view(run: Runner = _run) -> dict[str, Any]:
    routes = _json(run(["/usr/bin/ip", "-j", "route", "show", "default"]))
    gateways = [str(r.get("gateway")) for r in routes if r.get("gateway")]
    nets = []
    for link in _json(run(["/usr/bin/ip", "-j", "addr", "show"])):
        if str(link.get("ifname") or "") == "lo":
            continue
        for a in link.get("addr_info") or []:
            try:
                nets.append(ipaddress.ip_interface(f"{a.get('local')}/{a.get('prefixlen')}").network)
            except ValueError:
                continue
    neigh = []
    for n in _json(run(["/usr/bin/ip", "-j", "neigh", "show"])):
        states = {str(s).upper() for s in (n.get("state") or [])}
        if n.get("dst") and states & {"REACHABLE", "STALE", "DELAY", "PROBE", "PERMANENT"}:
            neigh.append(str(n["dst"]))
    return {"gateways": gateways, "networks": nets, "neighbours": neigh}


def _is_local_device_ip(ip: ipaddress._BaseAddress) -> bool:
    if ip in _METADATA or ip.is_loopback or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return False
    if isinstance(ip, ipaddress.IPv4Address):
        return ip.is_private or ip.is_link_local
    return ip.is_link_local or ip in ipaddress.ip_network("fc00::/7")


def resolve_local_device_url(target: str, *, run: Runner = _run) -> str:
    raw = str(target or "").strip()
    view = network_view(run)
    scheme, port, path = "http", None, "/"
    if raw.casefold() in ("", "gateway", "router", "modem", "ağ geçidi", "ag gecidi"):
        if not view["gateways"]:
            raise PolicyError("Varsayılan ağ geçidi bulunamadı; yerel cihaz adresi doğrulanamadı.")
        host = view["gateways"][0]
    else:
        if "://" not in raw:
            raw = "http://" + raw
        parts = urlsplit(raw)
        if parts.scheme not in ("http", "https"):
            raise PolicyError("Yerel cihaz yalnız http veya https ile açılabilir.")
        if parts.username or parts.password or "@" in parts.netloc:
            raise PolicyError("Adreste kullanıcı adı veya parola olamaz; parolayı kullanıcı tarayıcıda kendisi girer.")
        if parts.query or parts.fragment:
            raise PolicyError("Yerel cihaz adresinde sorgu parametresi kabul edilmiyor.")
        scheme = parts.scheme
        host = parts.hostname or ""
        try:
            port = parts.port
        except ValueError:
            raise PolicyError("Geçersiz bağlantı noktası.") from None
        path = parts.path or "/"
        if not _PATH_RE.fullmatch(path) or ".." in path:
            raise PolicyError("Geçersiz yerel cihaz yolu.")
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        raise PolicyError("Yerel cihaz IP adresiyle belirtilmeli (ör. ağ geçidi 192.168.1.1); ad çözümlemesi kullanılmaz.") from None
    if not _is_local_device_ip(ip):
        raise PolicyError("Bu adres yerel ağdaki özel bir cihaz adresi değil; açılmadı.")
    known = str(ip) in view["gateways"] or str(ip) in view["neighbours"]
    on_link = any(ip in net for net in view["networks"] if net.prefixlen < net.max_prefixlen)
    if not (known and on_link):
        raise PolicyError("Bu adres ne varsayılan ağ geçidi ne de doğrudan bağlı ağda görülen bir cihaz; açılmadı.")
    host_txt = f"[{ip}]" if ip.version == 6 else str(ip)
    return f"{scheme}://{host_txt}{f':{port}' if port else ''}{path}"


_LOOPBACK_URL_RE = re.compile(r"(?i)(?<![\w.@/-])(?:https?://)?(localhost|127(?:\.\d{1,3}){3}|\[::1\])(?::(\d{1,5}))?(?![\w.@-]|:\d)")


def _loopback_origin(host: str, port: int | None, scheme: str) -> tuple[str, int]:
    return host.strip("[]").casefold(), port or (443 if scheme == "https" else 80)


def loopback_pages_named(text: str) -> frozenset[tuple[str, int]]:
    """Servers on this very computer whose address the user wrote ("http://localhost:3000 sayfasını aç")."""
    out = set()
    for m in _LOOPBACK_URL_RE.finditer(str(text or "")):
        scheme = "https" if m.group(0).casefold().startswith("https") else "http"
        out.add(_loopback_origin(m.group(1), int(m.group(2)) if m.group(2) else None, scheme))
    return frozenset(out)


def named_loopback_url(url: str, named: frozenset[tuple[str, int]]) -> str:
    """The url when it leads to a server in `named`, else "". No page, file or model can add one: only the user's words do."""
    try:
        parts = urlsplit(str(url or "").strip())
        port = parts.port
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or parts.username or parts.password or any(ord(c) < 33 for c in url.strip()):
        return ""
    return parts.geturl() if _loopback_origin(parts.hostname or "", port, parts.scheme) in named else ""

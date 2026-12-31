"""Production-grade Model Context Protocol (MCP) JSON-RPC 2.0 stdio client & manager.

Features:
- Protocol version negotiation (`2025-03-26` preferred, `2024-11-05` fallback) on Python 3.14 stdlib.
- Strict explicit server configuration only; never auto-installs or auto-starts untrusted servers.
- Per-server and per-tool permission boundaries (`read_only_tools`, `allowed_tools`, `blocked_tools`,
  `default_risk`, `requires_approval`), unified with Root/Suggestion modes.
- Secret redaction on outgoing arguments/logs and incoming tool outputs.
- Bounded output size, `UntrustedContent(TrustBoundary.MCP_SERVER)` prompt-injection isolation,
  crash detection, error reporting, and deterministic process-group teardown.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import threading
import time
from typing import Any

from ..security import PolicyError, require_normal_user
from .contracts import CapabilitySpec, RiskLevel, TrustBoundary, UntrustedContent, sanitize_external_output, validate_schema
from .registry import CapabilityRegistry

SUPPORTED_MCP_PROTOCOLS = ("2025-03-26", "2024-11-05")
MCP_PROTOCOL_VERSION = SUPPORTED_MCP_PROTOCOLS[0]
SERVER_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{0,39}$")
TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,79}$")
MAX_MCP_TOOLS_PER_SERVER = 64
MAX_MCP_LINE_BYTES = 4 * 1024 * 1024  # 4 MiB bounded cap for rich schemas & PNG screenshots

FORBIDDEN_ENV_KEYS = frozenset({
    "LD_PRELOAD", "LD_LIBRARY_PATH", "PYTHONPATH", "PYTHONSTARTUP",
    "COMPUTER_USE_LINUX_ENABLE_SHELL", "COMPUTER_USE_LINUX_ENABLE_REPL",
    "COMPUTER_USE_LINUX_REPL_ONLY",
})

SECRET_VALUE_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_\-]{12,}|ghp_[A-Za-z0-9]{16,}|gho_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,}|"
    r"glpat-[A-Za-z0-9_\-]{12,}|npm_[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}|"
    r"ya29\.[A-Za-z0-9._\-]{12,}|eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+|"
    r"AIza[0-9A-Za-z\-_]{20,}|Bearer\s+[A-Za-z0-9._\-]{16,}|"
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)|"
    r"(?i:api[_\-]?key|secret[_\-]?key|access[_\-]?token|refresh[_\-]?token|password|passwd|parola|[sş]ifre|passphrase)\s*[:=]\s*['\"]?[^\s'\",;]{4,})"
)


def redact_mcp_text(text: str) -> str:
    clean = sanitize_external_output(text or "", max_chars=131072)
    return SECRET_VALUE_RE.sub("[GİZLİ_VERİ_MASKELENDİ]", clean)


@dataclass(frozen=True)
class McpServerConfig:
    name: str
    command: str
    args: tuple[str, ...] = ()
    enabled: bool = False
    read_only_tools: tuple[str, ...] = ()
    allowed_tools: tuple[str, ...] = ()
    blocked_tools: tuple[str, ...] = ()
    default_risk: RiskLevel = RiskLevel.MEDIUM
    requires_approval: bool = False  # the owner can make every changing tool of a server ask
    timeout_s: float = 12.0
    max_output_bytes: int = 32768
    env_allowlist: tuple[str, ...] = ("PATH", "HOME", "LANG", "LC_ALL", "PYTHONPATH")
    env_overrides: tuple[tuple[str, str], ...] = ()
    idle_timeout_s: float = 0.0
    description_tr: str = ""
    expected_sha256: str = ""
    expected_version: str = ""
    source_url: str = ""

    def validate(self) -> None:
        if not SERVER_NAME_RE.fullmatch(self.name):
            raise PolicyError(f"Geçersiz MCP sunucu adı: {self.name!r}")
        cmd_path = Path(self.command)
        if not cmd_path.is_absolute() or not cmd_path.is_file():
            raise PolicyError(f"MCP sunucu yürütülebiliri mutlak ve mevcut bir dosya olmalıdır: {self.command}")
        if self.expected_sha256 and not re.fullmatch(r"[0-9a-fA-F]{64}", self.expected_sha256.strip()):
            raise PolicyError("MCP sunucu SHA-256 özeti 64 karakterlik geçerli onaltılık değer olmalıdır.")
        if self.source_url and not str(self.source_url).strip().startswith("https://"):
            raise PolicyError("MCP sunucu kaynak adresi yalnızca https:// olabilir.")
        if any(not isinstance(a, str) or "\x00" in a for a in self.args):
            raise PolicyError("MCP sunucu argümanları geçersiz.")
        if not 1.0 <= self.timeout_s <= 60.0:
            raise PolicyError("MCP zaman aşımı 1–60 saniye aralığında olmalıdır.")
        if not 512 <= self.max_output_bytes <= 131072:
            raise PolicyError("MCP çıktı sınırı geçersiz.")
        if not 0.0 <= self.idle_timeout_s <= 600.0:
            raise PolicyError("MCP boşta kapanma süresi 0–600 saniye aralığında olmalıdır.")
        for k, v in self.env_overrides:
            if not isinstance(k, str) or not isinstance(v, str) or "\x00" in k or "\x00" in v:
                raise PolicyError("Geçersiz MCP ortam değişkeni.")
            if k in FORBIDDEN_ENV_KEYS:
                raise PolicyError(f"Güvenlik politikası gereği '{k}' ortam değişkeni MCP sunucusuna verilemez.")
            if SECRET_VALUE_RE.search(f"{k}={v}"):
                raise PolicyError("Gizli kimlik bilgisi MCP ortam değişkenine yazılamaz.")

    def is_tool_permitted(self, tool_name: str) -> bool:
        if tool_name in self.blocked_tools:
            return False
        if self.allowed_tools and tool_name not in self.allowed_tools:
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "command": self.command,
            "args": list(self.args),
            "enabled": self.enabled,
            "read_only_tools": list(self.read_only_tools),
            "allowed_tools": list(self.allowed_tools),
            "blocked_tools": list(self.blocked_tools),
            "default_risk": int(self.default_risk),
            "requires_approval": self.requires_approval,
            "timeout_s": self.timeout_s,
            "max_output_bytes": self.max_output_bytes,
            "env_allowlist": list(self.env_allowlist),
            "env_overrides": {k: v for k, v in self.env_overrides},
            "idle_timeout_s": self.idle_timeout_s,
            "description_tr": self.description_tr,
            "expected_sha256": self.expected_sha256,
            "expected_version": self.expected_version,
            "source_url": self.source_url,
        }


class McpClientError(RuntimeError):
    """Raised when an MCP server connection, handshake, or tool call fails."""


class McpStdioClient:
    """Lifecycle-managed MCP JSON-RPC 2.0 stdio client for a single configured server."""

    def __init__(self, config: McpServerConfig) -> None:
        config.validate()
        self.config = config
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._next_id = 1
        self._connected = False
        self._negotiated_protocol = ""
        self._server_info: dict[str, Any] = {}
        self._server_capabilities: dict[str, Any] = {}
        self._discovered_tools: list[dict[str, Any]] = []
        self._last_error = ""
        self._last_activity = 0.0
        self._idle_timer: threading.Timer | None = None

    def _schedule_idle_locked(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None
        if self.config.idle_timeout_s > 0:
            t = threading.Timer(self.config.idle_timeout_s, self._check_idle)
            t.daemon = True
            t.start()
            self._idle_timer = t

    def _check_idle(self) -> None:
        with self._lock:
            if self.connected and (time.monotonic() - self._last_activity) >= self.config.idle_timeout_s:
                self._close_locked()

    @property
    def connected(self) -> bool:
        return self._connected and self._proc is not None and self._proc.poll() is None

    @property
    def negotiated_protocol(self) -> str:
        return self._negotiated_protocol

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def server_info(self) -> dict[str, Any]:
        return dict(self._server_info)

    @property
    def server_capabilities(self) -> dict[str, Any]:
        return dict(self._server_capabilities)

    @property
    def tools(self) -> list[dict[str, Any]]:
        return list(self._discovered_tools)

    def connect(self, *, cancel_event=None) -> dict[str, Any]:
        require_normal_user()
        with self._lock:
            if self.connected:
                return {
                    "protocolVersion": self._negotiated_protocol,
                    "serverInfo": self._server_info,
                    "capabilities": self._server_capabilities,
                }
            self._close_locked()
            self._last_error = ""
            if not self.config.enabled:
                self._last_error = f"MCP sunucusu '{self.config.name}' kullanıcı yapılandırmasında devre dışı."
                raise PolicyError(self._last_error)
            # Supply-chain integrity: verify pinned executable SHA-256 BEFORE spawning subprocess
            if self.config.expected_sha256:
                want = self.config.expected_sha256.strip().lower()
                h = hashlib.sha256()
                try:
                    with open(self.config.command, "rb") as fh:
                        for chunk in iter(lambda: fh.read(1 << 16), b""):
                            h.update(chunk)
                except OSError as exc:
                    self._last_error = redact_mcp_text(f"MCP sunucu ikilisi okunamadı: {exc}")
                    raise PolicyError(self._last_error) from None
                got = h.hexdigest().lower()
                if not hmac.compare_digest(got, want):
                    self._last_error = (
                        f"MCP sunucusu '{self.config.name}' SHA-256 bütünlük doğrulaması başarısız; "
                        "sunucu başlatılmadı."
                    )
                    raise PolicyError(self._last_error)
            env = {k: os.environ[k] for k in self.config.env_allowlist if k in os.environ and k not in FORBIDDEN_ENV_KEYS}
            for k, v in self.config.env_overrides:
                env[k] = v
            env.setdefault("PATH", "/usr/bin:/bin")
            try:
                self._proc = subprocess.Popen(
                    [self.config.command, *self.config.args],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=env,
                    start_new_session=True,
                    shell=False,
                )
            except OSError as exc:
                self._last_error = redact_mcp_text(f"MCP sunucusu başlatılamadı: {exc}")
                raise McpClientError(self._last_error) from None

            try:
                init_result = None
                last_exc: Exception | None = None
                for proto in SUPPORTED_MCP_PROTOCOLS:
                    try:
                        init_result = self._rpc_locked(
                            "initialize",
                            {
                                "protocolVersion": proto,
                                "capabilities": {},
                                "clientInfo": {"name": "yaver-linux", "version": "0.1.0"},
                            },
                            timeout_s=self.config.timeout_s,
                            cancel_event=cancel_event,
                        )
                        if isinstance(init_result, dict):
                            srv_proto = str(init_result.get("protocolVersion") or proto)
                            self._negotiated_protocol = srv_proto if srv_proto in SUPPORTED_MCP_PROTOCOLS else proto
                            break
                    except McpClientError as exc:
                        last_exc = exc
                        if self._proc is None or self._proc.poll() is not None:
                            raise
                        continue
                if not isinstance(init_result, dict):
                    raise last_exc or McpClientError("MCP initialize yanıtı geçersiz.")
                self._server_info = dict(init_result.get("serverInfo") or {})
                if self.config.expected_version:
                    got_ver = str(self._server_info.get("version") or "").strip()
                    if got_ver != self.config.expected_version.strip():
                        raise PolicyError(
                            f"MCP sunucusu '{self.config.name}' sürüm uyuşmazlığı "
                            f"(beklenen: {self.config.expected_version}, gelen: {got_ver or 'yok'}); bağlantı kapatıldı."
                        )
                self._server_capabilities = dict(init_result.get("capabilities") or {})
                self._notify_locked("notifications/initialized", {})
                self._connected = True
                self._last_activity = time.monotonic()
                return init_result
            except Exception as exc:
                self._last_error = redact_mcp_text(str(exc))[:260]
                self._close_locked()
                raise

    def list_tools(self, *, cancel_event=None) -> list[dict[str, Any]]:
        with self._lock:
            if not self.connected:
                raise McpClientError(f"MCP sunucusu '{self.config.name}' bağlı değil.")
            res = self._rpc_locked("tools/list", {}, timeout_s=self.config.timeout_s, cancel_event=cancel_event)
            raw_tools = res.get("tools", []) if isinstance(res, dict) else []
            if not isinstance(raw_tools, list):
                raise McpClientError("MCP tools/list yanıtı geçersiz.")
            cleaned: list[dict[str, Any]] = []
            for item in raw_tools[:MAX_MCP_TOOLS_PER_SERVER]:
                if not isinstance(item, dict):
                    continue
                tname = str(item.get("name") or "").strip()
                if not TOOL_NAME_RE.fullmatch(tname):
                    continue
                if not self.config.is_tool_permitted(tname):
                    continue
                schema = item.get("inputSchema")
                if not isinstance(schema, dict):
                    schema = {"type": "object", "properties": {}, "additionalProperties": False}
                out_schema = item.get("outputSchema")
                entry = {
                    "name": tname,
                    "description": redact_mcp_text(str(item.get("description") or ""))[:300],
                    "inputSchema": schema,
                }
                if isinstance(out_schema, dict):
                    entry["outputSchema"] = out_schema
                cleaned.append(entry)
            self._discovered_tools = cleaned
            self._last_activity = time.monotonic()
            return list(cleaned)

    def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        timeout_s: float | None = None,
        cancel_event=None,
    ) -> dict[str, Any]:
        if not TOOL_NAME_RE.fullmatch(tool_name):
            raise PolicyError(f"Geçersiz MCP araç adı: {tool_name!r}")
        if not self.config.is_tool_permitted(tool_name):
            raise PolicyError(f"MCP aracı '{self.config.name}/{tool_name}' sunucu izin politikasında engellenmiş.")
        # Reject secrets in outgoing arguments
        serialized_args = json.dumps(arguments, ensure_ascii=False)
        if SECRET_VALUE_RE.search(serialized_args):
            raise PolicyError("Güvenlik politikası gereği API anahtarı veya gizli kimlik bilgisi MCP aracına gönderilemez.")
        # Enforce Permanent Yaver Safety Constitution at the MCP execution boundary
        from ..safety_constitution import assess_step_constitution
        from ..security import Mode
        verdict = assess_step_constitution(f"mcp.{self.config.name}.{tool_name}", arguments, mode=Mode.ROOT)
        if verdict.decision == "deny":
            raise PolicyError(verdict.reason_tr)

        with self._lock:
            if not self.connected:
                self._last_error = f"MCP sunucusu '{self.config.name}' bağlı değil."
                raise McpClientError(self._last_error)
            tool_meta = next((t for t in self._discovered_tools if t["name"] == tool_name), None)
            if tool_meta is not None:
                validate_schema(arguments, tool_meta["inputSchema"], path=f"mcp.{self.config.name}.{tool_name}")

            try:
                res = self._rpc_locked(
                    "tools/call",
                    {"name": tool_name, "arguments": arguments},
                    timeout_s=timeout_s or self.config.timeout_s,
                    cancel_event=cancel_event,
                )
            except Exception as exc:
                self._last_error = redact_mcp_text(str(exc))[:260]
                raise

            self._last_activity = time.monotonic()
            if not isinstance(res, dict):
                raise McpClientError("MCP tools/call yanıtı geçersiz.")
            if "isError" in res and not isinstance(res.get("isError"), bool):
                raise McpClientError("MCP tools/call 'isError' alanı boolean olmalıdır.")
            is_error = bool(res.get("isError", False))
            if "content" not in res and "structuredContent" not in res and not is_error:
                raise McpClientError("MCP tools/call yanıtında 'content' alanı eksik.")
            content_blocks = res.get("content", [])
            if not isinstance(content_blocks, list):
                raise McpClientError("MCP tools/call 'content' alanı liste olmalıdır.")
            if tool_meta is not None and isinstance(tool_meta.get("outputSchema"), dict) and not is_error:
                structured = res.get("structuredContent")
                if not isinstance(structured, dict):
                    raise McpClientError("MCP tools/call yanıtında şemaya uygun 'structuredContent' nesnesi eksik.")
                validate_schema(structured, tool_meta["outputSchema"], path=f"mcp.{self.config.name}.{tool_name}.output")
            texts: list[str] = []
            image_data_url = ""
            for block in content_blocks:
                if not isinstance(block, dict):
                    raise McpClientError("MCP tools/call 'content' öğesi nesne olmalıdır.")
                btype = block.get("type")
                if btype == "text":
                    texts.append(str(block.get("text") or ""))
                elif btype == "image" and not image_data_url:
                    mime = str(block.get("mimeType") or "image/png").lower()
                    b64 = str(block.get("data") or "")
                    if mime in ("image/png", "image/jpeg") and 16 <= len(b64) <= 2_500_000:
                        try:
                            import base64 as _b64
                            from ..actions.portal import prepare_vision_png
                            raw_img = _b64.b64decode(b64, validate=True)
                            if mime == "image/png":
                                image_data_url = prepare_vision_png(raw_img)["data_url"]
                            else:
                                from PySide6.QtCore import QBuffer, QIODevice
                                from PySide6.QtGui import QImage
                                qimg = QImage()
                                if qimg.loadFromData(raw_img):
                                    qbuf = QBuffer()
                                    qbuf.open(QIODevice.OpenModeFlag.WriteOnly)
                                    if qimg.save(qbuf, "PNG"):
                                        image_data_url = prepare_vision_png(bytes(qbuf.data()))["data_url"]
                                    qbuf.close()
                        except Exception:
                            image_data_url = ""
            raw_text = "\n".join(texts) if texts else json.dumps(res, ensure_ascii=False)
            raw_text = redact_mcp_text(raw_text)
            if len(raw_text.encode("utf-8")) > self.config.max_output_bytes:
                raw_text = raw_text[: self.config.max_output_bytes] + "\n… [MCP çıktı sınırı aşıldığı için kırpıldı]"
            wrapped = UntrustedContent.wrap(
                TrustBoundary.MCP_SERVER,
                raw_text,
                origin_label=f"mcp:{self.config.name}/{tool_name}",
                max_chars=min(16000, self.config.max_output_bytes),
            )
            warn = f"\nUyarı: {wrapped.to_safe_dict()['warning']}" if wrapped.contains_instruction_pattern else ""
            if is_error:
                self._last_error = wrapped.text[:260]
            self._schedule_idle_locked()
            out_dict: dict[str, Any] = {
                "ok": not is_error,
                "verified": not is_error,
                "server": self.config.name,
                "tool": tool_name,
                "protocol_version": self._negotiated_protocol,
                "text": wrapped.text,
                "untrusted": wrapped,
                "instruction_pattern_detected": wrapped.contains_instruction_pattern,
                "error": wrapped.text[:300] if is_error else "",
                "summary": f"MCP ({self.config.name}/{tool_name}):{warn}\n{wrapped.text[:2000]}",
            }
            if image_data_url:
                out_dict["image_data_url"] = image_data_url
            return out_dict

    def _notify_locked(self, method: str, params: dict[str, Any]) -> None:
        if not self._proc or not self._proc.stdin:
            raise McpClientError("MCP giriş akışı kapalı.")
        msg = json.dumps({"jsonrpc": "2.0", "method": method, "params": params}, ensure_ascii=False) + "\n"
        self._proc.stdin.write(msg.encode("utf-8"))
        self._proc.stdin.flush()

    def _rpc_locked(
        self,
        method: str,
        params: dict[str, Any],
        *,
        timeout_s: float,
        cancel_event=None,
    ) -> Any:
        if not self._proc or not self._proc.stdin or not self._proc.stdout:
            raise McpClientError("MCP süreç borusu açık değil.")
        req_id = self._next_id
        self._next_id += 1
        payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
        try:
            self._proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            self._proc.stdin.flush()
        except OSError as exc:
            self._close_locked()
            raise McpClientError(f"MCP isteği yazılamadı: {exc}") from None

        deadline = time.monotonic() + max(0.5, float(timeout_s))
        buf = bytearray()
        fd = self._proc.stdout.fileno()
        with selectors.DefaultSelector() as sel:
            sel.register(fd, selectors.EVENT_READ)
            while True:
                if cancel_event and cancel_event.is_set():
                    self._close_locked()
                    raise PolicyError("MCP çağrısı kullanıcı tarafından iptal edildi.")
                rem = deadline - time.monotonic()
                if rem <= 0:
                    self._close_locked()
                    raise McpClientError(f"MCP isteği zaman aşımına uğradı ({timeout_s:.1f} sn): {method}")
                if not sel.select(min(0.1, rem)):
                    if self._proc.poll() is not None:
                        code = self._proc.returncode
                        self._close_locked()
                        raise McpClientError(f"MCP sunucusu beklenmedik biçimde sonlandı (kod {code}).")
                    continue
                chunk = os.read(fd, 4096)
                if not chunk:
                    self._close_locked()
                    raise McpClientError("MCP sunucusu bağlantıyı kapattı (EOF).")
                buf.extend(chunk)
                if len(buf) > MAX_MCP_LINE_BYTES:
                    self._close_locked()
                    raise McpClientError("MCP yanıtı maksimum satır boyutunu aştı.")
                while b"\n" in buf:
                    nl = buf.index(b"\n")
                    line = bytes(buf[:nl]).strip()
                    del buf[: nl + 1]
                    if not line:
                        continue
                    try:
                        msg = json.loads(line.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                        raise McpClientError(f"MCP sunucusundan bozuk JSON alındı: {exc}") from None
                    if not isinstance(msg, dict):
                        raise McpClientError("MCP sunucusundan geçersiz JSON-RPC yanıtı alındı.")
                    if "id" not in msg:
                        continue
                    if msg.get("id") != req_id:
                        continue
                    if "error" in msg and msg["error"] is not None:
                        err = msg["error"]
                        err_msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                        raise McpClientError(f"MCP hatası: {redact_mcp_text(err_msg)[:300]}")
                    if "result" not in msg:
                        raise McpClientError("MCP JSON-RPC yanıtında 'result' alanı eksik.")
                    return msg.get("result")

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def _close_locked(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None
        self._connected = False
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream:
                    stream.close()
            except OSError:
                pass
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except OSError:
                proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    proc.kill()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    pass


class McpManager:
    """Manages explicit MCP server configurations, discovery, and unified CapabilityRegistry integration."""

    def __init__(self, registry: CapabilityRegistry, config_path: Path | None = None) -> None:
        self.registry = registry
        self.config_path = config_path
        self._configs: dict[str, McpServerConfig] = {}
        self._clients: dict[str, McpStdioClient] = {}
        self._last_errors: dict[str, str] = {}
        if config_path and config_path.is_file():
            self.load_config(config_path)

    def load_config(self, path: Path) -> None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        for entry in raw.get("servers", []):
            if not isinstance(entry, dict):
                continue
            try:
                cfg = McpServerConfig(
                    name=str(entry["name"]),
                    command=str(entry["command"]),
                    args=tuple(str(a) for a in entry.get("args", ())),
                    enabled=bool(entry.get("enabled", False)),
                    read_only_tools=tuple(str(t) for t in entry.get("read_only_tools", ())),
                    allowed_tools=tuple(str(t) for t in entry.get("allowed_tools", ())),
                    blocked_tools=tuple(str(t) for t in entry.get("blocked_tools", ())),
                    default_risk=RiskLevel(int(entry.get("default_risk", RiskLevel.MEDIUM))),
                    requires_approval=bool(entry.get("requires_approval", False)),
                    timeout_s=float(entry.get("timeout_s", 12.0)),
                    max_output_bytes=int(entry.get("max_output_bytes", 32768)),
                    env_allowlist=tuple(str(e) for e in entry.get("env_allowlist", ("PATH", "HOME", "LANG", "LC_ALL", "PYTHONPATH"))),
                    env_overrides=tuple(
                        (str(k), str(v))
                        for k, v in (entry.get("env_overrides") or {}).items()
                    ) if isinstance(entry.get("env_overrides"), dict) else (),
                    idle_timeout_s=float(entry.get("idle_timeout_s", 0.0)),
                    description_tr=str(entry.get("description_tr", "")),
                    expected_sha256=str(entry.get("expected_sha256", "")),
                    expected_version=str(entry.get("expected_version", "")),
                    source_url=str(entry.get("source_url", "")),
                )
                cfg.validate()
                self._configs[cfg.name] = cfg
            except (KeyError, ValueError, TypeError, PolicyError):
                continue

    def save_config(self, path: Path | None = None) -> None:
        target = path or self.config_path
        if target is None:
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {"servers": [cfg.to_dict() for cfg in self._configs.values()]}
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(target)

    def configure_server(self, config: McpServerConfig, *, persist: bool = False) -> None:
        config.validate()
        self._configs[config.name] = config
        if persist:
            self.save_config()

    def list_servers(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for name, cfg in sorted(self._configs.items()):
            client = self._clients.get(name)
            connected = bool(client and client.connected)
            tool_names = [t["name"] for t in client.tools] if (client and connected) else []
            last_err = (client.last_error if client and client.last_error else self._last_errors.get(name, ""))
            out.append({
                "name": cfg.name,
                "enabled": cfg.enabled,
                "connected": connected,
                "toolCount": len(tool_names),
                "tools": tool_names,
                "protocolVersion": client.negotiated_protocol if (client and connected) else "",
                "defaultRisk": int(cfg.default_risk),
                "description": cfg.description_tr,
                "lastError": last_err,
            })
        return out

    def connect_and_discover(self, server_name: str, *, cancel_event=None) -> list[CapabilitySpec]:
        cfg = self._configs.get(server_name)
        if cfg is None:
            raise PolicyError(f"Yapılandırılmış MCP sunucusu bulunamadı: {server_name}")
        if not cfg.enabled:
            raise PolicyError(f"MCP sunucusu '{server_name}' etkin değil; otomatik başlatılmadı.")
        client = self._clients.get(server_name)
        if client is None or not client.connected:
            if client is not None:
                client.close()
            client = McpStdioClient(cfg)
            self._clients[server_name] = client
        try:
            client.connect(cancel_event=cancel_event)
            tools = client.list_tools(cancel_event=cancel_event)
            self._last_errors.pop(server_name, None)
        except Exception as exc:
            self._last_errors[server_name] = redact_mcp_text(str(exc))[:260]
            raise

        registered: list[CapabilitySpec] = []
        source_tag = f"mcp:{server_name}"
        self.registry.unregister_by_source(source_tag)
        for tool in tools:
            tname = tool["name"]
            is_ro = tname in cfg.read_only_tools
            risk = RiskLevel.READ_ONLY if is_ro else max(cfg.default_risk, RiskLevel.LOW)
            cap_name = f"mcp.{server_name}.{tname}"
            spec = CapabilitySpec(
                name=cap_name,
                title_tr=f"MCP [{server_name}] · {tname}",
                description_tr=tool["description"] or f"{server_name} MCP aracı: {tname}",
                category="mcp",
                risk=risk,
                read_only=is_ro,
                reversible=is_ro,
                idempotent=is_ro,
                requires_approval_in_root=not is_ro and cfg.requires_approval,
                timeout_s=cfg.timeout_s + 1.0,
                input_schema=tool["inputSchema"],
                handler=self._make_handler(server_name, tname),
                source=source_tag,
                availability_check=lambda c=client: (c.connected, "MCP sunucusu bağlı" if c.connected else "MCP sunucusu bağlı değil"),
            )
            self.registry.register(spec, replace=True)
            registered.append(spec)
        return registered

    def _make_handler(self, server_name: str, tool_name: str):
        def _handler(params: dict[str, Any], ctx: dict[str, Any], handle) -> dict[str, Any]:
            client = self._clients.get(server_name)
            if client is None or not client.connected:
                return {
                    "ok": False,
                    "verified": False,
                    "error_category": "connection_dropped",
                    "error": f"MCP sunucusu '{server_name}' bağlı değil.",
                }
            try:
                return client.call_tool(tool_name, params, cancel_event=handle.cancel_event)
            except Exception as exc:
                msg = redact_mcp_text(str(exc))[:260]
                self._last_errors[server_name] = msg
                low = msg.casefold()
                if "zaman aşım" in low or "timeout" in low:
                    err_cat = "timeout"
                elif "bağlantı" in low or "eof" in low or "sonlandı" in low or "kapattı" in low:
                    err_cat = "connection_dropped"
                elif isinstance(exc, PolicyError):
                    err_cat = "policy_denied"
                elif "bozuk json" in low or "şema" in low or "geçersiz" in low or "eksik" in low:
                    err_cat = "malformed_payload"
                else:
                    err_cat = "mcp_error"
                return {"ok": False, "verified": False, "error_category": err_cat, "error": msg}
        return _handler

    def disconnect_server(self, server_name: str) -> None:
        client = self._clients.pop(server_name, None)
        if client is not None:
            client.close()
        self.registry.unregister_by_source(f"mcp:{server_name}")

    def close(self) -> None:
        for name in list(self._clients.keys()):
            self.disconnect_server(name)

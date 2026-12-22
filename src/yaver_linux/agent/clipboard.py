"""On-demand KDE/Qt/Wayland smart clipboard assistant with strict sensitive-content protection.

Privacy & Security Invariants:
- NEVER continuously monitors, polls, or archives clipboard contents.
- Reads the system clipboard ONLY when explicitly requested by the user/tool.
- Respects KDE's `x-kde-passwordManagerHint` MIME marker (KeePassXC/KWallet).
- Blocks passwords, API keys, JWTs, bearer tokens, private keys, .env secrets,
  credit card numbers, and labeled OTP/TCKN strings from leaving the machine.
- Wraps all returned clipboard text as untrusted data (never executed as commands).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Callable

from ..sensitive_text import contains_secret
from .contracts import CapabilitySpec, RiskLevel, TrustBoundary, UntrustedContent


_MAX_CLIPBOARD_CHARS = 8000

_PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----", re.IGNORECASE)
_SSH_KEY_RE = re.compile(r"\bssh-(?:rsa|ed25519|ecdsa)\s+[A-Za-z0-9+/]{40,}", re.IGNORECASE)
_TOKEN_RE = re.compile(
    r"(?:"
    r"\bsk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{16,}\b"
    r"|\bAIza[0-9A-Za-z_-]{25,}\b"
    r"|\bgh[pousr]_[A-Za-z0-9_]{20,}\b"
    r"|\bgithub_pat_[A-Za-z0-9_]{20,}\b"
    r"|\bxox[baprs]-[0-9A-Za-z-]{16,}\b"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{8,}\b"
    r"|\bbearer\s+[A-Za-z0-9._~+/=-]{20,}\b"
    r")",
    re.IGNORECASE,
)
_ENV_SECRET_RE = re.compile(
    r"(?im)^\s*(?:export\s+)?[A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|API_KEY|APIKEY|ACCESS_TOKEN|REFRESH_TOKEN|PRIVATE_KEY|AUTH_TOKEN)\s*=\s*['\"]?[^\s'\"]{6,}"
)
_KV_SECRET_RE = re.compile(
    r"(?i)(?:parola(?:m|n|sı|si|mız|miz)?|şifre(?:m|n|si|miz)?|sifre(?:m|n|si|miz)?|password|passwd|api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|private[_-]?key|otp|doğrulama\s+kodu)\s*[:=]\s*['\"]?[^\s'\",;]{4,}"
)
_CARD_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_LABELED_TCKN_RE = re.compile(r"(?i)\b(?:tc|t\.c\.|tckn|kimlik\s*no)\s*[:=#-]?\s*[1-9]\d{10}\b")


def _luhn_valid(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    rev = digits[::-1]
    for i, ch in enumerate(rev):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def detect_sensitive_clipboard_text(text: str) -> tuple[bool, str]:
    """Return `(is_sensitive, reason_tr)` for clipboard text without leaking the content."""
    s = str(text or "")
    if not s.strip():
        return False, ""
    if _PRIVATE_KEY_RE.search(s) or _SSH_KEY_RE.search(s):
        return True, "Panoda özel anahtar (private key / SSH key) algılandı; gizlilik nedeniyle dış sağlayıcıya gönderilmedi."
    if _TOKEN_RE.search(s):
        return True, "Panoda API anahtarı, JWT veya erişim belirteci (token) algılandı; gizlilik nedeniyle engellendi."
    if _ENV_SECRET_RE.search(s) or _KV_SECRET_RE.search(s) or contains_secret(s):
        return True, "Panoda parola, gizli anahtar veya doğrulama kodu biçimi algılandı; gizlilik nedeniyle engellendi."
    if _LABELED_TCKN_RE.search(s):
        return True, "Panoda kimlik numarası (TCKN) biçimi algılandı; gizlilik nedeniyle engellendi."
    for m in _CARD_CANDIDATE_RE.finditer(s):
        digits = re.sub(r"[ -]", "", m.group(0))
        if _luhn_valid(digits):
            return True, "Panoda ödeme kartı numarası biçimi algılandı; gizlilik nedeniyle engellendi."
    return False, ""


def classify_clipboard_text(text: str) -> str:
    """Classify safe clipboard text into a practical hint type."""
    s = text.strip()
    if not s:
        return "empty"
    if re.fullmatch(r"https?://\S+", s, re.IGNORECASE):
        return "url"
    if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
        try:
            json.loads(s)
            return "json"
        except ValueError:
            pass
    if any(tok in s for tok in ("Traceback (most recent call last):", "Error:", "Exception:", "FAILED", "panic:", "error[E", "fatal:")):
        return "error_log"
    lines = s.splitlines()
    if len(lines) <= 3 and re.match(
        r"^(?:sudo\s+)?(?:git|pacman|paru|yay|systemctl|journalctl|docker|podman|python|pip|uv|npm|cargo|ffmpeg|curl|wget|rsync|find|grep|rg|awk|sed|chmod|chown|tar|ssh|btrfs|snapper)\b",
        lines[0].strip(),
    ):
        return "command"
    if any(re.search(pat, s, re.MULTILINE) for pat in (r"^\s*(?:def|class|import|from|function|const|let|var|fn|pub\s+fn|#include)\b", r"^\s*<\w+[^>]*>", r";\s*$")):
        return "code"
    return "text"


_OWNER_CLIPBOARD_RE = re.compile(
    r"(?<!gösterge )(?<!kontrol )(?<!ilan )\bpano(?:m|mu|mda|mdaki\w*|mdan|nu|nda|ndaki\w*|yu|da|daki\w*|dan|nun)\b|\bpano içeri|clipboard|kopyalad|kopyalamış",
    re.IGNORECASE)
_LEAVE_ALONE_RE = re.compile(r"\b(?:pano\w*|clipboard\w*)\s+(?:\w+\s+){0,2}(?:okuma|bakma|kullanma|dokunma)(?:dan|yın|yin|sın)?\b|\byapıştırma(?:dan|yın|yin)?\b", re.IGNORECASE)
_COPY_KEYS = frozenset(frozenset(k.split()) for k in ("ctrl c", "ctrl x", "ctrl insert", "ctrl shift c"))
_PASTE_KEYS = frozenset(frozenset(k.split()) for k in ("ctrl v", "shift insert", "ctrl shift v", "ctrl shift insert", "paste"))
_KEY_NAMES = {"control": "ctrl", "ins": "insert", "xf86paste": "paste"}
_PASTE_CONTROL_RE = re.compile(r"(?i)(?:^|\W)(?:yapıştır|paste)(?:$|\W)")


def _key(value: Any) -> frozenset[str]:
    """The keys themselves, whatever the spelling and order: "Shift+Control_L+V" is Ctrl+Shift+V."""
    raw = "+".join(str(x or "") for x in value) if isinstance(value, (list, tuple)) else str(value or "")
    out = set()
    for part in re.split(r"[\s+]+", raw.casefold()):
        part = re.sub(r"^kp_|_[lr]$|^left(?=ctrl|control|shift)|^right(?=ctrl|control|shift)", "", part)
        if part:
            out.add(_KEY_NAMES.get(part, part))
    return frozenset(out)


def is_copy_key(value: Any) -> bool:
    return _key(value) in _COPY_KEYS


def is_paste_key(value: Any) -> bool:
    return _key(value) in _PASTE_KEYS


def _is_middle_click(params: Any) -> bool:
    if not isinstance(params, dict):
        return False
    btn = str(params.get("button") or "").strip().casefold()
    return btn in ("middle", "mid", "2", "button2")


def clipboard_refusal(capability: str, params: dict[str, Any], instruction: str, own_copy_ready: Callable[[], bool]) -> str:
    """Why this call may not touch what the user copied, or "".

    The clipboard can hold anything the user copied for another purpose. It is used only when the user speaks of it, or
    when its content came from Yaver's own copy in this task (2026-12-20: a calculator task read it unasked).
    Covers clipboard.read, keyboard paste shortcuts (Ctrl+V, Shift+Insert, Shift+Ins, Ctrl+Shift+V),
    Linux middle-click PRIMARY-selection paste, and desktop.run_batch sequences."""
    text = str(instruction or "")
    forbidden_by_user = bool(_LEAVE_ALONE_RE.search(text))
    asked = bool(_OWNER_CLIPBOARD_RE.search(text)) and not forbidden_by_user
    paste_asked = asked or ("yapıştır" in text.casefold() and not forbidden_by_user)
    if capability == "clipboard.read":
        wanted = True
    elif capability == "desktop.press_key":
        wanted = is_paste_key(params.get("key") or params.get("keys"))
        asked = paste_asked
    elif capability == "desktop.click":
        wanted = _is_middle_click(params)
        asked = paste_asked
    elif capability == "desktop.perform_action":
        wanted = bool(_PASTE_CONTROL_RE.search(str(params.get("name") or params.get("target_id") or "")))
        asked = paste_asked
    elif capability == "desktop.run_batch":
        wanted = False
        saw_copy = False
        for step in params.get("steps") or []:
            if not isinstance(step, dict):
                continue
            action = str(step.get("action") or step.get("op") or step.get("type") or "").strip().casefold()
            args = step.get("args") if isinstance(step.get("args"), dict) else step
            key = args.get("key") or args.get("keys")
            # Orta tık Linux PRIMARY seçimini yapıştırır; Ctrl+C (CLIPBOARD) bunu güvenli kılmaz
            if action in ("click", "mouse_click", "") and _is_middle_click(args):
                wanted = True
                break
            if is_copy_key(key):
                saw_copy = True
                continue
            if not saw_copy and is_paste_key(key):
                wanted = True
                break
        asked = paste_asked
    else:
        return ""
    if not wanted:
        return ""
    if forbidden_by_user:
        return ("Kullanıcı panonun kullanılmamasını açıkça belirtti; pano okuma/yapıştırma engellendi.")
    if asked or own_copy_ready():
        return ""
    return ("Panoda kullanıcının başka bir iş için kopyaladığı kişisel içerik olabilir; kullanıcı panoyu anmadığı ve içerik "
            "bu görevde Yaver'in kopyaladığı bir şey olmadığı için kullanılmadı. Gereken bilgiyi uygulamanın ekranından oku, "
            "metni doğrudan yaz.")


class SmartClipboardService:
    """On-demand KDE/Qt/Wayland clipboard reader integrated with CapabilityRegistry."""

    def __init__(self, *, gui_invoke: Callable[[Callable[[], Any]], Any] | None = None) -> None:
        self._gui_invoke = gui_invoke

    def _on_gui(self, fn: Callable[[], Any]) -> Any:
        if self._gui_invoke is not None:
            return self._gui_invoke(fn)
        return fn()

    def _read_qt_clipboard(self) -> dict[str, Any]:
        from PySide6.QtGui import QGuiApplication

        cb = QGuiApplication.clipboard()
        if cb is None:
            return {"available": False, "reason": "Qt pano nesnesi kullanılamıyor."}
        mime = cb.mimeData()
        if mime is None:
            return {"available": True, "empty": True}
        formats = list(mime.formats())
        # Respect KDE / KeePassXC / KWallet password-manager secret hint MIME type!
        for hint_mime in ("x-kde-passwordManagerHint", "application/x-kde-passwordManagerHint"):
            if mime.hasFormat(hint_mime):
                raw_hint = bytes(mime.data(hint_mime)).decode("utf-8", errors="ignore").strip().casefold()
                if not raw_hint or raw_hint == "secret":
                    return {
                        "available": True,
                        "sensitive_blocked": True,
                        "sensitive_reason_tr": "Pano içeriği parola yöneticisi tarafından gizli (x-kde-passwordManagerHint) olarak işaretlenmiş; okunmadı.",
                    }
        if mime.hasText():
            txt = str(mime.text() or "")
            if txt.strip():
                return {"available": True, "kind": "text", "text": txt, "formats": formats[:10]}
        if mime.hasUrls():
            urls = [u.toString() for u in mime.urls() if u.isValid()]
            if urls:
                return {"available": True, "kind": "text", "text": "\n".join(urls), "formats": formats[:10]}
        if mime.hasImage():
            return {"available": True, "kind": "image", "has_image": True, "formats": formats[:10]}
        return {"available": True, "empty": True, "formats": formats[:10]}

    @staticmethod
    def _read_wayland_fallback() -> dict[str, Any]:
        """Bounded non-hanging wl-paste / KDE Klipper D-Bus fallback when Qt clipboard has no text on Wayland."""
        wl_paste = Path("/usr/bin/wl-paste")
        if wl_paste.is_file() and os.environ.get("WAYLAND_DISPLAY"):
            try:
                types_proc = subprocess.run(
                    [str(wl_paste), "--list-types"],
                    capture_output=True, text=True, timeout=1.2,
                )
                if types_proc.returncode == 0:
                    types = [t.strip() for t in (types_proc.stdout or "").splitlines() if t.strip()]
                    if any("passwordmanagerhint" in t.casefold() for t in types):
                        return {
                            "available": True,
                            "sensitive_blocked": True,
                            "sensitive_reason_tr": "Pano içeriği parola yöneticisi tarafından gizli (x-kde-passwordManagerHint) olarak işaretlenmiş; okunmadı.",
                        }
                    if any(t.startswith("text/") or t in ("UTF8_STRING", "STRING") for t in types):
                        txt_proc = subprocess.run(
                            [str(wl_paste), "--no-newline"],
                            capture_output=True, text=True, timeout=1.2,
                        )
                        if txt_proc.returncode == 0 and (txt_proc.stdout or "").strip():
                            return {"available": True, "kind": "text", "text": txt_proc.stdout, "formats": types[:10]}
                    if any(t.startswith("image/") for t in types):
                        return {"available": True, "kind": "image", "has_image": True, "formats": types[:10]}
            except (OSError, subprocess.SubprocessError):
                pass
        # Native KDE Plasma 6 Klipper D-Bus fallback (works even when Yaver is unfocused on Wayland;
        # Klipper automatically excludes x-kde-passwordManagerHint secrets and we still run full regex scanning).
        qdbus = Path("/usr/bin/qdbus6") if Path("/usr/bin/qdbus6").is_file() else Path("/usr/bin/qdbus")
        if qdbus.is_file():
            try:
                proc = subprocess.run(
                    [str(qdbus), "org.kde.klipper", "/klipper", "getClipboardContents"],
                    capture_output=True, text=True, timeout=1.2,
                )
                if proc.returncode == 0 and (proc.stdout or "").strip():
                    return {"available": True, "kind": "text", "text": proc.stdout.rstrip("\n"), "formats": ["text/plain"]}
            except (OSError, subprocess.SubprocessError):
                pass
        return {"available": False}

    def read_clipboard(self, *, max_chars: int = _MAX_CLIPBOARD_CHARS) -> dict[str, Any]:
        """Read current clipboard text/metadata once on explicit demand with privacy filtering."""
        limit = max(200, min(_MAX_CLIPBOARD_CHARS, int(max_chars or _MAX_CLIPBOARD_CHARS)))
        try:
            raw = self._on_gui(self._read_qt_clipboard)
        except Exception:
            raw = {"available": False}
        if (not raw.get("available") or raw.get("empty")) and not raw.get("sensitive_blocked"):
            fb = self._read_wayland_fallback()
            if fb.get("available") and not fb.get("empty"):
                raw = fb

        if raw.get("sensitive_blocked"):
            reason = str(raw.get("sensitive_reason_tr") or "Pano içeriği gizlilik nedeniyle engellendi.")
            return {
                "ok": False,
                "verified": True,
                "sensitive_blocked": True,
                "error": reason,
                "summary": reason,
            }

        if raw.get("empty") or not raw.get("available"):
            return {
                "ok": False,
                "verified": True,
                "empty": True,
                "error": "Panoda okunabilir metin veya görsel bulunamadı.",
                "summary": "Pano şu anda boş görünüyor.",
            }

        if raw.get("kind") == "image":
            return {
                "ok": True,
                "verified": True,
                "content_type": "image",
                "has_image": True,
                "summary": (
                    "Panoda bir görsel bulunuyor. Görseli güvenli biçimde incelemek için sohbet kutusunda "
                    "Ctrl+V ile ek olarak yapıştırabilirsin (pano görselleri açık ekleme olmadan sağlayıcıya gönderilmez)."
                ),
            }

        text = str(raw.get("text") or "")
        is_sens, sens_reason = detect_sensitive_clipboard_text(text)
        if is_sens:
            return {
                "ok": False,
                "verified": True,
                "sensitive_blocked": True,
                "error": sens_reason,
                "summary": sens_reason,
            }

        truncated = len(text) > limit
        clipped = text[:limit]
        ctype = classify_clipboard_text(clipped)
        wrapped = UntrustedContent.wrap(
            TrustBoundary.EXTERNAL_DOCUMENT,
            clipped,
            origin_label="system_clipboard",
            max_chars=limit,
        )
        return {
            "ok": True,
            "verified": True,
            "content_type": ctype,
            "char_count": len(text),
            "line_count": len(text.splitlines()),
            "truncated": truncated,
            "clipboard_text": clipped,
            "untrusted": wrapped.to_safe_dict(),
            "summary": (
                f"Panodan {len(text)} karakter ({ctype}) okundu"
                + (" (üst sınır nedeniyle kısaltıldı)." if truncated else ".")
            ),
        }

    def register_capabilities(self, registry) -> None:
        registry.register(
            CapabilitySpec(
                name="clipboard.read",
                title_tr="Sistem panosunu oku",
                description_tr=(
                    "Kullanıcı açıkça kopyaladığı metin, kod, hata, bağlantı veya komut hakkında soru sorduğunda "
                    "KDE/Wayland panosunu tek seferlik okur. Sürekli izleme yapmaz; parola, API anahtarı, "
                    "token, özel anahtar ve parola yöneticisi verilerini otomatik engeller."
                ),
                category="desktop",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "max_chars": {"type": "integer", "minimum": 200, "maximum": 8000},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.read_clipboard(max_chars=int(p.get("max_chars", _MAX_CLIPBOARD_CHARS))),
                source="clipboard",
            )
        )

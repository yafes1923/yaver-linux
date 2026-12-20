"""No system mutation capability exists in Phase 1, in any mode."""

from enum import StrEnum
import os
import re
from urllib.parse import urlsplit

from .sensitive_text import mask_secrets


class Mode(StrEnum):
    ADVICE = "Sadece Öneri"
    ROOT = "Root"


class PolicyError(ValueError):
    pass


def require_normal_user(uid: int | None = None) -> None:
    if (os.geteuid() if uid is None else uid) == 0:
        raise PolicyError("Yaver root olarak çalışmaz. Normal kullanıcı hesabınla başlat.")


def authorize(action: str, mode: Mode, params: dict | None = None) -> None:
    """Explicit catalog: not a command sanitizer or shell executor."""
    if not isinstance(mode, Mode):
        raise PolicyError("Geçersiz güvenlik modu.")
    if action != "telemetry.read" or params:
        raise PolicyError("Faz 1'de sistem işlemleri kapalı. Yalnızca izleme ve sohbet kullanılabilir.")


def safe_auth_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return (parsed.scheme == "https" and parsed.hostname in
                {"auth.openai.com", "chatgpt.com", "auth.chatgpt.com"}
                and parsed.port in (None, 443) and not parsed.username
                and not parsed.password and not any(ord(c) < 32 for c in url))
    except ValueError:
        return False


def safe_google_auth_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return (parsed.scheme == "https" and parsed.hostname in
                {"accounts.google.com"}
                and parsed.port in (None, 443) and not parsed.username
                and not parsed.password and not any(ord(c) < 32 for c in url))
    except ValueError:
        return False


def redact(text: str) -> str:
    text = re.sub(r"\x1b\][^\x07]*(?:\x07|\x1b\\)", "", text)
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    text = re.sub(r"(?:sk-[\w-]{8,}|eyJ[\w-]+\.[\w-]+\.[\w-]+|ya29\.[A-Za-z0-9._-]+|1//[A-Za-z0-9_-]{10,}|4/0[A-Za-z0-9_-]{10,})", "[gizlendi]", text)
    text = mask_secrets(text)
    text = re.sub(r"(?i)(bearer\s+)\S+", r"\1[gizlendi]", text)
    text = re.sub(r"(?i)((?:x-api-key|x-subscription-token|api[_-]?key|code_verifier|refresh_token|access_token)\s*[:=]\s*)\S+", r"\1[gizlendi]", text)
    text = re.sub(r"(?i)([?&](?:code|state|access_token|refresh_token|id_token)=)[^&\s\"'<>]+", r"\1[gizlendi]", text)
    text = re.sub(r"/home/[^/\s]+", "/home/[kullanıcı]", text)
    return text[:800]

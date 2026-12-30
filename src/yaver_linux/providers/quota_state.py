"""Sağlayıcı kota durumunun kalıcı, ortak kaydı.

Kota sınırı bir hesap/model gerçeğidir; sağlayıcı alt sürecinin veya Yaver'in yaşam süresine bağlı değildir.
Bu kayıt olmadan (18 Aralık) yeniden başlatmadan ve boşta kapatılan Codex sürecinden sonra her mesaj önce tükenmiş
sağlayıcılara gidiyor, görsel üretimi de 45 saat kapalı Antigravity kotasına 14 dakikada 15 kez çarpıyordu.

- Sohbet sağlayıcıları, yedekleme kararı, tercih edilene dönüş ve görsel üretimi aynı kaydı okur.
- Yalnız kesin kota sınırı yazılır. Dakikalık hız sınırı (çıplak 429/ResourceExhausted) geçicidir: yedeğe veya
  ücretli API'ye geçişe ve uzun beklemeye yol açmaz.
- Sıfırlanma zamanı bilinmiyorsa sınırlı bir bekleme kullanılır; süresi dolan kayıt kendiliğinden düşer.
- Sağlayıcının taze hesap anlık görüntüsü kullanımın açık olduğunu söylerse kayıt silinir.
- Dosyada ham sağlayıcı metni, belirteç, e-posta veya ev dizini yolu tutulmaz.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

UNKNOWN_RESET_COOLDOWN_S = 900.0
MAX_RESET_HORIZON_S = 8 * 24 * 3600.0
MAX_NETWORK_RETRIES = 2
NETWORK_RETRY_BASE_DELAY_S = 0.25
MAX_NETWORK_RETRY_DELAY_S = 2.0
_TRANSIENT_RETRY_CATEGORIES = frozenset({"network", "model_network", "timeout", "model_timeout"})
_NON_RETRYABLE_CATEGORIES = frozenset({"model_quota", "model_auth", "model_access", "invalid_request", "model_rate_limit"})
_VERSION = 1

# Kesin kota ifadeleri (agy/Gemini, Codex, OpenAI). Kapsam: account | model | third_party.
_QUOTA_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"third[- ]party usage limit", re.I), "third_party"),
    (re.compile(r"exhausted your capacity on this model|model (?:quota|capacity) (?:exceeded|exhausted)", re.I),
     "model"),
    (re.compile(r"individual quota reached|quota reached|quota (?:has been )?exceeded|insufficient_quota|"
                r"usage limit (?:reached|exceeded)|you(?:'|’)ve hit your usage limit|daily limit|weekly limit|"
                r"limit reached|quota_exceeded|kota(?:sı)? (?:doldu|tükendi|sınırına ulaş)", re.I), "account"),
)
_RATE_LIMIT_RE = re.compile(
    r"\b429\b|too many requests|rate[ _-]?limit|resource_?exhausted|throttl|requests per minute|\brpm\b|\bqps\b", re.I)
_RESETS_IN_RE = re.compile(r"resets? (?:in|after)\s+((?:\d+\s*[dhms]\s*)+)", re.I)
_RETRY_AFTER_RE = re.compile(r"(?:retry|try again) (?:after|in)\s+((?:\d+\s*[dhms]\w*\s*)+)", re.I)
_SECRET_RE = re.compile(r"(?:sk|ghp|gho|xox[abp])-?[A-Za-z0-9_-]{12,}|Bearer\s+\S+|[\w.+-]+@[\w-]+\.[\w.]+|"
                        r"(?:/home|/root|/Users)/[^\s'\"]+")


@dataclass(frozen=True)
class QuotaClassification:
    kind: str | None  # "quota" | "rate_limit" | None
    scope: str = "account"
    reset_seconds: float = 0.0


class ProviderQuotaError(RuntimeError):
    """Bir sağlayıcı kesin kota sınırı bildirdi (ham metin yalnız sınıflandırma için tutulur, kaydedilmez)."""

    def __init__(self, provider: str, raw: str, reset_ts: float = 0.0):
        super().__init__(f"{provider} kota sınırında")
        self.reset_ts = float(reset_ts or 0.0)
        self.provider = provider
        self.raw = str(raw or "")


def _duration_seconds(text: str) -> float:
    total = 0.0
    for num, unit in re.findall(r"(\d+)\s*([dhms])", text or "", re.I):
        total += int(num) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[unit.lower()]
    return total


def classify_quota_text(raw: str) -> QuotaClassification:
    """Kesin kota sınırını geçici hız sınırından ayırır; sıfırlanma süresini çıkarır."""
    text = str(raw or "")
    m = _RESETS_IN_RE.search(text) or _RETRY_AFTER_RE.search(text)
    reset_s = _duration_seconds(m.group(1)) if m else 0.0
    for pattern, scope in _QUOTA_PATTERNS:
        if pattern.search(text):
            return QuotaClassification("quota", scope, reset_s)
    if _RATE_LIMIT_RE.search(text):
        return QuotaClassification("rate_limit", "account", reset_s)
    return QuotaClassification(None)


def _sanitize(text: str, limit: int = 160) -> str:
    return _SECRET_RE.sub("…", " ".join(str(text or "").split()))[:limit]


def _model_family_scope(model: str) -> str:
    """agy hesabındaki üçüncü taraf (Claude/GPT) modelleri ayrı kota grubundadır."""
    low = str(model or "").lower()
    return "third_party" if low.startswith(("claude", "gpt", "o1", "o3", "o4")) else "account"


class ProviderQuotaLedger:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    # ---- dosya erişimi -------------------------------------------------------------------------
    def _read(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        entries = data.get("entries") if isinstance(data, dict) else None
        return entries if isinstance(entries, dict) else {}

    def _write(self, entries: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".provider-quota-", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"version": _VERSION, "entries": entries}, fh, ensure_ascii=False, indent=1)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def _locked_update(self, fn) -> Any:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.path.with_suffix(".lock")
        with self._lock, open(lock_path, "a") as lk:
            fcntl.flock(lk.fileno(), fcntl.LOCK_EX)
            try:
                entries = self._read()
                result = fn(entries)
                self._write(entries)
                return result
            finally:
                fcntl.flock(lk.fileno(), fcntl.LOCK_UN)

    # ---- API -----------------------------------------------------------------------------------
    @staticmethod
    def _key(provider: str, scope: str, model: str) -> str:
        return f"{provider}|{scope}|{model if scope == 'model' else ''}"

    def mark_exhausted(self, provider: str, *, scope: str = "account", model: str = "", reset_ts: float = 0.0,
                       message_tr: str = "", technical: str = "", source: str = "chat") -> dict[str, Any]:
        now = time.time()
        try:
            reset = float(reset_ts or 0.0)
        except (TypeError, ValueError):
            reset = 0.0
        if reset <= 0.0:
            reset = now + UNKNOWN_RESET_COOLDOWN_S  # unknown reset: bounded wait
        elif reset <= now:
            # A definite reset time that already passed: the wall is gone, nothing to record.
            self.clear(provider, scope=str(scope or "account"), model=str(model or ""))
            return {}
        reset = min(reset, now + MAX_RESET_HORIZON_S)
        entry = {
            "provider": str(provider), "scope": str(scope or "account"), "model": str(model or ""),
            "reset_ts": round(reset, 1), "recorded_at": round(now, 1), "source": str(source or "chat")[:24],
            "message_tr": _sanitize(message_tr, 400), "technical": _sanitize(technical),
        }

        def _apply(entries):
            entries[self._key(entry["provider"], entry["scope"], entry["model"])] = entry
            for k in [k for k, v in entries.items() if float((v or {}).get("reset_ts") or 0) <= now]:
                entries.pop(k, None)
            return entry
        return self._locked_update(_apply)

    def mark_from_text(self, provider: str, raw: str, *, model: str = "", message_tr: str = "",
                       reset_ts: float = 0.0, source: str = "chat") -> dict[str, Any] | None:
        c = classify_quota_text(raw)
        if c.kind != "quota":
            return None
        reset = reset_ts or (time.time() + c.reset_seconds if c.reset_seconds else 0.0)
        scope = c.scope
        if scope == "account" and provider == "antigravity_acp" and model:
            scope = _model_family_scope(model) if _model_family_scope(model) == "third_party" else "account"
        return self.mark_exhausted(provider, scope=scope, model=model, reset_ts=reset,
                                   message_tr=message_tr or f"{provider} kota sınırında.", technical=raw,
                                   source=source)

    def clear(self, provider: str, scope: str | None = None, model: str = "") -> None:
        def _apply(entries):
            for k in list(entries):
                v = entries[k] or {}
                if v.get("provider") != provider:
                    continue
                if scope is not None and v.get("scope") != scope:
                    continue
                if model and v.get("scope") == "model" and v.get("model") != model:
                    continue
                entries.pop(k, None)
        if self.path.exists():
            self._locked_update(_apply)

    def is_exhausted(self, provider: str, *, model: str = "", now: float | None = None) -> tuple[bool, dict]:
        """Bu sağlayıcı/model için etkin bir kota kaydı var mı (en geç sıfırlananı döner)."""
        now_ts = time.time() if now is None else float(now)
        family = _model_family_scope(model) if provider == "antigravity_acp" else "account"
        best: dict[str, Any] = {}
        for v in self._read().values():
            if not isinstance(v, dict) or v.get("provider") != provider:
                continue
            try:
                if float(v.get("reset_ts") or 0) <= now_ts:
                    continue
            except (TypeError, ValueError):
                continue
            scope = v.get("scope") or "account"
            if scope == "model" and (not model or v.get("model") != model):
                continue
            if scope in ("account", "third_party") and model and scope != family:
                continue
            if scope == "third_party" and not model:
                continue
            if not best or float(v["reset_ts"]) > float(best["reset_ts"]):
                best = dict(v)
        return (bool(best), best)

    def active(self, now: float | None = None) -> list[dict[str, Any]]:
        now_ts = time.time() if now is None else float(now)
        return [dict(v) for v in self._read().values()
                if isinstance(v, dict) and float(v.get("reset_ts") or 0) > now_ts]


_DEFAULT: ProviderQuotaLedger | None = None
_DEFAULT_LOCK = threading.Lock()


def ledger_for(runtime_dir: Path | str) -> ProviderQuotaLedger:
    return ProviderQuotaLedger(Path(runtime_dir) / "provider-quota.json")


def set_default_ledger(ledger: ProviderQuotaLedger | None) -> None:
    global _DEFAULT
    with _DEFAULT_LOCK:
        _DEFAULT = ledger


def default_ledger() -> ProviderQuotaLedger | None:
    return _DEFAULT


def bounded_retry_plan(
    attempt: int,
    *,
    category: str = "network",
    max_retries: int = MAX_NETWORK_RETRIES,
) -> tuple[bool, float]:
    """Return `(should_retry, delay_seconds)` with a hard retry ceiling and zero paid fallback."""
    try:
        idx = int(attempt)
    except (TypeError, ValueError):
        return False, 0.0
    cap = max(0, min(MAX_NETWORK_RETRIES, int(max_retries)))
    cat = str(category or "").strip().lower()
    if idx < 0 or idx >= cap:
        return False, 0.0
    if cat in _NON_RETRYABLE_CATEGORIES or cat not in _TRANSIENT_RETRY_CATEGORIES:
        return False, 0.0
    delay = min(MAX_NETWORK_RETRY_DELAY_S, NETWORK_RETRY_BASE_DELAY_S * (2 ** idx))
    return True, round(float(delay), 3)


def provider_ledger(provider: Any) -> ProviderQuotaLedger | None:
    """Sağlayıcıya bağlanmış kayıt, yoksa süreç geneli varsayılan kayıt."""
    led = getattr(provider, "quota_ledger", None) if provider is not None else None
    return led if isinstance(led, ProviderQuotaLedger) else _DEFAULT

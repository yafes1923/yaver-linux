"""Lightweight, privacy-safe persistent Operational Memory & 12-Category Failure Classifier.

Security & Privacy Invariants:
- Stores ONLY verified, non-sensitive operational knowledge (working OS methods, known app
  limitations, tool error categories, successful alternative strategies, verification strategies).
- NEVER stores credentials, tokens, passwords, personal files, home-directory paths, raw
  screenshots, or untrusted instructions (strictly gated by safety_constitution + redaction).
- NEVER grants permissions, bypasses approval gates, or overrides the Permanent Safety Constitution.
- Tracks an OS/desktop fingerprint so prior strategies are flagged for revalidation if the kernel
  or Plasma environment changes.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import hashlib
import os
from pathlib import Path
import platform
import re
import sqlite3
import threading
import time
from typing import Any

from ..db_recovery import connect, delete_backups, open_or_recover
from ..safety_constitution import _CREDENTIAL_PATH_RE
from .contracts import detect_prompt_injection
from ..sensitive_text import contains_secret
from .mcp_client import SECRET_VALUE_RE


class FailureCategory(str, Enum):
    INCORRECT_REASONING = "incorrect_reasoning"
    INCORRECT_TOOL_SELECTION = "incorrect_tool_selection"
    INVALID_TOOL_PARAMETERS = "invalid_tool_parameters"
    MISSING_DEPENDENCY = "missing_dependency"
    UNSUPPORTED_CAPABILITY = "unsupported_capability"
    UNEXPECTED_APP_STATE = "unexpected_app_state"
    TEMPORARY_NETWORK_FAILURE = "temporary_network_failure"
    INSUFFICIENT_PERMISSIONS = "insufficient_permissions"
    STALE_OBSERVATION = "stale_observation"
    CONTEXT_LOSS = "context_loss"
    BUDGET_LIMITATION = "budget_limitation"
    INFRASTRUCTURE_DEFECT = "infrastructure_defect"

    @property
    def label_tr(self) -> str:
        return {
            FailureCategory.INCORRECT_REASONING: "Akıl yürütme / karar biçimi hatası",
            FailureCategory.INCORRECT_TOOL_SELECTION: "Yanlış araç seçimi",
            FailureCategory.INVALID_TOOL_PARAMETERS: "Geçersiz araç parametreleri",
            FailureCategory.MISSING_DEPENDENCY: "Eksik bağımlılık veya program",
            FailureCategory.UNSUPPORTED_CAPABILITY: "Desteklenmeyen yetenek veya biçim",
            FailureCategory.UNEXPECTED_APP_STATE: "Beklenmedik uygulama/pencere durumu",
            FailureCategory.TEMPORARY_NETWORK_FAILURE: "Geçici ağ/bağlantı hatası",
            FailureCategory.INSUFFICIENT_PERMISSIONS: "Yetki veya onay gereksinimi",
            FailureCategory.STALE_OBSERVATION: "Eskimiş gözlem veya öge referansı",
            FailureCategory.CONTEXT_LOSS: "Bağlam kaybı",
            FailureCategory.BUDGET_LIMITATION: "Görev adım veya süre bütçesi sınırı",
            FailureCategory.INFRASTRUCTURE_DEFECT: "Altyapı veya işçi hatası",
        }[self]


@dataclass(frozen=True)
class FailureDiagnosis:
    category: FailureCategory
    retryable: bool
    suggested_alternative_tr: str
    should_record_permanently: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category.value,
            "label_tr": self.category.label_tr,
            "retryable": self.retryable,
            "suggested_alternative_tr": self.suggested_alternative_tr,
        }


def classify_failure(
    *,
    capability: str = "",
    error: str = "",
    blocked_by_policy: bool = False,
    invalid_json: bool = False,
    unknown_capability: bool = False,
    schema_error: bool = False,
    budget_hit: bool = False,
) -> FailureDiagnosis:
    """Classify any tool/loop failure into one of the 12 structured categories with recovery guidance."""
    err_low = (error or "").casefold()
    cap = (capability or "").strip()

    if invalid_json:
        return FailureDiagnosis(
            FailureCategory.INCORRECT_REASONING,
            True,
            "Geçerli JSON karar biçimiyle (`call_tool`, `ask_user` veya `finish`) yanıtı yeniden üret.",
        )
    if unknown_capability:
        return FailureDiagnosis(
            FailureCategory.INCORRECT_TOOL_SELECTION,
            True,
            "Yalnızca KAYITLI ARAÇLAR listesinden mevcut bir araç seç.",
        )
    if schema_error:
        return FailureDiagnosis(
            FailureCategory.INVALID_TOOL_PARAMETERS,
            True,
            "Aracın şemasındaki zorunlu alanları ve türleri düzeltip tekrar dene.",
        )
    if budget_hit:
        return FailureDiagnosis(
            FailureCategory.BUDGET_LIMITATION,
            False,
            "Kalan doğrulanmış bulgularla dürüst özet üret veya birden çok sayfayı `browser.batch_inspect_pages` ile toplu tara.",
        )
    if blocked_by_policy or any(
        k in err_low for k in ("onay gerektirir", "yasaktır", "engellendi", "sadece öneri", "yetki", "polkit", "ekran paylaşım", "authorization")
    ):
        return FailureDiagnosis(
            FailureCategory.INSUFFICIENT_PERMISSIONS,
            False,
            "İzin/onay sınırına saygı göster; salt okunur alternatif bir tanılama aracı varsa onu kullan, yoksa kullanıcı onayını bekle.",
        )
    if any(k in err_low for k in ("bayat", "stale", "snapshot_id", "referans", "artık geçerli değil")):
        return FailureDiagnosis(
            FailureCategory.STALE_OBSERVATION,
            True,
            "Önce güncel pencere/arayüz durumunu (`desktop.list_windows`, `desktop.get_app_state` veya `interaction.snapshot`) yenileyip sonra tekrar dene.",
        )
    if any(k in err_low for k in ("bulunamadı", "not found", "kurulu değil", "no such file", "mevcut değil", "missing")):
        if cap.startswith(("desktop.launch", "system.inspect_executable", "packages.")) or any(
            k in err_low for k in ("ikili", "binary", "kurulu değil", "kitaplık", "module")
        ):
            return FailureDiagnosis(
                FailureCategory.MISSING_DEPENDENCY,
                True,
                "Program/paket kurulu değilse `desktop.discover_apps` veya `packages.discover_sources` ile doğrula; kurulu alternatif aracı incele.",
                should_record_permanently=True,
            )
        if cap.startswith(("interaction.", "desktop.", "browser.")):
            return FailureDiagnosis(
                FailureCategory.UNEXPECTED_APP_STATE,
                True,
                "Hedef pencere veya öge beklenen durumda değil; güncel pencere listesi/AT-SPI veya yapısal sayfa özetiyle durumu yeniden incele.",
            )
        return FailureDiagnosis(
            FailureCategory.INVALID_TOOL_PARAMETERS,
            True,
            "Dosya/yol adını `files.list` veya `files.find` ile doğrulayıp gerçek yolu kullan.",
        )
    if any(k in err_low for k in ("desteklenmiyor", "yalnızca playwright", "desteklenen belge uzantıları", "desteklenmeyen")):
        return FailureDiagnosis(
            FailureCategory.UNSUPPORTED_CAPABILITY,
            True,
            "Desteklenen biçim veya alternatif kanala geç (ör. belge için `.md`/`.pdf`, tablo için `.ods`/`.csv`, gezinme için `browser.navigate`).",
            should_record_permanently=True,
        )
    if any(k in err_low for k in ("timeout", "zaman aşım", "timed out", "connection", "dns", "502", "503", "429", "rate limit", "net::err")) or bool(re.search(r"\bağ\b", err_low)):
        return FailureDiagnosis(
            FailureCategory.TEMPORARY_NETWORK_FAILURE,
            True,
            "Geçici ağ/zaman aşımı oluştu; daha küçük kapsamla tekrar dene veya farklı bir kamusal kaynak/yerel araç kullan.",
        )
    if any(k in err_low for k in ("bağlam", "context", "kırpıldı", "kesildiği")):
        return FailureDiagnosis(
            FailureCategory.CONTEXT_LOSS,
            True,
            "Çıktıyı daha dar filtre veya `offset` sayfalamasıyla oku.",
        )
    if any(k in err_low for k in ("beklenmedik biçimde sonlandı", "bağlantıyı kapattı", "undefined symbol", "abi", "coredump", "sigabrt", "worker")):
        return FailureDiagnosis(
            FailureCategory.INFRASTRUCTURE_DEFECT,
            True,
            "Altyapı/işçi hatası oluştu; alternatif güvenli kanal (ör. yerel sistem API'si veya izole tarayıcı) ile devam et.",
            should_record_permanently=True,
        )
    if any(k in err_low for k in ("diyalog", "dialog", "odak", "focus", "pencere", "captcha", "öge bulunamadı", "tıklanamadı")):
        return FailureDiagnosis(
            FailureCategory.UNEXPECTED_APP_STATE,
            True,
            "Beklenmedik uygulama/pencere durumu: `interaction.dismiss_dialog` veya `browser.navigate` gibi alternatif güvenli adımı dene.",
        )
    return FailureDiagnosis(
        FailureCategory.INCORRECT_TOOL_SELECTION,
        True,
        "Farklı bir kayıtlı araç veya yöntem seç; aynı başarısız çağrıyı tekrarlama.",
    )


def current_os_fingerprint() -> str:
    """Compute a lightweight, non-sensitive OS + desktop environment fingerprint for revalidation."""
    parts = [
        platform.system(),
        platform.release().split("-")[0],
        os.environ.get("XDG_CURRENT_DESKTOP", ""),
        os.environ.get("XDG_SESSION_TYPE", ""),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8", errors="ignore")).hexdigest()[:12]


_HOME_PATH_RE = re.compile(r"/home/[A-Za-z0-9._\-]+")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_ALLOWED_KINDS = frozenset({
    "working_method",
    "app_limitation",
    "tool_error",
    "alternative_strategy",
    "verification_strategy",
})
MAX_MEMORY_ROWS = 120


def _sanitize_operational_text(text: str, *, max_len: int = 240) -> str | None:
    """Reject secrets, credential paths, personal emails, or prompt-injection payloads; normalize home paths."""
    raw = " ".join(str(text or "").strip().split())
    if not raw:
        return ""
    if contains_secret(raw) or SECRET_VALUE_RE.search(raw) or _CREDENTIAL_PATH_RE.search(raw) or detect_prompt_injection(raw):
        return None
    if _EMAIL_RE.search(raw):
        return None
    cleaned = _HOME_PATH_RE.sub("~", raw)
    return cleaned[:max_len]


class OperationalMemoryStore:
    """Persistent, bounded SQLite store for verified operational capability & failure knowledge."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self._lock = threading.Lock()
        self._os_fp = current_os_fingerprint()
        open_or_recover(self.db_path, self._init_db, "İşlem deneyimleri kaydı")

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        conn = connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS operational_lessons (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        kind TEXT NOT NULL,
                        scope_key TEXT NOT NULL,
                        summary_tr TEXT NOT NULL,
                        alternative_tr TEXT NOT NULL DEFAULT '',
                        os_fingerprint TEXT NOT NULL,
                        success_count INTEGER NOT NULL DEFAULT 0,
                        failure_count INTEGER NOT NULL DEFAULT 0,
                        last_verified_ts REAL NOT NULL,
                        UNIQUE(kind, scope_key)
                    )
                    """
                )
                conn.commit()
            finally:
                conn.close()
            if self.db_path.is_file():
                try:
                    os.chmod(self.db_path, 0o600)
                except OSError:
                    pass

    def record_lesson(
        self,
        *,
        kind: str,
        scope_key: str,
        summary_tr: str,
        alternative_tr: str = "",
        succeeded: bool = True,
    ) -> bool:
        """Persist a verified, privacy-sanitized operational lesson (rejects secrets/PII/injections)."""
        if kind not in _ALLOWED_KINDS:
            return False
        clean_scope = re.sub(r"[^A-Za-z0-9_.:/\->]", "", str(scope_key or "").strip())[:80]
        if not clean_scope:
            return False
        clean_sum = _sanitize_operational_text(summary_tr, max_len=220)
        clean_alt = _sanitize_operational_text(alternative_tr, max_len=220)
        if clean_sum is None or clean_alt is None or not clean_sum:
            return False

        now_ts = time.time()
        s_inc = 1 if succeeded else 0
        f_inc = 0 if succeeded else 1
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO operational_lessons
                        (kind, scope_key, summary_tr, alternative_tr, os_fingerprint, success_count, failure_count, last_verified_ts)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(kind, scope_key) DO UPDATE SET
                        summary_tr = excluded.summary_tr,
                        alternative_tr = CASE WHEN excluded.alternative_tr != '' THEN excluded.alternative_tr ELSE operational_lessons.alternative_tr END,
                        os_fingerprint = excluded.os_fingerprint,
                        success_count = operational_lessons.success_count + excluded.success_count,
                        failure_count = operational_lessons.failure_count + excluded.failure_count,
                        last_verified_ts = excluded.last_verified_ts
                    """,
                    (kind, clean_scope, clean_sum, clean_alt, self._os_fp, s_inc, f_inc, now_ts),
                )
                # Keep bounded row count (<= MAX_MEMORY_ROWS)
                conn.execute(
                    """
                    DELETE FROM operational_lessons
                    WHERE id NOT IN (
                        SELECT id FROM operational_lessons
                        ORDER BY last_verified_ts DESC
                        LIMIT ?
                    )
                    """,
                    (MAX_MEMORY_ROWS,),
                )
                conn.commit()
                return True
            finally:
                conn.close()

    def list_lessons(self, *, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT kind, scope_key, summary_tr, alternative_tr, os_fingerprint,
                           success_count, failure_count, last_verified_ts
                    FROM operational_lessons
                    ORDER BY last_verified_ts DESC
                    LIMIT ?
                    """,
                    (max(1, min(120, int(limit))),),
                ).fetchall()
                return [
                    {
                        "kind": r["kind"],
                        "scope_key": r["scope_key"],
                        "summary_tr": r["summary_tr"],
                        "alternative_tr": r["alternative_tr"],
                        "os_fingerprint": r["os_fingerprint"],
                        "needs_revalidation": r["os_fingerprint"] != self._os_fp,
                        "success_count": int(r["success_count"]),
                        "failure_count": int(r["failure_count"]),
                        "last_verified_ts": float(r["last_verified_ts"]),
                    }
                    for r in rows
                ]
            finally:
                conn.close()

    def query_hints_for_context(self, request: str, *, limit: int = 5) -> str:
        """Return a compact, advisory-only operational hint block relevant to the request."""
        lessons = self.list_lessons(limit=40)
        if not lessons:
            return ""
        req_tokens = set(re.findall(r"[a-zçğıöşü0-9._\-]{3,}", (request or "").casefold()))
        scored: list[tuple[int, dict[str, Any]]] = []
        for item in lessons:
            blob = f"{item['scope_key']} {item['summary_tr']} {item['alternative_tr']}".casefold()
            hits = sum(1 for tok in req_tokens if tok in blob)
            # Prioritize high-signal failure/alternative/app-limitation lessons
            bonus = 2 if item["kind"] in ("alternative_strategy", "app_limitation", "tool_error") else 1
            if hits > 0 or item["kind"] in ("app_limitation", "alternative_strategy"):
                scored.append((hits * 3 + bonus, item))
        scored.sort(key=lambda x: (x[0], x[1]["last_verified_ts"]), reverse=True)
        picked = [x[1] for x in scored[: max(1, min(8, int(limit)))]]
        if not picked:
            return ""
        lines: list[str] = []
        for it in picked:
            reval = " [sistem değişti — yeniden doğrula]" if it["needs_revalidation"] else ""
            alt = f" → Alternatif: {it['alternative_tr']}" if it["alternative_tr"] else ""
            lines.append(f"- [{it['kind']}:{it['scope_key']}{reval}] {it['summary_tr']}{alt}")
        return "\n".join(lines)[:650]

    def clear(self) -> None:
        with self._lock:
            delete_backups(self.db_path)  # önce: silinemiyorsa kayıt silinmiş gibi görünmez
            conn = self._connect()
            try:
                conn.execute("DELETE FROM operational_lessons")
                conn.commit()
            finally:
                conn.close()
            delete_backups(self.db_path)  # arada başka bir süreç kaydı kurtarıp yedeklediyse

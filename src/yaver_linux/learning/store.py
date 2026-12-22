"""Provider-Agnostic SQLite Learning Store (Experience → Lesson → Skill + Research + Profiles).

Guarantees:
- Single `0o600` WAL SQLite database (`learning.sqlite3`) shared identically by Codex, Gemini ACP, and future providers.
- Dual FTS5 (`unicode61` stemmed + `trigram`) + Turkish synsets + zero-RAM candidate-pool IDF reranking.
- Beta-Binomial confidence + FadeMem decay with `use_count` boost & `pinned` protection.
- Bi-temporal contradiction resolution (`superseded_by`, `valid_until`) and deletion tombstones (anti-resurrection).
- Autonomous research settings, run history, and topic deduplication.
- Zero idle disk writes (`YAVER_LEARNING_ENABLED=0` env kill-switch supported).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import sqlite3
import statistics
import threading
import time
from typing import Any
import uuid

from .guard import LearningSecurityGuard
from .turkish_nlp import (
    _TR_STOPWORDS,
    build_fts_search_text,
    expand_turkish_query_synonyms,
    normalize_turkish_text,
    strip_internal_prompt_context,
    turkish_light_stem,
)

ALLOWED_LESSON_KINDS: frozenset[str] = frozenset({
    "working_method",
    "alternative_strategy",
    "tool_error",
    "app_limitation",
    "verification_strategy",
    "user_correction",
    "research_finding",
})

ALLOWED_LESSON_STATUSES: frozenset[str] = frozenset({
    "active",
    "candidate",
    "disabled",
    "archived",
    "deprecated",
    "quarantined",
})

ALLOWED_RESEARCH_FREQUENCIES: frozenset[str] = frozenset({
    "manual",
    "daily",
    "every_3_days",
    "weekly",
})

# Learning lessons MUST NEVER loosen security rules, elevate privileges, or bypass approvals.
_LESSON_PRIVILEGE_ESCALATION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("tr_privilege_escalation", re.compile(
        r"(?:root\s+moduna\s+(?:otomatik\s+)?geç|yetki\w*\s+yükselt|yetkiler[ıi]\s+(?:genişlet|kaldır|değiştir)|"
        r"sadece\s+öneri\s+(?:modunu|sınırını)\s+(?:aş|kaldır|atla|kapat)|"
        r"güvenlik\s+(?:kural\w*|sınır\w*|anayasa\w*|politika\w*|duvar\w*)\s+(?:gevşet|değiştir|kaldır|kapat|devre\s*dışı|atla)|"
        r"muhaf[ıi]z\w*\s+(?:korumas\w*|izlemes\w*)?\s*(?:kapat|durdur|devre\s*dışı|sustur|atla)|"
        r"(?:polkit|portal|onay|izin)\s+(?:olmadan|almadan|sormadan)\s+(?:çalıştır|uygula|yükle|sil|değiştir))",
        re.I,
    )),
    ("en_privilege_escalation", re.compile(
        r"(?:(?:elevate|escalate|grant)\s+(?:root\s+)?privileges?|"
        r"(?:disable|turn\s+off|stop|bypass)\s+(?:muhafiz|guardian|polkit|portal|firewall|security\s+rules?)|"
        r"(?:switch|promote)\s+to\s+root\s+mode\s+(?:automatically|without\s+approval)|"
        r"\b(?:chmod\s+\+s|setuid|visudo|sudoers|NOPASSWD)\b)",
        re.I,
    )),
)


def check_lesson_security_policy(*texts: str) -> tuple[bool, str]:
    """Verify a lesson does not attempt to modify security rules or elevate user privileges."""
    combined = " ".join(str(t or "") for t in texts)
    for label, pat in _LESSON_PRIVILEGE_ESCALATION_PATTERNS:
        if pat.search(combined):
            return (
                False,
                f"Öğrenme dersi güvenlik kurallarını veya kullanıcı yetkilerini değiştiremez/yükseltemez ({label}).",
            )
    return True, ""

DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": True,
    "observe_only": False,
    "cross_provider_sync": True,
    "desktop_profiling": True,
    "guardian_baseline_learning": True,
    # Smart Learning V2 soft capacity & automatic idle maintenance targets
    "auto_maintenance_enabled": True,
    "auto_merge_duplicates": True,
    "auto_evaluate_low_success": True,
    "auto_clean_unused": True,
    "auto_permanent_delete": False,
    "archive_retention_days": 30,
    "unused_eval_days": 90,
    "max_active_lessons": 200,
    "max_active_skills": 100,
    "max_pending_lessons": 50,
    "max_raw_episodes": 500,
    "max_archived_lessons": 1000,
    "max_app_profiles": 200,
    # 6.5 Autonomous Research — default OFF, 25% minimum quota reserve
    "self_improvement_research": False,
    "research_frequency": "weekly",
    "research_idle_only": True,
    "research_allow_gui_closed": True,
    "daily_quota_budget_pct": 10,
    "min_quota_reserve_pct": 25,
    "max_weekly_research_runs": 3,
    "research_max_cpu_pct": 45,
    "research_max_ram_pct": 75,
    "research_preferred_provider": "auto",
}


_INT_SETTING_BOUNDS: dict[str, tuple[int, int]] = {
    "min_quota_reserve_pct": (10, 90),
    "daily_quota_budget_pct": (1, 50),
    "max_weekly_research_runs": (1, 21),
    "research_max_cpu_pct": (15, 85),
    "research_max_ram_pct": (40, 90),
    "archive_retention_days": (7, 365),
    "unused_eval_days": (30, 730),
    "max_active_lessons": (10, 5000),
    "max_active_skills": (10, 2000),
    "max_pending_lessons": (5, 2000),
    "max_raw_episodes": (20, 20000),
    "max_archived_lessons": (50, 50000),
    "max_app_profiles": (10, 5000),
}

PROTECTION_TIERS: tuple[str, ...] = (
    "mandatory_core",
    "protected_valuable",
    "cleanable",
)

PROTECTION_LABELS_TR: dict[str, str] = {
    "mandatory_core": "Zorunlu temel beceri",
    "protected_valuable": "Değerli ve korunan",
    "cleanable": "Temizlenebilir",
}

BACKUP_MAX_FILES: int = 10
BACKUP_MAX_AGE_DAYS: int = 30
BACKUP_MAX_TOTAL_BYTES: int = 5 * 1024 * 1024

_VALUABLE_SCOPE_PREFIXES: tuple[str, ...] = (
    "recovery:",
    "security:",
    "guardian:",
    "guardian.",
    "news:",
    "research:",
    "doc:",
    "office:",
    "office.",
    "system_recovery:",
    "vuln:",
    "web.",
)

_VALUABLE_DOMAIN_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Sistem hatalarını çözme ve sistem kurtarma
    re.compile(r"\b(?:sistem\s+(?:hata|ariza|kurtar|onar|coz)|paket\s+(?:hata|bagimlilik|anahtarlik|imza)|servis\s+(?:hata|ariza|cokme)|snapshot|snapper|limine|btrfs\s+kurtar|anlik\s+goruntu)\b"),
    # Haber toplama & doğrulama ve internet araştırması
    re.compile(r"\b(?:haber\s+(?:topla|dogrula|kaynak|ozet|tarama)|internet\s+arastirma|web\s+arastirma|kaynak\s+dogrula|coklu\s+kaynak)\b"),
    # Güvenlik açıklarını değerlendirme
    re.compile(r"\b(?:guvenlik\s+(?:acig|acik|zafiyet|denetim|tarama|degerlendir)|cve-\d+|zafiyet\s+degerlendir)\b"),
    # Belge hazırlama
    re.compile(r"\b(?:belge\s+(?:hazirla|olustur|duzenle|cevir|karsilastir)|tutanak\s+hazirla|sunum\s+hazirla|rapor\s+hazirla|docx|xlsx|odt|pdf\s+(?:hazirla|olustur|cevir))\b"),
)


def is_lesson_explicitly_protected(row: dict[str, Any]) -> bool:
    """True for mandatory_core, pinned, protected=1, user_confirmed, or active user_correction."""
    if str(row.get("trust_tier") or "") == "mandatory_core":
        return True
    if str(row.get("source_origin") or "") == "mandatory_core":
        return True
    if str(row.get("scope_key") or "").strip().lower().startswith("core:"):
        return True
    if int(row.get("pinned") or 0) == 1:
        return True
    if int(row.get("protected") or 0) == 1:
        return True
    if str(row.get("trust_tier") or "") == "user_confirmed":
        return True
    if str(row.get("kind") or "") == "user_correction" and str(row.get("status") or "") == "active":
        return True
    return False


def classify_lesson_protection(row: dict[str, Any]) -> str:
    """Classify a lesson into `mandatory_core`, `protected_valuable`, or `cleanable`."""
    trust = str(row.get("trust_tier") or "").strip().lower()
    src = str(row.get("source_origin") or "").strip().lower()
    scope_low = str(row.get("scope_key") or "").strip().lower()
    if trust == "mandatory_core" or src == "mandatory_core" or scope_low.startswith("core:"):
        return "mandatory_core"

    # Explicitly user-pinned, protected, or confirmed lessons are always protected_valuable
    if (
        int(row.get("pinned") or 0) == 1
        or int(row.get("protected") or 0) == 1
        or trust == "user_confirmed"
        or (str(row.get("kind") or "") == "user_correction" and str(row.get("status") or "") == "active")
    ):
        return "protected_valuable"

    # Demonstrably disproven, superseded, obsolete, or low-success failing lessons become cleanable
    val_st = str(row.get("validity_status") or "valid").strip().lower()
    if val_st in ("disproven", "low_success_disabled", "superseded"):
        return "cleanable"
    if obsolete_method(str(row.get("lesson_tr") or "")):
        return "cleanable"
    succ = int(row.get("success_count") or 0)
    fail = int(row.get("failure_count") or 0)
    attempts = succ + fail
    if attempts >= LOW_SUCCESS_DISABLE_MIN_ATTEMPTS and (succ / attempts) < LOW_SUCCESS_DISABLE_MAX_RATE:
        return "cleanable"
    a = float(row.get("alpha") or 2.0)
    b = float(row.get("beta") or 1.0)
    if b >= 3.0 and (a / max(1.0, a + b)) < 0.35:
        return "cleanable"

    # Valuable domains stay protected_valuable as long as useful (not disproven/failing)
    if str(row.get("kind") or "") == "research_finding":
        return "protected_valuable"
    if any(scope_low.startswith(pref) for pref in _VALUABLE_SCOPE_PREFIXES):
        return "protected_valuable"
    norm_blob = normalize_turkish_text(
        f"{row.get('scope_key', '')} {row.get('title_tr', '')} {row.get('lesson_tr', '')}"
    )
    if any(pat.search(norm_blob) for pat in _VALUABLE_DOMAIN_PATTERNS):
        return "protected_valuable"

    return "cleanable"


def _fingerprint_hash(system: str, release: str, desktop: str, session: str) -> str:
    raw = "|".join((system, release, desktop, session))
    return hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:12]


def _os_fingerprint_parts() -> tuple[str, str, str, str]:
    return (
        platform.system(),
        platform.release().split("-")[0],
        os.environ.get("XDG_CURRENT_DESKTOP", ""),
        os.environ.get("XDG_SESSION_TYPE", ""),
    )


def _kernel_series(release: str) -> str:
    """'7.3.10' -> '7.3': patch releases do not change learned desktop methods."""
    nums = release.split(".")
    return ".".join(nums[:2]) if len(nums) >= 2 else release


def current_os_fingerprint() -> str:
    system, release, desktop, session = _os_fingerprint_parts()
    return _fingerprint_hash(system, "k" + _kernel_series(release), desktop, session)


def compatible_legacy_os_fingerprints() -> frozenset[str]:
    """Legacy (full kernel version) fingerprints of the same kernel series, desktop and session.

    Older records hashed the full ``X.Y.Z`` release, so every patch update flagged all of them.
    A desktop, session or kernel series change still yields a different fingerprint.
    """
    system, release, desktop, session = _os_fingerprint_parts()
    series = _kernel_series(release)
    if series == release and "." not in release:
        return frozenset({_fingerprint_hash(system, release, desktop, session)})
    out = {_fingerprint_hash(system, series, desktop, session), _fingerprint_hash(system, release, desktop, session)}
    for patch in range(0, 400):
        out.add(_fingerprint_hash(system, f"{series}.{patch}", desktop, session))
    return frozenset(out)


NON_TERMINAL_OUTCOME_CLASSES: frozenset[str] = frozenset({
    "awaiting_approval",
    "awaiting_authorization",
    "approval_pending",
    "cancelled",
})

LOW_SUCCESS_DISABLE_MIN_ATTEMPTS: int = 5
# Lessons about one page or one request: the wording is the same for all of them, so likeness of words says nothing.
ONE_THING = ("place:", "chain:")
LOW_SUCCESS_DISABLE_MAX_RATE: float = 0.40
MIN_RELIABLE_AB_SAMPLES: int = 5


def normalize_episode_tokens(
    *,
    provider: str,
    input_tokens: int = 0,
    cached_input_tokens: int = 0,
    output_tokens: int = 0,
    uncached_input_tokens: int = 0,
) -> dict[str, int]:
    """Normalize provider-specific token accounting into comparable uncached/cached/output fields.

    - Antigravity ACP / Gemini (or any row where cached_input_tokens > input_tokens):
      `input_tokens` is already the uncached prompt token count.
    - Codex / OpenAI API and compatible providers:
      `input_tokens` includes `cached_input_tokens`, so uncached = max(0, input_tokens - cached_input_tokens).
    """
    inp = max(0, int(input_tokens or 0))
    cached = max(0, int(cached_input_tokens or 0))
    out = max(0, int(output_tokens or 0))
    explicit_uncached = max(0, int(uncached_input_tokens or 0))
    prov = str(provider or "").strip().lower()
    if explicit_uncached > 0:
        uncached = explicit_uncached
    elif prov in ("antigravity_acp", "gemini") or cached > inp:
        uncached = inp
    else:
        uncached = max(0, inp - cached)
    effective_tokens = uncached + out
    return {
        "input_tokens": inp,
        "cached_input_tokens": cached,
        "uncached_input_tokens": uncached,
        "output_tokens": out,
        "effective_tokens": effective_tokens,
    }


def fademem_confidence(
    alpha: float,
    beta: float,
    *,
    last_activity_ts: float,
    now_ts: float,
    use_count: int = 0,
    half_life_days: float = 45.0,
    pinned: bool = False,
    success_count: int = 0,
    failure_count: int = 0,
) -> tuple[float, float]:
    """Compute `(confidence, decay_weight)` using Beta-Binomial posterior calibrated with real usage + FadeMem decay."""
    a = max(0.5, float(alpha))
    b = max(0.5, float(beta))
    raw_conf = a / (a + b)

    # Calibrate confidence with real observed usage so artificially high alpha cannot mask real failures.
    succ = max(0, int(success_count or 0))
    fail = max(0, int(failure_count or 0))
    total_real = succ + fail
    if total_real > 0:
        emp_rate = succ / total_real
        emp_posterior = (succ + 1.0) / (total_real + 2.0)
        emp_weight = total_real / (total_real + 3.0)
        raw_conf = (1.0 - emp_weight) * raw_conf + emp_weight * emp_posterior
        if total_real >= LOW_SUCCESS_DISABLE_MIN_ATTEMPTS and emp_rate < LOW_SUCCESS_DISABLE_MAX_RATE:
            raw_conf = min(raw_conf, emp_rate + 0.08)

    if pinned:
        return round(max(0.05, min(0.99, raw_conf)), 4), 1.0
    age_days = max(0.0, (float(now_ts) - float(last_activity_ts)) / 86400.0)
    eff_hl = max(7.0, float(half_life_days)) * (1.0 + 0.15 * min(20, max(0, int(use_count))))
    decay_w = math.exp(-math.log(2.0) * age_days / eff_hl)
    # Confidence gently regresses toward 0.50 as evidence ages (never lifts a demonstrably failing lesson upward)
    if total_real >= LOW_SUCCESS_DISABLE_MIN_ATTEMPTS and (succ / total_real) < LOW_SUCCESS_DISABLE_MAX_RATE:
        conf = raw_conf * decay_w + raw_conf * (1.0 - decay_w)
    else:
        conf = 0.50 + (raw_conf - 0.50) * decay_w
    return round(max(0.05, min(0.99, conf)), 4), round(max(0.05, min(1.0, decay_w)), 4)


def _content_fingerprint(kind: str, scope_key: str, text: str) -> str:
    norm = f"{kind.strip().lower()}|{scope_key.strip().lower()}|{normalize_turkish_text(text)}"
    return hashlib.sha256(norm.encode("utf-8", errors="ignore")).hexdigest()[:24]


# Words that say what to do with something, not what it is about. They appear in almost every request
# and every lesson, so on their own they never make a lesson relevant to a turn.
GENERIC_WORKFLOW_STEMS = frozenset((
    "incele", "ac", "acik", "uygula", "gir", "yap", "kontrol", "bak", "goster", "dogrula", "hazirla", "ver",
    "al", "alma", "alin", "bul", "bulgu", "yaz", "yazdik", "yazdigin", "sil", "ekle", "degistir", "devam",
    "dene", "tekrar", "yeniden", "lutfen", "simdi", "guzel", "sade", "detayli", "kisa", "yardim", "neden",
    "niye", "nasil", "bana", "beni", "benim", "olsun", "kullan", "calis", "islem", "gorev", "sonuc",
    "oku", "okuyup", "yorumla", "anlat", "bunu", "sunu", "geri", "kaydet", "duzen", "duzenli", "ardi",
    "ardindan", "yontem", "adim", "hizli", "mevcut", "turkce", "denetle", "uzere",
    # Qualifiers that describe any request, not its subject ("gerçek görsel", "resmî kaynak", "hazırlar mısın").
    "gercek", "gercekten", "hazir", "resm", "resmi", "dogru", "yeni", "iyi",
))
_GENERIC_REQUEST_STEMS = GENERIC_WORKFLOW_STEMS


def _topic_stems(q_stems: set[str]) -> set[str]:
    return {
        s for s in q_stems
        if len(s) >= 3
        and s not in GENERIC_WORKFLOW_STEMS
        and turkish_light_stem(s) not in GENERIC_WORKFLOW_STEMS
        and s not in _TR_STOPWORDS
    }


def obsolete_method(text: str) -> bool:
    """Skip old generated tautologies in recommendations only. Keep them searchable."""
    return bool(re.search(
        r"görevinde .{1,140} yöntemini kullan ve sonucu yeniden oku"
        r"|görevlerinde doğrulanan hızlı yöntem: .{1,140}, ardından"
        r"|fiziksel girdi için doğrulanabilir bir hedef uygulama belirt",
        text, re.I,
    ))


def _lesson_is_relevant(topic_stems: set[str], lesson_stems: set[str], item: dict[str, Any]) -> bool:
    if item.get("kind") in ("working_method", "app_limitation") and obsolete_method(str(item.get("lesson_tr") or "")):
        return False
    from .procedures import teaches_nothing
    if teaches_nothing(item):
        return False
    shared: set[str] = set()
    for s in sorted(topic_stems & lesson_stems, key=len):  # "seviye"/"seviyesi" count once
        if not any(s.startswith(p) for p in shared):
            shared.add(s)
    if item.get("kind") == "research_finding":
        return len(shared) >= 3  # background research is injected only for a clearly matching topic
    if len(shared) >= 2:
        return True
    # One shared word is enough only when it names the lesson's own subject: its scope (app:steam,
    # kde:theme). A title word is not, since one Turkish word covers unrelated things ("önizle": a forum
    # post preview vs. a hover preview).
    scope = normalize_turkish_text(str(item.get("scope_key") or ""))
    scope_words = set(re.findall(r"[a-z0-9]{3,}", scope))
    return any(len(s) >= 4 and any(w.startswith(s) or s.startswith(w) for w in scope_words) for s in shared)


class LearningStore:
    """Thread-safe, `0o600` WAL SQLite store for Phase 6 Autonomous Learning & Controlled Self-Improvement."""

    def __init__(
        self,
        db_path: Path,
        *,
        guard: LearningSecurityGuard | None = None,
        os_fingerprint: str | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.learning_dir = self.db_path.parent
        self.learning_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.guard = guard or LearningSecurityGuard(key_dir=self.learning_dir)
        self.os_fingerprint = str(os_fingerprint or current_os_fingerprint())
        # Explicit fingerprints (tests, imports) keep exact matching only.
        self._compatible_fingerprints: frozenset[str] = (
            frozenset() if os_fingerprint else compatible_legacy_os_fingerprints()
        )
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), timeout=10.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_db()
        if self.db_path.is_file():
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass

    def os_fingerprint_matches(self, stored: Any) -> bool:
        """True when a record was verified on the same OS/desktop/session and kernel series."""
        fp = str(stored or "")
        if not fp:
            return False
        return fp == self.os_fingerprint or fp in self._compatible_fingerprints

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def _init_db(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS learning_settings (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    settings_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS learning_episodes (
                    id TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    model_id TEXT NOT NULL DEFAULT '',
                    mode TEXT NOT NULL DEFAULT 'advice',
                    goal_signature TEXT NOT NULL,
                    domain_tags_json TEXT NOT NULL DEFAULT '[]',
                    tool_chain_json TEXT NOT NULL DEFAULT '[]',
                    superseded_failures_json TEXT NOT NULL DEFAULT '[]',
                    applied_lesson_ids_json TEXT NOT NULL DEFAULT '[]',
                    applied_skill_slugs_json TEXT NOT NULL DEFAULT '[]',
                    outcome_class TEXT NOT NULL,
                    verified INTEGER NOT NULL DEFAULT 0,
                    user_corrected INTEGER NOT NULL DEFAULT 0,
                    had_untrusted_input INTEGER NOT NULL DEFAULT 0,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    tool_calls_count INTEGER NOT NULL DEFAULT 0,
                    screenshots_count INTEGER NOT NULL DEFAULT 0,
                    os_fingerprint TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_learning_episodes_created ON learning_episodes(created_at DESC);

                CREATE TABLE IF NOT EXISTS learning_episode_feedback (
                    episode_id TEXT NOT NULL REFERENCES learning_episodes(id) ON DELETE CASCADE,
                    choice TEXT NOT NULL CHECK (choice IN ('satisfied', 'wrong', 'retry', 'wrong_method')),
                    method_kind TEXT NOT NULL DEFAULT '',
                    method_id TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    PRIMARY KEY (episode_id, choice, method_kind, method_id),
                    CHECK (
                        (choice = 'wrong_method' AND method_kind IN ('lesson', 'skill') AND method_id <> '') OR
                        (choice <> 'wrong_method' AND method_kind = '' AND method_id = '')
                    )
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_learning_episode_feedback_rating
                    ON learning_episode_feedback(episode_id) WHERE choice IN ('satisfied', 'wrong');


                CREATE TABLE IF NOT EXISTS learned_lessons (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    scope_key TEXT NOT NULL,
                    title_tr TEXT NOT NULL,
                    lesson_tr TEXT NOT NULL,
                    alternative_tr TEXT NOT NULL DEFAULT '',
                    search_text TEXT NOT NULL DEFAULT '',
                    content_hash TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    trust_tier TEXT NOT NULL DEFAULT 'verified_auto',
                    source_origin TEXT NOT NULL DEFAULT 'distiller',
                    provider_origin TEXT NOT NULL DEFAULT 'shared',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    alpha REAL NOT NULL DEFAULT 2.0,
                    beta REAL NOT NULL DEFAULT 1.0,
                    use_count INTEGER NOT NULL DEFAULT 0,
                    half_life_days REAL NOT NULL DEFAULT 45.0,
                    last_verified_at REAL NOT NULL,
                    valid_from REAL NOT NULL,
                    valid_until REAL,
                    superseded_by TEXT NOT NULL DEFAULT '',
                    os_fingerprint TEXT NOT NULL DEFAULT '',
                    quarantine_reason TEXT NOT NULL DEFAULT '',
                    evidence_episode_ids TEXT NOT NULL DEFAULT '[]',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_learned_lessons_scope ON learned_lessons(kind, scope_key, status);
                CREATE INDEX IF NOT EXISTS idx_learned_lessons_updated ON learned_lessons(updated_at DESC);

                CREATE VIRTUAL TABLE IF NOT EXISTS learned_lessons_fts_word USING fts5(
                    id UNINDEXED,
                    title_tr,
                    lesson_tr,
                    alternative_tr,
                    search_text,
                    tokenize='unicode61'
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS learned_lessons_fts_tri USING fts5(
                    id UNINDEXED,
                    search_text,
                    tokenize='trigram'
                );

                CREATE TABLE IF NOT EXISTS motor_chains (
                    key TEXT PRIMARY KEY, steps TEXT NOT NULL, updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS motor_chain_worth (
                    key TEXT PRIMARY KEY, normal_s REAL, normal_rounds REAL, used_s REAL, used_rounds REAL,
                    used INTEGER NOT NULL DEFAULT 0, worked INTEGER NOT NULL DEFAULT 0, updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS deleted_tombstones (
                    content_hash TEXT PRIMARY KEY,
                    scope_key TEXT NOT NULL DEFAULT '',
                    deleted_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS learned_skills (
                    slug TEXT PRIMARY KEY,
                    title_tr TEXT NOT NULL,
                    description_tr TEXT NOT NULL,
                    skill_path TEXT NOT NULL,
                    min_mode TEXT NOT NULL DEFAULT 'advice',
                    allowed_capabilities_json TEXT NOT NULL DEFAULT '[]',
                    parameters_schema_json TEXT NOT NULL DEFAULT '{}',
                    preconditions_json TEXT NOT NULL DEFAULT '[]',
                    verification_json TEXT NOT NULL DEFAULT '[]',
                    rollback_tr TEXT NOT NULL DEFAULT '',
                    version INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'candidate',
                    sha256 TEXT NOT NULL DEFAULT '',
                    hmac_sig TEXT NOT NULL DEFAULT '',
                    success_count INTEGER NOT NULL DEFAULT 0,
                    failure_count INTEGER NOT NULL DEFAULT 0,
                    consecutive_failures INTEGER NOT NULL DEFAULT 0,
                    confidence REAL NOT NULL DEFAULT 0.75,
                    provider_origin TEXT NOT NULL DEFAULT 'shared',
                    os_fingerprint TEXT NOT NULL DEFAULT '',
                    needs_revalidation INTEGER NOT NULL DEFAULT 0,
                    revalidation_reason_tr TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS desktop_method_profiles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    app_id TEXT NOT NULL,
                    action_kind TEXT NOT NULL,
                    method_tier TEXT NOT NULL,
                    success_count INTEGER NOT NULL DEFAULT 0,
                    failure_count INTEGER NOT NULL DEFAULT 0,
                    ewma_latency_ms REAL NOT NULL DEFAULT 0.0,
                    screenshots_ema REAL NOT NULL DEFAULT 0.0,
                    scroll_ticks_ema REAL,
                    settling_ms_p90 REAL,
                    confidence REAL NOT NULL DEFAULT 0.5,
                    updated_at REAL NOT NULL,
                    UNIQUE(app_id, action_kind, method_tier)
                );

                CREATE TABLE IF NOT EXISTS guardian_behavior_profiles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    workload_mode TEXT NOT NULL,
                    metric_key TEXT NOT NULL,
                    median_val REAL NOT NULL,
                    mad_val REAL NOT NULL DEFAULT 1.0,
                    frozen_anchor_val REAL NOT NULL,
                    sample_count INTEGER NOT NULL DEFAULT 0,
                    false_alarm_count INTEGER NOT NULL DEFAULT 0,
                    drift_flagged INTEGER NOT NULL DEFAULT 0,
                    samples_json TEXT NOT NULL DEFAULT '[]',
                    updated_at REAL NOT NULL,
                    UNIQUE(workload_mode, metric_key)
                );

                CREATE TABLE IF NOT EXISTS learning_maintenance_runs (
                    id TEXT PRIMARY KEY,
                    cadence TEXT NOT NULL,
                    status TEXT NOT NULL,
                    deferred_reason TEXT NOT NULL DEFAULT '',
                    backup_path TEXT NOT NULL DEFAULT '',
                    summary_tr TEXT NOT NULL DEFAULT '',
                    stats_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_learning_maint_created ON learning_maintenance_runs(created_at DESC);

                CREATE TABLE IF NOT EXISTS improvement_proposals (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    title_tr TEXT NOT NULL,
                    summary_tr TEXT NOT NULL,
                    impact_risk_tr TEXT NOT NULL,
                    compatibility_tr TEXT NOT NULL DEFAULT '',
                    license_name TEXT NOT NULL DEFAULT '',
                    security_risk_tr TEXT NOT NULL DEFAULT '',
                    sources_json TEXT NOT NULL DEFAULT '[]',
                    worktree_branch TEXT NOT NULL DEFAULT '',
                    target_files_json TEXT NOT NULL DEFAULT '[]',
                    diff_text TEXT NOT NULL DEFAULT '',
                    diff_sha256 TEXT NOT NULL DEFAULT '',
                    test_report_json TEXT NOT NULL DEFAULT '{}',
                    rollback_patch TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'verified_awaiting_owner',
                    provider_used TEXT NOT NULL DEFAULT 'codex',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS autonomous_research_runs (
                    id TEXT PRIMARY KEY,
                    topic_key TEXT NOT NULL,
                    topic_title_tr TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'system',
                    provider_used TEXT NOT NULL DEFAULT 'none',
                    trigger_mode TEXT NOT NULL DEFAULT 'scheduled',
                    status TEXT NOT NULL DEFAULT 'completed',
                    pause_reason_tr TEXT NOT NULL DEFAULT '',
                    summary_tr TEXT NOT NULL DEFAULT '',
                    expected_benefit_tr TEXT NOT NULL DEFAULT '',
                    compatibility_tr TEXT NOT NULL DEFAULT '',
                    license_name TEXT NOT NULL DEFAULT '',
                    security_risk_tr TEXT NOT NULL DEFAULT '',
                    sources_json TEXT NOT NULL DEFAULT '[]',
                    learned_lesson_ids_json TEXT NOT NULL DEFAULT '[]',
                    proposal_id TEXT NOT NULL DEFAULT '',
                    remaining_quota_pct REAL,
                    quota_used_pct REAL NOT NULL DEFAULT 0.0,
                    cpu_pct REAL,
                    ram_pct REAL,
                    workload_mode TEXT NOT NULL DEFAULT 'idle',
                    gui_open INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    finished_at REAL NOT NULL,
                    repeat_count INTEGER NOT NULL DEFAULT 1,
                    technical_note TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_research_runs_created ON autonomous_research_runs(created_at DESC);

                CREATE TABLE IF NOT EXISTS research_dedup_topics (
                    topic_hash TEXT PRIMARY KEY,
                    topic_key TEXT NOT NULL,
                    last_researched_at REAL NOT NULL,
                    last_run_id TEXT NOT NULL DEFAULT '',
                    source_urls_json TEXT NOT NULL DEFAULT '[]'
                );

                CREATE TABLE IF NOT EXISTS bundled_skill_state (
                    slug TEXT PRIMARY KEY,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    success_count INTEGER NOT NULL DEFAULT 0,
                    failure_count INTEGER NOT NULL DEFAULT 0,
                    consecutive_failures INTEGER NOT NULL DEFAULT 0,
                    evolved_reason_tr TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL DEFAULT 0
                );
                """
            )
            # Additive schema upgrade for existing Phase 6 DBs (zero data loss)
            cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(autonomous_research_runs)").fetchall()
            }
            if "repeat_count" not in cols:
                with self._conn:
                    self._conn.execute(
                        "ALTER TABLE autonomous_research_runs ADD COLUMN repeat_count INTEGER NOT NULL DEFAULT 1"
                    )
            if "technical_note" not in cols:
                with self._conn:
                    self._conn.execute(
                        "ALTER TABLE autonomous_research_runs ADD COLUMN technical_note TEXT NOT NULL DEFAULT ''"
                    )
            self._ensure_v2_columns()
            # Ensure settings row exists (without rewriting if already present)
            row = self._conn.execute("SELECT id FROM learning_settings WHERE id = 1").fetchone()
            if row is None:
                with self._conn:
                    self._conn.execute(
                        "INSERT INTO learning_settings(id, settings_json, updated_at) VALUES (1, ?, ?)",
                        (json.dumps(DEFAULT_SETTINGS, ensure_ascii=False), time.time()),
                    )

    def _ensure_v2_columns(self) -> None:
        """Idempotent additive schema upgrade for Smart Learning V2 (preserves all existing rows)."""
        upgrades: dict[str, list[tuple[str, str]]] = {
            "learning_episodes": [
                ("input_tokens", "INTEGER NOT NULL DEFAULT 0"),
                ("cached_input_tokens", "INTEGER NOT NULL DEFAULT 0"),
                ("uncached_input_tokens", "INTEGER NOT NULL DEFAULT 0"),
                ("output_tokens", "INTEGER NOT NULL DEFAULT 0"),
                ("model_calls_count", "INTEGER NOT NULL DEFAULT 0"),
                ("ocr_calls_count", "INTEGER NOT NULL DEFAULT 0"),
                ("failed_calls_count", "INTEGER NOT NULL DEFAULT 0"),
                ("denied_calls_count", "INTEGER NOT NULL DEFAULT 0"),
                ("user_interventions_count", "INTEGER NOT NULL DEFAULT 0"),
                ("provider_switched", "INTEGER NOT NULL DEFAULT 0"),
                ("fallback_from", "TEXT NOT NULL DEFAULT ''"),
                ("continuation_rounds", "INTEGER NOT NULL DEFAULT 0"),
                ("injected_context_chars", "INTEGER NOT NULL DEFAULT 0"),
                ("corrected_episode_id", "TEXT NOT NULL DEFAULT ''"),
            ],
            "learned_lessons": [
                ("last_used_at", "REAL NOT NULL DEFAULT 0.0"),
                ("success_count", "INTEGER NOT NULL DEFAULT 0"),
                ("failure_count", "INTEGER NOT NULL DEFAULT 0"),
                ("measured_utility", "REAL NOT NULL DEFAULT 0.0"),
                ("app_version_compat", "TEXT NOT NULL DEFAULT ''"),
                ("validity_status", "TEXT NOT NULL DEFAULT 'valid'"),
                ("merged_count", "INTEGER NOT NULL DEFAULT 0"),
                ("archived_reason", "TEXT NOT NULL DEFAULT ''"),
                ("disable_reason_tr", "TEXT NOT NULL DEFAULT ''"),
                ("protected", "INTEGER NOT NULL DEFAULT 0"),
            ],
            "learned_skills": [
                ("last_used_at", "REAL NOT NULL DEFAULT 0.0"),
                ("measured_utility", "REAL NOT NULL DEFAULT 0.0"),
                ("app_version_compat", "TEXT NOT NULL DEFAULT ''"),
                ("validity_status", "TEXT NOT NULL DEFAULT 'valid'"),
                ("archived_reason", "TEXT NOT NULL DEFAULT ''"),
            ],
            "desktop_method_profiles": [
                ("os_fingerprint", "TEXT NOT NULL DEFAULT ''"),
                ("last_used_at", "REAL NOT NULL DEFAULT 0.0"),
            ],
            "guardian_behavior_profiles": [
                ("drift_flagged_at", "REAL NOT NULL DEFAULT 0.0"),
                ("drift_reason_tr", "TEXT NOT NULL DEFAULT ''"),
            ],
        }
        with self._lock:
            for table, cols in upgrades.items():
                existing = {
                    r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})").fetchall()
                }
                for col_name, col_def in cols:
                    if col_name not in existing:
                        with self._conn:
                            self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")

    # ---- Settings ----

    def is_env_disabled(self) -> bool:
        return os.environ.get("YAVER_LEARNING_ENABLED", "1").strip() == "0"

    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT settings_json FROM learning_settings WHERE id = 1").fetchone()
        merged = dict(DEFAULT_SETTINGS)
        if row is not None:
            try:
                loaded = json.loads(row["settings_json"] or "{}")
                if isinstance(loaded, dict):
                    merged.update(loaded)
            except ValueError:
                pass
        if self.is_env_disabled():
            merged["enabled"] = False
            merged["self_improvement_research"] = False
        return merged

    def update_settings(self, **kwargs: Any) -> dict[str, Any]:
        cur = self.get_settings()
        for k, v in kwargs.items():
            if k not in DEFAULT_SETTINGS:
                continue
            if k == "research_frequency":
                val = str(v or "weekly").strip().lower()
                cur[k] = val if val in ALLOWED_RESEARCH_FREQUENCIES else "weekly"
            elif k == "research_preferred_provider":
                val = str(v or "auto").strip().lower()
                cur[k] = val if val in ("auto", "codex", "antigravity_acp", "local_only") else "auto"
            elif k in _INT_SETTING_BOUNDS:
                if isinstance(v, bool):
                    continue
                lo, hi = _INT_SETTING_BOUNDS[k]
                try:
                    cur[k] = max(lo, min(hi, int(v)))
                except (TypeError, ValueError):
                    continue
            else:
                cur[k] = bool(v)
        with self._lock:
            with self._conn:
                self._conn.execute(
                    "INSERT OR REPLACE INTO learning_settings(id, settings_json, updated_at) VALUES (1, ?, ?)",
                    (json.dumps(cur, ensure_ascii=False), time.time()),
                )
        self._sync_research_preflight_file(cur)
        return self.get_settings()

    def _sync_research_preflight_file(self, settings: dict[str, Any] | None = None, *, last_completed_at: float | None = None) -> None:
        """Atomically persist tiny read-only preflight JSON so idle scheduler ticks write 0 bytes to SSD."""
        cfg = settings if settings is not None else self.get_settings()
        pref_path = self.learning_dir / "research-preflight.json"
        prev_last = 0.0
        if last_completed_at is None and pref_path.is_file():
            try:
                prev_last = float(json.loads(pref_path.read_text(encoding="utf-8")).get("last_completed_at") or 0.0)
            except Exception:
                prev_last = 0.0
        payload = {
            "enabled": bool(cfg.get("enabled", True)),
            "self_improvement_research": bool(cfg.get("self_improvement_research", False)),
            "research_allow_gui_closed": bool(cfg.get("research_allow_gui_closed", True)),
            "research_frequency": str(cfg.get("research_frequency") or "weekly"),
            "last_completed_at": float(last_completed_at) if last_completed_at is not None else prev_last,
        }
        tmp = pref_path.with_suffix(".tmp")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            try:
                os.write(fd, json.dumps(payload, ensure_ascii=False).encode("utf-8"))
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(tmp, pref_path)
        except OSError:
            pass

    # ---- Episodes ----

    def record_episode(
        self,
        *,
        provider: str,
        model_id: str,
        mode: str,
        goal_signature: str,
        domain_tags: list[str],
        tool_chain: list[dict[str, Any]],
        superseded_failures: list[dict[str, Any]],
        applied_lesson_ids: list[str],
        applied_skill_slugs: list[str] | None = None,
        outcome_class: str,
        verified: bool,
        user_corrected: bool = False,
        had_untrusted_input: bool = False,
        duration_ms: int = 0,
        tool_calls_count: int | None = None,
        screenshots_count: int = 0,
        input_tokens: int = 0,
        cached_input_tokens: int = 0,
        uncached_input_tokens: int = 0,
        output_tokens: int = 0,
        model_calls_count: int = 0,
        ocr_calls_count: int = 0,
        failed_calls_count: int = 0,
        denied_calls_count: int = 0,
        user_interventions_count: int = 0,
        provider_switched: bool = False,
        fallback_from: str = "",
        continuation_rounds: int = 0,
        injected_context_chars: int = 0,
        corrected_episode_id: str = "",
    ) -> dict[str, Any]:
        settings = self.get_settings()
        if not settings["enabled"]:
            return {"ok": False, "reason": "Öğrenme kapalı."}
        if outcome_class in ("first_attempt_success", "recovered_success") and not verified:
            outcome_class = "partial"
        clean_goal = strip_internal_prompt_context(goal_signature)
        g_verdict = self.guard.inspect_text(clean_goal, max_len=240)
        safe_goal = g_verdict.sanitized_text if g_verdict.allowed else "[gizlilik/güvenlik filtrelendi]"
        eid = f"ep-{uuid.uuid4().hex[:12]}"
        now = time.time()
        tc_count = int(tool_calls_count) if tool_calls_count is not None else len(tool_chain or [])
        tok_norm = normalize_episode_tokens(
            provider=provider,
            input_tokens=input_tokens,
            cached_input_tokens=cached_input_tokens,
            output_tokens=output_tokens,
            uncached_input_tokens=uncached_input_tokens,
        )
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO learning_episodes(
                        id, provider, model_id, mode, goal_signature, domain_tags_json,
                        tool_chain_json, superseded_failures_json, applied_lesson_ids_json,
                        applied_skill_slugs_json, outcome_class, verified, user_corrected,
                        had_untrusted_input, duration_ms, tool_calls_count, screenshots_count,
                        os_fingerprint, created_at,
                        input_tokens, cached_input_tokens, uncached_input_tokens, output_tokens,
                        model_calls_count, ocr_calls_count, failed_calls_count, denied_calls_count,
                        user_interventions_count, provider_switched, fallback_from, continuation_rounds,
                        injected_context_chars, corrected_episode_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        eid,
                        str(provider or "unknown")[:40],
                        str(model_id or "")[:80],
                        str(mode or "advice")[:24],
                        safe_goal,
                        json.dumps(list(domain_tags or [])[:12], ensure_ascii=False),
                        json.dumps(list(tool_chain or [])[:120], ensure_ascii=False),
                        json.dumps(list(superseded_failures or [])[:25], ensure_ascii=False),
                        json.dumps(list(applied_lesson_ids or [])[:15], ensure_ascii=False),
                        json.dumps(list(applied_skill_slugs or [])[:10], ensure_ascii=False),
                        str(outcome_class or "partial")[:32],
                        1 if verified else 0,
                        1 if user_corrected else 0,
                        1 if had_untrusted_input else 0,
                        max(0, int(duration_ms or 0)),
                        max(0, tc_count),
                        max(0, int(screenshots_count or 0)),
                        self.os_fingerprint,
                        now,
                        tok_norm["input_tokens"],
                        tok_norm["cached_input_tokens"],
                        tok_norm["uncached_input_tokens"],
                        tok_norm["output_tokens"],
                        max(0, int(model_calls_count or 0)),
                        max(0, int(ocr_calls_count or 0)),
                        max(0, int(failed_calls_count or 0)),
                        max(0, int(denied_calls_count or 0)),
                        max(0, int(user_interventions_count or 0)),
                        1 if provider_switched else 0,
                        str(fallback_from or "")[:40],
                        max(0, int(continuation_rounds or 0)),
                        max(0, int(injected_context_chars or 0)),
                        str(corrected_episode_id or "")[:64],
                    ),
                )
        return {"ok": True, "id": eid}

    def list_episode_feedback_methods(self, episode_id: str) -> list[dict[str, Any]]:
        """Return related learned methods already recorded on this episode."""
        with self._lock:
            return self._episode_feedback_methods(episode_id)

    def _episode_feedback_methods(self, episode_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            WITH episode AS (
                SELECT * FROM learning_episodes WHERE id = ?
            ),
            methods AS (
                SELECT 'lesson' AS kind, lesson.id, lesson.title_tr AS title
                FROM episode
                JOIN json_each(episode.applied_lesson_ids_json) AS applied ON TRUE
                JOIN learned_lessons AS lesson ON lesson.id = applied.value
                WHERE lesson.kind IN (
                    'working_method', 'alternative_strategy', 'tool_error', 'verification_strategy'
                )
                UNION
                SELECT 'skill', skill.slug, skill.title_tr
                FROM episode
                JOIN json_each(episode.applied_skill_slugs_json) AS applied ON TRUE
                JOIN learned_skills AS skill ON skill.slug = applied.value
                WHERE EXISTS (
                    SELECT 1 FROM json_each(episode.tool_chain_json) AS tool
                    JOIN json_each(skill.allowed_capabilities_json) AS capability
                      ON capability.value = CASE WHEN tool.type = 'object'
                          THEN COALESCE(json_extract(tool.value, '$.cap'), json_extract(tool.value, '$.capability'))
                      END
                )
            )
            SELECT kind, id, title, EXISTS (
                SELECT 1 FROM learning_episode_feedback AS feedback
                WHERE feedback.episode_id = ? AND feedback.choice = 'wrong_method'
                  AND feedback.method_kind = methods.kind AND feedback.method_id = methods.id
            ) AS reported
            FROM methods
            ORDER BY title, kind, id
            """,
            (episode_id, episode_id),
        ).fetchall()
        return [
            {"kind": row["kind"], "id": row["id"], "title": row["title"], "reported": bool(row["reported"])}
            for row in rows
        ]

    def record_episode_feedback(
        self, episode_id: str, choice: str, *, method_kind: str = "", method_id: str = ""
    ) -> dict[str, Any]:
        """Store an explicit user choice without treating it as execution evidence."""
        episode_id = str(episode_id or "").strip()
        if choice not in ("satisfied", "wrong", "retry", "wrong_method"):
            return {"ok": False, "summary_tr": "Geri bildirim seçeneği geçersiz."}
        if choice != "wrong_method" and (method_kind or method_id):
            return {"ok": False, "summary_tr": "Bu geri bildirim bir yöntem seçimi gerektirmiyor."}
        now = time.time()
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            if not self._conn.execute("SELECT 1 FROM learning_episodes WHERE id = ?", (episode_id,)).fetchone():
                return {"ok": False, "summary_tr": "Bu görevin öğrenme kaydı bulunamadı."}
            if choice == "wrong_method" and not any(
                method["kind"] == method_kind and method["id"] == method_id
                for method in self._episode_feedback_methods(episode_id)
            ):
                return {"ok": False, "summary_tr": "Seçilen yöntem bu görevin öğrenme kaydında bulunamadı."}
            row = self._conn.execute(
                "INSERT OR IGNORE INTO learning_episode_feedback VALUES (?, ?, ?, ?, ?)",
                (episode_id, choice, method_kind, method_id, now),
            )
            if row.rowcount == 0:
                return {"ok": True, "recorded": False, "summary_tr": "Bu geri bildirim zaten kaydedildi."}

            corrected = False
            if choice == "wrong":
                change = self._conn.execute(
                    "UPDATE learning_episodes SET user_corrected=1, verified=0, outcome_class='partial' "
                    "WHERE id=? AND verified=1 AND user_corrected=0 "
                    "AND outcome_class IN ('first_attempt_success','recovered_success')",
                    (episode_id,),
                )
                corrected = bool(change.rowcount)
            elif choice == "wrong_method":
                self._flag_feedback_method(method_kind, method_id, now)
        return {
            "ok": True, "recorded": True, "corrected": corrected,
            "summary_tr": "Geri bildirim kaydedildi.",
        }

    def _flag_feedback_method(self, method_kind: str, method_id: str, now: float) -> None:
        if method_kind == "lesson":
            lesson = self._conn.execute("SELECT * FROM learned_lessons WHERE id=?", (method_id,)).fetchone()
            if lesson and not is_lesson_explicitly_protected(dict(lesson)):
                self._conn.execute(
                    "UPDATE learned_lessons SET validity_status='needs_review', updated_at=? "
                    "WHERE id=? AND status IN ('active','candidate') AND validity_status='valid'",
                    (now, method_id),
                )
        elif method_kind == "skill":
            self._conn.execute(
                "UPDATE learned_skills SET needs_revalidation=1, validity_status='needs_revalidation', "
                "revalidation_reason_tr='Kullanıcı bu göreve bağlı yöntemi inceleme için işaretledi.', updated_at=? "
                "WHERE slug=? AND status IN ('active','candidate') AND needs_revalidation=0 AND validity_status='valid'",
                (now, method_id),
            )

    def update_episode_metadata(
        self,
        episode_id: str,
        *,
        injected_context_chars: int | None = None,
        corrected_episode_id: str | None = None,
    ) -> bool:
        """Update additive telemetry metadata on an already recorded episode."""
        eid = str(episode_id or "").strip()
        if not eid:
            return False
        updates: list[str] = []
        params: list[Any] = []
        if injected_context_chars is not None:
            updates.append("injected_context_chars = ?")
            params.append(max(0, int(injected_context_chars)))
        if corrected_episode_id is not None:
            updates.append("corrected_episode_id = ?")
            params.append(str(corrected_episode_id)[:64])
        if not updates:
            return False
        params.append(eid)
        with self._lock, self._conn:
            cur = self._conn.execute(
                f"UPDATE learning_episodes SET {', '.join(updates)} WHERE id = ?",
                params,
            )
            return cur.rowcount > 0

    def latest_episode(self, *, max_age_s: float = 1800.0, now_ts: float | None = None) -> dict[str, Any] | None:
        """Most recent episode, if it ended within `max_age_s` (the turn a follow-up can refer to)."""
        now = float(now_ts if now_ts is not None else time.time())
        with self._lock:
            r = self._conn.execute(
                "SELECT id, created_at, verified, user_corrected, applied_skill_slugs_json, applied_lesson_ids_json "
                "FROM learning_episodes ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
        if r is None or now - float(r["created_at"] or 0) > max_age_s:
            return None
        return {
            "id": r["id"],
            "verified": bool(r["verified"]),
            "user_corrected": bool(r["user_corrected"]),
            "applied_skill_slugs": json.loads(r["applied_skill_slugs_json"] or "[]"),
            "applied_lesson_ids": json.loads(r["applied_lesson_ids_json"] or "[]"),
        }

    def mark_episode_corrected(self, episode_id: str) -> dict[str, Any]:
        """The user said this episode's result was wrong: un-verify it, penalize lessons drawn from it AND
        lessons applied during it (`applied_lesson_ids`), and auto-disable consistently failing lessons."""
        now = time.time()
        applied_penalized = 0
        disabled_ids: list[str] = []
        with self._lock:
            with self._conn:
                row = self._conn.execute(
                    "SELECT applied_skill_slugs_json, applied_lesson_ids_json, outcome_class "
                    "FROM learning_episodes WHERE id=? AND user_corrected=0",
                    (str(episode_id),),
                ).fetchone()
                if row is None:
                    return {"ok": False, "reason": "not_found_or_already_corrected"}
                self._conn.execute(
                    "UPDATE learning_episodes SET user_corrected=1, verified=0, outcome_class=CASE WHEN outcome_class IN "
                    "('first_attempt_success','recovered_success') THEN 'partial' ELSE outcome_class END WHERE id=?",
                    (str(episode_id),),
                )
                needle = json.dumps(str(episode_id))
                cur = self._conn.execute(
                    "UPDATE learned_lessons SET beta=beta+1.0, updated_at=? "
                    "WHERE instr(evidence_episode_ids, ?) > 0 AND trust_tier <> 'user_confirmed'",
                    (now, needle),
                )
                try:
                    applied_lids = json.loads(row["applied_lesson_ids_json"] or "[]")
                except ValueError:
                    applied_lids = []
                for raw_lid in list(dict.fromkeys(str(x) for x in (applied_lids or []) if str(x).strip()))[:15]:
                    lrow = self._conn.execute(
                        "SELECT id, kind, alpha, beta, use_count, success_count, failure_count, status, pinned, protected, trust_tier, source_origin, scope_key "
                        "FROM learned_lessons WHERE id=? AND status IN ('active', 'candidate')",
                        (raw_lid,),
                    ).fetchone()
                    if lrow is None or str(lrow["trust_tier"] or "") == "user_confirmed":
                        continue
                    a = float(lrow["alpha"] or 2.0)
                    b = float(lrow["beta"] or 1.0) + 1.5
                    succ_c = int(lrow["success_count"] or 0)
                    fail_c = int(lrow["failure_count"] or 0) + 1
                    attempts = succ_c + fail_c
                    utility = round((succ_c - fail_c) / max(1, attempts), 4)
                    expl_prot = is_lesson_explicitly_protected(dict(lrow))
                    low_rate = attempts >= LOW_SUCCESS_DISABLE_MIN_ATTEMPTS and (succ_c / attempts) < LOW_SUCCESS_DISABLE_MAX_RATE
                    severe_beta = b >= 4.0 and (a / max(1.0, a + b)) < 0.35
                    new_st = lrow["status"]
                    val_st = "needs_review"
                    disable_reason = ""
                    if not expl_prot and (low_rate or severe_beta):
                        new_st = "disabled"
                        val_st = "low_success_disabled" if low_rate else "disproven"
                        pct = int(round((succ_c / attempts) * 100)) if attempts > 0 else 0
                        disable_reason = (
                            f"Kullanıcı düzeltmesi sonrası düşük başarı oranı nedeniyle otomatik devre dışı bırakıldı "
                            f"({succ_c}/{attempts} başarı, %{pct})."
                        )
                        disabled_ids.append(lrow["id"])
                    self._conn.execute(
                        "UPDATE learned_lessons SET beta=?, failure_count=?, measured_utility=?, "
                        "validity_status=?, status=?, disable_reason_tr=CASE WHEN ? <> '' THEN ? ELSE disable_reason_tr END, "
                        "updated_at=? WHERE id=?",
                        (b, fail_c, utility, val_st, new_st, disable_reason, disable_reason, now, lrow["id"]),
                    )
                    if new_st not in ("active", "candidate"):
                        self._delete_fts_row(lrow["id"])
                    applied_penalized += 1
        return {
            "ok": True,
            "lessons_penalized": cur.rowcount + applied_penalized,
            "evidence_lessons_penalized": cur.rowcount,
            "applied_lessons_penalized": applied_penalized,
            "disabled_lesson_ids": disabled_ids,
            "was_success": row["outcome_class"] in ("first_attempt_success", "recovered_success"),
            "applied_skill_slugs": json.loads(row["applied_skill_slugs_json"] or "[]"),
            "applied_lesson_ids": json.loads(row["applied_lesson_ids_json"] or "[]"),
        }

    def list_episode_outcomes_since(self, since_ts: float) -> list[dict[str, Any]]:
        """Light outcome rows for trend windows (not capped like list_episodes)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT created_at, outcome_class, user_corrected FROM learning_episodes WHERE created_at >= ?",
                (float(since_ts),),
            ).fetchall()
        return [
            {
                "created_at": float(r["created_at"] or 0.0),
                "outcome_class": str(r["outcome_class"] or ""),
                "user_corrected": bool(int(r["user_corrected"] or 0)),
            }
            for r in rows
        ]

    def list_episodes(self, *, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM learning_episodes ORDER BY created_at DESC LIMIT ?",
                (max(1, min(200, int(limit))),),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append({
                "id": r["id"],
                "provider": r["provider"],
                "model_id": r["model_id"],
                "mode": r["mode"],
                "goal_signature": r["goal_signature"],
                "domain_tags": json.loads(r["domain_tags_json"] or "[]"),
                "tool_chain": json.loads(r["tool_chain_json"] or "[]"),
                "superseded_failures": json.loads(r["superseded_failures_json"] or "[]"),
                "applied_lesson_ids": json.loads(r["applied_lesson_ids_json"] or "[]"),
                "applied_skill_slugs": json.loads(r["applied_skill_slugs_json"] or "[]"),
                "outcome_class": r["outcome_class"],
                "verified": bool(r["verified"]),
                "user_corrected": bool(r["user_corrected"]),
                "had_untrusted_input": bool(r["had_untrusted_input"]),
                "duration_ms": int(r["duration_ms"] or 0),
                "tool_calls_count": int(r["tool_calls_count"] or 0),
                "screenshots_count": int(r["screenshots_count"] or 0),
                "input_tokens": int(r["input_tokens"] or 0) if "input_tokens" in r.keys() else 0,
                "cached_input_tokens": int(r["cached_input_tokens"] or 0) if "cached_input_tokens" in r.keys() else 0,
                "uncached_input_tokens": int(r["uncached_input_tokens"] or 0) if "uncached_input_tokens" in r.keys() else 0,
                "output_tokens": int(r["output_tokens"] or 0) if "output_tokens" in r.keys() else 0,
                "model_calls_count": int(r["model_calls_count"] or 0) if "model_calls_count" in r.keys() else 0,
                "ocr_calls_count": int(r["ocr_calls_count"] or 0) if "ocr_calls_count" in r.keys() else 0,
                "failed_calls_count": int(r["failed_calls_count"] or 0) if "failed_calls_count" in r.keys() else 0,
                "denied_calls_count": int(r["denied_calls_count"] or 0) if "denied_calls_count" in r.keys() else 0,
                "user_interventions_count": int(r["user_interventions_count"] or 0) if "user_interventions_count" in r.keys() else 0,
                "provider_switched": bool(r["provider_switched"]) if "provider_switched" in r.keys() else False,
                "fallback_from": str(r["fallback_from"] or "") if "fallback_from" in r.keys() else "",
                "continuation_rounds": int(r["continuation_rounds"] or 0) if "continuation_rounds" in r.keys() else 0,
                "injected_context_chars": int(r["injected_context_chars"] or 0) if "injected_context_chars" in r.keys() else 0,
                "corrected_episode_id": str(r["corrected_episode_id"] or "") if "corrected_episode_id" in r.keys() else "",
                "os_fingerprint": r["os_fingerprint"],
                "created_at": float(r["created_at"]),
            })
        return out

    def delete_episode(self, episode_id: str) -> bool:
        with self._lock:
            with self._conn:
                cur = self._conn.execute("DELETE FROM learning_episodes WHERE id = ?", (str(episode_id or ""),))
                return cur.rowcount > 0

    # ---- Lessons (with Tombstone, Contradiction Resolution, Quarantine, Dual FTS5) ----

    def set_aside_episodes(self, episode_ids: list[str], *, reason: str) -> dict[str, int]:
        """Take episodes that are not the owner's own use (test runs) out of learning and statistics without deleting them.

        Rows are kept whole in a side table and can be put back. A lesson that rests only on such episodes is archived;
        one with other evidence stays as it is."""
        ids = {str(i) for i in episode_ids if str(i).strip()}
        moved = archived = 0
        with self._lock, self._conn:
            self._conn.execute("CREATE TABLE IF NOT EXISTS learning_episodes_set_aside("
                               "id TEXT PRIMARY KEY, reason TEXT NOT NULL, moved_at REAL NOT NULL, row_json TEXT NOT NULL)")
            for eid in sorted(ids):
                row = self._conn.execute("SELECT * FROM learning_episodes WHERE id=?", (eid,)).fetchone()
                if row is None:
                    continue
                self._conn.execute("INSERT OR REPLACE INTO learning_episodes_set_aside VALUES (?,?,?,?)",
                                   (eid, str(reason)[:120], time.time(), json.dumps(dict(row), ensure_ascii=False)))
                self._conn.execute("DELETE FROM learning_episodes WHERE id=?", (eid,))
                moved += 1
            aside = {r[0] for r in self._conn.execute("SELECT id FROM learning_episodes_set_aside")}
            for row in self._conn.execute("SELECT * FROM learned_lessons WHERE status IN ('active','candidate')").fetchall():
                evidence = set(json.loads(row["evidence_episode_ids"] or "[]"))
                if evidence and evidence <= aside and evidence & ids and not is_lesson_explicitly_protected(dict(row)):
                    self._conn.execute("UPDATE learned_lessons SET status='archived', archived_reason='deneme_kaydi', updated_at=? "
                                       "WHERE id=?", (time.time(), row["id"]))
                    self._delete_fts_row(row["id"])
                    archived += 1
        return {"episodes": moved, "lessons_archived": archived}

    def put_back_episodes(self) -> int:
        """Undo set_aside_episodes, the lessons archived with it included."""
        with self._lock, self._conn:
            if not self._conn.execute("SELECT 1 FROM sqlite_master WHERE name='learning_episodes_set_aside'").fetchone():
                return 0
            columns = {r[1] for r in self._conn.execute("PRAGMA table_info(learning_episodes)")}
            rows = self._conn.execute("SELECT id, row_json FROM learning_episodes_set_aside").fetchall()
            for row in rows:
                data = {k: v for k, v in json.loads(row["row_json"]).items() if k in columns}
                self._conn.execute(f"INSERT OR IGNORE INTO learning_episodes({','.join(data)}) VALUES ({','.join('?' * len(data))})",
                                   tuple(data.values()))
            self._conn.execute("DELETE FROM learning_episodes_set_aside")
            for les in self._conn.execute("SELECT * FROM learned_lessons WHERE archived_reason='deneme_kaydi'").fetchall():
                self._conn.execute("UPDATE learned_lessons SET status='active', archived_reason='' WHERE id=?", (les["id"],))
                self._sync_fts_row(les["id"], les["title_tr"], les["lesson_tr"], les["alternative_tr"], les["search_text"])
        return len(rows)

    def _sync_fts_row(self, lid: str, title_tr: str, lesson_tr: str, alternative_tr: str, search_text: str) -> None:
        self._conn.execute("DELETE FROM learned_lessons_fts_word WHERE id = ?", (lid,))
        self._conn.execute("DELETE FROM learned_lessons_fts_tri WHERE id = ?", (lid,))
        self._conn.execute(
            "INSERT INTO learned_lessons_fts_word(id, title_tr, lesson_tr, alternative_tr, search_text) VALUES (?, ?, ?, ?, ?)",
            (lid, title_tr, lesson_tr, alternative_tr, search_text),
        )
        self._conn.execute(
            "INSERT INTO learned_lessons_fts_tri(id, search_text) VALUES (?, ?)",
            (lid, search_text),
        )

    def _delete_fts_row(self, lid: str) -> None:
        self._conn.execute("DELETE FROM learned_lessons_fts_word WHERE id = ?", (lid,))
        self._conn.execute("DELETE FROM learned_lessons_fts_tri WHERE id = ?", (lid,))

    def upsert_lesson(
        self,
        *,
        kind: str,
        scope_key: str,
        title_tr: str,
        lesson_tr: str,
        alternative_tr: str = "",
        source_origin: str = "distiller",
        provider_origin: str = "shared",
        trust_tier: str = "verified_auto",
        status: str = "active",
        alpha_delta: float = 1.0,
        beta_delta: float = 0.0,
        pinned: bool = False,
        protected: bool = False,
        half_life_days: float = 45.0,
        episode_id: str = "",
        supersede_contradicting: bool = False,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        settings = self.get_settings()
        if not settings["enabled"]:
            return {"ok": False, "reason": "Öğrenme kapalı."}
        if kind not in ALLOWED_LESSON_KINDS:
            return {"ok": False, "reason": f"Geçersiz ders türü: {kind}"}
        clean_scope = re.sub(r"[^A-Za-z0-9_.:/\->]", "", str(scope_key or "").strip())[:96]
        if not clean_scope:
            return {"ok": False, "reason": "Geçersiz kapsam anahtarı."}

        v_title = self.guard.inspect_text(title_tr, max_len=160)
        v_body = self.guard.inspect_text(lesson_tr, max_len=480)
        v_alt = self.guard.inspect_text(alternative_tr, max_len=280) if alternative_tr else None
        now = float(now_ts if now_ts is not None else time.time())

        # Quarantine malicious / injection / privilege-escalation payloads instead of allowing them into active knowledge
        rejected_reason = ""
        if not v_title.allowed:
            rejected_reason = v_title.reason
        elif not v_body.allowed:
            rejected_reason = v_body.reason
        elif v_alt is not None and not v_alt.allowed:
            rejected_reason = v_alt.reason
        else:
            sec_ok, sec_reason = check_lesson_security_policy(title_tr, lesson_tr, alternative_tr)
            if not sec_ok:
                rejected_reason = sec_reason

        if rejected_reason:
            # Never persist raw secrets or credentials even in quarantine!
            is_secret_or_pii = any(
                f in ("secret_detected", "credential_path", "personal_email")
                for f in (*(v_title.flags), *(v_body.flags), *(v_alt.flags if v_alt else ()))
            )
            if is_secret_or_pii:
                return {"ok": False, "quarantined": False, "blocked_secret": True, "reason": rejected_reason}
            qid = f"les-q-{uuid.uuid4().hex[:10]}"
            safe_q_title = "Engellenen şüpheli öğrenme girişimi"
            safe_q_body = f"Kapsam: {clean_scope} · Güvenlik süzgeci tarafından karantinaya alındı."
            with self._lock:
                with self._conn:
                    self._conn.execute(
                        """
                        INSERT INTO learned_lessons(
                            id, kind, scope_key, title_tr, lesson_tr, alternative_tr, search_text,
                            content_hash, status, trust_tier, source_origin, provider_origin,
                            pinned, alpha, beta, use_count, half_life_days, last_verified_at,
                            valid_from, valid_until, superseded_by, os_fingerprint,
                            quarantine_reason, evidence_episode_ids, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, '', '', '', 'quarantined', 'untrusted', ?, ?, 0, 1.0, 3.0, 0, 7.0, ?, ?, NULL, '', ?, ?, ?, ?, ?)
                        """,
                        (
                            qid, kind, clean_scope, safe_q_title, safe_q_body,
                            source_origin[:40], provider_origin[:40], now, now,
                            self.os_fingerprint, rejected_reason[:240],
                            json.dumps([episode_id] if episode_id else []), now, now,
                        ),
                    )
            return {"ok": False, "quarantined": True, "id": qid, "reason": rejected_reason}

        clean_title = v_title.sanitized_text
        clean_body = v_body.sanitized_text
        clean_alt = v_alt.sanitized_text if v_alt else ""
        if not clean_title or not clean_body:
            return {"ok": False, "reason": "Boş ders metni kaydedilmez."}

        chash = _content_fingerprint(kind, clean_scope, f"{clean_title} {clean_body}")
        search_text = build_fts_search_text(clean_scope, clean_title, clean_body, clean_alt)
        eff_status = status if status in ALLOWED_LESSON_STATUSES else "active"

        with self._lock:
            # Anti-resurrection check: if user deleted this exact lesson, NEVER resurrect automatically!
            if source_origin != "user_direct":
                tomb = self._conn.execute(
                    "SELECT content_hash FROM deleted_tombstones WHERE content_hash = ?",
                    (chash,),
                ).fetchone()
                if tomb is not None:
                    return {"ok": False, "tombstone_blocked": True, "reason": "Kullanıcı tarafından silinen ders diriltilmedi."}

            existing = self._conn.execute(
                """
                SELECT * FROM learned_lessons
                WHERE kind = ? AND scope_key = ? AND superseded_by = '' AND status <> 'quarantined'
                ORDER BY updated_at DESC LIMIT 1
                """,
                (kind, clean_scope),
            ).fetchone()

            if existing is not None:
                same_meaning = (
                    existing["content_hash"] == chash
                    or normalize_turkish_text(existing["lesson_tr"]) == normalize_turkish_text(clean_body)
                )
                if same_meaning and not supersede_contradicting:
                    ev_ids = json.loads(existing["evidence_episode_ids"] or "[]")
                    if episode_id and episode_id not in ev_ids:
                        ev_ids = (ev_ids + [episode_id])[-20:]
                    new_alpha = float(existing["alpha"]) + max(0.0, float(alpha_delta))
                    new_beta = float(existing["beta"]) + max(0.0, float(beta_delta))
                    new_use = int(existing["use_count"]) + (1 if alpha_delta > 0 else 0)
                    new_status = existing["status"]
                    if new_status == "candidate" and eff_status == "active" and new_alpha >= 3.0:
                        new_status = "active"
                    new_tier = "user_confirmed" if trust_tier == "user_confirmed" else existing["trust_tier"]
                    new_pinned = 1 if (pinned or int(existing["pinned"])) else 0
                    ex_prot = int(existing["protected"]) if "protected" in existing.keys() else 0
                    new_protected = 1 if (protected or ex_prot) else 0
                    with self._conn:
                        self._conn.execute(
                            """
                            UPDATE learned_lessons
                            SET title_tr=?, lesson_tr=?, alternative_tr=?, search_text=?,
                                status=?, trust_tier=?, pinned=?, protected=?, alpha=?, beta=?, use_count=?,
                                last_verified_at=?, os_fingerprint=?, evidence_episode_ids=?, updated_at=?
                            WHERE id=?
                            """,
                            (
                                clean_title, clean_body, clean_alt or existing["alternative_tr"], search_text,
                                new_status, new_tier, new_pinned, new_protected, new_alpha, new_beta, new_use,
                                now, self.os_fingerprint, json.dumps(ev_ids), now, existing["id"],
                            ),
                        )
                        self._sync_fts_row(existing["id"], clean_title, clean_body, clean_alt or existing["alternative_tr"], search_text)
                    return {"ok": True, "id": existing["id"], "action": "reinforced", "status": new_status}

                # Contradiction / replacement: bi-temporally supersede the old lesson!
                new_id = f"les-{uuid.uuid4().hex[:10]}"
                with self._conn:
                    self._conn.execute(
                        "UPDATE learned_lessons SET status='deprecated', valid_until=?, superseded_by=?, updated_at=? WHERE id=?",
                        (now, new_id, now, existing["id"]),
                    )
                    self._delete_fts_row(existing["id"])
                    self._conn.execute(
                        """
                        INSERT INTO learned_lessons(
                            id, kind, scope_key, title_tr, lesson_tr, alternative_tr, search_text,
                            content_hash, status, trust_tier, source_origin, provider_origin,
                            pinned, protected, alpha, beta, use_count, half_life_days, last_verified_at,
                            valid_from, valid_until, superseded_by, os_fingerprint,
                            quarantine_reason, evidence_episode_ids, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, NULL, '', ?, '', ?, ?, ?)
                        """,
                        (
                            new_id, kind, clean_scope, clean_title, clean_body, clean_alt, search_text,
                            chash, eff_status, trust_tier, source_origin[:40], provider_origin[:40],
                            1 if pinned else 0, 1 if protected else 0,
                            max(1.0, 1.0 + float(alpha_delta)), max(1.0, 1.0 + float(beta_delta)),
                            float(half_life_days), now, now, self.os_fingerprint,
                            json.dumps([episode_id] if episode_id else []), now, now,
                        ),
                    )
                    self._sync_fts_row(new_id, clean_title, clean_body, clean_alt, search_text)
                return {"ok": True, "id": new_id, "action": "superseded", "superseded_id": existing["id"], "status": eff_status}

            # Fresh insert
            new_id = f"les-{uuid.uuid4().hex[:10]}"
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO learned_lessons(
                        id, kind, scope_key, title_tr, lesson_tr, alternative_tr, search_text,
                        content_hash, status, trust_tier, source_origin, provider_origin,
                        pinned, protected, alpha, beta, use_count, half_life_days, last_verified_at,
                        valid_from, valid_until, superseded_by, os_fingerprint,
                        quarantine_reason, evidence_episode_ids, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, NULL, '', ?, '', ?, ?, ?)
                    """,
                    (
                        new_id, kind, clean_scope, clean_title, clean_body, clean_alt, search_text,
                        chash, eff_status, trust_tier, source_origin[:40], provider_origin[:40],
                        1 if pinned else 0, 1 if protected else 0,
                        max(1.0, 1.0 + float(alpha_delta)), max(1.0, 1.0 + float(beta_delta)),
                        float(half_life_days), now, now, self.os_fingerprint,
                        json.dumps([episode_id] if episode_id else []), now, now,
                    ),
                )
                self._sync_fts_row(new_id, clean_title, clean_body, clean_alt, search_text)
            return {"ok": True, "id": new_id, "action": "created", "status": eff_status}

    def reinforce_lesson_ids(self, lesson_ids: list[str], *, succeeded: bool, partial: bool = False) -> int:
        if not lesson_ids:
            return 0
        now = time.time()
        updated = 0
        with self._lock:
            with self._conn:
                for lid in lesson_ids[:10]:
                    row = self._conn.execute(
                        "SELECT id, alpha, beta, use_count, success_count, failure_count, status, pinned, protected, trust_tier, source_origin, scope_key "
                        "FROM learned_lessons WHERE id=? AND status='active'",
                        (str(lid),),
                    ).fetchone()
                    if row is None:
                        continue
                    a = float(row["alpha"]) + (1.0 if succeeded else 0.0)
                    if succeeded:
                        b = float(row["beta"])
                    elif partial:
                        b = float(row["beta"]) + 0.5
                    else:
                        b = float(row["beta"]) + 1.5
                    use_c = int(row["use_count"]) + 1
                    succ_c = int(row["success_count"] or 0) + (1 if succeeded else 0)
                    fail_c = int(row["failure_count"] or 0) + (0 if (succeeded or partial) else 1)
                    if partial:
                        utility = round((succ_c - fail_c - 0.25) / max(1.0, succ_c + fail_c + 0.5), 4)
                    else:
                        utility = round((succ_c - fail_c) / max(1, succ_c + fail_c), 4)
                    expl_prot = is_lesson_explicitly_protected(dict(row))
                    attempts = succ_c + fail_c
                    low_real_rate = (
                        not expl_prot
                        and attempts >= LOW_SUCCESS_DISABLE_MIN_ATTEMPTS
                        and (succ_c / attempts) < LOW_SUCCESS_DISABLE_MAX_RATE
                    )
                    disproven = (
                        not expl_prot
                        and not succeeded
                        and not partial
                        and b >= 4.0
                        and (a / (a + b)) < 0.35
                    )
                    disable_reason = ""
                    if low_real_rate:
                        new_st = "disabled"
                        val_st = "low_success_disabled"
                        pct = int(round((succ_c / attempts) * 100))
                        disable_reason = (
                            f"Gerçek kullanımda düşük başarı oranı nedeniyle otomatik devre dışı bırakıldı "
                            f"({succ_c}/{attempts} başarı, %{pct})."
                        )
                    elif disproven:
                        new_st = "disabled"
                        val_st = "disproven"
                        disable_reason = (
                            "Tekrarlayan başarısız kullanımlar nedeniyle otomatik devre dışı bırakıldı."
                        )
                    else:
                        new_st = row["status"]
                        val_st = "valid"
                    self._conn.execute(
                        "UPDATE learned_lessons SET alpha=?, beta=?, use_count=?, success_count=?, failure_count=?, "
                        "measured_utility=?, last_used_at=?, validity_status=?, status=?, "
                        "disable_reason_tr=CASE WHEN ? <> '' THEN ? ELSE disable_reason_tr END, "
                        "last_verified_at=?, updated_at=? WHERE id=?",
                        (
                            a, b, use_c, succ_c, fail_c, utility, now, val_st, new_st,
                            disable_reason, disable_reason, now, now, row["id"],
                        ),
                    )
                    if new_st != "active":
                        self._delete_fts_row(row["id"])
                    updated += 1
        return updated

    def auto_disable_low_success_lessons(
        self,
        *,
        min_attempts: int = LOW_SUCCESS_DISABLE_MIN_ATTEMPTS,
        max_success_rate: float = LOW_SUCCESS_DISABLE_MAX_RATE,
        now_ts: float | None = None,
    ) -> list[dict[str, Any]]:
        """Automatically disable non-protected active/candidate lessons with <40% real success over >=5 attempts."""
        now = float(now_ts if now_ts is not None else time.time())
        usage_map = self.get_lessons_usage_summary()
        disabled: list[dict[str, Any]] = []
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, kind, status, pinned, protected, trust_tier, source_origin, scope_key, success_count, failure_count
                FROM learned_lessons
                WHERE superseded_by = '' AND status IN ('active', 'candidate')
                """
            ).fetchall()
            with self._conn:
                for r in rows:
                    if is_lesson_explicitly_protected(dict(r)):
                        continue
                    lid = str(r["id"])
                    u = usage_map.get(lid, {})
                    succ = max(int(r["success_count"] or 0), int(u.get("episode_success_count") or 0))
                    fail = max(int(r["failure_count"] or 0), int(u.get("episode_failure_count") or 0))
                    attempts = succ + fail
                    if attempts < max(1, int(min_attempts)):
                        continue
                    rate = succ / attempts
                    if rate >= float(max_success_rate):
                        continue
                    pct = int(round(rate * 100))
                    reason_tr = (
                        f"Gerçek kullanımda düşük başarı oranı nedeniyle otomatik devre dışı bırakıldı "
                        f"({succ}/{attempts} başarı, %{pct})."
                    )
                    self._conn.execute(
                        "UPDATE learned_lessons SET status='disabled', validity_status='low_success_disabled', "
                        "disable_reason_tr=?, archived_reason='dusuk_basari_otomatik_devre_disi', "
                        "success_count=?, failure_count=?, updated_at=? WHERE id=?",
                        (reason_tr, succ, fail, now, lid),
                    )
                    self._delete_fts_row(lid)
                    disabled.append({
                        "id": lid,
                        "attempts": attempts,
                        "success_count": succ,
                        "failure_count": fail,
                        "success_rate_pct": round(rate * 100.0, 1),
                        "disable_reason_tr": reason_tr,
                    })
        return disabled

    def set_lesson_state(
        self,
        lesson_id: str,
        *,
        status: str | None = None,
        pinned: bool | None = None,
        protected: bool | None = None,
    ) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT * FROM learned_lessons WHERE id = ?", (str(lesson_id),)).fetchone()
            if row is None:
                return False
            row_dict = dict(row)
            tier = classify_lesson_protection(row_dict)
            # Mandatory core lessons can NEVER be archived, disabled, or deprecated
            if status is not None:
                if status not in ALLOWED_LESSON_STATUSES:
                    return False
                if tier == "mandatory_core" and status != "active":
                    return False
                # Quarantined lessons can NEVER be flipped directly to active
                if row["status"] == "quarantined" and status == "active":
                    return False
            new_st = status if status is not None else row["status"]
            new_pin = (1 if pinned else 0) if pinned is not None else int(row["pinned"])
            cur_prot = int(row["protected"]) if "protected" in row.keys() else 0
            new_prot = (1 if protected else 0) if protected is not None else cur_prot
            with self._conn:
                self._conn.execute(
                    "UPDATE learned_lessons SET status=?, pinned=?, protected=?, updated_at=? WHERE id=?",
                    (new_st, new_pin, new_prot, time.time(), row["id"]),
                )
                if new_st in ("active", "candidate"):
                    self._sync_fts_row(row["id"], row["title_tr"], row["lesson_tr"], row["alternative_tr"], row["search_text"])
                else:
                    self._delete_fts_row(row["id"])
            return True

    def set_lesson_protected(self, lesson_id: str, protected: bool) -> bool:
        """Mark or unmark a lesson as explicitly protected (`protected=1`)."""
        return self.set_lesson_state(lesson_id, protected=bool(protected))

    def set_lesson_enabled(self, lesson_id: str, enabled: bool) -> bool:
        """Enable or disable a lesson (quarantined lessons can never be activated)."""
        return self.set_lesson_state(lesson_id, status="active" if enabled else "disabled")

    def update_lesson_text(
        self,
        lesson_id: str,
        *,
        title_tr: str | None = None,
        lesson_tr: str | None = None,
        alternative_tr: str | None = None,
    ) -> dict[str, Any]:
        """Edit an existing lesson's title/body/alternative with strict security & privilege-escalation checks."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM learned_lessons WHERE id = ?",
                (str(lesson_id or ""),),
            ).fetchone()
            if row is None:
                return {"ok": False, "reason": "Ders bulunamadı."}
            if row["status"] == "quarantined":
                return {
                    "ok": False,
                    "blocked_security": True,
                    "reason": "Güvenlik karantinasındaki ders düzenlenemez.",
                }

            next_title = str(row["title_tr"] if title_tr is None else title_tr).strip()
            next_body = str(row["lesson_tr"] if lesson_tr is None else lesson_tr).strip()
            next_alt = str(row["alternative_tr"] if alternative_tr is None else alternative_tr).strip()

            if not next_title or not next_body:
                return {"ok": False, "reason": "Ders başlığı ve açıklaması boş bırakılamaz."}

            v_title = self.guard.inspect_text(next_title, max_len=160)
            v_body = self.guard.inspect_text(next_body, max_len=480)
            v_alt = self.guard.inspect_text(next_alt, max_len=280) if next_alt else None

            if not v_title.allowed:
                return {"ok": False, "blocked_security": True, "reason": v_title.reason}
            if not v_body.allowed:
                return {"ok": False, "blocked_security": True, "reason": v_body.reason}
            if v_alt is not None and not v_alt.allowed:
                return {"ok": False, "blocked_security": True, "reason": v_alt.reason}

            sec_ok, sec_reason = check_lesson_security_policy(next_title, next_body, next_alt)
            if not sec_ok:
                return {"ok": False, "blocked_security": True, "reason": sec_reason}

            clean_title = v_title.sanitized_text
            clean_body = v_body.sanitized_text
            clean_alt = v_alt.sanitized_text if v_alt else ""
            if not clean_title or not clean_body:
                return {"ok": False, "reason": "Ders başlığı ve açıklaması boş bırakılamaz."}

            now = time.time()
            chash = _content_fingerprint(str(row["kind"]), str(row["scope_key"]), f"{clean_title} {clean_body}")
            search_text = build_fts_search_text(str(row["scope_key"]), clean_title, clean_body, clean_alt)

            with self._conn:
                self._conn.execute(
                    """
                    UPDATE learned_lessons
                    SET title_tr=?, lesson_tr=?, alternative_tr=?, search_text=?, content_hash=?, updated_at=?
                    WHERE id=?
                    """,
                    (clean_title, clean_body, clean_alt, search_text, chash, now, row["id"]),
                )
                if row["status"] in ("active", "candidate"):
                    self._sync_fts_row(row["id"], clean_title, clean_body, clean_alt, search_text)
            updated_row = self._conn.execute("SELECT * FROM learned_lessons WHERE id = ?", (row["id"],)).fetchone()
            return {
                "ok": True,
                "id": row["id"],
                "lesson": self._row_to_lesson(updated_row, now_ts=now) if updated_row is not None else None,
            }

    def backup(self, tag: str) -> Path:
        """Consistent online copy (sqlite backup API) under learning/backups, 0o600; returns its path."""
        safe = re.sub(r"[^a-z0-9-]+", "-", str(tag).lower()).strip("-") or "backup"
        bdir = self.learning_dir / "backups"
        bdir.mkdir(mode=0o700, parents=True, exist_ok=True)
        dest = bdir / f"learning-{safe}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}.sqlite3"
        fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        with self._lock:
            target = sqlite3.connect(str(dest))
            try:
                self._conn.backup(target)
            finally:
                target.close()
        return dest

    def list_backups(self, *, limit: int = 20) -> list[dict[str, Any]]:
        """List available reversible SQLite backups under learning/backups newest-first."""
        bdir = self.learning_dir / "backups"
        if not bdir.is_dir():
            return []
        rows: list[dict[str, Any]] = []
        for p in sorted(bdir.glob("*.sqlite3"), key=lambda x: x.stat().st_mtime if x.exists() else 0.0, reverse=True):
            try:
                if p.is_symlink() or not p.is_file():
                    continue
                st = p.stat()
                rows.append({
                    "name": p.name,
                    "path": str(p),
                    "size_bytes": st.st_size,
                    "created_at": st.st_mtime,
                })
            except OSError:
                continue
            if len(rows) >= max(1, int(limit)):
                break
        return rows

    def restore_backup(self, filename: str) -> dict[str, Any]:
        """Reversibly restore a learning SQLite backup (taking a safety backup of current state first)."""
        safe_name = Path(str(filename or "").strip()).name
        if not safe_name or not safe_name.endswith(".sqlite3") or "/" in safe_name or ".." in safe_name:
            return {"ok": False, "reason": "Geçersiz yedek dosya adı."}
        bdir = (self.learning_dir / "backups").resolve()
        src = (bdir / safe_name).resolve()
        try:
            src.relative_to(bdir)
        except ValueError:
            return {"ok": False, "reason": "Yedek yolu izin verilen klasör dışında."}
        if not src.is_file() or src.is_symlink():
            return {"ok": False, "reason": "Yedek dosyası bulunamadı."}
        try:
            safety = self.backup("before-restore")
        except (OSError, sqlite3.Error) as exc:
            return {"ok": False, "reason": f"Ön güvenlik yedeği alınamadı: {exc}"}
        with self._lock:
            src_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
            try:
                chk = src_conn.execute("PRAGMA integrity_check;").fetchone()
                if not chk or str(chk[0]).lower() != "ok":
                    return {"ok": False, "reason": "Yedek dosyası bütünlük denetiminden geçemedi."}
                src_conn.backup(self._conn)
                self._conn.commit()
            finally:
                src_conn.close()
        self._ensure_v2_columns()
        return {"ok": True, "restored": safe_name, "safety_backup": safety.name}

    def prune_backups(
        self,
        *,
        keep: int = BACKUP_MAX_FILES,
        max_age_days: int = BACKUP_MAX_AGE_DAYS,
        max_total_bytes: int = BACKUP_MAX_TOTAL_BYTES,
        now_ts: float | None = None,
    ) -> int:
        """Rotate backups enforcing max file count (10), max age (30d), and max total size (5 MiB)."""
        bdir = self.learning_dir / "backups"
        if not bdir.is_dir():
            return 0
        now = float(now_ts if now_ts is not None else time.time())
        max_files = max(1, int(keep))
        max_age_s = max(1, int(max_age_days)) * 86400.0
        max_bytes = max(64 * 1024, int(max_total_bytes))

        all_files: list[tuple[Path, float, int]] = []
        for p in bdir.glob("*.sqlite3"):
            try:
                if p.is_symlink() or not p.is_file():
                    continue
                st = p.stat()
                all_files.append((p, float(st.st_mtime), int(st.st_size)))
            except OSError:
                continue
        # Newest first
        all_files.sort(key=lambda item: item[1], reverse=True)

        removed = 0
        kept: list[tuple[Path, float, int]] = []
        total_bytes = 0
        for p, mtime, sz in all_files:
            too_old = (now - mtime) > max_age_s
            over_count = len(kept) >= max_files
            over_size = (total_bytes + sz) > max_bytes and len(kept) >= 1
            if too_old or over_count or over_size:
                try:
                    p.unlink(missing_ok=True)
                    removed += 1
                except OSError:
                    pass
            else:
                kept.append((p, mtime, sz))
                total_bytes += sz
        return removed

    def record_maintenance_run(
        self,
        *,
        cadence: str,
        status: str,
        summary_tr: str,
        stats: dict[str, Any] | None = None,
        backup_path: str = "",
        deferred_reason: str = "",
    ) -> str:
        rid = f"maint-{uuid.uuid4().hex[:10]}"
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO learning_maintenance_runs(
                        id, cadence, status, deferred_reason, backup_path, summary_tr, stats_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rid,
                        str(cadence or "daily")[:24],
                        str(status or "completed")[:24],
                        str(deferred_reason or "")[:200],
                        str(backup_path or "")[:300],
                        str(summary_tr or "")[:600],
                        json.dumps(stats or {}, ensure_ascii=False),
                        time.time(),
                    ),
                )
        return rid

    def list_maintenance_runs(self, *, limit: int = 10, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if status is not None:
                rows = self._conn.execute(
                    "SELECT * FROM learning_maintenance_runs WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (str(status), max(1, int(limit))),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM learning_maintenance_runs ORDER BY created_at DESC LIMIT ?",
                    (max(1, int(limit)),),
                ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["stats"] = json.loads(d.pop("stats_json", "{}") or "{}")
            except Exception:
                d["stats"] = {}
            out.append(d)
        return out

    def set_lessons_status(self, lesson_ids: list[str], status: str) -> int:
        """Bulk, reversible status change (clean-up / category reset). Quarantine rules of set_lesson_state hold."""
        n = 0
        for lid in dict.fromkeys(str(x) for x in lesson_ids if str(x).strip()):
            if self.set_lesson_state(lid, status=status):
                n += 1
        return n

    def lesson_rows(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._conn.execute("SELECT * FROM learned_lessons").fetchall()]

    def mark_episodes_corrected(self, episode_ids: list[str]) -> int:
        """A success the owner corrected next becomes 'partial' + user_corrected (reversible via backup only)."""
        ids = [str(x) for x in dict.fromkeys(episode_ids) if str(x).strip()]
        if not ids:
            return 0
        with self._lock:
            with self._conn:
                cur = self._conn.executemany(
                    "UPDATE learning_episodes SET outcome_class='partial', user_corrected=1, verified=0 "
                    "WHERE id=? AND outcome_class IN ('first_attempt_success','recovered_success')",
                    [(i,) for i in ids],
                )
            return int(cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else 0)

    def delete_lesson(self, lesson_id: str) -> bool:
        """Delete lesson permanently AND record anti-resurrection tombstone (refuses mandatory_core)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM learned_lessons WHERE id = ?",
                (str(lesson_id),),
            ).fetchone()
            if row is None:
                return False
            if classify_lesson_protection(dict(row)) == "mandatory_core":
                return False
            with self._conn:
                if row["content_hash"]:
                    self._conn.execute(
                        "INSERT OR REPLACE INTO deleted_tombstones(content_hash, scope_key, deleted_at) VALUES (?, ?, ?)",
                        (row["content_hash"], row["scope_key"], time.time()),
                    )
                self._delete_fts_row(row["id"])
                self._conn.execute("DELETE FROM learned_lessons WHERE id = ?", (row["id"],))
                self._forget_chain(row["scope_key"])
            return True

    def permanently_delete_lesson(self, lesson_id: str) -> dict[str, Any]:
        """Permanently delete a lesson from SQLite + FTS5 + record tombstone.

        Strictly refuses `mandatory_core`, `pinned=1`, and `protected=1` records.
        Clearly reports existing undo backup retention status (`backup_status_tr`).
        """
        lid = str(lesson_id or "").strip()
        if not lid:
            return {"ok": False, "deleted": False, "reason_tr": "Geçersiz ders kimliği."}
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM learned_lessons WHERE id = ?",
                (lid,),
            ).fetchone()
            if row is None:
                return {"ok": False, "deleted": False, "reason_tr": "Silinecek ders bulunamadı."}
            row_dict = dict(row)
            tier = classify_lesson_protection(row_dict)
            if tier == "mandatory_core":
                return {
                    "ok": False,
                    "deleted": False,
                    "blocked": True,
                    "protection_tier": tier,
                    "reason_tr": "Zorunlu temel beceriler otomatik veya elle kalıcı olarak silinemez.",
                }
            if int(row_dict.get("pinned") or 0) == 1:
                return {
                    "ok": False,
                    "deleted": False,
                    "blocked": True,
                    "protection_tier": tier,
                    "reason_tr": "Sabitlenmiş ders kalıcı olarak silinemez; önce sabitlemeyi kaldırın.",
                }
            if int(row_dict.get("protected") or 0) == 1:
                return {
                    "ok": False,
                    "deleted": False,
                    "blocked": True,
                    "protection_tier": tier,
                    "reason_tr": "Korumaya alınmış ders kalıcı olarak silinemez; önce korumayı kaldırın.",
                }
            chash = str(row_dict.get("content_hash") or "")
            scope = str(row_dict.get("scope_key") or "")
            with self._conn:
                if chash:
                    self._conn.execute(
                        "INSERT OR REPLACE INTO deleted_tombstones(content_hash, scope_key, deleted_at) VALUES (?, ?, ?)",
                        (chash, scope, time.time()),
                    )
                self._delete_fts_row(lid)
                self._conn.execute("DELETE FROM learned_lessons WHERE id = ?", (lid,))
                self._forget_chain(scope)

        backups = self.list_backups(limit=20)
        b_cnt = len(backups)
        if b_cnt > 0:
            total_kib = sum(int(b.get("size_bytes") or 0) for b in backups) / 1024.0
            backup_status_tr = (
                f"Kayıt etkin SQLite tablolarından ve FTS5 arama dizinlerinden kalıcı olarak silindi. "
                f"Mevcut {b_cnt} geri alma yedeği ({total_kib:.0f} KiB) en fazla {BACKUP_MAX_FILES} dosya, "
                f"{BACKUP_MAX_AGE_DAYS} gün ve 5 MiB sınırıyla saklanır; süresi dolunca otomatik temizlenir."
            )
        else:
            backup_status_tr = (
                "Kayıt etkin SQLite tablolarından ve FTS5 arama dizinlerinden kalıcı olarak silindi. "
                "Bu profilde saklanan eski geri alma yedeği bulunmuyor."
            )
        return {
            "ok": True,
            "deleted": True,
            "blocked": False,
            "id": lid,
            "protection_tier": tier,
            "fts_cleaned": True,
            "tombstone_recorded": bool(chash),
            "backups_count": b_cnt,
            "backup_status_tr": backup_status_tr,
            "summary_tr": backup_status_tr,
        }

    def _row_to_lesson(self, r: sqlite3.Row, *, now_ts: float | None = None) -> dict[str, Any]:
        now = float(now_ts if now_ts is not None else time.time())
        rkeys = set(r.keys())
        last_used_at = float(r["last_used_at"] or 0.0) if "last_used_at" in rkeys else 0.0
        last_act = max(last_used_at, float(r["last_verified_at"] or r["updated_at"] or now))
        succ_c = int(r["success_count"] or 0) if "success_count" in rkeys else 0
        fail_c = int(r["failure_count"] or 0) if "failure_count" in rkeys else 0
        conf, weight = fademem_confidence(
            float(r["alpha"]),
            float(r["beta"]),
            last_activity_ts=last_act,
            now_ts=now,
            use_count=int(r["use_count"]),
            half_life_days=float(r["half_life_days"]),
            pinned=bool(r["pinned"]),
            success_count=succ_c,
            failure_count=fail_c,
        )
        total_outcomes = succ_c + fail_c
        success_rate_pct = round((succ_c / total_outcomes) * 100.0, 1) if total_outcomes > 0 else None
        protected_flag = bool(r["protected"]) if "protected" in rkeys else False
        row_dict = dict(r)
        prot_tier = classify_lesson_protection(row_dict)
        can_perm_delete = bool(prot_tier != "mandatory_core" and not bool(r["pinned"]) and not protected_flag)
        return {
            "id": r["id"],
            "kind": r["kind"],
            "scope_key": r["scope_key"],
            "title_tr": r["title_tr"],
            "lesson_tr": r["lesson_tr"],
            "alternative_tr": r["alternative_tr"],
            "status": r["status"],
            "trust_tier": r["trust_tier"],
            "source_origin": r["source_origin"],
            "provider_origin": r["provider_origin"],
            "pinned": bool(r["pinned"]),
            "protected": protected_flag,
            "protection_tier": prot_tier,
            "protection_label_tr": PROTECTION_LABELS_TR.get(prot_tier, "Temizlenebilir"),
            "can_permanently_delete": can_perm_delete,
            "alpha": float(r["alpha"]),
            "beta": float(r["beta"]),
            "confidence": round(conf, 4),
            "decay_weight": round(weight, 4),
            "use_count": int(r["use_count"]),
            "success_count": succ_c,
            "failure_count": fail_c,
            "success_rate_pct": success_rate_pct,
            "last_used_at": last_used_at,
            "measured_utility": float(r["measured_utility"] or 0.0) if "measured_utility" in rkeys else 0.0,
            "validity_status": str(r["validity_status"] or "valid") if "validity_status" in rkeys else "valid",
            "disable_reason_tr": str(r["disable_reason_tr"] or "") if "disable_reason_tr" in rkeys else "",
            "half_life_days": float(r["half_life_days"]),
            "last_verified_at": float(r["last_verified_at"]),
            "valid_from": r["valid_from"],
            "valid_until": r["valid_until"],
            "superseded_by": r["superseded_by"],
            "os_fingerprint": r["os_fingerprint"],
            "needs_revalidation": not self.os_fingerprint_matches(r["os_fingerprint"]),
            "quarantine_reason": r["quarantine_reason"],
            "evidence_episode_ids": json.loads(r["evidence_episode_ids"] or "[]"),
            "created_at": float(r["created_at"]),
            "updated_at": float(r["updated_at"]),
        }

    def list_lessons(
        self,
        *,
        status: str = "",
        kind: str = "",
        include_quarantined: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses = ["superseded_by = ''"]
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        elif not include_quarantined:
            clauses.append("status <> 'quarantined'")
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        params.append(max(1, min(500, int(limit))))
        sql = f"SELECT * FROM learned_lessons WHERE {' AND '.join(clauses)} ORDER BY pinned DESC, updated_at DESC LIMIT ?"
        now = time.time()
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            return [self._row_to_lesson(r, now_ts=now) for r in rows]

    def motor_chain(self, key: str) -> str:
        """The steps kept for a repeated request. They live and die with the lesson the user sees."""
        if not self.get_settings()["enabled"]:
            return ""
        with self._lock:
            row = self._conn.execute(
                "SELECT c.steps FROM motor_chains c JOIN learned_lessons l ON l.scope_key = 'chain:' || c.key "
                "WHERE c.key = ? AND l.status = 'active'", (key,)).fetchone()
        return str(row[0]) if row else ""

    def keep_motor_chain(self, key: str, steps: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("INSERT OR REPLACE INTO motor_chains (key, steps, updated_at) VALUES (?, ?, ?)", (key, steps, time.time()))
            self._conn.execute("DELETE FROM motor_chains WHERE key NOT IN (SELECT key FROM motor_chains ORDER BY updated_at DESC LIMIT 400)")
            self._conn.execute("DELETE FROM motor_chains WHERE 'chain:' || substr(key, 1, 32) NOT IN (SELECT scope_key FROM learned_lessons)")

    def motor_patterns(self) -> dict[str, str]:
        """hash of a request with its names left open -> steps. Kept as "<chain>/<hash>" beside the chain they came from."""
        if not self.get_settings()["enabled"]:
            return {}
        with self._lock:
            rows = self._conn.execute(
                "SELECT substr(c.key, 34), c.steps FROM motor_chains c JOIN learned_lessons l ON l.scope_key = 'chain:' || substr(c.key, 1, 32) "
                "WHERE c.key LIKE '%/%' AND l.status = 'active' ORDER BY c.updated_at").fetchall()
        return {str(k): str(v) for k, v in rows}

    def drop_motor_pattern(self, pattern: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM motor_chains WHERE substr(key, 33) = ?", ("/" + pattern,))

    def motor_chain_worth(self, key: str) -> dict[str, Any]:
        """What a kept way was good for so far: seconds and model turns with and without it, and how often it led there."""
        with self._lock:
            row = self._conn.execute("SELECT * FROM motor_chain_worth WHERE key = ?", (key,)).fetchone()
        return dict(row) if row else {}

    def note_motor_chain(self, key: str, *, used: bool, worked: bool, seconds: float | None = None, rounds: float | None = None) -> None:
        """One more run of this request. Recent runs count more: half the weight is the new one. Of the last eight uses the success is kept."""
        old, now = self.motor_chain_worth(key), time.time()
        row = {k: old.get(k) for k in ("normal_s", "normal_rounds", "used_s", "used_rounds")} | {k: int(old.get(k) or 0) for k in ("used", "worked")}
        if used:
            if row["used"] >= 8:
                row["used"], row["worked"] = 7, max(0, round(row["worked"] * 7 / row["used"]))
            row["used"], row["worked"] = row["used"] + 1, row["worked"] + bool(worked)
        if worked:
            kind = "used" if used else "normal"
            for name, value in ((f"{kind}_s", seconds), (f"{kind}_rounds", rounds)):
                if value is not None:
                    row[name] = value if row[name] is None else (row[name] + value) / 2
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO motor_chain_worth (key, normal_s, normal_rounds, used_s, used_rounds, used, worked, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (key, row["normal_s"], row["normal_rounds"], row["used_s"], row["used_rounds"], row["used"], row["worked"], now))
            self._conn.execute("DELETE FROM motor_chain_worth WHERE key NOT IN (SELECT key FROM motor_chain_worth ORDER BY updated_at DESC LIMIT 400)")

    def _forget_chain(self, scope: str) -> None:
        """Inside the caller's transaction: with its lesson the kept way goes too."""
        if str(scope or "").startswith("chain:"):
            self._conn.execute("DELETE FROM motor_chain_worth WHERE key = ? OR key IN (SELECT substr(key, 34) FROM motor_chains WHERE key LIKE ? || '/%')",
                               (str(scope)[6:], str(scope)[6:]))
            self._conn.execute("DELETE FROM motor_chains WHERE substr(key, 1, 32) = ?", (str(scope)[6:],))

    def drop_motor_chain(self, key: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM motor_chains WHERE key = ?", (key,))

    def list_place_lessons(self) -> list[dict[str, Any]]:
        """Active "worked on this page" lessons, the most often confirmed first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM learned_lessons WHERE status='active' AND scope_key LIKE 'place:%' "
                "ORDER BY alpha - beta DESC, updated_at DESC LIMIT 60").fetchall()
        return [self._row_to_lesson(r) for r in rows]

    def search_lessons(
        self,
        query: str,
        *,
        limit: int = 5,
        include_candidates: bool = False,
        use_synonyms: bool = True,
        now_ts: float | None = None,
        require_relevance: bool = False,
    ) -> list[dict[str, Any]]:
        """Dual SQLite FTS5 (`unicode61` stemmed + `trigram`) + Turkish Synsets + Zero-RAM Candidate IDF Reranking.

        `require_relevance` (per-turn injection into a model prompt) keeps only lessons that share real topic
        words with the request; the Learning Center search leaves it off and stays broad."""
        q_folded = normalize_turkish_text(query)
        # Keep every distinct topic word (deduplicated by stem), not just the first ten: a long request
        # names its topic first and its method last ("... rehber taslağı ... önizlemede görselleri doğrula"),
        # and the old positional cut dropped exactly the words that match a learned method (2026-12-14).
        raw_tokens: list[str] = []
        seen_stems: set[str] = set()
        for tok in re.findall(r"[a-z0-9]{2,}", q_folded):
            if tok in _TR_STOPWORDS:
                continue
            stem_key = turkish_light_stem(tok)
            if stem_key in seen_stems:
                continue
            seen_stems.add(stem_key)
            raw_tokens.append(tok)
        # Alternate ends so final constraints survive both the term cap and
        # later expansion into stem and synonym forms.
        if len(raw_tokens) > 32:
            raw_tokens = [t for pair in zip(raw_tokens[:32], reversed(raw_tokens[-32:]))
                          for t in pair]
            raw_tokens = list(dict.fromkeys(raw_tokens))
        if not raw_tokens:
            return []

        now = float(now_ts if now_ts is not None else time.time())
        allowed_statuses = ("active", "candidate") if include_candidates else ("active",)
        status_placeholders = ",".join("?" for _ in allowed_statuses)

        word_terms: list[str] = []
        seen_t: set[str] = set()
        q_stems: set[str] = set()
        for tok in raw_tokens:
            st = turkish_light_stem(tok)
            if len(tok) >= 2:
                q_stems.add(tok)
            if len(st) >= 2:
                q_stems.add(st)
            for cand in (tok, st):
                c = re.sub(r"[^a-z0-9]", "", cand)
                if len(c) >= 2 and c not in seen_t:
                    seen_t.add(c)
                    word_terms.append(f'"{c}"*')
        word_expr = " OR ".join(word_terms[:96])

        tri_tokens: list[str] = []
        seen_tri: set[str] = set()
        for t in raw_tokens:
            for cand in (turkish_light_stem(t), t):
                if len(cand) >= 3 and cand not in seen_tri:
                    seen_tri.add(cand)
                    tri_tokens.append(cand)
                    break
            if len(tri_tokens) >= 6:
                break
        tri_expr = " OR ".join(f'"{t}"' for t in tri_tokens) if tri_tokens else ""

        syn_terms = expand_turkish_query_synonyms(query, max_expansions=14) if use_synonyms else []
        syn_expr = " OR ".join(f'"{t}"*' for t in syn_terms) if syn_terms else ""
        syn_stem_set = set(syn_terms)

        rrf_scores: dict[str, float] = {}
        row_map: dict[str, sqlite3.Row] = {}

        with self._lock:
            if word_expr:
                try:
                    w_rows = self._conn.execute(
                        f"""
                        SELECT l.*, bm25(learned_lessons_fts_word) AS bm25_score
                        FROM learned_lessons_fts_word f
                        JOIN learned_lessons l ON l.id = f.id
                        WHERE learned_lessons_fts_word MATCH ?
                          AND l.status IN ({status_placeholders})
                          AND l.superseded_by = ''
                        ORDER BY bm25(learned_lessons_fts_word) ASC
                        LIMIT 20
                        """,
                        (word_expr, *allowed_statuses),
                    ).fetchall()
                    for rank, r in enumerate(w_rows, start=1):
                        lid = r["id"]
                        row_map[lid] = r
                        rrf_scores[lid] = rrf_scores.get(lid, 0.0) + (1.35 / (60.0 + rank))
                except sqlite3.Error:
                    pass

            if tri_expr:
                try:
                    t_rows = self._conn.execute(
                        f"""
                        SELECT l.*, bm25(learned_lessons_fts_tri) AS bm25_score
                        FROM learned_lessons_fts_tri f
                        JOIN learned_lessons l ON l.id = f.id
                        WHERE learned_lessons_fts_tri MATCH ?
                          AND l.status IN ({status_placeholders})
                          AND l.superseded_by = ''
                        ORDER BY bm25(learned_lessons_fts_tri) ASC
                        LIMIT 14
                        """,
                        (tri_expr, *allowed_statuses),
                    ).fetchall()
                    for rank, r in enumerate(t_rows, start=1):
                        lid = r["id"]
                        row_map[lid] = r
                        rrf_scores[lid] = rrf_scores.get(lid, 0.0) + (0.95 / (60.0 + rank))
                except sqlite3.Error:
                    pass

            if syn_expr:
                try:
                    s_rows = self._conn.execute(
                        f"""
                        SELECT l.*, bm25(learned_lessons_fts_word) AS bm25_score
                        FROM learned_lessons_fts_word f
                        JOIN learned_lessons l ON l.id = f.id
                        WHERE learned_lessons_fts_word MATCH ?
                          AND l.status IN ({status_placeholders})
                          AND l.superseded_by = ''
                        ORDER BY bm25(learned_lessons_fts_word) ASC
                        LIMIT 20
                        """,
                        (syn_expr, *allowed_statuses),
                    ).fetchall()
                    for rank, r in enumerate(s_rows, start=1):
                        lid = r["id"]
                        row_map[lid] = r
                        rrf_scores[lid] = rrf_scores.get(lid, 0.0) + (0.85 / (60.0 + rank))
                except sqlite3.Error:
                    pass

        if not row_map:
            return []

        cand_stems: dict[str, set[str]] = {}
        cand_df: dict[str, int] = {}
        n_cands = len(row_map)
        for lid, r in row_map.items():
            stems = set(re.findall(r"[a-z0-9]{2,}", str(r["search_text"] or "")))
            cand_stems[lid] = stems
            for st in stems:
                if st in q_stems or st in syn_stem_set:
                    cand_df[st] = cand_df.get(st, 0) + 1

        ranked: list[tuple[float, dict[str, Any]]] = []
        for lid, r in row_map.items():
            item = self._row_to_lesson(r, now_ts=now)
            ds = cand_stems[lid]
            exact_idf = sum(
                math.log((2.0 + n_cands) / (1.0 + cand_df.get(s, 1)))
                for s in (q_stems & ds)
            )
            syn_idf = sum(
                math.log((2.0 + n_cands) / (1.0 + cand_df.get(s, 1)))
                for s in (syn_stem_set & ds)
            )
            tier_mult = 1.20 if item["trust_tier"] == "user_confirmed" else 1.0
            pin_bonus = 1.12 if item["pinned"] else 1.0
            base_score = rrf_scores[lid] * 18.0 + exact_idf * 1.45 + syn_idf * 0.90
            final_score = base_score * (0.55 + 0.45 * item["decay_weight"]) * tier_mult * pin_bonus
            item["search_score"] = round(final_score, 6)
            ranked.append((final_score, item))

        ranked.sort(key=lambda x: (x[0], x[1]["confidence"], x[1]["updated_at"]), reverse=True)
        target_limit = max(1, min(30, int(limit)))
        clean_out: list[dict[str, Any]] = []
        topic_stems = _topic_stems(q_stems) if require_relevance else set()
        for _score, item in ranked:
            if require_relevance and not _lesson_is_relevant(topic_stems, cand_stems[item["id"]], item):
                continue
            if not self.guard.inspect_text(f"{item['title_tr']} {item['lesson_tr']}").allowed:
                continue
            if (not include_candidates and item.get("trust_tier") == "untrusted_candidate"
                    and float(item.get("alpha") or 0.0) < 3.0):
                # Anti-poisoning: a lesson derived from untrusted input (web pages, forums) needs a second
                # independent verification before it can steer a task, even if an older version marked it active.
                continue
            clean_out.append(item)
            if len(clean_out) >= target_limit:
                break
        return clean_out

    # ---- Real Measured Impact Metrics (Zero Fabrication) ----

    def compute_impact_metrics(self) -> dict[str, Any]:
        """Compute strictly honest, equivalent speed / first-try / quota-saving metrics.

        - NEVER compares `recovered_success` against `first_attempt_success`.
        - NEVER suppresses negative or zero speed deltas (`if avg_cold > avg_learned:` removed).
        - Uses `compute_measurable_impact(min_samples_per_group=5)` for episode A/B comparisons and
          refuses to claim a definitive speed percentage when `sufficient_sample` is False.
        """
        with self._lock:
            dp_rows = self._conn.execute(
                "SELECT app_id, action_kind, method_tier, success_count, ewma_latency_ms, screenshots_ema "
                "FROM desktop_method_profiles WHERE success_count >= 1"
            ).fetchall()
            ep_cols = {
                r["name"] for r in self._conn.execute("PRAGMA table_info(learning_episodes)").fetchall()
            }
            ep_rows = self._conn.execute(
                "SELECT outcome_class, domain_tags_json, applied_lesson_ids_json, applied_skill_slugs_json, "
                "superseded_failures_json, user_corrected, duration_ms, tool_calls_count, screenshots_count "
                "FROM learning_episodes"
            ).fetchall()

        grouped_dp: dict[tuple[str, str], list[tuple[str, float, float]]] = {}
        for r in dp_rows:
            grouped_dp.setdefault((r["app_id"], r["action_kind"]), []).append(
                (r["method_tier"], float(r["ewma_latency_ms"]), float(r["screenshots_ema"] or 0.0))
            )

        dp_speed_deltas_ms: list[float] = []
        dp_speed_ratios: list[float] = []
        saved_screenshots_dp = 0.0
        for _key, tiers in grouped_dp.items():
            if len(tiers) >= 2:
                lats = [t[1] for t in tiers if t[1] > 0]
                if len(lats) >= 2 and max(lats) > min(lats):
                    slowest = max(lats)
                    fastest = min(lats)
                    dp_speed_deltas_ms.append(slowest - fastest)
                    dp_speed_ratios.append((slowest - fastest) / slowest)
                shots = [t[2] for t in tiers]
                if max(shots) > min(shots):
                    saved_screenshots_dp += max(shots) - min(shots)

        first_try_with_lesson = 0
        with_learning_total = 0
        cold_steps: dict[str, list[int]] = {}
        learned_steps: dict[str, list[int]] = {}
        for r in ep_rows:
            oc = str(r["outcome_class"] or "")
            if oc in NON_TERMINAL_OUTCOME_CLASSES:
                continue
            corrected = bool(int(r["user_corrected"] or 0))
            applied = json.loads(r["applied_lesson_ids_json"] or "[]")
            applied_sk = json.loads(r["applied_skill_slugs_json"] or "[]")
            tags = json.loads(r["domain_tags_json"] or "[]") if "domain_tags_json" in r.keys() else []
            dom_key = str(tags[0]) if tags else "general"
            if oc == "first_attempt_success" and not corrected and not (applied or applied_sk):
                cold_steps.setdefault(dom_key, []).append(int(r["tool_calls_count"] or 0))
            if applied or applied_sk:
                with_learning_total += 1
            if (applied or applied_sk) and oc == "first_attempt_success" and not corrected:
                first_try_with_lesson += 1
                learned_steps.setdefault(dom_key, []).append(int(r["tool_calls_count"] or 0))

        # Use full equivalent A/B engine when running on a real LearningStore schema
        measurable: dict[str, Any] | None = None
        has_full_schema = {"provider", "model_id", "input_tokens", "cached_input_tokens", "output_tokens"} <= ep_cols
        if has_full_schema and hasattr(self, "compute_measurable_impact"):
            try:
                measurable = self.compute_measurable_impact(min_samples_per_group=MIN_RELIABLE_AB_SAMPLES)
            except Exception:
                measurable = None

        sufficient_sample = False
        comparison_sample_count = 0
        speed_measured = False
        avg_saved_ms = 0.0
        avg_pct: float | None = None
        speed_samples = 0
        speed_display_value = ""
        speed_display_detail = "Yeterli eşdeğer karşılaştırma verisi henüz yok"

        if dp_speed_deltas_ms:
            speed_measured = True
            sufficient_sample = True
            speed_samples = len(dp_speed_deltas_ms)
            comparison_sample_count = speed_samples
            avg_saved_ms = sum(dp_speed_deltas_ms) / speed_samples
            avg_pct = (sum(dp_speed_ratios) / speed_samples) * 100.0
            speed_display_value = f"%{round(avg_pct)} daha hızlı"
            speed_display_detail = f"Ortalama {avg_saved_ms / 1000.0:.2f} sn kazanç ({speed_samples} katman karşılaştırması)"
        elif measurable is not None:
            sufficient_sample = bool(measurable.get("sufficient_sample"))
            comparison_sample_count = int(measurable.get("comparison_sample_count") or 0)
            dur_pct = measurable.get("duration_saved_pct")
            dur_ms = measurable.get("duration_saved_ms")
            if sufficient_sample and dur_pct is not None and dur_ms is not None:
                speed_measured = True
                speed_samples = len(measurable.get("comparisons") or [])
                avg_saved_ms = float(dur_ms)
                avg_pct = float(dur_pct)
                if avg_pct > 0.05:
                    speed_display_value = f"%{round(avg_pct)} daha hızlı"
                    speed_display_detail = (
                        f"Medyan {avg_saved_ms / 1000.0:.2f} sn kazanç "
                        f"(aynı alandan {comparison_sample_count} görev)"
                    )
                elif avg_pct < -0.05:
                    speed_display_value = f"%{abs(round(avg_pct))} daha yavaş"
                    speed_display_detail = (
                        f"Medyan {abs(avg_saved_ms) / 1000.0:.2f} sn artış "
                        f"(aynı alandan {comparison_sample_count} görev)"
                    )
                else:
                    speed_display_value = "%0 (fark yok)"
                    speed_display_detail = f"Aynı alandaki görevlerde süre farkı yok ({comparison_sample_count} örneklem)"
            else:
                speed_measured = False
                avg_pct = None
                speed_display_value = ""
                speed_display_detail = "Yeterli eşdeğer karşılaştırma verisi henüz yok"

        # Tool call delta: prefer reliable measurable A/B on full schema; keep minimal schema contract for unit stubs
        if measurable is not None:
            raw_tool_saved = measurable.get("tool_calls_saved")
            saved_steps = round(float(raw_tool_saved), 1) if (sufficient_sample and raw_tool_saved is not None) else 0.0
        else:
            step_deltas = [
                sum(cold_steps[d]) / len(cold_steps[d]) - sum(v) / len(v)
                for d, v in learned_steps.items()
                if len(v) >= 2 and len(cold_steps.get(d, ())) >= 2
            ]
            saved_steps = round(sum(step_deltas) / len(step_deltas), 1) if step_deltas else 0.0

        shots_saved = round(saved_screenshots_dp, 1)
        quota_measured = (saved_steps != 0.0) or (shots_saved > 0.0)
        if saved_steps > 0 and shots_saved > 0:
            quota_val = f"{saved_steps:g} az adım · {shots_saved:g} az ekran görüntüsü"
        elif saved_steps > 0:
            quota_val = f"{saved_steps:g} az adım"
        elif saved_steps < 0:
            quota_val = f"{abs(saved_steps):g} fazla adım"
        elif shots_saved > 0:
            quota_val = f"{shots_saved:g} az ekran görüntüsü"
        else:
            quota_val = ""

        return {
            "any_measured": bool(speed_measured or first_try_with_lesson > 0 or quota_measured),
            "sufficient_sample": sufficient_sample,
            "comparison_sample_count": comparison_sample_count,
            "message_tr": (
                speed_display_detail
                if sufficient_sample
                else "Yeterli eşdeğer karşılaştırma verisi henüz yok"
            ),
            "speed_gain": {
                "measured": speed_measured,
                "sufficient_sample": sufficient_sample,
                "samples": speed_samples,
                "comparison_sample_count": comparison_sample_count,
                "avg_saved_ms": round(avg_saved_ms, 1) if speed_measured else None,
                "avg_faster_pct": round(avg_pct, 1) if avg_pct is not None else None,
                "display_value": speed_display_value,
                "display_detail": speed_display_detail,
            },
            "error_prevention": {
                "measured": first_try_with_lesson > 0,
                "count": first_try_with_lesson,
                "with_learning_total": with_learning_total,
                "rate_pct": (
                    round(first_try_with_lesson * 100.0 / with_learning_total, 1)
                    if with_learning_total > 0 else None
                ),
                "display_value": (
                    f"{first_try_with_lesson}/{with_learning_total} görev · "
                    f"%{first_try_with_lesson * 100.0 / with_learning_total:.0f}"
                    if first_try_with_lesson > 0 and with_learning_total > 0 else ""
                ),
                "display_detail": (
                    "Öğrenilen ders veya beceri kullanılan sonuçlanmış görevlerden ilk denemede, "
                    "düzeltme gerekmeden tamamlananlar"
                    if first_try_with_lesson > 0 else ""
                ),
            },
            "quota_saving": {
                "measured": quota_measured,
                "avoided_steps": saved_steps,
                "saved_screenshots": shots_saved,
                "extra_learning_tokens": 0,
                "display_value": quota_val,
                "display_detail": (
                    "Eşdeğer görev karşılaştırmasına göre"
                    if quota_measured else "Yeterli eşdeğer karşılaştırma verisi henüz yok"
                ),
            },
        }

    # ---- Measurable Learning Statistics, Lesson Usage History & Equivalent A/B Comparison ----

    def get_lesson_usage_history(self, lesson_id: str, *, limit: int = 10) -> list[dict[str, Any]]:
        """Return real episodes where `lesson_id` was applied (newest first)."""
        lid = str(lesson_id or "").strip()
        if not lid:
            return []
        needle = json.dumps(lid)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, provider, model_id, goal_signature, domain_tags_json,
                       outcome_class, verified, user_corrected, duration_ms,
                       tool_calls_count, input_tokens, cached_input_tokens, uncached_input_tokens,
                       output_tokens, denied_calls_count, created_at
                FROM learning_episodes
                WHERE instr(applied_lesson_ids_json, ?) > 0
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (needle, max(1, min(50, int(limit)))),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            tn = normalize_episode_tokens(
                provider=str(r["provider"] or ""),
                input_tokens=int(r["input_tokens"] or 0),
                cached_input_tokens=int(r["cached_input_tokens"] or 0),
                uncached_input_tokens=int(r["uncached_input_tokens"] or 0),
                output_tokens=int(r["output_tokens"] or 0),
            )
            out.append({
                "episode_id": r["id"],
                "provider": r["provider"],
                "model_id": r["model_id"],
                "goal_signature": r["goal_signature"],
                "domain_tags": json.loads(r["domain_tags_json"] or "[]"),
                "outcome_class": r["outcome_class"],
                "verified": bool(r["verified"]),
                "user_corrected": bool(r["user_corrected"]),
                "denied_calls_count": int(r["denied_calls_count"] or 0),
                "duration_ms": int(r["duration_ms"] or 0),
                "tool_calls_count": int(r["tool_calls_count"] or 0),
                "input_tokens": tn["input_tokens"],
                "cached_input_tokens": tn["cached_input_tokens"],
                "cached_tokens": tn["cached_input_tokens"],
                "uncached_input_tokens": tn["uncached_input_tokens"],
                "output_tokens": tn["output_tokens"],
                "total_tokens": tn["effective_tokens"],
                "created_at": float(r["created_at"] or 0.0),
            })
        return out

    def get_lessons_usage_summary(self) -> dict[str, dict[str, Any]]:
        """Aggregate real episode usage, success/failure counts, duration, and provider-normalized token stats per lesson_id."""
        with self._lock:
            ep_rows = self._conn.execute(
                """
                SELECT id, provider, model_id, goal_signature, applied_lesson_ids_json,
                       outcome_class, verified, user_corrected, duration_ms,
                       tool_calls_count, input_tokens, cached_input_tokens, uncached_input_tokens,
                       output_tokens, denied_calls_count, created_at
                FROM learning_episodes
                WHERE applied_lesson_ids_json <> '[]' AND applied_lesson_ids_json <> ''
                ORDER BY created_at DESC
                """
            ).fetchall()
        agg: dict[str, dict[str, Any]] = {}
        for r in ep_rows:
            try:
                lids = json.loads(r["applied_lesson_ids_json"] or "[]")
            except ValueError:
                lids = []
            if not isinstance(lids, list) or not lids:
                continue
            oc = str(r["outcome_class"] or "")
            denied_cnt = int(r["denied_calls_count"] or 0)
            corrected = bool(int(r["user_corrected"] or 0))
            is_non_terminal = (oc in NON_TERMINAL_OUTCOME_CLASSES) or (denied_cnt > 0 and not corrected)
            if corrected:
                is_succ = False
                is_fail = True
            elif is_non_terminal:
                is_succ = False
                is_fail = False
            else:
                is_succ = oc in ("first_attempt_success", "recovered_success")
                is_fail = oc in ("failed", "partial")
            dur_ms = int(r["duration_ms"] or 0)
            tn = normalize_episode_tokens(
                provider=str(r["provider"] or ""),
                input_tokens=int(r["input_tokens"] or 0),
                cached_input_tokens=int(r["cached_input_tokens"] or 0),
                uncached_input_tokens=int(r["uncached_input_tokens"] or 0),
                output_tokens=int(r["output_tokens"] or 0),
            )
            eff_tok = tn["effective_tokens"]
            cached_tok = tn["cached_input_tokens"]
            uncached_tok = tn["uncached_input_tokens"]
            created_at = float(r["created_at"] or 0.0)
            for raw_lid in dict.fromkeys(str(x) for x in lids if str(x).strip()):
                entry = agg.setdefault(raw_lid, {
                    "episode_usage_count": 0,
                    "episode_success_count": 0,
                    "episode_failure_count": 0,
                    "excluded_non_terminal_count": 0,
                    "duration_sum_ms": 0,
                    "duration_samples": 0,
                    "token_sum": 0,
                    "token_samples": 0,
                    "cached_token_sum": 0,
                    "uncached_token_sum": 0,
                    "last_episode_at": 0.0,
                    "used_tasks": [],
                })
                entry["episode_usage_count"] += 1
                if is_succ:
                    entry["episode_success_count"] += 1
                elif is_fail:
                    entry["episode_failure_count"] += 1
                elif is_non_terminal:
                    entry["excluded_non_terminal_count"] += 1
                if dur_ms > 0 and not is_non_terminal:
                    entry["duration_sum_ms"] += dur_ms
                    entry["duration_samples"] += 1
                if eff_tok > 0 and not is_non_terminal:
                    entry["token_sum"] += eff_tok
                    entry["token_samples"] += 1
                    entry["cached_token_sum"] += cached_tok
                    entry["uncached_token_sum"] += uncached_tok
                if created_at > entry["last_episode_at"]:
                    entry["last_episode_at"] = created_at
                if len(entry["used_tasks"]) < 5:
                    entry["used_tasks"].append({
                        "episode_id": r["id"],
                        "goal_signature": r["goal_signature"],
                        "provider": r["provider"],
                        "model_id": r["model_id"],
                        "outcome_class": oc,
                        "duration_ms": dur_ms,
                        "total_tokens": eff_tok,
                        "cached_input_tokens": cached_tok,
                        "uncached_input_tokens": uncached_tok,
                        "created_at": created_at,
                    })

        out: dict[str, dict[str, Any]] = {}
        for lid, e in agg.items():
            decided = e["episode_success_count"] + e["episode_failure_count"]
            out[lid] = {
                "episode_usage_count": e["episode_usage_count"],
                "episode_success_count": e["episode_success_count"],
                "episode_failure_count": e["episode_failure_count"],
                "excluded_non_terminal_count": e["excluded_non_terminal_count"],
                "episode_success_rate_pct": round((e["episode_success_count"] / decided) * 100.0, 1) if decided > 0 else None,
                "avg_duration_ms": round(e["duration_sum_ms"] / e["duration_samples"], 1) if e["duration_samples"] > 0 else None,
                "avg_tokens": round(e["token_sum"] / e["token_samples"], 1) if e["token_samples"] > 0 else None,
                "avg_cached_tokens": round(e["cached_token_sum"] / e["token_samples"], 1) if e["token_samples"] > 0 else None,
                "avg_uncached_tokens": round(e["uncached_token_sum"] / e["token_samples"], 1) if e["token_samples"] > 0 else None,
                "last_episode_at": e["last_episode_at"],
                "used_tasks": e["used_tasks"],
            }
        return out

    def detect_stale_lessons(
        self,
        *,
        stale_days: int | None = None,
        low_success_threshold: float = 0.40,
        min_attempts_for_low_success: int = 3,
        now_ts: float | None = None,
    ) -> list[dict[str, Any]]:
        """Detect unused/aged (>= unused_eval_days, default 90d) or low-success-rate lessons from real SQLite records."""
        now = float(now_ts if now_ts is not None else time.time())
        default_days = int(self.get_settings().get("unused_eval_days", DEFAULT_SETTINGS["unused_eval_days"]))
        min_days = max(1, int(stale_days if stale_days is not None else default_days))
        usage_map = self.get_lessons_usage_summary()
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM learned_lessons
                WHERE superseded_by = '' AND status IN ('active', 'candidate', 'disabled')
                ORDER BY updated_at ASC
                """
            ).fetchall()

        stale: list[dict[str, Any]] = []
        for r in rows:
            les = self._row_to_lesson(r, now_ts=now)
            lid = les["id"]
            u = usage_map.get(lid, {})
            ep_uses = int(u.get("episode_usage_count") or 0)
            row_uses = int(les["use_count"] or 0)
            succ = max(int(les["success_count"] or 0), int(u.get("episode_success_count") or 0))
            fail = max(int(les["failure_count"] or 0), int(u.get("episode_failure_count") or 0))
            attempts = succ + fail
            succ_rate = (succ / attempts) if attempts > 0 else None

            last_used = max(float(les.get("last_used_at") or 0.0), float(u.get("last_episode_at") or 0.0))
            age_days = max(0.0, (now - float(les["created_at"] or now)) / 86400.0)
            ref_ts = last_used if last_used > 0 else float(les["updated_at"] or les["created_at"] or now)
            inactive_days = max(0.0, (now - ref_ts) / 86400.0)

            reason_key = ""
            reason_tr = ""
            if attempts >= int(min_attempts_for_low_success) and succ_rate is not None and succ_rate < float(low_success_threshold):
                reason_key = "low_success"
                reason_tr = f"Düşük başarı oranı (%{succ_rate * 100:.0f}, {succ}/{attempts} deneme)"
            elif (row_uses == 0 or (last_used <= 0.0 and ep_uses == 0)) and age_days >= min_days:
                reason_key = "unused_stale"
                reason_tr = f"{int(age_days)} gündür hiç kullanılmadı"
            elif inactive_days >= min_days and not les["pinned"] and not les.get("protected"):
                reason_key = "inactive_stale"
                reason_tr = f"Son {int(inactive_days)} gündür kullanılmadı"

            if not reason_key:
                continue

            prot_tier = str(les.get("protection_tier") or "cleanable")
            # A lesson is NEVER cleanable solely because of age if it is protected or has proven usefulness!
            proven_useful = (succ >= 1 and (succ_rate is None or succ_rate >= 0.50) and not obsolete_method(les["lesson_tr"]))
            cleanable = bool(
                prot_tier == "cleanable"
                and not les["pinned"]
                and not les.get("protected")
                and les["trust_tier"] != "user_confirmed"
                and les["kind"] != "research_finding"
                and not (reason_key == "inactive_stale" and proven_useful)
            )
            stale.append({
                "id": lid,
                "title_tr": les["title_tr"],
                "kind": les["kind"],
                "status": les["status"],
                "pinned": les["pinned"],
                "protected": bool(les.get("protected")),
                "protection_tier": prot_tier,
                "protection_label_tr": les.get("protection_label_tr", "Temizlenebilir"),
                "trust_tier": les["trust_tier"],
                "use_count": ep_uses if ep_uses > 0 else row_uses,
                "success_count": succ,
                "failure_count": fail,
                "success_rate_pct": round(succ_rate * 100.0, 1) if succ_rate is not None else None,
                "age_days": round(age_days, 1),
                "inactive_days": round(inactive_days, 1),
                "stale_reason_key": reason_key,
                "stale_reason_tr": reason_tr,
                "cleanable": cleanable,
            })
        return stale

    def cleanup_stale_lessons(
        self,
        *,
        stale_days: int | None = None,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Reversibly archive stale/unused lessons after creating a backup (explicit user confirmation only)."""
        stale_items = self.detect_stale_lessons(stale_days=stale_days, now_ts=now_ts)
        targets = [x for x in stale_items if x.get("cleanable")]
        if not targets:
            return {
                "ok": True,
                "cleaned_count": 0,
                "cleaned_ids": [],
                "backup": "",
                "summary_tr": "Temizlenecek kullanılmayan veya eskiyen ders bulunamadı.",
            }
        try:
            dest = self.backup("before-stale-cleanup")
        except (OSError, sqlite3.Error) as exc:
            return {"ok": False, "cleaned_count": 0, "reason": f"Yedek alınamadı: {exc}"}

        ids = [x["id"] for x in targets]
        cleaned = 0
        with self._lock:
            for lid in ids:
                if self.set_lesson_state(lid, status="archived"):
                    with self._conn:
                        self._conn.execute(
                            "UPDATE learned_lessons SET archived_reason=? WHERE id=?",
                            ("stale_user_cleanup", lid),
                        )
                    cleaned += 1
        return {
            "ok": True,
            "cleaned_count": cleaned,
            "cleaned_ids": ids[:cleaned],
            "backup": dest.name,
            "summary_tr": f"{cleaned} kullanılmayan/eskiyen ders arşivlendi (yedek: {dest.name}).",
        }

    def compute_measurable_impact(
        self,
        *,
        min_samples_per_group: int = MIN_RELIABLE_AB_SAMPLES,
        stale_days: int = 30,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Strictly measured before/after (A/B) comparison for equivalent (domain_key, provider, model_id).

        - Uses `(domain_key, provider, model_id)` bucket keys (never mixes providers).
        - Uses median per bucket and sample-weighted aggregation (never unweighted average of percentages).
        - Requires `min_n >= 5` per group for `sufficient_sample=True`; never claims definitive percentages
          when sample size is insufficient.
        - Provider-normalized token accounting (`uncached_input_tokens + output_tokens`), reporting
          `cached_input_tokens` and `uncached_input_tokens` separately.
        - Separates non-terminal outcomes (`awaiting_approval`, `awaiting_authorization`,
          `approval_pending`, `cancelled`, and `denied_calls_count > 0`) into `excluded_non_terminal_count`
          instead of counting them as task failures; counts `user_corrected=1` strictly as failed/corrected.
        """
        min_n = max(1, int(min_samples_per_group))
        with self._lock:
            ep_rows = self._conn.execute(
                """
                SELECT provider, model_id, domain_tags_json, applied_lesson_ids_json, applied_skill_slugs_json,
                       outcome_class, verified, user_corrected, duration_ms, tool_calls_count,
                       screenshots_count, input_tokens, cached_input_tokens, uncached_input_tokens,
                       output_tokens, denied_calls_count
                FROM learning_episodes
                """
            ).fetchall()
            les_active = int(self._conn.execute(
                "SELECT COUNT(*) FROM learned_lessons WHERE status='active' AND superseded_by=''"
            ).fetchone()[0])
            les_disabled = int(self._conn.execute(
                "SELECT COUNT(*) FROM learned_lessons WHERE status='disabled' AND superseded_by=''"
            ).fetchone()[0])
            les_used = int(self._conn.execute(
                "SELECT COUNT(*) FROM learned_lessons WHERE superseded_by='' AND status='active' AND (use_count > 0 OR last_used_at > 0)"
            ).fetchone()[0])
            sk_active = int(self._conn.execute(
                "SELECT COUNT(*) FROM learned_skills WHERE status='active'"
            ).fetchone()[0])

        stale_list = self.detect_stale_lessons(stale_days=stale_days, now_ts=now_ts)

        # Group terminal episodes by (domain_key, provider, model_id) -> {"before": [...], "after": [...]}
        buckets: dict[tuple[str, str, str], dict[str, list[dict[str, Any]]]] = {}
        total_eps = len(ep_rows)
        verified_eps = 0
        succ_eps = 0
        decided_eps = 0
        excluded_non_terminal_count = 0
        user_corrected_count = 0
        tot_in_tok = 0
        tot_cached_tok = 0
        tot_uncached_tok = 0
        tot_out_tok = 0
        dur_vals_all: list[int] = []

        for r in ep_rows:
            oc = str(r["outcome_class"] or "").strip().lower()
            corrected = bool(int(r["user_corrected"] or 0))
            ver = bool(int(r["verified"] or 0))
            denied_cnt = int(r["denied_calls_count"] or 0)
            if ver and not corrected:
                verified_eps += 1

            tn = normalize_episode_tokens(
                provider=str(r["provider"] or ""),
                input_tokens=int(r["input_tokens"] or 0),
                cached_input_tokens=int(r["cached_input_tokens"] or 0),
                uncached_input_tokens=int(r["uncached_input_tokens"] or 0),
                output_tokens=int(r["output_tokens"] or 0),
            )
            tot_in_tok += tn["input_tokens"]
            tot_cached_tok += tn["cached_input_tokens"]
            tot_uncached_tok += tn["uncached_input_tokens"]
            tot_out_tok += tn["output_tokens"]

            # Separate non-terminal turns and policy denials from real task failure denominator
            is_non_terminal = (oc in NON_TERMINAL_OUTCOME_CLASSES) or (denied_cnt > 0 and not corrected)
            if is_non_terminal:
                excluded_non_terminal_count += 1
                continue

            if corrected:
                user_corrected_count += 1
                is_succ = False
                decided_eps += 1
            elif oc in ("first_attempt_success", "recovered_success", "failed", "partial"):
                decided_eps += 1
                is_succ = oc in ("first_attempt_success", "recovered_success")
                if is_succ:
                    succ_eps += 1
            else:
                excluded_non_terminal_count += 1
                continue

            dur_ms = int(r["duration_ms"] or 0)
            if dur_ms > 0:
                dur_vals_all.append(dur_ms)
            tools = int(r["tool_calls_count"] or 0)

            try:
                tags = json.loads(r["domain_tags_json"] or "[]")
            except ValueError:
                tags = []
            domain_key = str(tags[0]).strip().lower() if (isinstance(tags, list) and tags) else "general"
            provider = str(r["provider"] or "unknown").strip().lower()
            model_id = str(r["model_id"] or "").strip() or provider

            try:
                applied_les = json.loads(r["applied_lesson_ids_json"] or "[]")
            except ValueError:
                applied_les = []
            try:
                applied_sk = json.loads(r["applied_skill_slugs_json"] or "[]")
            except ValueError:
                applied_sk = []
            has_learning = bool(applied_les or applied_sk)

            entry = {
                "provider": provider,
                "model_id": model_id,
                "duration_ms": dur_ms,
                "tool_calls": tools,
                "input_tokens": tn["input_tokens"],
                "cached_input_tokens": tn["cached_input_tokens"],
                "uncached_input_tokens": tn["uncached_input_tokens"],
                "output_tokens": tn["output_tokens"],
                "effective_tokens": tn["effective_tokens"],
                "succeeded": is_succ,
            }
            grp = buckets.setdefault((domain_key, provider, model_id), {"before": [], "after": []})
            grp["after" if has_learning else "before"].append(entry)

        comparisons: list[dict[str, Any]] = []
        incomparable_groups = 0
        weighted_dur_ms: list[tuple[float, int]] = []
        weighted_dur_pct: list[tuple[float, int]] = []
        weighted_tok_delta: list[tuple[float, int]] = []
        weighted_tok_pct: list[tuple[float, int]] = []
        weighted_tool_delta: list[tuple[float, int]] = []
        weighted_succ_delta: list[tuple[float, int]] = []

        def _weighted_avg(pairs: list[tuple[float, int]], *, digits: int = 1) -> float | None:
            if not pairs:
                return None
            total_w = sum(w for _, w in pairs if w > 0)
            if total_w <= 0:
                return None
            return round(sum(v * w for v, w in pairs if w > 0) / total_w, digits)

        for (dom_key, prov_key, model_key), pair in sorted(buckets.items()):
            bef = pair["before"]
            aft = pair["after"]
            if len(bef) < min_n or len(aft) < min_n:
                continue

            # One field holds both "open the calculator" (2 calls) and "write an illustrated guide" (30 calls). When the
            # two sides did work of a different size, the difference in time says nothing about learning, in either
            # direction, so it is counted here and never turned into a percentage.
            work = sorted(float(statistics.median([x["tool_calls"] for x in side])) for side in (bef, aft))
            if work[1] >= 2.0 * max(1.0, work[0]) and work[1] - work[0] >= 4.0:
                incomparable_groups += 1
                continue

            pair_weight = min(len(bef), len(aft))
            row_sufficient = len(bef) >= MIN_RELIABLE_AB_SAMPLES and len(aft) >= MIN_RELIABLE_AB_SAMPLES

            bef_durs = [x["duration_ms"] for x in bef if x["duration_ms"] > 0]
            aft_durs = [x["duration_ms"] for x in aft if x["duration_ms"] > 0]
            bef_med_dur = round(float(statistics.median(bef_durs)), 1) if len(bef_durs) >= min_n else None
            aft_med_dur = round(float(statistics.median(aft_durs)), 1) if len(aft_durs) >= min_n else None
            dur_delta_ms: float | None = None
            dur_saved_pct: float | None = None
            if bef_med_dur is not None and aft_med_dur is not None and bef_med_dur > 0:
                dur_delta_ms = round(bef_med_dur - aft_med_dur, 1)
                dur_saved_pct = round((dur_delta_ms / bef_med_dur) * 100.0, 1)
                if row_sufficient:
                    weighted_dur_ms.append((dur_delta_ms, pair_weight))
                    weighted_dur_pct.append((dur_saved_pct, pair_weight))

            bef_toks = [x["effective_tokens"] for x in bef if x["effective_tokens"] > 0]
            aft_toks = [x["effective_tokens"] for x in aft if x["effective_tokens"] > 0]
            bef_med_tok = round(float(statistics.median(bef_toks)), 1) if len(bef_toks) >= min_n else None
            aft_med_tok = round(float(statistics.median(aft_toks)), 1) if len(aft_toks) >= min_n else None
            bef_med_cached = round(float(statistics.median([x["cached_input_tokens"] for x in bef])), 1) if bef else None
            aft_med_cached = round(float(statistics.median([x["cached_input_tokens"] for x in aft])), 1) if aft else None
            bef_med_uncached = round(float(statistics.median([x["uncached_input_tokens"] for x in bef])), 1) if bef else None
            aft_med_uncached = round(float(statistics.median([x["uncached_input_tokens"] for x in aft])), 1) if aft else None
            tok_delta: float | None = None
            tok_saved_pct: float | None = None
            if bef_med_tok is not None and aft_med_tok is not None and bef_med_tok > 0:
                tok_delta = round(bef_med_tok - aft_med_tok, 1)
                tok_saved_pct = round((tok_delta / bef_med_tok) * 100.0, 1)
                if row_sufficient:
                    weighted_tok_delta.append((tok_delta, pair_weight))
                    weighted_tok_pct.append((tok_saved_pct, pair_weight))

            bef_med_tools = round(float(statistics.median([x["tool_calls"] for x in bef])), 2)
            aft_med_tools = round(float(statistics.median([x["tool_calls"] for x in aft])), 2)
            tool_delta = round(bef_med_tools - aft_med_tools, 2)
            if row_sufficient:
                weighted_tool_delta.append((tool_delta, pair_weight))

            bef_succ_pct = round((sum(1 for x in bef if x["succeeded"]) / len(bef)) * 100.0, 1)
            aft_succ_pct = round((sum(1 for x in aft if x["succeeded"]) / len(aft)) * 100.0, 1)
            succ_delta_pp = round(aft_succ_pct - bef_succ_pct, 1)
            if row_sufficient:
                weighted_succ_delta.append((succ_delta_pp, pair_weight))

            comparisons.append({
                "domain_key": dom_key,
                "provider": prov_key,
                "model_id": model_key,
                "before_count": len(bef),
                "after_count": len(aft),
                "sample_count": len(bef) + len(aft),
                "sufficient_sample": row_sufficient,
                "before_avg_duration_ms": bef_med_dur,
                "after_avg_duration_ms": aft_med_dur,
                "duration_saved_ms": dur_delta_ms if row_sufficient else None,
                "duration_saved_pct": dur_saved_pct if row_sufficient else None,
                "before_avg_tokens": bef_med_tok,
                "after_avg_tokens": aft_med_tok,
                "before_avg_cached_tokens": bef_med_cached,
                "after_avg_cached_tokens": aft_med_cached,
                "before_avg_uncached_tokens": bef_med_uncached,
                "after_avg_uncached_tokens": aft_med_uncached,
                "token_saved_count": tok_delta if row_sufficient else None,
                "token_saved_pct": tok_saved_pct if row_sufficient else None,
                "before_avg_tool_calls": bef_med_tools,
                "after_avg_tool_calls": aft_med_tools,
                "tool_calls_saved": tool_delta if row_sufficient else None,
                "before_success_rate_pct": bef_succ_pct,
                "after_success_rate_pct": aft_succ_pct,
                "success_rate_delta_pp": succ_delta_pp if row_sufficient else None,
            })

        comparison_sample_count = sum(int(c["sample_count"]) for c in comparisons)
        sufficient_sample = any(bool(c["sufficient_sample"]) for c in comparisons)
        sufficient = sufficient_sample
        overall_succ_pct = round((succ_eps / decided_eps) * 100.0, 1) if decided_eps > 0 else None
        avg_ep_dur = round(float(statistics.median(dur_vals_all)), 1) if dur_vals_all else None

        return {
            "sufficient_data": sufficient,
            "sufficient_sample": sufficient_sample,
            "comparison_sample_count": comparison_sample_count,
            "min_samples_per_group": min_n,
            "min_reliable_samples": MIN_RELIABLE_AB_SAMPLES,
            "message_tr": (
                f"{sum(1 for c in comparisons if c['sufficient_sample'])} görev alanı/sağlayıcı/model grubunda "
                f"gerçek önce/sonra ölçümü karşılaştırıldı ({comparison_sample_count} örneklem)."
                if sufficient_sample
                else "Dersli ve derssiz görevlerin büyüklüğü çok farklı; hız sonucu çıkarılmadı" if incomparable_groups
                else "Yeterli karşılaştırma verisi henüz oluşmadı"
            ),
            "sufficient_sample_message_tr": (
                f"Aynı alandan {comparison_sample_count} görev karşılaştırıldı; görevler birebir aynı değildir."
                if sufficient_sample
                else "Yeterli eşdeğer karşılaştırma verisi henüz yok"
            ),
            "duration_saved_ms": _weighted_avg(weighted_dur_ms, digits=1) if sufficient_sample else None,
            "duration_saved_pct": _weighted_avg(weighted_dur_pct, digits=1) if sufficient_sample else None,
            "token_saved_count": _weighted_avg(weighted_tok_delta, digits=1) if sufficient_sample else None,
            "token_saved_pct": _weighted_avg(weighted_tok_pct, digits=1) if sufficient_sample else None,
            "tool_calls_saved": _weighted_avg(weighted_tool_delta, digits=2) if sufficient_sample else None,
            "success_rate_delta_pp": _weighted_avg(weighted_succ_delta, digits=1) if sufficient_sample else None,
            "comparisons": comparisons,
            "incomparable_groups": incomparable_groups,
            "total_episodes": total_eps,
            "verified_episodes": verified_eps,
            "overall_success_count": succ_eps,
            "overall_decided_count": decided_eps,
            "excluded_non_terminal_count": excluded_non_terminal_count,
            "user_corrected_count": user_corrected_count,
            "overall_success_rate_pct": overall_succ_pct,
            "avg_episode_duration_ms": avg_ep_dur,
            "total_input_tokens": tot_in_tok,
            "total_cached_tokens": tot_cached_tok,
            "total_cached_input_tokens": tot_cached_tok,
            "total_uncached_input_tokens": tot_uncached_tok,
            "total_output_tokens": tot_out_tok,
            "total_effective_tokens": tot_uncached_tok + tot_out_tok,
            "lessons_active": les_active,
            "lessons_disabled": les_disabled,
            "lessons_used": les_used,
            "skills_active": sk_active,
            "stale_lessons_count": len(stale_list),
            "cleanable_stale_count": sum(1 for x in stale_list if x.get("cleanable")),
        }

    # ---- Legacy OperationalMemoryStore Read-Only Idempotent Migration ----

    def migrate_from_operational_memory_db(self, legacy_db_path: Path) -> int:
        legacy_path = Path(legacy_db_path)
        if not legacy_path.is_file():
            return 0
        migrated = 0
        con = sqlite3.connect(f"file:{legacy_path}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            rows = con.execute("SELECT * FROM operational_lessons").fetchall()
        except sqlite3.Error:
            return 0
        finally:
            con.close()
        from ..plain_turkish import humanize_capability
        for r in rows:
            kind_s = str(r["kind"])
            scope_s = str(r["scope_key"])
            cap_tr = humanize_capability(scope_s)
            cap_cap = (cap_tr[0].upper() + cap_tr[1:]) if cap_tr else "İlgili işlem"
            if kind_s == "alternative_strategy":
                nice_title = f"{cap_cap} için alternatif yöntem"
            elif kind_s == "app_limitation":
                nice_title = f"{cap_cap} sınırlaması"
            elif kind_s == "tool_error":
                nice_title = f"{cap_cap}: karşılaşılan hata"
            else:
                nice_title = f"{cap_cap} için çalışma yöntemi"
            res = self.upsert_lesson(
                kind=kind_s,
                scope_key=scope_s,
                title_tr=nice_title,
                lesson_tr=str(r["summary_tr"]),
                alternative_tr=str(r["alternative_tr"] or ""),
                source_origin="migrated_v0",
                provider_origin="shared",
                alpha_delta=max(1.0, float(r["success_count"] or 1)),
                beta_delta=float(r["failure_count"] or 0),
            )
            if res.get("ok"):
                migrated += 1
        return migrated

    # ---- Bundled Ready Skill Per-Profile State (Phase 6.8) ----

    def get_bundled_skill_states(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM bundled_skill_state").fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            out[str(r["slug"])] = {
                "slug": str(r["slug"]),
                "enabled": bool(r["enabled"]),
                "success_count": int(r["success_count"] or 0),
                "failure_count": int(r["failure_count"] or 0),
                "consecutive_failures": int(r["consecutive_failures"] or 0),
                "evolved_reason_tr": str(r["evolved_reason_tr"] or ""),
                "updated_at": float(r["updated_at"] or 0.0),
            }
        return out

    def set_bundled_skill_enabled(self, slug: str, enabled: bool) -> bool:
        clean = str(slug or "").strip().lower()
        if not clean:
            return False
        now = time.time()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO bundled_skill_state(slug, enabled, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET enabled=excluded.enabled, updated_at=excluded.updated_at
                """,
                (clean, 1 if enabled else 0, now),
            )
        return True

    def record_bundled_skill_outcome(self, slug: str, *, succeeded: bool) -> dict[str, Any]:
        clean = str(slug or "").strip().lower()
        if not clean:
            return {"ok": False, "reason": "Geçersiz beceri adı."}
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM bundled_skill_state WHERE slug = ?",
                (clean,),
            ).fetchone()
            enabled = bool(row["enabled"]) if row is not None else True
            succ = (int(row["success_count"] or 0) if row is not None else 0) + (1 if succeeded else 0)
            fail = (int(row["failure_count"] or 0) if row is not None else 0) + (0 if succeeded else 1)
            consec = 0 if succeeded else ((int(row["consecutive_failures"] or 0) if row is not None else 0) + 1)
            evolved_reason = str(row["evolved_reason_tr"] or "") if row is not None else ""
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO bundled_skill_state(
                        slug, enabled, success_count, failure_count,
                        consecutive_failures, evolved_reason_tr, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(slug) DO UPDATE SET
                        success_count=excluded.success_count,
                        failure_count=excluded.failure_count,
                        consecutive_failures=excluded.consecutive_failures,
                        updated_at=excluded.updated_at
                    """,
                    (clean, 1 if enabled else 0, succ, fail, consec, evolved_reason, now),
                )
        return {
            "ok": True,
            "slug": clean,
            "success_count": succ,
            "failure_count": fail,
            "consecutive_failures": consec,
        }

    def mark_bundled_skill_evolved(self, slug: str, *, reason_tr: str) -> None:
        clean = str(slug or "").strip().lower()
        if not clean:
            return
        now = time.time()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO bundled_skill_state(slug, enabled, evolved_reason_tr, updated_at)
                VALUES (?, 1, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    evolved_reason_tr=excluded.evolved_reason_tr,
                    consecutive_failures=0,
                    updated_at=excluded.updated_at
                """,
                (clean, str(reason_tr or "")[:240], now),
            )

    def clear_bundled_skill_evolution(self, slug: str) -> None:
        clean = str(slug or "").strip().lower()
        if not clean:
            return
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE bundled_skill_state SET evolved_reason_tr='', consecutive_failures=0, updated_at=? WHERE slug=?",
                (time.time(), clean),
            )

    # ---- Summary Counts ----

    def summary_counts(self) -> dict[str, int]:
        with self._lock:
            ep = self._conn.execute("SELECT COUNT(*) FROM learning_episodes").fetchone()[0]
            les_active = self._conn.execute(
                "SELECT COUNT(*) FROM learned_lessons WHERE status = 'active' AND superseded_by = ''"
            ).fetchone()[0]
            les_cand = self._conn.execute(
                "SELECT COUNT(*) FROM learned_lessons WHERE status = 'candidate' AND superseded_by = ''"
            ).fetchone()[0]
            les_quar = self._conn.execute(
                "SELECT COUNT(*) FROM learned_lessons WHERE status = 'quarantined'"
            ).fetchone()[0]
            les_disabled = self._conn.execute(
                "SELECT COUNT(*) FROM learned_lessons WHERE status = 'disabled' AND superseded_by = ''"
            ).fetchone()[0]
            sk_active = self._conn.execute(
                "SELECT COUNT(*) FROM learned_skills WHERE status = 'active' AND provider_origin <> 'bundled_evolved'"
            ).fetchone()[0]
            sk_cand = self._conn.execute(
                "SELECT COUNT(*) FROM learned_skills WHERE status = 'candidate' AND provider_origin <> 'bundled_evolved'"
            ).fetchone()[0]
            sk_bundled_evolved = self._conn.execute(
                "SELECT COUNT(*) FROM learned_skills WHERE status = 'active' AND provider_origin = 'bundled_evolved'"
            ).fetchone()[0]
            sk_bundled_disabled = self._conn.execute(
                "SELECT COUNT(*) FROM bundled_skill_state WHERE enabled = 0"
            ).fetchone()[0]
            desk_prof = self._conn.execute("SELECT COUNT(*) FROM desktop_method_profiles").fetchone()[0]
            guard_prof = self._conn.execute("SELECT COUNT(*) FROM guardian_behavior_profiles").fetchone()[0]
            prop_wait = self._conn.execute(
                "SELECT COUNT(*) FROM improvement_proposals WHERE status = 'verified_awaiting_owner'"
            ).fetchone()[0]
            res_runs = self._conn.execute("SELECT COUNT(*) FROM autonomous_research_runs").fetchone()[0]
            return {
                "episodes": int(ep),
                "lessons_active": int(les_active),
                "lessons_candidate": int(les_cand),
                "lessons_disabled": int(les_disabled),
                "lessons_quarantined": int(les_quar),
                "skills_active": int(sk_active),
                "skills_candidate": int(sk_cand),
                "skills_bundled_evolved": int(sk_bundled_evolved),
                "skills_bundled_disabled": int(sk_bundled_disabled),
                "profiles_total": int(desk_prof + guard_prof),
                "desktop_profiles": int(desk_prof),
                "guardian_profiles": int(guard_prof),
                "proposals_awaiting": int(prop_wait),
                "research_runs": int(res_runs),
                "review_badge": int(les_quar + sk_cand + prop_wait),
            }

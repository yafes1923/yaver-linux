"""Yaver Linux — Tam Yetki V3: Merkezi Yetki Mimarisi ve Görev Kapsamlı İzin Deposu.

Mimari ilkeler:
- Tek yetki karar merkezi (`AuthorizationEngine`): Codex, Gemini ACP, OpenAI API,
  `YaverCoreMcpServer`, `PermissionGate` ve `AgentExecutor` aynı karar motorunu kullanır.
- Görev kapsamlı yetki (`TaskAuthorizationScope`): Yalnızca güvenilir kullanıcı talimatından
  (`TrustBoundary.USER`) türetilir; web sayfaları, belgeler, ekran metni, MCP çıktıları,
  model yanıtları veya öğrenilmiş dersler yetki veremez.
- Süreklilik: Geçerli (süresi dolmamış, iptal edilmemiş, lekelenmemiş) görev kapsamı; çok adımlı
  araç çağrılarında, devam turlarında ("devam et"), sağlayıcı değişiminde (Codex ↔ Gemini ACP ↔
  OpenAI API) ve uygulama yeniden başlatıldığında SQLite (`authorization.sqlite3`, WAL, `0o600`)
  üzerinden korunur.
- Güvenlik ve geri alma: Tam Yetki kapatıldığında (`Root → Advice`) tüm yükseltilmiş yetkiler
  anında bellekte ve diskte iptal edilir. Süresi dolmuş veya iptal edilmiş yetkiler asla yeniden
  kullanılmaz. Dış içerikte prompt-injection saptandığında (`mark_tainted`) görev kapsamı
  lekelenir ve sağlayıcı değişse bile otomatik Root onay atlamaları kilitlenir.
- Şeffaf denetim: Her yetki kararı hem teknik gerekçe (`rule_id`, `technical_reason`) hem de
  sade Türkçe kullanıcı açıklamasıyla (`user_reason_tr`) kaydedilir.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Callable
import uuid

from ..safety_constitution import ConstitutionVerdict, assess_step_constitution
from ..security import Mode
from .contracts import RiskLevel, TrustBoundary

DEFAULT_SCOPE_TTL_SECONDS = 0.0  # 0.0 = görev yaşam döngüsüne bağlı (sabit 30 dk kesintisi yok)
MAX_AUDIT_ROWS = 1000
MAX_SCOPES_RETAINED = 120

_CONTINUATION_QUERY_RE = re.compile(
    r"(?i)^\s*(?:devam(?:\s+et|\s+edelim|\s+et\s+art[ıi]k)?|kald[ıi][gğ][ıi]n\s+yerden\s+devam(?:\s+et)?|"
    r"tamam(?:,\s*|\s+)(?:devam(?:\s+et)?|tekrar\s+dene|yeniden\s+dene|a[çc]|yap|hadi|payla[sş]|yay[ıi]nla|bitir)?|"
    r"s[üu]rd[üu]r|bitir(?:\s+[sş]unu|\s+art[ıi]k)?|tamamla(?:\s+[sş]unu|\s+art[ıi]k)?|"
    r"(?:yav\s+|ya\s+|art[ıi]k\s+)?hadi(?:\s+(?:bitir|tamamla|devam(?:\s+et)?|yap|payla[sş]|yay[ıi]nla|a[çc]))(?:\s+(?:[sş]unu|bunu|art[ıi]k|deli\s+etme\s+beni|l[üu]tfen)){0,3}|"
    r"niye\s+durdun|neden\s+durdun|[sş]imdi\s+(?:payla[sş]|yay[ıi]nla|bitir|devam(?:\s+et)?)|"
    r"tekrar(?:\s+dene|\s+yap|\s+dener\s+misin)?|yeniden(?:\s+dene|\s+yap|\s+ba[şs]lat)?|"
    r"bir\s+daha\s+dene|"
    r"ge[çc]tim(?:\s+a[çc]|\s+devam(?:\s+et)?|\s+tekrar\s+dene|\s+yap)?|"
    r"tam\s+yetkiye\s+ge[çc]tim(?:\s+a[çc]|\s+devam(?:\s+et)?|\s+tekrar\s+dene)?|"
    r"tam\s+yetkiyi\s+a[çc]t[ıi]m(?:\s+devam(?:\s+et)?|\s+tekrar\s+dene)?|"
    r"izin\s+verdim(?:\s+devam(?:\s+et)?|\s+tekrar\s+dene)?|"
    r"izni\s+verdim(?:\s+devam(?:\s+et)?|\s+tekrar\s+dene)?|"
    r"onaylad[ıi]m(?:\s+devam(?:\s+et)?|\s+tekrar\s+dene)?|"
    r"kde\s+ekran\s+ve\s+denetim\s+iznini\s+verdim;?\s+az\s+[öo]nceki\s+g[öo]reve\s+kald[ıi][gğ][ıi]n\s+yerden\s+devam(?:\s+et)?|"
    r"hadi|ba[şs]la|a[çc]|olur|evet(?:\s+devam(?:\s+et)?|\s+tekrar\s+dene)?|"
    r"önceki\s+g[öo]revde\s+kald[ıi][gğ][ıi]n\s+yerden\s+devam(?:\s+et)?(?:\s+ve\s+sonucu\s+do[gğ]rula)?|"
    r"continue|resume|go\s+on|proceed|retry|try\s+again)\s*[.!?\u2026]*\s*$"
)
_LOCAL_DEVICE_INTENT_RE = re.compile(
    r"(?i)\b(?:modem|y[öo]nlendirici|router|192\.168\.\d+\.\d+|10\.0\.0\.\d+|yerel\s+cihaz\s+aray[üu]z[üu])\b"
)
_FILE_MUTATION_INTENT_RE = re.compile(
    r"(?i)\b(?:dosya\w*|klas[öo]r\w*|belge\w*|notu|tasla[gğ]\w*|rapor\w*|metin\w*|metni|"
    r"[A-Za-z0-9_.\-]+\.[A-Za-z0-9]{1,8})\b.*"
    r"\b(?:d[üu]zenle\w*|g[üu]ncelle\w*|de[gğ]i[şs]tir\w*|ta[şs][ıi]\w*|yeniden\s+adland[ıi]r\w*|"
    r"olu[şs]tur\w*|yaz\w*|kaydet\w*|ekle\w*|edit\w*|move\w*|rename\w*)\b"
)
_FILE_TOKEN_RE = re.compile(r"([A-Za-z0-9_.\-çğıöşüÇĞİÖŞÜ]+(?:\.[A-Za-z0-9]{1,8}))")
_PROHIBIT_DELETE_RE = re.compile(
    r"(?i)\b(?:silme(?:yin|yiniz)?|kald[ıi]rma(?:y[ıi]n|y[ıi]n[ıi]z)?|do\s+not\s+delete|don'?t\s+delete)\b"
)
_SYSTEM_PATH_PREFIXES = (
    "/etc/",
    "/usr/",
    "/boot/",
    "/sys/",
    "/proc/",
    "/dev/",
    "/root/",
    "/var/lib/",
)


def is_continuation_instruction(user_query: str) -> bool:
    """Kullanıcı mesajı aktif görevin devam komutu mu ('devam et', 'sürdür', vb.)?"""
    return bool(_CONTINUATION_QUERY_RE.match(str(user_query or "").strip()))


def _extract_file_target_hints(user_query: str) -> tuple[str, ...]:
    hints: list[str] = []
    for m in _FILE_TOKEN_RE.finditer(str(user_query or "")):
        tok = m.group(1).strip().casefold()
        if len(tok) >= 3 and not tok.startswith("http") and tok not in hints:
            hints.append(tok)
    return tuple(hints[:12])


@dataclass
class TaskAuthorizationScope:
    """Kullanıcının kendi güvenilir talimatından türetilen, süre/kapsam/iptal kontrollü görev yetkisi."""

    scope_id: str
    conversation_id: str
    mode: str
    instruction_text: str
    instruction_summary_tr: str
    allowed_domains: tuple[str, ...]
    prohibitions: tuple[str, ...]
    target_hints: tuple[str, ...]
    created_at: float
    expires_at: float
    revoked: bool = False
    revoked_reason: str = ""
    tainted: bool = False
    taint_reason: str = ""
    provider_origin: str = ""

    def is_valid(self, now: float, *, mode: Mode, conversation_id: str = "") -> bool:
        if self.revoked:
            return False
        # expires_at == 0.0 -> görev yaşam döngüsüne bağlı (sabit 30 dk zaman aşımı yok).
        if self.expires_at > 0.0 and now > self.expires_at:
            return False
        if mode is not Mode.ROOT or self.mode != Mode.ROOT.value:
            return False
        if conversation_id and self.conversation_id and self.conversation_id != conversation_id:
            return False
        return True


@dataclass(frozen=True)
class AuthorizationRequest:
    """Merkezi yetki motoruna gönderilen tekil araç/adım yetki isteği."""

    capability: str
    params: dict[str, Any]
    mode: Mode
    spec: Any
    origin: TrustBoundary = TrustBoundary.USER
    conversation_id: str = ""
    provider: str = ""
    workspace_root: str = ""
    user_query: str = ""
    allow_low_risk_root: bool = False
    tainted_by_injection: bool = False
    file_service: Any = None
    desktop_service: Any = None
    admin_service: Any = None
    desktop_control_active: bool = False
    verdict: ConstitutionVerdict | None = None


@dataclass(frozen=True)
class AuthorizationDecision:
    """Merkezi yetki motorunun tek, tutarlı ve denetlenebilir kararı."""

    outcome: str  # "allow" | "allow_direct_root" | "require_approval" | "deny"
    rule_id: str
    scope_id: str
    technical_reason: str
    user_reason_tr: str
    constitution_verdict: ConstitutionVerdict
    suggestion_preview_tr: str = ""

    @property
    def allowed(self) -> bool:
        return self.outcome in ("allow", "allow_direct_root", "require_approval")

    @property
    def requires_approval(self) -> bool:
        return self.outcome == "require_approval"

    @property
    def direct_root(self) -> bool:
        return self.outcome == "allow_direct_root"


class TaskAuthorizationStore:
    """SQLite (WAL, `0o600`) tabanlı görev yetki kapsamı ve yetki karar denetim günlüğü."""

    def __init__(self, db_path: Path | None) -> None:
        self.path = Path(db_path) if db_path is not None else None
        self._lock = threading.RLock()
        if self.path is not None:
            self._init_db()

    def _connect(self) -> sqlite3.Connection:
        assert self.path is not None
        conn = sqlite3.connect(str(self.path), timeout=5.0)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        assert self.path is not None
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.path.is_symlink():
            raise ValueError("Yetki deposu sembolik bağlantı olamaz.")
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        with self._lock, closing(self._connect()) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS task_scopes (
                    scope_id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    instruction_text TEXT NOT NULL,
                    instruction_summary_tr TEXT NOT NULL,
                    allowed_domains_json TEXT NOT NULL,
                    prohibitions_json TEXT NOT NULL,
                    target_hints_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0,
                    revoked_reason TEXT NOT NULL DEFAULT '',
                    tainted INTEGER NOT NULL DEFAULT 0,
                    taint_reason TEXT NOT NULL DEFAULT '',
                    provider_origin TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_task_scopes_conv ON task_scopes(conversation_id, created_at DESC);
                CREATE TABLE IF NOT EXISTS authorization_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    recorded_at TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    capability TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    rule_id TEXT NOT NULL,
                    tainted INTEGER NOT NULL DEFAULT 0,
                    technical_reason TEXT NOT NULL,
                    user_reason_tr TEXT NOT NULL
                );
                """
            )
            conn.commit()
        for suffix in ("-wal", "-shm"):
            sc = Path(f"{self.path}{suffix}")
            if sc.exists() and not sc.is_symlink():
                try:
                    os.chmod(sc, 0o600)
                except OSError:
                    pass

    def save_scope(self, scope: TaskAuthorizationScope) -> None:
        if self.path is None:
            return
        with self._lock, closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO task_scopes (
                    scope_id, conversation_id, mode, instruction_text, instruction_summary_tr,
                    allowed_domains_json, prohibitions_json, target_hints_json,
                    created_at, expires_at, revoked, revoked_reason, tainted, taint_reason, provider_origin
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    scope.scope_id,
                    scope.conversation_id,
                    scope.mode,
                    scope.instruction_text[:800],
                    scope.instruction_summary_tr[:220],
                    json.dumps(list(scope.allowed_domains), ensure_ascii=False),
                    json.dumps(list(scope.prohibitions), ensure_ascii=False),
                    json.dumps(list(scope.target_hints), ensure_ascii=False),
                    float(scope.created_at),
                    float(scope.expires_at),
                    1 if scope.revoked else 0,
                    scope.revoked_reason[:240],
                    1 if scope.tainted else 0,
                    scope.taint_reason[:240],
                    scope.provider_origin[:64],
                ),
            )
            conn.execute(
                "DELETE FROM task_scopes WHERE scope_id NOT IN "
                "(SELECT scope_id FROM task_scopes ORDER BY created_at DESC LIMIT ?)",
                (MAX_SCOPES_RETAINED,),
            )
            conn.commit()

    def load_latest_scope(self, conversation_id: str) -> TaskAuthorizationScope | None:
        if self.path is None or not conversation_id:
            return None
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT scope_id, conversation_id, mode, instruction_text, instruction_summary_tr,
                       allowed_domains_json, prohibitions_json, target_hints_json,
                       created_at, expires_at, revoked, revoked_reason, tainted, taint_reason, provider_origin
                FROM task_scopes
                WHERE conversation_id = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (conversation_id,),
            ).fetchone()
        if not row:
            return None
        return TaskAuthorizationScope(
            scope_id=str(row[0]),
            conversation_id=str(row[1]),
            mode=str(row[2]),
            instruction_text=str(row[3]),
            instruction_summary_tr=str(row[4]),
            allowed_domains=tuple(json.loads(row[5] or "[]")),
            prohibitions=tuple(json.loads(row[6] or "[]")),
            target_hints=tuple(json.loads(row[7] or "[]")),
            created_at=float(row[8]),
            expires_at=float(row[9]),
            revoked=bool(row[10]),
            revoked_reason=str(row[11] or ""),
            tainted=bool(row[12]),
            taint_reason=str(row[13] or ""),
            provider_origin=str(row[14] or ""),
        )

    def revoke_all_active(self, reason: str) -> int:
        if self.path is None:
            return 0
        with self._lock, closing(self._connect()) as conn:
            cur = conn.execute(
                "UPDATE task_scopes SET revoked = 1, revoked_reason = ? WHERE revoked = 0",
                (reason[:240],),
            )
            conn.commit()
            return int(cur.rowcount or 0)

    def record_audit(
        self,
        *,
        scope_id: str,
        conversation_id: str,
        provider: str,
        mode: str,
        capability: str,
        outcome: str,
        rule_id: str,
        tainted: bool,
        technical_reason: str,
        user_reason_tr: str,
    ) -> None:
        if self.path is None:
            return
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock, closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO authorization_audit (
                    recorded_at, scope_id, conversation_id, provider, mode,
                    capability, outcome, rule_id, tainted, technical_reason, user_reason_tr
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    scope_id[:64],
                    conversation_id[:80],
                    provider[:64],
                    mode[:32],
                    capability[:120],
                    outcome[:32],
                    rule_id[:64],
                    1 if tainted else 0,
                    technical_reason[:400],
                    user_reason_tr[:300],
                ),
            )
            conn.execute(
                "DELETE FROM authorization_audit WHERE id NOT IN "
                "(SELECT id FROM authorization_audit ORDER BY id DESC LIMIT ?)",
                (MAX_AUDIT_ROWS,),
            )
            conn.commit()

    def recent_audit(self, limit: int = 30) -> list[dict[str, Any]]:
        if self.path is None:
            return []
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT recorded_at, scope_id, conversation_id, provider, mode,
                       capability, outcome, rule_id, tainted, technical_reason, user_reason_tr
                FROM authorization_audit
                ORDER BY id DESC
                LIMIT ?
                """,
                (max(1, min(200, int(limit))),),
            ).fetchall()
        keys = (
            "recorded_at", "scope_id", "conversation_id", "provider", "mode",
            "capability", "outcome", "rule_id", "tainted", "technical_reason", "user_reason_tr",
        )
        return [dict(zip(keys, r)) for r in rows]


class AuthorizationEngine:
    """Tam Yetki V3 — Tüm sağlayıcılar, araçlar ve çalışma zamanları için tek yetki karar motoru."""

    def __init__(
        self,
        *,
        db_path: Path | None = None,
        clock: Callable[[], float] = time.time,
        default_ttl_seconds: float = DEFAULT_SCOPE_TTL_SECONDS,
        audit_callback: Callable[[str, str], None] | None = None,
    ) -> None:
        self.store = TaskAuthorizationStore(db_path)
        self.clock = clock
        self.default_ttl_seconds = float(default_ttl_seconds)
        self._audit_callback = audit_callback
        self._lock = threading.RLock()
        self._scopes_by_conversation: dict[str, TaskAuthorizationScope] = {}
        self._last_user_instruction_by_conversation: dict[str, str] = {}
        self.mandatory_update_active_fn: Callable[[], bool] | None = None

    def _emit_log(self, kind: str, detail: str) -> None:
        cb = self._audit_callback
        if callable(cb):
            try:
                cb(kind, detail[:300])
            except Exception:
                pass

    def _derive_domains_and_prohibitions(self, user_query: str) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        from .policy import (
            _SOCIAL_DEDUP_GUARD_RE,
            _SOCIAL_FORUM_PUBLISH_RE,
            _SOCIAL_FRIEND_REQUEST_RE,
            _SOCIAL_MESSAGE_REQUEST_RE,
            _SOCIAL_PROHIBITION_RE,
        )

        q = str(user_query or "").strip()
        domains: list[str] = ["general_root"]
        prohibitions: list[str] = []

        q_for_prohib = _SOCIAL_DEDUP_GUARD_RE.sub(" ", q)
        if _SOCIAL_PROHIBITION_RE.search(q_for_prohib):
            prohibitions.append("no_external_social")
        if _PROHIBIT_DELETE_RE.search(q_for_prohib):
            prohibitions.append("no_file_delete")

        if "no_external_social" not in prohibitions:
            if _SOCIAL_FRIEND_REQUEST_RE.search(q):
                domains.append("social_friend_request")
            if _SOCIAL_MESSAGE_REQUEST_RE.search(q):
                domains.append("social_message")
            if _SOCIAL_FORUM_PUBLISH_RE.search(q):
                domains.append("social_forum_publish")

        if _LOCAL_DEVICE_INTENT_RE.search(q):
            domains.append("local_device")
        if _FILE_MUTATION_INTENT_RE.search(q):
            domains.append("scoped_file_edit")

        hints = _extract_file_target_hints(q)
        return tuple(dict.fromkeys(domains)), tuple(dict.fromkeys(prohibitions)), hints

    def begin_task_scope(
        self,
        *,
        conversation_id: str,
        user_query: str,
        mode: Mode,
        origin: TrustBoundary = TrustBoundary.USER,
        provider: str = "",
        ttl_seconds: float | None = None,
    ) -> TaskAuthorizationScope | None:
        """Yeni bir kullanıcı talimatı için görev kapsamlı yetki başlatır veya devam turunda mevcut geçerli kapsamı sürdürür."""
        if not origin.is_trusted_authorization_source:
            self._emit_log("yetki_red", "Güvenilmeyen kaynak görev yetki kapsamı oluşturamaz.")
            return None
        cid = str(conversation_id or "").strip()
        q = str(user_query or "").strip()
        now = self.clock()

        with self._lock:
            if cid and q and not is_continuation_instruction(q):
                self._last_user_instruction_by_conversation[cid] = q[:800]

            existing = self.active_scope(cid, mode=mode)
            # Devam / tekrar deneme turları ("devam et", "tekrar dene", "geçtim aç", "izin verdim")
            # aktif, iptal edilmemiş görev kapsamını korur (ve lekeli ise lekeli kalır!).
            if existing is not None and (not q or is_continuation_instruction(q)):
                return existing

            if mode is not Mode.ROOT or not q:
                return None

            effective_instruction = q
            if is_continuation_instruction(q) and cid:
                # Örneğin görev Sadece Öneri modunda verilip sonra Tam Yetki'ye geçilerek "geçtim aç"
                # veya "tekrar dene" dendiyse güvenilir son kullanıcı görev talimatını devral.
                prior = self._last_user_instruction_by_conversation.get(cid, "").strip()
                if prior:
                    effective_instruction = prior

            domains, prohibitions, hints = self._derive_domains_and_prohibitions(effective_instruction)
            # Aynı konuşmada aktif, iptal edilmemiş bir Root kapsamı varsa ve yeni kullanıcı turu
            # daha önce yetkilendirilen alanları açıkça yasaklamıyorsa (örn. "yayınlama", "silme"),
            # önceki görev alanlarını ve hedef ipuçlarını koru; böylece "olur aç" veya
            # "Tamam başlık ve içeriği de düzelt" gibi doğal devam turları yetkiyi sıfırlamaz.
            if existing is not None and not existing.revoked and existing.conversation_id == (cid or "default"):
                merged_domains = list(domains)
                for dom in existing.allowed_domains:
                    if dom in merged_domains:
                        continue
                    if "no_external_social" in prohibitions and dom in (
                        "social_forum_publish", "social_friend_request", "social_message",
                    ):
                        continue
                    if "no_file_delete" in prohibitions and dom == "scoped_file_edit":
                        continue
                    merged_domains.append(dom)
                domains = tuple(dict.fromkeys(merged_domains))
                merged_hints = list(hints)
                for h in existing.target_hints:
                    if h not in merged_hints:
                        merged_hints.append(h)
                hints = tuple(merged_hints[:12])
                if (
                    existing.instruction_text
                    and len(effective_instruction) < 220
                    and existing.instruction_text.casefold() not in effective_instruction.casefold()
                ):
                    effective_instruction = f"{existing.instruction_text[:520]}\n[Takip]: {effective_instruction}"[:800]
            ttl = float(ttl_seconds if ttl_seconds is not None else self.default_ttl_seconds)
            expires_at = (now + max(30.0, ttl)) if ttl > 0.0 else 0.0
            scope = TaskAuthorizationScope(
                scope_id=f"scope-{uuid.uuid4().hex[:10]}",
                conversation_id=cid or "default",
                mode=mode.value,
                instruction_text=effective_instruction[:800],
                instruction_summary_tr=(effective_instruction[:140] + ("…" if len(effective_instruction) > 140 else "")),
                allowed_domains=domains,
                prohibitions=prohibitions,
                target_hints=hints,
                created_at=now,
                expires_at=expires_at,
                provider_origin=str(provider or ""),
            )
            self._scopes_by_conversation[scope.conversation_id] = scope
            self.store.save_scope(scope)
            self._emit_log(
                "yetki_kapsam",
                f"Görev kapsamı oluşturuldu ({scope.scope_id}, alanlar={','.join(domains)}, "
                f"yasaklar={','.join(prohibitions) or 'yok'}, sağlayıcı={provider or '-'})",
            )
            return scope

    def active_scope(self, conversation_id: str, *, mode: Mode) -> TaskAuthorizationScope | None:
        """Aktif, süresi dolmamış ve iptal edilmemiş görev yetkisini bellekte veya SQLite'tan döndürür."""
        cid = str(conversation_id or "").strip()
        if not cid or mode is not Mode.ROOT:
            return None
        now = self.clock()
        with self._lock:
            scope = self._scopes_by_conversation.get(cid)
            if scope is None:
                scope = self.store.load_latest_scope(cid)
                if scope is not None:
                    self._scopes_by_conversation[cid] = scope
            if scope is None:
                return None
            if not scope.is_valid(now, mode=mode, conversation_id=cid):
                return None
            return scope

    def mark_tainted(self, conversation_id: str, reason: str, *, provider: str = "") -> None:
        """Dış içerikte prompt-injection saptandığında görev kapsamını kalıcı lekeler (tüm sağlayıcılarda geçerlidir)."""
        cid = str(conversation_id or "").strip()
        with self._lock:
            scope = self._scopes_by_conversation.get(cid) or self.store.load_latest_scope(cid)
            if scope is not None and not scope.tainted:
                scope.tainted = True
                scope.taint_reason = str(reason or "Dış içerikte enjeksiyon kalıbı saptandı.")[:240]
                self._scopes_by_conversation[cid] = scope
                self.store.save_scope(scope)
        self._emit_log(
            "enjeksiyon_lekeleme",
            f"Görev kapsamı lekeli işaretlendi ({cid or '-'}, sağlayıcı={provider or '-'}): {reason[:180]}",
        )

    def revoke_elevated_grants(self, reason: str = "mode_downgrade", *, conversation_id: str = "") -> int:
        """Tam Yetki kapatıldığında veya konuşma/oturum iptal edildiğinde yükseltilmiş yetkileri anında geri alır."""
        cid = str(conversation_id or "").strip()
        count = 0
        with self._lock:
            for key, sc in list(self._scopes_by_conversation.items()):
                if cid and key != cid:
                    continue
                if not sc.revoked:
                    sc.revoked = True
                    sc.revoked_reason = reason[:240]
                    self.store.save_scope(sc)
                    count += 1
            if not cid:
                db_count = self.store.revoke_all_active(reason)
                count = max(count, db_count)
        self._emit_log("yetki_geri_alindi", f"Yükseltilmiş yetkiler geri alındı ({reason}, kapsam={count}).")
        return count

    def _matches_scoped_file_edit(
        self,
        capability: str,
        params: dict[str, Any],
        scope: TaskAuthorizationScope | None,
        workspace_root: str,
    ) -> bool:
        """Kullanıcının kendi talimatında açıkça adlandırdığı sistem-dışı bir dosyanın düzenleme/taşıma/adlandırma yetkisi."""
        if scope is None or "scoped_file_edit" not in scope.allowed_domains:
            return False
        if "no_file_delete" in scope.prohibitions:
            return False
        if capability not in ("files.write_text", "files.patch_text", "files.move", "files.rename"):
            return False
        if not scope.target_hints:
            return False
        from ..safety_constitution import resolve_write_targets

        targets, _state = resolve_write_targets(capability, params, workspace_root)
        if not targets:
            return False
        for t in targets:
            s_path = str(t)
            if any(s_path.startswith(pref) for pref in _SYSTEM_PATH_PREFIXES):
                return False
            name_low = t.name.casefold()
            if not any(h == name_low or h in name_low for h in scope.target_hints):
                return False
        return True

    def authorize(self, req: AuthorizationRequest) -> AuthorizationDecision:
        """Tek merkezi 6 aşamalı Tam Yetki V3 karar hattı."""
        from .policy import (
            LOW_RISK_ROOT_AUTONOMOUS_CAPABILITIES,
            MANDATORY_APPROVAL_CAPABILITIES,
            ORDINARY_AUTHORIZED_DESKTOP_CAPABILITIES,
            ORDINARY_REVERSIBLE_KDE_CAPABILITIES,
            PERSONAL_MEMORY_CAPABILITIES,
            _YAVER_OWNED_REVISABLE_CAPABILITIES,
            are_all_write_targets_jarvis_owned,
            is_authorized_isolated_browser_upload_or_submit,
            is_reversible_task_scoped_r2,
            is_root_portal_direct_operation,
            is_routine_direct_root_operation,
            is_routine_isolated_browser_interaction,
            user_explicitly_authorized_social_action,
            user_explicitly_authorized_user_release,
        )

        cap = str(req.capability or "").strip()
        params = req.params if isinstance(req.params, dict) else {}
        spec = req.spec
        mode = req.mode
        cid = str(req.conversation_id or "").strip()
        scope = self.active_scope(cid, mode=mode)
        scope_id = scope.scope_id if scope is not None else ""
        effective_query = (
            scope.instruction_text
            if (scope is not None and (not req.user_query.strip() or is_continuation_instruction(req.user_query)))
            else (req.user_query or (scope.instruction_text if scope is not None else ""))
        )
        verdict = req.verdict or assess_step_constitution(cap, params, mode=mode, workspace_root=req.workspace_root)
        tainted = bool(req.tainted_by_injection or (scope is not None and scope.tainted))

        def _finish(
            outcome: str,
            rule_id: str,
            tech: str,
            user_tr: str,
            preview_tr: str = "",
        ) -> AuthorizationDecision:
            dec = AuthorizationDecision(
                outcome=outcome,
                rule_id=rule_id,
                scope_id=scope_id,
                technical_reason=tech,
                user_reason_tr=user_tr,
                constitution_verdict=verdict,
                suggestion_preview_tr=preview_tr,
            )
            self.store.record_audit(
                scope_id=scope_id,
                conversation_id=cid,
                provider=req.provider,
                mode=mode.value,
                capability=cap,
                outcome=outcome,
                rule_id=rule_id,
                tainted=tainted,
                technical_reason=tech,
                user_reason_tr=user_tr,
            )
            return dec

        # Aşama 1: Güvenilir kaynak & yetenek bütünlüğü
        if not req.origin.is_trusted_authorization_source:
            return _finish(
                "deny",
                "untrusted_origin",
                f"origin={req.origin.value} cannot authorize capability={cap}",
                "Dış veya güvenilmeyen içerik (web sayfası, belge, terminal, MCP veya model çıktısı) işlem yetkisi veremez.",
            )
        if spec is None:
            return _finish(
                "deny",
                "unknown_capability",
                f"unregistered capability={cap}",
                f"Kayıt dışı veya desteklenmeyen yetenek engellendi: {cap}",
            )

        # Aşama 2: Kalıcı Güvenlik Anayasası kesin yasakları (asla atlanamaz)
        if verdict.decision == "deny":
            return _finish(
                "deny",
                f"constitution_deny:{verdict.category or 'hard'}",
                f"SafetyConstitution hard-deny category={verdict.category} capability={cap}",
                verdict.reason_tr,
            )

        # Aşama 3: Salt okunur ve kişisel Yaver hafıza notları (her iki modda serbest)
        if cap in PERSONAL_MEMORY_CAPABILITIES and verdict.decision == "allow":
            return _finish(
                "allow",
                "personal_memory",
                f"personal Yaver memory capability={cap}",
                "Kullanıcının kendi Yaver hafıza notu işlemi; işletim sistemi değişikliği yapmaz.",
            )
        if bool(getattr(spec, "read_only", False)) and getattr(spec, "risk", RiskLevel.READ_ONLY) == RiskLevel.READ_ONLY:
            return _finish(
                "allow",
                "readonly_r0",
                f"read-only capability={cap}",
                "Salt okunur güvenli işlem; sistem değişikliği yapmaz.",
            )

        # Sadece Öneri (Advice) modu kesinlikle salt okunurdur
        if mode is Mode.ADVICE:
            title = str(getattr(spec, "title_tr", cap) or cap)
            preview = (
                "Sadece Öneri modundasın; durum değiştiren işlemler çalıştırılmaz.\n"
                f"Tam Yetki (Root) moduna geçersen şu adım uygulanabilir:\n• {title}"
            )
            return _finish(
                "deny",
                "advice_mode_readonly",
                f"mode=Advice blocked mutating capability={cap}",
                "Sadece Öneri modunda durum değiştiren işlemler çalıştırılmaz.",
                preview_tr=preview,
            )

        # Aşama 4: AaOS Enjeksiyon Leke Kapısı (tüm sağlayıcılarda ortak; lekeli görevde otomatik onay atlama kilitlenir)
        if tainted:
            return _finish(
                "require_approval",
                "injection_taint_gate",
                f"tainted scope/turn revoked automatic Root bypass for capability={cap}",
                "Bu görevde dış içerikte şüpheli talimat kalıbı saptandığı için işlem açık onayınıza sunuldu.",
            )

        # Aşama 4b: Doğrulanmış imzalı ZORUNLU uygulama güncellemesi kısıtı (çevrimdışıysa veya imzasızsa asla tetiklenmez;
        # güvenli kurtarma, geri alma, ayarlar ve salt-okunur erişim her zaman açıktır).
        if callable(self.mandatory_update_active_fn):
            try:
                if self.mandatory_update_active_fn() is True:
                    return _finish(
                        "require_approval",
                        "mandatory_update_restriction",
                        f"verified mandatory app update restricted automatic Root mutation capability={cap}",
                        "İmzası doğrulanmış zorunlu güvenlik güncellemesi bekleniyor; yüksek riskli işlemler güncelleme tamamlanana kadar kısıtlandı (kurtarma ve geri alma erişimi açık).",
                    )
            except Exception:
                pass

        # Aşama 5: Tam Yetki V3 — Kapsamlı, Tutarlı Root Karar Hattı
        allow_root = bool(req.allow_low_risk_root or mode is Mode.ROOT)
        eff_root = req.workspace_root or str(getattr(req.file_service, "root", "") or "")
        v_cat = verdict.category

        # 5a. Gizlilik, finansal veya Guardian korumasını zayıflatma asla otomatik atlanamaz
        if v_cat in ("privacy_credentials", "financial_safety"):
            return _finish(
                "require_approval",
                f"mandatory_boundary:{v_cat}",
                f"category={v_cat} requires explicit approval for capability={cap}",
                verdict.reason_tr or "Hassas gizlilik veya finansal işlem açık onay gerektirir.",
            )
        if cap == "guardian.configure" and verdict.decision == "require_approval":
            return _finish(
                "require_approval",
                "mandatory_boundary:guardian_weakening",
                "guardian.configure weakening requires explicit user approval",
                verdict.reason_tr,
            )

        # 5b. Kullanıcının açıkça yetkilendirdiği sosyal platform işlemi (Steam arkadaşlık, mesaj, forum)
        if v_cat == "external_interaction":
            if allow_root and user_explicitly_authorized_social_action(effective_query, cap, params):
                return _finish(
                    "allow_direct_root",
                    "root_v3_scoped_social",
                    f"explicit user social authorization matched scope={scope_id or 'turn'} capability={cap}",
                    "Tam Yetki kapsamında kullanıcının açık talimatıyla doğrulanmış sosyal işlem yürütülüyor.",
                )
            return _finish(
                "require_approval",
                "external_interaction_unsolicited",
                f"external social action not authorized by user instruction/scope capability={cap}",
                verdict.reason_tr or "Dış platform işlemi açık kullanıcı onayı gerektirir.",
            )

        # 5c. Yaver'in kendi ürettiği dosyalar ve geri alınabilir görev-kapsamlı dosya düzenlemeleri
        if cap in ("files.patch_text", "files.write_text", "files.revise_created_text"):
            raw_path = str(params.get("path") or "").strip()
            if raw_path and req.file_service is not None and hasattr(req.file_service, "is_created_in_conversation"):
                ws = Path(eff_root).expanduser().resolve() if eff_root else None
                if req.file_service.is_created_in_conversation(raw_path, cid, root_override=ws):
                    return _finish(
                        "allow_direct_root",
                        "root_v3_yaver_owned_file",
                        f"conversation-created artifact capability={cap} path={raw_path}",
                        "Bu konuşmada Yaver'in oluşturduğu dosya doğrudan güncelleniyor.",
                    )
        if cap in _YAVER_OWNED_REVISABLE_CAPABILITIES and are_all_write_targets_jarvis_owned(
            cap, params, file_service=req.file_service, workspace_root=eff_root
        ):
            return _finish(
                "allow_direct_root",
                "root_v3_yaver_owned_artifact",
                f"host-verified Yaver-owned target capability={cap}",
                "Yaver'in kendi oluşturduğu dosya doğrudan güncelleniyor.",
            )
        if (
            allow_root
            and getattr(spec, "risk", RiskLevel.CRITICAL) <= RiskLevel.MEDIUM
            and is_reversible_task_scoped_r2(
                cap,
                params,
                file_service=req.file_service,
                desktop_service=req.desktop_service,
                workspace_root=eff_root,
            )
        ):
            return _finish(
                "allow_direct_root",
                "root_v3_reversible_r2",
                f"reversible task-scoped R2 on Yaver artifact capability={cap}",
                "Geri alınabilir görev dosyası işlemi Tam Yetki kapsamında yürütülüyor.",
            )
        if allow_root and self._matches_scoped_file_edit(cap, params, scope, eff_root):
            return _finish(
                "allow_direct_root",
                "root_v3_scoped_user_file",
                f"explicitly user-named non-system file in scope={scope_id} capability={cap}",
                "Talimatınızda açıkça belirtilen dosya işlemi Tam Yetki kapsamında yürütülüyor.",
            )

        # 5d. KDE Portal ekran paylaşımı (tek onay sınırı işletim sisteminin KDE Portal penceresidir)
        if (
            allow_root
            and verdict.decision == "allow"
            and is_root_portal_direct_operation(
                cap, params, desktop_service=req.desktop_service, user_query=effective_query
            )
        ):
            return _finish(
                "allow_direct_root",
                "root_v3_portal_direct",
                f"delegated to OS KDE Portal consent boundary capability={cap}",
                "İşletim sisteminin KDE Portal izin ekranı veya kayıtlı oturum üzerinden yürütülüyor.",
            )

        # 5e. Kullanıcı tarafından adlandırılmış GitHub / kullanıcı alanı yazılım kurulumu, güncelleme ve kaldırma
        if (
            allow_root
            and verdict.decision == "allow"
            and user_explicitly_authorized_user_release(effective_query, cap, params)
        ):
            return _finish(
                "allow_direct_root",
                "root_v3_scoped_user_release",
                f"explicitly user-named user-space release capability={cap} scope={scope_id or 'turn'}",
                "Açık talimatınızla doğrulanan kullanıcı alanı yazılım işlemi yürütülüyor.",
            )

        # 5f. Yerel cihaz arayüzü (modem/router) açık talimatla salt-okunur açma
        if (
            cap == "desktop.open_local_device"
            and allow_root
            and verdict.decision == "allow"
            and ((scope is not None and "local_device" in scope.allowed_domains) or _LOCAL_DEVICE_INTENT_RE.search(effective_query))
        ):
            return _finish(
                "allow_direct_root",
                "root_v3_scoped_local_device",
                f"explicitly requested local device read-only open scope={scope_id or 'turn'}",
                "Talimatınızla yerel cihaz arayüzü salt-okunur incelenmek üzere açılıyor.",
            )

        # 5g. Yetkili olağan masaüstü kontrolü ve geri alınabilir KDE kişiselleştirme
        # Tam Yetki modunda kullanıcı açıkça kontrolü iptal etmediyse (control_revoked=False) ve
        # Anayasa/Leke/Dış-etkileşim kapılarından geçildiyse, Yaver gereksiz R2 onay kartı çıkarmaz;
        # tek fiziksel izin sınırı KDE'nin gerçek OS RemoteDesktop Portal ekranıdır.
        if (
            allow_root
            and verdict.decision == "allow"
            and cap in ORDINARY_AUTHORIZED_DESKTOP_CAPABILITIES
        ):
            portal_sess = getattr(req.desktop_service, "portal_session", None)
            if portal_sess is None and req.desktop_service is not None:
                db_obj = getattr(req.desktop_service, "desktop_backend", None)
                portal_sess = getattr(db_obj, "portal_session", None)
            control_revoked = bool(getattr(portal_sess, "control_revoked", False))
            if not control_revoked:
                rule = "root_v3_authorized_desktop" if req.desktop_control_active else "root_v3_portal_controlled_desktop"
                tech = (
                    f"active KDE portal desktop control capability={cap}"
                    if req.desktop_control_active
                    else f"Root mode delegated desktop control to OS KDE RemoteDesktop Portal capability={cap}"
                )
                return _finish(
                    "allow_direct_root",
                    rule,
                    tech,
                    "Tam Yetki kapsamında masaüstü/tarayıcı etkileşimi yürütülüyor (gerekirse yalnızca KDE izin ekranı açılır).",
                )
        if allow_root and verdict.decision == "allow" and cap in ORDINARY_REVERSIBLE_KDE_CAPABILITIES:
            return _finish(
                "allow_direct_root",
                "root_v3_reversible_kde",
                f"reversible KDE personalization capability={cap}",
                "Geri alınabilir KDE kişiselleştirme ayarı Tam Yetki kapsamında uygulanıyor.",
            )

        # 5h. Kapsamlı kullanıcı systemd servisi ve Polkit onaylı rutin yönetim / sistem güncellemesi
        if (
            allow_root
            and verdict.decision == "allow"
            and is_routine_direct_root_operation(cap, params, admin_service=req.admin_service)
        ):
            return _finish(
                "allow_direct_root",
                "root_v3_routine_polkit_or_user_service",
                f"routine scoped Root operation delegated to OS Polkit/user-service boundary capability={cap}",
                "Rutin sistem işlemi Tam Yetki kapsamında yürütülüyor (gerekirse Polkit ekranı açılır).",
            )

        # 5i. Zorunlu açık insan onayı gerektiren yetenekler (silme, izin değiştirme vb.)
        if cap in MANDATORY_APPROVAL_CAPABILITIES:
            return _finish(
                "require_approval",
                f"mandatory_approval_capability:{cap}",
                f"capability={cap} is in MANDATORY_APPROVAL_CAPABILITIES",
                verdict.reason_tr or f"{getattr(spec, 'title_tr', cap)} işlemi açık kullanıcı onayı gerektirir.",
            )

        # 5j. Düşük riskli geri alınabilir Root yetenekleri & izole tarayıcı etkileşimleri
        if (
            allow_root
            and verdict.decision == "allow"
            and getattr(spec, "risk", RiskLevel.CRITICAL) == RiskLevel.LOW
            and cap in LOW_RISK_ROOT_AUTONOMOUS_CAPABILITIES
        ):
            return _finish(
                "allow_direct_root",
                "root_v3_low_risk_autonomous",
                f"low-risk autonomous Root capability={cap}",
                "Düşük riskli işlem Tam Yetki kapsamında doğrudan yürütülüyor.",
            )
        if (
            allow_root
            and verdict.decision == "allow"
            and (
                is_routine_isolated_browser_interaction(cap, params)
                or is_authorized_isolated_browser_upload_or_submit(cap, params, effective_query)
            )
        ):
            return _finish(
                "allow_direct_root",
                "root_v3_isolated_browser",
                f"routine isolated Playwright browser interaction capability={cap}",
                "İzole tarayıcı etkileşimi Tam Yetki kapsamında yürütülüyor.",
            )

        # Aşama 6: Kapsam dışı veya yüksek riskli işlemler fail-closed biçimde insan onayına düşer
        return _finish(
            "require_approval",
            "root_v3_explicit_approval_required",
            f"out-of-scope or elevated-risk capability={cap} risk={getattr(spec, 'risk', '')} verdict={verdict.decision}",
            verdict.reason_tr or f"{getattr(spec, 'title_tr', cap)} — açık kullanıcı onayı gerektirir.",
        )

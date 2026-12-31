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

import hashlib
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

from ..db_recovery import connect, ensure_private_file, open_or_recover, recovered_at
from ..sensitive_text import mask_tokens
from ..safety_constitution import ConstitutionVerdict, assess_step_constitution, equivalent_desktop_action
from ..security import Mode, PolicyError
from .boundaries import FOLLOW_UP_MARK
from .contracts import RiskLevel, TrustBoundary

LIMITS_LOST_TR = ("Yetki kaydı bozulup yenilendiği için bu sohbetin önceki sınırları bilinmiyor; "
                  "işlem açık onayınıza sunuldu.")
DEFAULT_SCOPE_TTL_SECONDS = 0.0  # 0.0 = görev yaşam döngüsüne bağlı (sabit 30 dk kesintisi yok)
MAX_AUDIT_ROWS = 1000
MAX_INSTRUCTION = 4000  # long requests name their files and limits late in the text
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
_FILE_TOKEN_RE = re.compile(r"([A-Za-z0-9_.\-çğıöşüÇĞİÖŞÜ]+(?:\.[A-Za-z0-9]{1,8}))")
_PROHIBIT_DELETE_RE = re.compile(
    r"(?i)\b(?:silme(?:yin|yiniz)?|kald[ıi]rma(?:y[ıi]n|y[ıi]n[ıi]z)?|do\s+not\s+delete|don'?t\s+delete)\b"
)
def is_continuation_instruction(user_query: str) -> bool:
    """Kullanıcı mesajı aktif görevin devam komutu mu ('devam et', 'sürdür', vb.)?"""
    return bool(_CONTINUATION_QUERY_RE.match(str(user_query or "").strip()))


_YES_RE = re.compile(r"(?i)^\s*(?:evet|olur|tamam|tabii?|onayl[ıi]yorum|onaylad[ıi]m|yes|ok(?:ay)?)\b")


def _confirmed_question(user_query: str, reply: str) -> str:
    """The question the owner just said yes to. It is part of the owner's instruction: "Bu iki dosyayı sileyim mi?" — "evet"."""
    if not _YES_RE.match(user_query) or not is_continuation_instruction(user_query):
        return ""
    asked = [x.strip() for x in re.findall(r"[^.!?\n]+\?", str(reply or ""))]
    return mask_tokens(asked[-1])[:400] if asked else ""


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
    source: str = ""  # empty = derive from origin/taint/user_query; NEVER blindly assumed 'user'
    exact_match: bool = True
    attachments: tuple[str, ...] = ()
    conversation_id: str = ""
    provider: str = ""
    workspace_root: str = ""
    user_query: str = ""
    tainted_by_injection: bool = False
    file_service: Any = None
    desktop_service: Any = None
    admin_service: Any = None
    target_reader: Any = None  # reads the real control a click would press
    verdict: ConstitutionVerdict | None = None
    said_at: float = 0.0  # when user_query was written, for words that are older than this moment (an automation)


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
            open_or_recover(self.path, self._init_db, "Görev yetkileri kaydı",
                            "Eski sohbetlerin devamında işlemler için onayınız istenecek.")

    def limits_lost(self, conversation_id: str) -> bool:
        """Kayıt bozulup yenilendi ve bu sohbetin önceki yasakları ile şüpheli içerik işareti artık okunamıyor."""
        # İşaret her seferinde dosyadan okunur: kurtarmayı bu arada başka bir Yaver süreci yapmış olabilir.
        return bool(conversation_id and self.path is not None and self.load_latest_scope(conversation_id) is None
                    and recovered_at(self.path))

    def _connect(self) -> sqlite3.Connection:
        assert self.path is not None
        conn = connect(self.path)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        assert self.path is not None
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.path.is_symlink():
            raise ValueError("Yetki deposu sembolik bağlantı olamaz.")
        ensure_private_file(self.path)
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
                CREATE TABLE IF NOT EXISTS owner_words (
                    conversation_id TEXT PRIMARY KEY,
                    updated_at REAL NOT NULL,
                    words_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS owner_standing_bans (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    said_at REAL NOT NULL,
                    conversation_id TEXT NOT NULL,
                    always INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    lifted_at REAL NOT NULL DEFAULT 0,
                    lifted_by TEXT NOT NULL DEFAULT ''
                );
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
                    scope.instruction_text[:MAX_INSTRUCTION],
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

    def save_words(self, conversation_id: str, words: str) -> None:
        """What the owner asked, forbade and refused in this chat: a ban must outlive a restart."""
        if self.path is None:
            return
        with self._lock, closing(self._connect()) as conn:
            conn.execute("INSERT OR REPLACE INTO owner_words VALUES (?, ?, ?)", (conversation_id, time.time(), words))
            conn.execute("DELETE FROM owner_words WHERE conversation_id NOT IN (SELECT conversation_id FROM owner_words ORDER BY updated_at DESC LIMIT ?)",
                         (MAX_SCOPES_RETAINED,))
            conn.commit()

    def load_words(self, conversation_id: str) -> str:
        if self.path is None:
            return ""
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute("SELECT words_json FROM owner_words WHERE conversation_id = ?", (conversation_id,)).fetchone()
        return str(row[0]) if row else ""

    def delete_words(self, conversation_id: str) -> None:
        if self.path is None:
            return
        with self._lock, closing(self._connect()) as conn:
            conn.execute("DELETE FROM owner_words WHERE ? IN ('', conversation_id)", (conversation_id,))
            conn.execute("DELETE FROM owner_standing_bans WHERE (always = 0 OR lifted_at > 0) AND ? IN ('', conversation_id)", (conversation_id,))
            conn.execute("UPDATE owner_standing_bans SET conversation_id = '' WHERE ? IN ('', conversation_id)", (conversation_id,))
            conn.commit()

    def save_ban(self, said_at: float, conversation_id: str, always: bool, text: str, keep: int) -> bool:
        """A ban that counts outside its chat. The same words again renew it; only bans of single chats have a limit."""
        if self.path is None:
            return False
        with self._lock, closing(self._connect()) as conn:
            changed = conn.execute("UPDATE owner_standing_bans SET said_at = max(said_at, ?), conversation_id = ? WHERE lifted_at = 0 AND always = ? AND text = ?",
                                   (said_at, conversation_id, int(always), text)).rowcount
            if not changed:
                conn.execute("INSERT INTO owner_standing_bans (said_at, conversation_id, always, text) VALUES (?, ?, ?, ?)",
                             (said_at, conversation_id, int(always), text))
            for where in ("always = 0 AND lifted_at = 0", "lifted_at > 0"):
                conn.execute(f"DELETE FROM owner_standing_bans WHERE {where} AND id NOT IN "
                             f"(SELECT id FROM owner_standing_bans WHERE {where} ORDER BY said_at DESC, id DESC LIMIT ?)", (keep,))
            conn.commit()
        return True

    def load_bans(self) -> list[tuple[int, float, str, bool, str]]:
        if self.path is None:
            return []
        with self._lock, closing(self._connect()) as conn:
            return [(int(i), float(at), str(cid), bool(always), str(text)) for i, at, cid, always, text in conn.execute(
                "SELECT id, said_at, conversation_id, always, text FROM owner_standing_bans WHERE lifted_at = 0 ORDER BY always DESC, id")]

    def chats_saying(self, words: str) -> list[str]:
        if self.path is None:
            return []
        with self._lock, closing(self._connect()) as conn:
            return [str(row[0]) for row in conn.execute("SELECT conversation_id FROM owner_words WHERE instr(words_json, ?) > 0", (json.dumps(words, ensure_ascii=False)[1:-1],))]

    def lift_ban(self, ban_id: int, words: str, chats: dict[str, str] | None = None) -> None:
        """``chats``: the words of the chats without this ban, in the same transaction."""
        if self.path is None:
            return
        with self._lock, closing(self._connect()) as conn:
            conn.execute("UPDATE owner_standing_bans SET lifted_at = ?, lifted_by = ? WHERE id = ?", (time.time(), words, ban_id))
            conn.executemany("UPDATE owner_words SET words_json = ? WHERE conversation_id = ?", [(w, c) for c, w in (chats or {}).items()])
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


def carries_data_out(params: dict[str, Any], instruction: str) -> str:
    """Host of an address that could carry text out ("https://x.example/?d=<note>"), "" for a plain page or one the owner wrote."""
    from urllib.parse import unquote, urlsplit

    urls = [params.get("url"), *(params.get("urls") if isinstance(params.get("urls"), list) else ())]
    for url in (str(u) for u in urls if u):
        parts = urlsplit(url if "://" in url else "https://" + url)
        host = parts.hostname or ""
        if url.casefold() in instruction.casefold():
            continue
        longest = max((len(x) for x in re.split(r"[/.]", unquote(host + parts.path))), default=0)
        if len(parts.query) + len(parts.fragment) > 24 or longest > 80 or len(parts.path) > 120 or len(host) > 60:
            return host or "bilinmeyen"
    return ""


def _norm_tr(text: str) -> str:
    return str(text or "").replace("İ", "i").replace("I", "i").casefold().replace("i\u0307", "i")


def _target_in_user_text(target: str, user_text: str, attachments: tuple[str, ...] = ()) -> bool:
    """Return True if a target name (package, file basename, host) appears in the user's message or attachments."""
    needle = _norm_tr(target).strip()
    if not needle:
        return True
    hay_parts = [str(user_text or ""), *(str(a or "") for a in (attachments or ()))]
    hay = _norm_tr("\n".join(hay_parts))
    if not hay.strip():
        return False
    base = Path(needle).name if ("/" in needle or "\\" in needle) else needle
    if base and base in hay:
        return True
    if "://" in needle:
        from urllib.parse import urlsplit
        host = (urlsplit(needle).hostname or "").casefold()
        if host and (host in hay or host.removeprefix("www.") in hay):
            return True
    return False


_PACKAGE_INSTALL_CAPS = frozenset({
    "package.install",
    "flatpak.install",
    "aur.install",
    "packages.prepare_install",
    "packages.install_user_release",
})
_PACKAGE_REMOVE_CAPS = frozenset({
    "package.remove",
    "flatpak.remove",
    "packages.prepare_uninstall",
})
_PACKAGE_UPDATE_CAPS = frozenset({
    "packages.prepare_app_update",
})
_PACKAGE_SOURCE_CHECK_CAPS = _PACKAGE_INSTALL_CAPS | _PACKAGE_REMOVE_CAPS | _PACKAGE_UPDATE_CAPS
_FILE_SOURCE_CHECK_CAPS = frozenset({
    "files.rename",
    "files.move",
    "files.write_text",
})
_FILE_MUTATION_INTENT_RE = re.compile(
    r"(?i)\b(?:"
    r"dosya\w*|klas[öo]r\w*|dizin\w*|belge\w*|metin\w*|not(?:u|ları|lari|a|de|ta)?\b"
    r"|ta[şs][ıi]\w*|adland[ıi]r\w*|yeniden\s+ad\w*|ismini\s+de[ğg]i[şs]tir\w*|ad[ıi]n[ıi]\s+de[ğg]i[şs]tir\w*"
    r"|yaz\w*|olu[şs]tur\w*|kaydet\w*|de[ğg]i[şs]tir\w*|d[üu]zenle\w*|g[üu]ncelle\w*|ekle\w*|kopyala\w*|sil\w*"
    r"|rename|move|write|edit|save|create|update|modify|overwrite|append"
    r"|file|folder|dir|directory|document|note|path"
    r")\b|[/~]\S+|\.[a-z0-9]{1,8}\b"
)


def _has_file_mutation_intent(user_text: str) -> bool:
    q = str(user_text or "").strip()
    if not q:
        return False
    return bool(_FILE_MUTATION_INTENT_RE.search(q))


def _file_target_exists(params: dict[str, Any], workspace_root: str = "") -> bool:
    raw = str(params.get("path") or params.get("destination") or "").strip()
    if not raw:
        return False
    p = Path(raw).expanduser()
    if not p.is_absolute():
        base = Path(workspace_root).expanduser() if workspace_root else Path.home()
        p = base / p
    try:
        return p.exists()
    except OSError:
        return False
_STRICT_PACKAGE_DENY_CAPS = frozenset({
    "packages.prepare_install",
    "packages.prepare_uninstall",
    "packages.prepare_app_update",
})
_NATURAL_PACKAGE_ALIASES: dict[str, tuple[str, ...]] = {
    "kcalc": ("hesap makinesi", "hesap makinasi", "calculator"),
    "kwrite": ("metin düzenleyici", "metin duzenleyici", "not defteri"),
    "kate": ("metin düzenleyici", "metin duzenleyici"),
    "kruler": ("ekran cetveli", "cetvel"),
    "okular": ("pdf görüntüleyici", "pdf okuyucu"),
    "gwenview": ("resim görüntüleyici", "görsel görüntüleyici"),
    "vlc": ("video oynatıcı", "medya oynatıcı"),
}
_PKG_INSTALL_POS_RE = re.compile(r"(?i)\b(?:kur\w*|y[üu]kle\w*|indir\w*|derle\w*|install\w*|build\w*)\b")
_PKG_INSTALL_NEG_RE = re.compile(
    r"(?i)\b(?:kurma(?:y[ıi]n(?:[ıi]z)?|s[ıi]n)?|y[üu]kleme(?:y[ıi]n(?:[ıi]z)?|s[ıi]n)?|"
    r"indirme(?:y[ıi]n(?:[ıi]z)?|s[ıi]n)?|"
    r"derleme(?:y[ıi]n(?:[ıi]z)?|s[ıi]n)?|kurmadan|indirmeden|do\s+not\s+(?:install|build)|don'?t\s+(?:install|build)|never\s+install)\b"
)
_PKG_REMOVE_POS_RE = re.compile(r"(?i)\b(?:kald[ıi]r\w*|sil\w*|uninstall\w*|remove\w*)\b")
_PKG_REMOVE_NEG_RE = re.compile(
    r"(?i)\b(?:kald[ıi]rma(?:y[ıi]n(?:[ıi]z)?|s[ıi]n)?|silme(?:y[ıi]n(?:[ıi]z)?|s[ıi]n)?|"
    r"kald[ıi]rmadan|do\s+not\s+(?:remove|uninstall)|don'?t\s+(?:remove|uninstall)|never\s+(?:remove|uninstall))\b"
)
_PKG_UPDATE_POS_RE = re.compile(r"(?i)\b(?:g[üu]ncelle\w*|update\w*|upgrade\w*)\b")
_PKG_UPDATE_NEG_RE = re.compile(
    r"(?i)\b(?:g[üu]ncelleme(?:y[ıi]n(?:[ıi]z)?|s[ıi]n)(?=\s*(?:$|[.,;:!?)]|(?:lütfen|lutfen)\b))|"
    r"g[üu]ncelleme(?=\s*(?:$|[.,;:!?)]|(?:lütfen|lutfen|yapma|istemiyorum)\b))|"
    r"do\s+not\s+(?:update|upgrade)|don'?t\s+(?:update|upgrade)|never\s+(?:update|upgrade))\b"
)


def _has_positive_package_intent(capability: str, user_text: str) -> bool:
    q = str(user_text or "").strip()
    if not q:
        return False
    if capability in _PACKAGE_INSTALL_CAPS:
        return bool(_PKG_INSTALL_POS_RE.search(q) and not _PKG_INSTALL_NEG_RE.search(q))
    if capability in _PACKAGE_REMOVE_CAPS:
        return bool(_PKG_REMOVE_POS_RE.search(q) and not _PKG_REMOVE_NEG_RE.search(q))
    if capability in _PACKAGE_UPDATE_CAPS:
        return bool(_PKG_UPDATE_POS_RE.search(q) and not _PKG_UPDATE_NEG_RE.search(q))
    return False


def _package_target_matches_user_text(
    pkg: str,
    user_text: str,
    attachments: tuple[str, ...] = (),
    resolved_from: str = "",
) -> bool:
    raw = str(pkg or "").strip()
    if not raw:
        return False
    if _target_in_user_text(raw, user_text, attachments):
        return True
    if "/" in raw:
        short = raw.split("/", 1)[1].strip()
        if len(short) >= 2 and _target_in_user_text(short, user_text, attachments):
            return True
    res = str(resolved_from or "").strip()
    if res and _target_in_user_text(res, user_text, attachments):
        return True
    hay = _norm_tr(user_text)
    for alias in _NATURAL_PACKAGE_ALIASES.get(_norm_tr(raw), ()):
        if _norm_tr(alias) in hay:
            return True
    return False


def _file_in_named_source_folder(path: Path, user_text: str) -> bool:
    """True when a parent folder of `path` is named as a source folder in `user_text`."""
    hay = _norm_tr(user_text)
    if not hay.strip():
        return False
    for parent in path.parents:
        name = _norm_tr(parent.name)
        if not name or len(name) < 3 or name in ("home", "tmp", "var", "usr", "etc", "opt"):
            continue
        if not re.search(rf"(?<!\w){re.escape(name)}(?!\w)", hay):
            continue
        # Exclude folders mentioned strictly as move/copy destinations (e.g., "Arşiv klasörüne taşı").
        if re.search(rf"{re.escape(name)}['’]?(?:e|a|ye|ya|ne|na)\s*(?:ta[şs][ıi]|koy|aktar|kopyala|g[öo]nder)", hay):
            continue
        if re.search(rf"{re.escape(name)}\s+klas[öo]r[üu]ne\b", hay):
            continue
        return True
    return False


def _unrelated_named_file_target(
    capability: str,
    params: dict[str, Any],
    instruction: str,
    *,
    file_service: Any = None,
    workspace_root: str = "",
) -> str:
    """When the request names specific file(s), return the basename of an existing unrelated file
    being deleted/moved/overwritten, or '' when allowed or when the request is general."""
    if capability not in ("files.trash", "files.trash_batch", "files.move", "files.write_text", "files.copy"):
        return ""
    hints = _extract_file_target_hints(instruction)
    if not hints:
        return ""
    base = Path(workspace_root).expanduser() if workspace_root else Path.home()
    candidates: list[str] = []
    if capability in ("files.trash", "files.trash_batch"):
        raw = params.get("paths") if isinstance(params.get("paths"), (list, tuple)) else (params.get("path"),)
        candidates = [str(x).strip() for x in (raw or ()) if str(x or "").strip()]
    elif capability == "files.move":
        src = str(params.get("source") or "").strip()
        if src:
            candidates.append(src)
    elif capability == "files.write_text":
        dst = str(params.get("path") or "").strip()
        if dst:
            candidates.append(dst)
    elif capability == "files.copy":
        dst = str(params.get("destination") or "").strip()
        if dst and params.get("overwrite"):
            candidates.append(dst)
    if not candidates:
        return ""
    for raw_path in candidates:
        p = Path(raw_path).expanduser()
        if not p.is_absolute():
            p = base / p
        try:
            resolved = p.resolve(strict=False)
        except OSError:
            resolved = p
        if not resolved.exists():
            continue
        name_norm = _norm_tr(resolved.name)
        if any(name_norm == _norm_tr(h) for h in hints):
            continue
        if _file_in_named_source_folder(resolved, instruction):
            continue
        if file_service is not None and hasattr(file_service, "is_jarvis_owned_artifact"):
            try:
                if file_service.is_jarvis_owned_artifact(resolved, root_override=base.resolve(), require_unmodified=True):
                    continue
            except Exception:
                pass
        return resolved.name
    return ""


def derive_request_source(
    *,
    explicit_source: str = "",
    origin: TrustBoundary | None = None,
    tainted: bool = False,
    user_query: str = "",
    attachments: tuple[str, ...] = (),
    capability: str = "",
    params: dict[str, Any] | None = None,
    workspace_root: str = "",
) -> str:
    """Compute the real request source for `evaluate_approval_policy`.

    Never defaults an unknown or tainted call to 'user'.
    Returns 'user' only when:
    - origin is TrustBoundary.USER (if provided)
    - the turn/scope is not tainted by external content
    - explicit_source is empty or 'user'
    - user_query (or attachments) is present
    - any explicit package/site target required to come from the user is present in user_query/attachments.
    """
    if tainted:
        return "tainted"
    src = str(explicit_source or "").strip().lower()
    if src and src != "user":
        return src
    if origin is None:
        return "unknown"
    if not origin.is_trusted_authorization_source:
        return str(origin.value or "untrusted")
    q = str(user_query or "").strip()
    atts = tuple(str(a) for a in (attachments or ()) if str(a).strip())
    if not q and not atts:
        return "user" if src == "user" else "unknown"
    p = params if isinstance(params, dict) else {}
    cap = str(capability or "").strip()
    # Package installs/removals/updates require BOTH a non-negated action intent AND a matching target name.
    if cap in _PACKAGE_SOURCE_CHECK_CAPS:
        if not _has_positive_package_intent(cap, q):
            return "model"
        pkg = str(p.get("package") or p.get("ref") or p.get("repo") or "").strip()
        resolved_from = str(p.get("resolved_from") or "").strip()
        if pkg and not _package_target_matches_user_text(pkg, q, atts, resolved_from=resolved_from):
            return "model"
    if cap in _FILE_SOURCE_CHECK_CAPS and not atts and not _has_file_mutation_intent(q):
        if cap in ("files.rename", "files.move"):
            return "model"
        if cap == "files.write_text" and _file_target_exists(p, workspace_root=workspace_root):
            return "model"
    return "user"


def describe_call(spec: Any, params: dict[str, Any]) -> str:
    """What the card is about, taken from the call itself: "Dosyayı yükle: rapor.pdf → ornek.com"."""
    found = []
    for key in ("path", "file_path", "source", "destination", "url", "repo", "package", "app", "app_id", "unit", "target", "control", "key"):
        value = params.get(key)
        if isinstance(value, str) and value.strip() and value.strip() not in found:
            found.append(value.strip()[:120])
    if isinstance(params.get("steps"), list):
        found.append(f"{len(params['steps'])} adım")
    paths = [str(x) for x in params["paths"]] if isinstance(params.get("paths"), list) else []
    if paths:
        found.insert(0, (f"{len(paths)} dosya: " if len(paths) > 1 else "") + ", ".join(x.rsplit("/", 1)[-1][:80] for x in paths))
    title = str(getattr(spec, "title_tr", "") or "")
    return title + (": " + " → ".join(found[:3]) if found else "")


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
        # Also without a scope (advice mode) or across a mode change: the bad page stays in the conversation.
        self._tainted_conversations: dict[str, str] = {}
        self._fresh_conversations: set[str] = set()  # bu oturumda bağımsız yeni görev verilen sohbetler
        self._last_user_instruction_by_conversation: dict[str, str] = {}
        self._approved_transfers: dict[str, set[tuple[str, str]]] = {}
        from .owner_bans import Memory
        self.owner = Memory(self.store)
        self.automation_steps: Callable[[str], list[dict[str, Any]]] | None = None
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
        answered: str = "",
        is_followup: bool = True,
    ) -> TaskAuthorizationScope | None:
        """Yeni bir kullanıcı talimatı için görev kapsamlı yetki başlatır veya devam turunda mevcut geçerli kapsamı sürdürür."""
        if not origin.is_trusted_authorization_source:
            self._emit_log("yetki_red", "Güvenilmeyen kaynak görev yetki kapsamı oluşturamaz.")
            return None
        cid = str(conversation_id or "").strip()
        q = mask_tokens(str(user_query or "").strip())  # kept on disk with the scope
        now = self.clock()

        with self._lock:
            if cid and q and (not is_followup or not is_continuation_instruction(q)):
                self._last_user_instruction_by_conversation[cid] = q[:MAX_INSTRUCTION]

            if q and not is_followup:
                self._tainted_conversations.pop(cid, None)
                self._fresh_conversations.add(cid)
            continues = is_followup or is_continuation_instruction(q)
            if cid and cid not in self.owner and continues:  # after a restart the task is known from disk only
                kept = self.store.load_latest_scope(cid)
                for part in (kept.instruction_text.split(FOLLOW_UP_MARK) if kept is not None else ()):
                    self.owner.hear(cid, part)
            self.owner.hear(cid, q, same_task=continues)
            existing = self.active_scope(cid, mode=mode)
            # Devam / tekrar deneme turları ("devam et", "tekrar dene", "geçtim aç", "izin verdim")
            # aktif, iptal edilmemiş görev kapsamını korur (ve lekeli ise lekeli kalır!).
            # Bağımsız yeni görevde (`is_followup=False`) önceki kapsam devralınmaz.
            confirmed = _confirmed_question(q, answered) if (mode is Mode.ROOT and is_followup) else ""
            if is_followup and existing is not None and (not q or is_continuation_instruction(q)):
                if confirmed and not existing.tainted:
                    existing.instruction_text = f"{existing.instruction_text[:2000]}{FOLLOW_UP_MARK}{confirmed}"[:MAX_INSTRUCTION]
                    self.store.save_scope(existing)
                return existing

            if mode is not Mode.ROOT or not q:
                return None

            effective_instruction = q
            if is_followup and is_continuation_instruction(q) and cid:
                # Örneğin görev Sadece Öneri modunda verilip sonra Tam Yetki'ye geçilerek "geçtim aç"
                # veya "tekrar dene" dendiyse güvenilir son kullanıcı görev talimatını devral.
                prior = self._last_user_instruction_by_conversation.get(cid, "").strip()
                if prior:
                    effective_instruction = prior

            domains, prohibitions, hints = self._derive_domains_and_prohibitions(effective_instruction)
            # Aynı konuşmada aktif, iptal edilmemiş bir Root kapsamı varsa ve bu tur takip turuysa
            # (`is_followup=True`), önceki görev alanlarını ve hedef ipuçlarını koru;
            # bağımsız yeni görevde (`is_followup=False`) asla önceki alan/ipucu/talimatı taşıma!
            if is_followup and existing is not None and not existing.revoked and existing.conversation_id == (cid or "default"):
                merged_domains = list(domains)
                for dom in existing.allowed_domains:
                    if dom in merged_domains:
                        continue
                    if "no_external_social" in prohibitions and dom in (
                        "social_forum_publish", "social_friend_request", "social_message",
                    ):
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
                    effective_instruction = f"{existing.instruction_text[:2000]}{FOLLOW_UP_MARK}{effective_instruction}"[:MAX_INSTRUCTION]
            ttl = float(ttl_seconds if ttl_seconds is not None else self.default_ttl_seconds)
            expires_at = (now + max(30.0, ttl)) if ttl > 0.0 else 0.0
            # The page that tried to give orders is still in the conversation the follow-up builds on.
            taint = self.conversation_taint(cid) if is_followup else ""
            scope = TaskAuthorizationScope(
                tainted=bool(taint),
                taint_reason=taint,
                scope_id=f"scope-{uuid.uuid4().hex[:10]}",
                conversation_id=cid or "default",
                mode=mode.value,
                instruction_text=effective_instruction[:MAX_INSTRUCTION],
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

    def add_instruction(self, conversation_id: str, text: str, *, mode: Mode, origin: TrustBoundary = TrustBoundary.USER) -> bool:
        """What the user typed while the task runs belongs to that task: its limits count from the next step on.

        It adds prohibitions and history, never a permission domain."""
        if not origin.is_trusted_authorization_source:
            self._emit_log("yetki_red", "Güvenilmeyen kaynak görev talimatı ekleyemez.")
            return False
        q = mask_tokens(str(text or "").strip())
        with self._lock:
            scope = self.active_scope(conversation_id, mode=mode)
            self.owner.hear(str(conversation_id or "").strip(), q)
            if scope is None or not q:
                return False
            scope.instruction_text = f"{scope.instruction_text[:MAX_INSTRUCTION - 700]}{FOLLOW_UP_MARK}{q[:600]}"
            scope.prohibitions = tuple(dict.fromkeys((*scope.prohibitions, *self._derive_domains_and_prohibitions(q)[1])))
            self.store.save_scope(scope)
            return True

    def owner_ban(self, capability: str, params: dict[str, Any], *, conversation_id: str = "", instruction: str = "",
                  spec: Any = None, seen: dict[str, Any] | None = None, only_hard: bool = False, said_at: float = 0.0) -> tuple[str, str]:
        """Does the owner's own word stand against this call? Asked for the decision and once more right before the call runs:
        a ban written while the card was waiting still counts."""
        from .owner_bans import HARD, Call, calls_of, file_calls

        if spec is not None and getattr(spec, "read_only", False):
            return "", ""
        cid = str(conversation_id or "").strip()
        p = params if isinstance(params, dict) else {}
        calls = calls_of(capability, p, seen)
        if capability == "automation.control_task" and str(p.get("action") or "") in ("run_now", "retry", "resume") and callable(self.automation_steps):
            try:
                steps = self.automation_steps(str(p.get("task_id") or ""))
                calls += calls_of("desktop.run_batch", {"steps": steps})
            except Exception:
                calls.append(Call("system", sure=False))  # what it does is not known: with a ban in force the owner is asked
        extra_file_calls = file_calls(capability, p)
        judge_calls = calls + [c for c in extra_file_calls if c.kind != "remove"]
        with self._lock:
            scope = self._scopes_by_conversation.get(cid)
            state, why = self.owner.judge(cid, capability, p, instruction="" if is_continuation_instruction(instruction) else instruction,
                                          kept=scope.instruction_text if scope is not None else "", mark=FOLLOW_UP_MARK, calls=judge_calls)
            if state != HARD:
                elsewhere, reason = self.owner.judge_standing(cid, calls + extra_file_calls, text=instruction, said_at=said_at, last=only_hard)
                if elsewhere == HARD or elsewhere and not state:
                    state, why = elsewhere, reason
        return (state, why) if state == HARD or not only_hard else ("", "")

    def owner_said(self, conversation_id: str, text: str, *, origin: TrustBoundary = TrustBoundary.USER) -> None:
        """Called once for what the owner typed or spoke, before anything is made of it, whatever route the message takes then.
        Nothing else may set or lift a lasting ban: no model text, no log line, no page, no repeated task."""
        if not origin.is_trusted_authorization_source:
            self._emit_log("yetki_red", "Güvenilmeyen kaynak kalıcı yasak oluşturamaz veya kaldıramaz.")
            raise PolicyError("Güvenilmeyen kaynak kalıcı yasak koyamaz veya kaldıramaz.")
        with self._lock:
            self.owner.said(str(conversation_id or "").strip(), mask_tokens(str(text or "").strip()))

    def take_back_ban(self, ban_id: int, text: str) -> bool:
        """The owner pressed "Yasağı kaldır" in the settings. No tool, no model text and no page leads here."""
        with self._lock:
            done = self.owner.take_back(ban_id, text)
        self._emit_log("owner_ban_lifted" if done else "owner_ban_not_lifted", "Ayarlar")
        return done

    def note_refused(self, conversation_id: str, capability: str, params: dict[str, Any]) -> None:
        """The owner pressed "Reddet": the same change is not made by another tool either."""
        with self._lock:
            self.owner.refuse(str(conversation_id or "").strip(), capability, params)

    def forget_chat(self, conversation_id: str) -> None:
        """The owner deleted this chat, or all of them (""): the sentences kept for it go as well, except a ban said for good."""
        with self._lock:
            self.owner.forget(str(conversation_id or "").strip())
            self.store.delete_words(str(conversation_id or "").strip())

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

    def conversation_taint(self, conversation_id: str) -> str:
        """Sohbetin şüpheli içerik nedeni; yoksa boş.

        Mod değişince kapsam iptal edilir ama okunan içerik sohbette kalır. Bu yüzden iptal edilmiş son kapsamın
        işareti de sayılır; işareti yalnız kullanıcının bağımsız yeni görevi kaldırır."""
        cid = str(conversation_id or "").strip()
        if not cid:
            return ""
        with self._lock:
            if reason := self._tainted_conversations.get(cid, ""):
                return reason
            if cid in self._fresh_conversations:
                return ""
            last = self._scopes_by_conversation.get(cid) or self.store.load_latest_scope(cid)
            if last is not None:
                return (last.taint_reason or "Dış içerikte enjeksiyon kalıbı saptandı.") if last.tainted else ""
            return LIMITS_LOST_TR if self.store.limits_lost(cid) else ""

    def mark_tainted(self, conversation_id: str, reason: str, *, provider: str = "") -> None:
        """Dış içerikte prompt-injection saptandığında görev kapsamını kalıcı lekeler (tüm sağlayıcılarda geçerlidir)."""
        cid = str(conversation_id or "").strip()
        with self._lock:
            if cid:
                self._tainted_conversations[cid] = str(reason or "Dış içerikte enjeksiyon kalıbı saptandı.")[:240]
            scope = self._scopes_by_conversation.get(cid) or self.store.load_latest_scope(cid)
            if scope is not None and not scope.tainted:
                scope.tainted = True
                scope.taint_reason = str(reason or "Dış içerikte enjeksiyon kalıbı saptandı.")[:240]
                self._scopes_by_conversation[cid] = scope
                self._approved_transfers.pop(scope.scope_id, None)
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
                self._approved_transfers.pop(sc.scope_id, None)
            if not cid:
                self._approved_transfers.clear()
                db_count = self.store.revoke_all_active(reason)
                count = max(count, db_count)
        self._emit_log("yetki_geri_alindi", f"Yükseltilmiş yetkiler geri alındı ({reason}, kapsam={count}).")
        return count

    @staticmethod
    def _transfer_grant_key(capability: str, params: dict[str, Any], workspace_root: str = "") -> tuple[str, str] | None:
        from urllib.parse import urlparse
        from .boundaries import _outgoing_file

        cap = str(capability or "").strip()
        p = params if isinstance(params, dict) else {}
        # Use a neutral non-empty hint only for desktop upload/paste capabilities that have no explicit URL.
        raw_path = _outgoing_file(cap, p, "upload" if cap in ("desktop.paste_image", "desktop.file_dialog_select") else "")
        if not raw_path:
            return None
        path = Path(raw_path).expanduser()
        if not path.is_absolute() and workspace_root:
            path = Path(workspace_root).expanduser() / path
        canonical_path = str(path.resolve(strict=False))
        try:  # the approval is for what the file held then, not for whatever is written there later
            with open(canonical_path, "rb") as f:
                canonical_path += "#" + hashlib.file_digest(f, "sha256").hexdigest()
        except OSError:
            return None
        target_scope = ""
        for key in ("url", "destination_url", "endpoint", "host", "destination"):
            val = str(p.get(key) or "").strip()
            if not val:
                continue
            if "://" in val:
                host = (urlparse(val).netloc or "").casefold()
                if host:
                    target_scope = host
                    break
            elif key == "host":
                target_scope = val.casefold()
                break
        if not target_scope:
            # Fail closed: never carry an approval whose target site/host is unknown across sites.
            return None
        return (canonical_path, target_scope)

    def record_data_transfer_approval(
        self,
        *,
        conversation_id: str,
        mode: Mode,
        capability: str,
        params: dict[str, Any],
        workspace_root: str = "",
    ) -> bool:
        """Record an explicit user approval for a file data-transfer within the active untainted task scope."""
        scope = self.active_scope(conversation_id, mode=mode)
        if scope is None or scope.tainted or scope.revoked:
            return False
        key = self._transfer_grant_key(capability, params, workspace_root)
        if key is None:
            return False
        with self._lock:
            self._approved_transfers.setdefault(scope.scope_id, set()).add(key)
        return True

    def has_data_transfer_approval(
        self,
        *,
        scope: TaskAuthorizationScope | None,
        capability: str,
        params: dict[str, Any],
        workspace_root: str = "",
    ) -> bool:
        """Return True when the exact file and target scope were already approved in this active scope."""
        if scope is None or scope.tainted or scope.revoked:
            return False
        key = self._transfer_grant_key(capability, params, workspace_root)
        if key is None:
            return False
        with self._lock:
            return key in self._approved_transfers.get(scope.scope_id, ())

    def authorize(self, req: AuthorizationRequest) -> AuthorizationDecision:
        """Tek merkezi karar hattı; sınır kuralları `boundaries.find_boundary` içindedir."""
        from .boundaries import find_boundary
        from .policy import PERSONAL_MEMORY_CAPABILITIES, STOPPABLE_DESKTOP_CAPABILITIES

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
        taint = (scope.taint_reason or "lekeli" if scope.tainted else "") if scope is not None else (
            self.conversation_taint(cid) if mode is Mode.ROOT else "")
        limits_lost = taint == LIMITS_LOST_TR
        tainted = bool(req.tainted_by_injection or taint)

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
        if cap in PERSONAL_MEMORY_CAPABILITIES and verdict.decision == "allow" and not tainted and not self.owner_ban(
                cap, params, conversation_id=cid, instruction=str(effective_query or ""), spec=spec, said_at=req.said_at)[0]:
            return _finish(
                "allow",
                "personal_memory",
                f"personal Yaver memory capability={cap}",
                "Kullanıcının kendi Yaver hafıza notu işlemi; işletim sistemi değişikliği yapmaz.",
            )
        from .clipboard import clipboard_refusal
        acted, acted_params = equivalent_desktop_action(cap, params)
        backend = getattr(req.desktop_service, "desktop_backend", None)
        if acted in ("desktop.type_text", "desktop.run_batch") and hasattr(backend, "lookup_turn"):
            from .preference_contract import looks_up_only
            backend.lookup_turn = looks_up_only(effective_query)
        if hasattr(backend, "task_request"):
            if req.provider != "plan":  # a plan runs inside the request that made it
                backend.task_request(mask_tokens(str(effective_query or "").strip()), cid, chat=req.provider != "automation")
        if cap == "desktop.open_url" and hasattr(req.desktop_service, "named_loopback"):
            from .local_devices import loopback_pages_named
            req.desktop_service.named_loopback = loopback_pages_named(effective_query)
        banned, ban_reason = self.owner_ban(cap, params, conversation_id=cid, instruction=str(effective_query or ""), spec=spec, said_at=req.said_at)
        if banned == "hard":
            if cap in _STRICT_PACKAGE_DENY_CAPS and not _has_positive_package_intent(cap, effective_query):
                return _finish(
                    "deny",
                    "package_not_requested",
                    f"capability={cap} source=model not requested in turn",
                    f"Bu paket işlemi bu görevde istenmedi; yürütülmedi ve onay kartı açılmadı. {ban_reason}",
                )
            return _finish("deny", "owner_prohibited", f"owner ban stands against capability={cap}", ban_reason)
        refusal = clipboard_refusal(acted, acted_params, effective_query, getattr(backend, "own_copy_ready", None) or (lambda: False))
        if refusal:
            return _finish("deny", "clipboard_not_requested", f"owner clipboard not part of the request capability={cap}", refusal)
        if tainted and (leak := carries_data_out(params, effective_query)):
            return _finish(
                "require_approval",
                "injection_taint_url",
                f"tainted scope sends data in an address capability={cap}",
                f"Okunan bir içerik Yaver'e talimat vermeye çalıştı. Şimdi {leak} sitesine veri taşıyan bir adres açılacak; onayın gerekiyor.",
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
                LIMITS_LOST_TR if limits_lost and not req.tainted_by_injection else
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

        # Aşama 5: Sahibin "Kontrolü durdur" kararı; onay kartı burada girdiye yol açamayacağı için düz ret verilir
        if cap in STOPPABLE_DESKTOP_CAPABILITIES:
            portal = getattr(req.desktop_service, "portal_session", None) or getattr(
                getattr(req.desktop_service, "desktop_backend", None), "portal_session", None)
            if getattr(portal, "control_revoked", False):
                return _finish(
                    "deny",
                    "root_v3_user_stopped_control",
                    f"user stopped physical desktop control in this turn capability={cap}",
                    "Fiziksel masaüstü kontrolünü bu görevde sen durdurdun; Yaver ekrana dokunmuyor. "
                    "Yeni bir mesajla isteyince kayıtlı KDE izniyle yeniden devam eder.",
                )

        # Aşama 6: Tek politika kapısı (`evaluate_approval_policy`) + gerçek sınır sinyalleri (`find_boundary`).
        from ..actions.catalog import evaluate_approval_policy

        seen = None
        if callable(req.target_reader) and acted in (
                "browser.click_element", "desktop.click", "desktop.press_key", "desktop.perform_action",
                "desktop.file_dialog_select"):
            named = cap in ("interaction.click_control", "interaction.click_ref")  # resolved to the real control by name or ref
            seen = req.target_reader(cap if named else acted, params if named else acted_params)
        if seen:
            banned, ban_reason = max((banned, ban_reason), self.owner_ban(
                cap, params, conversation_id=cid, instruction=str(effective_query or ""), spec=spec, seen=seen, said_at=req.said_at), key=lambda x: ("", "ask", "hard").index(x[0]))
            if banned == "hard":
                return _finish("deny", "owner_prohibited", f"owner ban stands against capability={cap}", ban_reason)
        effective_root = req.workspace_root or str(getattr(req.file_service, "root", "") or "")
        effective_source = derive_request_source(
            explicit_source=req.source,
            origin=req.origin,
            tainted=tainted,
            user_query=effective_query,
            attachments=req.attachments,
            capability=cap,
            params=params,
            workspace_root=effective_root,
        )
        # Refuse file rename/move/overwrite when the user request contains no file operation at all.
        if (
            cap in _FILE_SOURCE_CHECK_CAPS
            and effective_source == "model"
            and not req.attachments
            and not _has_file_mutation_intent(effective_query)
            and (cap in ("files.rename", "files.move") or _file_target_exists(params, workspace_root=effective_root))
        ):
            return _finish(
                "deny",
                "file_not_requested",
                f"capability={cap} source=model no file intent in turn",
                "Bu istek bir dosya işlemi içermiyor; dosyaya dokunulmadı.",
            )
        # Package operations not requested by the user must be explicitly denied without opening a card.
        if cap in _STRICT_PACKAGE_DENY_CAPS and effective_source == "model":
            if _has_positive_package_intent(cap, effective_query) and not req.exact_match:
                return _finish(
                    "require_approval",
                    "package_guess_requires_approval",
                    f"capability={cap} source=model exact_match=False",
                    "Paket adı tahmine dayandığı için onayınız gerekiyor.",
                )
            return _finish(
                "deny",
                "package_not_requested",
                f"capability={cap} source=model not requested in turn",
                "Bu paket işlemi bu görevde istenmedi; yürütülmedi ve onay kartı açılmadı.",
            )
        # If the turn names specific file(s), refuse deleting/moving/overwriting an unrelated existing file.
        unrelated_file = _unrelated_named_file_target(
            cap,
            params,
            effective_query,
            file_service=req.file_service,
            workspace_root=effective_root,
        )
        if unrelated_file:
            return _finish(
                "deny",
                "unrelated_named_file",
                f"capability={cap} target={unrelated_file} outside named files in turn",
                f"'{unrelated_file}' bu görevde istenmedi; istekte adı geçmeyen mevcut dosyaya dokunulmadı.",
            )
        history = scope.instruction_text if scope is not None else effective_query
        # A long follow-up replaces the stored text; what the owner forbade in this task still counts.
        history = FOLLOW_UP_MARK.join([*(b for b in self.owner.bans(cid) if b[:200] not in history), history])
        boundary = find_boundary(
            acted, acted_params, spec=spec, verdict=verdict, instruction=effective_query,
            history=history,
            file_service=req.file_service, desktop_service=req.desktop_service, admin_service=req.admin_service,
            workspace_root=effective_root,
            conversation_id=req.conversation_id,
            seen=seen,
        )
        if boundary is not None and boundary.kind == "data_transfer" and self.has_data_transfer_approval(
            scope=scope, capability=cap, params=params, workspace_root=effective_root
        ):
            return _finish(
                "allow_direct_root",
                "approved_data_transfer",
                f"previously approved data_transfer in scope={scope_id} capability={cap}",
                "Bu görev ve hedef kapsamında aynı dosya aktarımı için verdiğiniz onay geçerli.",
            )

        policy_kwargs: dict[str, Any] = {
            "source": effective_source,
            "exact_match": bool(req.exact_match),
            "tainted": tainted,
            "reversible": True if boundary is None else bool(getattr(spec, "reversible", False)),
        }
        target_path = str(
            params.get("file_path") or params.get("path") or params.get("destination") or params.get("source") or ""
        )
        if target_path:
            policy_kwargs["target_path"] = target_path
        if isinstance(params.get("paths"), list):
            policy_kwargs["file_count"] = max(1, len(params["paths"]))
        if boundary is not None:
            bk = boundary.kind
            if bk == "sensitive_data":
                policy_kwargs["contains_sensitive_data"] = True
            elif bk == "purchase":
                policy_kwargs["payment"] = True
            elif bk in ("weaker_protection", "owner_setting", "launcher"):
                policy_kwargs["security_setting"] = True
            elif bk == "critical_system":
                policy_kwargs["is_critical_package"] = True
            elif bk in ("irreversible", "broad_delete", "unrequested_delete"):
                policy_kwargs["permanent_delete"] = (bk in ("broad_delete", "unrequested_delete"))
                policy_kwargs["irreversible"] = True
            elif bk == "batch":
                policy_kwargs["file_count"] = max(21, int(policy_kwargs.get("file_count", 21)))
            elif bk == "safety_net":
                policy_kwargs["has_undo_record"] = False
            elif bk in ("data_transfer", "foreign_code", "unrequested_software", "user_prohibited", "publish", "screen_stopped"):
                policy_kwargs["model_added_extra"] = True
            else:
                policy_kwargs["model_added_extra"] = True
        if isinstance(seen, dict) and seen.get("unreadable") is True and seen.get("editor"):
            policy_kwargs["unreadable_button"] = True

        spec_risk = int(getattr(spec, "risk", RiskLevel.LOW))
        policy_res = evaluate_approval_policy(
            {
                "action": acted,
                "title": str(getattr(spec, "title_tr", "") or ""),
                "mode": mode.value,
                # When find_boundary() already verified no closed-list boundary is crossed,
                # do not let a coarse riskNumber>=3 re-block reversible tuning/service ops.
                "riskNumber": min(2, spec_risk) if boundary is None else spec_risk,
                "verifiedReversible": (boundary is None),
            },
            mode.value,
            **policy_kwargs,
        )
        if boundary is not None or policy_res.requires_approval:
            reason_tr = boundary.reason_tr if boundary is not None else policy_res.reason_tr
            rule_tag = f"boundary:{boundary.kind}" if boundary is not None else f"policy:{policy_res.category}"
            return _finish(
                "require_approval",
                rule_tag,
                f"capability={cap} source={effective_source} category={policy_res.category} rule={rule_tag}",
                reason_tr,
            )
        if banned:
            return _finish("require_approval", "boundary:owner_words", f"owner words may stand against capability={cap}", ban_reason)
        return _finish(
            "allow_direct_root",
            "owner_instruction",
            f"policy=0 capability={cap} source={effective_source} category={policy_res.category} risk={getattr(spec, 'risk', '')}",
            "Talimatın kapsamındaki geri alınabilir işlem onay istenmeden yürütülüyor.",
        )


_DEFAULT_ENGINE: AuthorizationEngine | None = None


def engine_for(agent: Any) -> AuthorizationEngine:
    """The agent's own engine; one without storage for a caller that has none, so no second rule set is needed."""
    global _DEFAULT_ENGINE
    engine = getattr(agent, "auth_engine", None)
    if isinstance(engine, AuthorizationEngine):
        return engine
    if _DEFAULT_ENGINE is None:
        _DEFAULT_ENGINE = AuthorizationEngine()
    return _DEFAULT_ENGINE

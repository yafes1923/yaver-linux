"""Private, versioned SQLite store. Controlled memory notes; no audio or logs."""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import uuid
import unicodedata

from .sensitive_text import mask_tokens
from .memory_trust import (
    MemoryTrustTier,
    RECALLABLE_TRUST_TIERS,
    normalize_trust_tier,
    scan_prompt_injection,
)
from .presentation import MAX_MESSAGE_SOURCES


class MemoryError(ValueError):
    pass


def data_directory():
    root = Path(os.environ.get('XDG_DATA_HOME', ''))
    if not root.is_absolute():
        root = Path.home() / '.local/share'
    return root / 'yaver-linux'


def fold(text):
    return ''.join(c for c in unicodedata.normalize('NFKD',text.casefold().replace('ı','i')) if not unicodedata.combining(c))


def credential(text):
    return bool(re.search(
        r'(?is)(-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|sk-[\w-]{8,}|bearer\s+\S+'
        r'|\b(?:gh[pousr]|github_pat)_[A-Za-z0-9_]{16,}|\bAIza[0-9A-Za-z_-]{20,}'
        r'|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b|\bxox[bpas]-[A-Za-z0-9-]{10,}'
        r'|https?://[^/\s@"\']+:[^/\s@"\']+@'
        r'|eyJ[\w-]+\.[\w-]+\.[\w-]+'
        r'|(?:api[_ -]?key|access_token|refresh_token|secret|token|password|parola|şifre)\s*[:=]\s*\S+)',
        text,
    ))


TRIVIAL_NOTES = frozenset({
    'merhaba', 'selam', 'selamlar', 'selam sana', 'gunaydin', 'gunaydinlar', 'iyi gunler', 'iyi aksamlar', 'iyi geceler',
    'nasilsin', 'nasilsiniz', 'naber', 'ne haber', 'iyiyim', 'tesekkur', 'tesekkurler', 'tesekkur ederim', 'rica ederim',
    'sag ol', 'sagol', 'eyvallah', 'gorusuruz', 'bay bay', 'hoscakal',
    'tamam', 'peki', 'olur', 'evet', 'hayir', 'iptal', 'vazgec',
    'evet sil', 'evet ac', 'evet baslat', 'evet calistir', 'onayliyorum',
    'butun notlari sil', 'tum notlari sil', 'butun hafiza notlarini sil', 'tum hafiza notlarini sil',
    'butun konusma gecmisini sil', 'tum konusma gecmisini sil', 'butun sohbet gecmisini sil', 'tum sohbet gecmisini sil',
    'kaynaklari goster', 'kaynaklari gizle', 'disk kullanimini goster', 'diskimi goster', 'sistemi tara',
    'saat kac', 'bugun gunlerden ne', 'hava durumu', 'sistem durumu', 'ram kullanimim nasil',
    'steam ac', 'firefox ac', 'brave ac', 'dolphin ac', 'youtube ac', 'ekran goruntusu al',
})


# A note that points at earlier output ("bu tarz", "böyle", "aynı formatta") means nothing once that output is
# out of context. Such a note must be rewritten with the concrete properties before it is stored.
_REFERENCE_RE = re.compile(
    r'\b(?:bu|şu|su|o|aynı|ayni|önceki|onceki|yukarıdaki|yukaridaki|son)\s+'
    r'(?:tarz\w*|şekil\w*|sekil\w*|bi[çc]im\w*|format\w*|stil\w*|üslup\w*|uslup\w*|düzen\w*|duzen\w*|gibi)\b'
    r'|\bböyle\b|\bboyle\b|\bbunun\s+gibi\b|\bbunlar\s+gibi\b|\baynısını\b|\baynisini\b',
    re.I,
)
_STANDING_RE = re.compile(r'\b(?:bundan\s+sonra|artık|artik|her\s+zaman|hep|daima|sonraki\s+\w+\s+de)\b', re.I)


def guide_preference_applies(text, query):
    """An old short-format note is only relevant to another short guide or explicit recall."""
    note = fold(text)
    if not re.search(r"\brehber\w*", note):
        return True
    if not re.search(r"\b(?:kisa|ozet|mini)\b|\b(?:en fazla )?(?:[1-5]|uc|iki|dort|bes) adim\w*", note):
        return True
    request = fold(query)
    if re.search(r"\b(?:tercihlerim|tercihim|hatirliyor|hafizam|hatirla)\w*", request):
        return True
    return bool(re.search(r"\brehber\w*", request)
                and re.search(r"\b(?:kisa|mini|ozet|kisaca)\b", request)
                and not re.search(r"\b(?:ayrintili|detayli|kapsamli|uzun)\b", request))


def unresolved_reference(note):
    """True when the note relies on an unstated earlier example instead of naming its properties."""
    text = str(note or '')
    if not _REFERENCE_RE.search(text):
        return False
    detail = text.split(':', 1)[1] if ':' in text else ''
    # Concrete properties are spelled out after a colon or as a list ("renkli başlıklar, eşit görseller, ...").
    return not (len(detail.strip()) >= 25 or text.count(',') >= 2)


def standing_preference_with_reference(text):
    """A lasting instruction ("bundan sonra / artık / hep") whose content is "like this" output."""
    return bool(_STANDING_RE.search(str(text or ''))) and unresolved_reference(text)


def is_trivial_note(text):
    cleaned = fold(str(text or '').strip()).strip(' .!?,:;')
    cleaned = re.sub(r'\s+', ' ', cleaned)
    stripped = re.sub(r'^(?:(?:yaver|jarvis)\s+)+|(?:\s+(?:yaver|jarvis))+$', '', cleaned).strip()
    return not stripped or cleaned in TRIVIAL_NOTES or stripped in TRIVIAL_NOTES


_MEMORY_TRAILING_CMD_RE = re.compile(
    r'(?is)(?:[,.;:\s]+(?:'
    r'(?:bunu|şunu|onu|bunları|bu\s+bilgiyi|bu\s+talimatı|bu\s+kuralı|bu\s+tercihi)(?:\s+(?:da|de))?'
    r'|lütfen|lutfen|sakın|sakin|tamam\s+mı|olur\s+mu|bir\s+de|bi\s+de'
    r'|hatırla|hatirla|unutma|aklında\s+(?:tut|olsun|kalsın)|aklinda\s+(?:tut|olsun|kalsin)'
    r'|hafızana\s+(?:kaydet|ekle)|hafizana\s+(?:kaydet|ekle)|hafızada\s+tut|hafizada\s+tut'
    r'|not\s+(?:al|et)|not\s+olarak\s+kaydet|kalıcı\s+olarak\s+kaydet|kaydet'
    r'))+[.!?\s]*$'
)
_MEMORY_LEADING_CMD_RE = re.compile(
    r'(?is)^(?:(?:yaver|jarvis|lütfen|lutfen|bir\s+de|bi\s+de)[,:\s]+)+'
)


def strip_memory_command_fragments(raw):
    """Strip trailing/leading conversational memory-command fragments while preserving meaningful note content."""
    s = str(raw or '').strip()
    if not s:
        return ''
    s = _MEMORY_LEADING_CMD_RE.sub('', s).strip()
    # Iteratively strip trailing conversational command fragments (e.g. "... bunu da", "... lütfen", "... aklında tut")
    for _ in range(4):
        updated = _MEMORY_TRAILING_CMD_RE.sub('', s).strip(' ,;:.!')
        if updated == s or not updated:
            break
        s = updated
    return s.strip(' ,;:')


def remember_intent(text, filter_trivial=True):
    stripped = text.strip()
    prefix = re.fullmatch(
        r'(?is)(?:yaver[, ]+)?(?:lütfen[, ]+)?(?:(?:bunu|şunu|onu)(?:\s+(?:da|de))?\s+)?'
        r'(?:hatırla|aklında\s+tut|hafızana\s+(?:kaydet|ekle)|hafızada\s+tut|not\s+al|not\s+olarak\s+kaydet)\s*:\s*(.+)',
        stripped,
    )
    if prefix:
        note = strip_memory_command_fragments(prefix[1])
        return None if (filter_trivial and is_trivial_note(note)) else note
    match = re.fullmatch(
        r'(?is)(?:yaver[, ]+)?(.+?)[, .;!]+'
        r'(?:(?:(?:bunu|şunu|onu|bunları|bu\s+bilgiyi|bu\s+talimatı|bu\s+kuralı|bu\s+tercihi)(?:\s+(?:da|de))?|lütfen|sakın|bir\s+de)\s+)*'
        r'(?:hatırla|unutma|aklında\s+(?:tut|olsun|kalsın)|hafızana\s+(?:kaydet|ekle)|hafızada\s+tut|not\s+(?:al|et)|not\s+olarak\s+kaydet|kalıcı\s+olarak\s+kaydet)'
        r'(?:\s+(?:lütfen|tamam\s+mı|olur\s+mu))?[.!?]*',
        stripped,
    )
    if not match:
        return None
    raw_body = match[1].strip(' .!,')
    if raw_body.casefold() in ('bunu', 'bu bilgiyi', 'şunu', 'onu'):
        note = raw_body
    else:
        note = strip_memory_command_fragments(raw_body)
    return None if (filter_trivial and is_trivial_note(note)) else note

def forget_intent(text):
    match=re.fullmatch(r'(?is)(?:yaver[, ]+)?(.+?)\s+(?:(?:notunu|notumu|bilgisini|kaydını|kaydımı|tercihimi)\s+)?(?:hafızandan\s+)?unut[.!]*',text.strip())
    return match[1].strip() if match else None


_APP_ID_WORDS = frozenset({'org', 'com', 'net', 'kde', 'gnome', 'app', 'desktop', 'browser', 'client', 'stable', 'linux', 'github', 'yaver', 'bin'})


class MemoryStore:
    VERSION = 4
    MAX_CONVERSATIONS = 50
    MAX_CONTEXT_CHARS = 8000
    MAX_EXPLICIT_MEMORY_CONTEXT_CHARS = 2800  # <=35% cap so old memories never crowd out current task/conversation

    def __init__(self, directory):
        self.last_pruned = []
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if directory.is_symlink() or directory.stat().st_uid != os.getuid():
            raise MemoryError('Hafıza dizini güvenli değil.')
        os.chmod(directory, 0o700)
        path = directory / 'memory.sqlite3'
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            meta = os.fstat(fd)
            if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_uid != os.getuid():
                raise MemoryError('Hafıza dosyası güvenli değil.')
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        self.path = path
        self.db = sqlite3.connect(path, timeout=0.25)
        self.db.create_function('jarvis_fold',1,fold,deterministic=True)
        try:
            self.db.execute('PRAGMA foreign_keys=ON')
            self.db.execute('PRAGMA secure_delete=ON')
            self.db.execute('PRAGMA busy_timeout=250')
            try:
                self.db.execute('PRAGMA journal_mode=WAL')
                self.db.execute('PRAGMA synchronous=NORMAL')
            except sqlite3.Error:
                pass
            for sidecar in (Path(f'{path}-wal'), Path(f'{path}-shm')):
                if sidecar.exists() and not sidecar.is_symlink():
                    try:
                        os.chmod(sidecar, 0o600)
                    except OSError:
                        pass
            version = self.db.execute('PRAGMA user_version').fetchone()[0]
            if version > self.VERSION:
                raise MemoryError('Hafıza veritabanı daha yeni bir uygulama sürümü gerektiriyor.')
            if version == 0:
                with self.db:
                    self.db.execute('CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL, history INTEGER NOT NULL, voice INTEGER NOT NULL, separate INTEGER NOT NULL DEFAULT 0)')
                    self.db.execute('INSERT OR IGNORE INTO settings VALUES(1,1,1,0,1)')
                    self.db.execute(
                        'CREATE TABLE IF NOT EXISTS memories ('
                        'id TEXT PRIMARY KEY, text TEXT NOT NULL, norm TEXT NOT NULL, '
                        'created TEXT NOT NULL, updated TEXT NOT NULL, '
                        "trust_tier TEXT NOT NULL DEFAULT 'legacy_unverified', "
                        "source_origin TEXT NOT NULL DEFAULT 'legacy', "
                        "quarantine_reason TEXT NOT NULL DEFAULT '', "
                        "quarantined_at TEXT NOT NULL DEFAULT '', "
                        "verified_at TEXT NOT NULL DEFAULT '', "
                        "valid_from TEXT NOT NULL DEFAULT '', "
                        "valid_until TEXT NOT NULL DEFAULT '', "
                        "superseded_by TEXT NOT NULL DEFAULT '', "
                        "scope_type TEXT NOT NULL DEFAULT 'global', "
                        "scope_id TEXT NOT NULL DEFAULT ''"
                        ')'
                    )
                    self.db.execute('CREATE TABLE IF NOT EXISTS deleted_memories (norm TEXT PRIMARY KEY, deleted_at TEXT NOT NULL)')
                    self.db.execute('CREATE TABLE IF NOT EXISTS conversations (id TEXT PRIMARY KEY, title TEXT NOT NULL, updated TEXT NOT NULL)')
                    self.db.execute('CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY, conversation TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE, role TEXT NOT NULL, text TEXT NOT NULL, norm TEXT NOT NULL, stamp TEXT NOT NULL, status TEXT NOT NULL, source TEXT NOT NULL, sources TEXT NOT NULL)')
                    self.db.execute('CREATE INDEX IF NOT EXISTS messages_conversation ON messages(conversation,id)')
                    self.db.execute('PRAGMA user_version=4')
                version = 4
            if version == 1:
                with self.db:
                    self.db.execute('ALTER TABLE settings ADD COLUMN separate INTEGER NOT NULL DEFAULT 0')
                    self.db.execute('PRAGMA user_version=2')
                version = 2
            if version == 2:
                # Transactional backward-compatible migration: unknown-origin legacy records stay
                # `legacy_unverified` (NEVER auto-promoted to `user_confirmed`).
                with self.db:
                    self.db.execute('BEGIN IMMEDIATE')
                    tables = {row[0] for row in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                    if 'memories' not in tables:
                        self.db.execute(
                            'CREATE TABLE IF NOT EXISTS memories ('
                            'id TEXT PRIMARY KEY, text TEXT NOT NULL, norm TEXT NOT NULL, '
                            'created TEXT NOT NULL, updated TEXT NOT NULL, '
                            "trust_tier TEXT NOT NULL DEFAULT 'legacy_unverified', "
                            "source_origin TEXT NOT NULL DEFAULT 'legacy', "
                            "quarantine_reason TEXT NOT NULL DEFAULT '', "
                            "quarantined_at TEXT NOT NULL DEFAULT '', "
                            "verified_at TEXT NOT NULL DEFAULT ''"
                            ')'
                        )
                    else:
                        existing_cols = {row[1] for row in self.db.execute('PRAGMA table_info(memories)').fetchall()}
                        if 'trust_tier' not in existing_cols:
                            self.db.execute("ALTER TABLE memories ADD COLUMN trust_tier TEXT NOT NULL DEFAULT 'legacy_unverified'")
                        if 'source_origin' not in existing_cols:
                            self.db.execute("ALTER TABLE memories ADD COLUMN source_origin TEXT NOT NULL DEFAULT 'legacy'")
                        if 'quarantine_reason' not in existing_cols:
                            self.db.execute("ALTER TABLE memories ADD COLUMN quarantine_reason TEXT NOT NULL DEFAULT ''")
                        if 'quarantined_at' not in existing_cols:
                            self.db.execute("ALTER TABLE memories ADD COLUMN quarantined_at TEXT NOT NULL DEFAULT ''")
                        if 'verified_at' not in existing_cols:
                            self.db.execute("ALTER TABLE memories ADD COLUMN verified_at TEXT NOT NULL DEFAULT ''")
                    self.db.execute('CREATE TABLE IF NOT EXISTS deleted_memories (norm TEXT PRIMARY KEY, deleted_at TEXT NOT NULL)')
                    self.db.execute('PRAGMA user_version=3')
                version = 3
            if version == 3:
                # Backward-compatible v3 -> v4 migration: temporal validity, superseded facts, and scopes.
                with self.db:
                    self.db.execute('BEGIN IMMEDIATE')
                    existing_cols = {row[1] for row in self.db.execute('PRAGMA table_info(memories)').fetchall()}
                    for col_name, col_def in (
                        ('valid_from', "TEXT NOT NULL DEFAULT ''"),
                        ('valid_until', "TEXT NOT NULL DEFAULT ''"),
                        ('superseded_by', "TEXT NOT NULL DEFAULT ''"),
                        ('scope_type', "TEXT NOT NULL DEFAULT 'global'"),
                        ('scope_id', "TEXT NOT NULL DEFAULT ''"),
                    ):
                        if col_name not in existing_cols:
                            self.db.execute(f'ALTER TABLE memories ADD COLUMN {col_name} {col_def}')
                    self.db.execute("UPDATE memories SET valid_from=created WHERE valid_from=''")
                    self.db.execute('PRAGMA user_version=4')
                version = 4
            with self.db:
                conv_cols = {row[1] for row in self.db.execute('PRAGMA table_info(conversations)').fetchall()}
                if conv_cols and 'archived' not in conv_cols:
                    # Over-limit conversations are archived, never silently deleted (2026-12-14).
                    self.db.execute('ALTER TABLE conversations ADD COLUMN archived INTEGER NOT NULL DEFAULT 0')
                self.db.execute('CREATE TABLE IF NOT EXISTS operation_turns (turn TEXT PRIMARY KEY, message INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE)')
                self.db.execute(
                    'CREATE TABLE IF NOT EXISTS message_export_metadata ('
                    'message INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE, '
                    'warning TEXT NOT NULL, outcomes TEXT NOT NULL)'
                )
                self.db.execute('CREATE TABLE IF NOT EXISTS deleted_memories (norm TEXT PRIMARY KEY, deleted_at TEXT NOT NULL)')
            self._fts_ready = False
            self._fts_triggers = False
            self._init_fts5()
            self.db.execute('SELECT enabled,history,voice FROM settings WHERE id=1').fetchone()
        except Exception:
            self.db.close()
            raise

    def _init_fts5(self):
        """Initialize zero-dependency SQLite FTS5 index + auto-sync triggers for ranked memory retrieval."""
        try:
            with self.db:
                self.db.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(id UNINDEXED, norm, tokenize='unicode61')"
                )
                # Transactional synchronization triggers guarantee memories_fts never drifts from memories.
                self.db.execute(
                    'CREATE TRIGGER IF NOT EXISTS memories_fts_ai AFTER INSERT ON memories BEGIN '
                    'DELETE FROM memories_fts WHERE id=NEW.id; '
                    'INSERT INTO memories_fts(id, norm) VALUES(NEW.id, NEW.norm); '
                    'END'
                )
                self.db.execute(
                    'CREATE TRIGGER IF NOT EXISTS memories_fts_ad AFTER DELETE ON memories BEGIN '
                    'DELETE FROM memories_fts WHERE id=OLD.id; '
                    'END'
                )
                self.db.execute(
                    'CREATE TRIGGER IF NOT EXISTS memories_fts_au AFTER UPDATE OF norm ON memories BEGIN '
                    'DELETE FROM memories_fts WHERE id=OLD.id; '
                    'INSERT INTO memories_fts(id, norm) VALUES(NEW.id, NEW.norm); '
                    'END'
                )
                mem_cnt = self.db.execute('SELECT count(*) FROM memories').fetchone()[0]
                fts_cnt = self.db.execute('SELECT count(*) FROM memories_fts').fetchone()[0]
                if mem_cnt != fts_cnt:
                    self.db.execute('DELETE FROM memories_fts')
                    self.db.execute('INSERT INTO memories_fts(id, norm) SELECT id, norm FROM memories')
            self._fts_ready = True
            self._fts_triggers = True
        except sqlite3.Error:
            self._fts_ready = False
            self._fts_triggers = False

    def _fts_upsert(self, ident, norm_text):
        if not self._fts_ready or self._fts_triggers:
            return
        try:
            self.db.execute('DELETE FROM memories_fts WHERE id=?', (ident,))
            self.db.execute('INSERT INTO memories_fts(id, norm) VALUES(?,?)', (ident, norm_text))
        except sqlite3.Error:
            pass

    def _fts_delete(self, ident):
        if not self._fts_ready or self._fts_triggers:
            return
        try:
            self.db.execute('DELETE FROM memories_fts WHERE id=?', (ident,))
        except sqlite3.Error:
            pass

    def _fts_clear(self):
        if not self._fts_ready or self._fts_triggers:
            return
        try:
            self.db.execute('DELETE FROM memories_fts')
        except sqlite3.Error:
            pass

    def settings(self):
        row = self.db.execute('SELECT enabled,history,voice,separate FROM settings WHERE id=1').fetchone()
        if row is None or any(type(v) is not int or v not in (0,1) for v in row): raise MemoryError('Hafıza ayarları okunamadı.')
        return dict(zip(('enabled','history','voice','separate'), map(bool, row)))

    def configure(self, enabled, history, voice):
        with self.db:
            self.db.execute('UPDATE settings SET enabled=?,history=?,voice=?,separate=1 WHERE id=1', (bool(enabled), bool(history), bool(voice)))
        return self.settings()

    def save_memory(
        self,
        text,
        ident='',
        *,
        source_origin='user',
        trust_tier=None,
        scope_type='global',
        scope_id='',
        valid_from='',
        valid_until='',
    ):
        if not self.settings()['enabled']: raise MemoryError('Hafıza kapalı; kayıt oluşturulmadı.')
        text = text.strip()
        if not text or len(text) > 2000: raise MemoryError('Hafıza notu 1–2000 karakter olmalı.')
        if is_trivial_note(text): raise MemoryError('Selamlaşma ve sıradan ifadeler kalıcı hafıza notu olarak kaydedilmez.')
        if credential(text) or re.search(r'(?i)\b(?:şifre\w*|parola\w*|password\w*|api\s+anahtar\w*|access_token|refresh_token)\b',text): raise MemoryError('Anahtar, erişim belirteci veya parola hafızaya kaydedilmez.')
        stamp = datetime.now().astimezone().isoformat(timespec='seconds')
        st_clean = str(scope_type or 'global').strip().lower()
        if st_clean not in ('global', 'conversation', 'project'):
            st_clean = 'global'
        sid_clean = str(scope_id or '').strip()[:120] if st_clean != 'global' else ''
        vf_clean = str(valid_from or stamp).strip()[:40]
        vu_clean = str(valid_until or '').strip()[:40]
        # Defense-in-depth prompt-injection scan: suspicious records are quarantined, never placed in model context
        scan = scan_prompt_injection(text)
        origin = str(source_origin or 'user').strip().lower()[:40]
        if scan.should_quarantine:
            tier = MemoryTrustTier.QUARANTINED.value
            q_reason = scan.summary_tr
            q_at = stamp
            v_at = ''
        else:
            if trust_tier is not None:
                tier = normalize_trust_tier(trust_tier).value
            elif origin == 'auto':
                tier = MemoryTrustTier.AUTO_EXTRACTED.value
            elif origin in ('research', 'external', 'web'):
                tier = MemoryTrustTier.EXTERNAL_RESEARCH.value
            elif origin == 'legacy':
                tier = MemoryTrustTier.LEGACY_UNVERIFIED.value
            else:
                tier = MemoryTrustTier.USER_CONFIRMED.value
            q_reason = ''
            q_at = ''
            v_at = stamp if tier == MemoryTrustTier.USER_CONFIRMED.value else ''
        from .memory_policy import stored_facts
        typed = {fact.key for fact in stored_facts(text)}
        norm_text = fold(text)
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            duplicate = self.db.execute(
                "SELECT id FROM memories WHERE norm=? AND id<>? AND superseded_by='' AND scope_type=? AND scope_id=?",
                (norm_text, ident, st_clean, sid_clean),
            ).fetchone()
            if duplicate:
                if not ident:
                    return duplicate[0]
                raise MemoryError('Aynı bilgi başka bir notta zaten kayıtlı.')
            if typed and tier != MemoryTrustTier.QUARANTINED.value:
                for (other,) in self.db.execute("SELECT text FROM memories WHERE id<>? AND trust_tier<>'quarantined' AND superseded_by=''", (ident,)):
                    if any(fact.key in typed for fact in stored_facts(other)):
                        raise MemoryError('Bu tercih zaten kayıtlı. Mevcut notu düzenleyebilirsin.')
            # Explicit re-save clears a prior deletion tombstone for the exact same normalized fact
            self.db.execute('DELETE FROM deleted_memories WHERE norm=?', (norm_text,))
            if ident:
                prev_row = self.db.execute('SELECT norm FROM memories WHERE id=?', (ident,)).fetchone()
                if prev_row and prev_row[0] and prev_row[0] != norm_text:
                    self.db.execute('INSERT OR REPLACE INTO deleted_memories(norm,deleted_at) VALUES(?,?)', (prev_row[0], stamp))
                if not self.db.execute(
                    'UPDATE memories SET text=?,norm=?,updated=?,trust_tier=?,source_origin=?,quarantine_reason=?,quarantined_at=?,verified_at=?,valid_from=?,valid_until=?,scope_type=?,scope_id=? WHERE id=?',
                    (text, norm_text, stamp, tier, origin, q_reason, q_at, v_at, vf_clean, vu_clean, st_clean, sid_clean, ident),
                ).rowcount:
                    raise MemoryError('Hafıza kaydı bulunamadı.')
                self._fts_upsert(ident, norm_text)
            else:
                ident = uuid.uuid4().hex
                self.db.execute(
                    'INSERT INTO memories(id,text,norm,created,updated,trust_tier,source_origin,quarantine_reason,quarantined_at,verified_at,valid_from,valid_until,superseded_by,scope_type,scope_id) '
                    'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (ident, text, norm_text, stamp, stamp, tier, origin, q_reason, q_at, v_at, vf_clean, vu_clean, '', st_clean, sid_clean),
                )
                self._fts_upsert(ident, norm_text)
        return ident

    def supersede_memory(self, old_id, new_text, *, source_origin='user', scope_type=None, scope_id=None):
        """Replace an existing fact while recording temporal supersession (`valid_until`, `superseded_by`)."""
        row = self.db.execute('SELECT id,scope_type,scope_id FROM memories WHERE id=?', (old_id,)).fetchone()
        if row is None:
            raise MemoryError('Güncellenecek önceki hafıza kaydı bulunamadı.')
        eff_scope_type = row[1] if scope_type is None else scope_type
        eff_scope_id = row[2] if scope_id is None else scope_id
        stamp = datetime.now().astimezone().isoformat(timespec='seconds')
        # Mark old record superseded before inserting replacement so typed slot conflict doesn't block it
        with self.db:
            self.db.execute('UPDATE memories SET valid_until=?, superseded_by=? WHERE id=?', (stamp, 'pending', old_id))
        try:
            new_id = self.save_memory(
                new_text,
                source_origin=source_origin,
                scope_type=eff_scope_type,
                scope_id=eff_scope_id,
                valid_from=stamp,
            )
        except Exception:
            with self.db:
                self.db.execute("UPDATE memories SET valid_until='', superseded_by='' WHERE id=?", (old_id,))
            raise
        with self.db:
            self.db.execute('UPDATE memories SET valid_until=?, superseded_by=? WHERE id=?', (stamp, new_id, old_id))
        return new_id

    @staticmethod
    def _is_temporally_valid(valid_until: str, now_iso: str) -> bool:
        vu = str(valid_until or '').strip()
        if not vu:
            return True
        return vu > now_iso

    def memories(self, query='', offset=0, *, include_quarantined=False, include_superseded=False, scope_type='', scope_id=''):
        q = fold(query[:240])
        now_iso = datetime.now().astimezone().isoformat(timespec='seconds')
        clauses = ['instr(jarvis_fold(text),?)>0']
        params = [q]
        if not include_quarantined:
            clauses.append("trust_tier<>'quarantined'")
        if not include_superseded:
            clauses.append("superseded_by=''")
            clauses.append("(valid_until='' OR valid_until>?)")
            params.append(now_iso)
        if scope_type:
            clauses.append('scope_type=?')
            params.append(str(scope_type).strip().lower())
            if scope_id:
                clauses.append('scope_id=?')
                params.append(str(scope_id).strip())
        params.append(max(0, int(offset)))
        where_sql = ' AND '.join(clauses)
        rows = self.db.execute(
            'SELECT id,text,created,updated,trust_tier,source_origin,quarantine_reason,quarantined_at,verified_at,'
            'valid_from,valid_until,superseded_by,scope_type,scope_id '
            f'FROM memories WHERE {where_sql} ORDER BY updated DESC,id LIMIT 100 OFFSET ?',
            params,
        ).fetchall()
        out = []
        for ident, text, created, updated, tier, origin, q_reason, q_at, v_at, vf, vu, sup_by, st, sid in rows:
            out.append({
                'id': ident,
                'text': text,
                'created': created,
                'updated': updated,
                'trustTier': tier,
                'sourceOrigin': origin,
                'quarantined': (tier == MemoryTrustTier.QUARANTINED.value),
                'quarantineReason': q_reason,
                'quarantinedAt': q_at,
                'verifiedAt': v_at,
                'validFrom': vf,
                'validUntil': vu,
                'supersededBy': sup_by,
                'scopeType': st,
                'scopeId': sid,
            })
        return out

    def quarantined_memories(self):
        rows = self.db.execute(
            "SELECT id,text,created,updated,trust_tier,source_origin,quarantine_reason,quarantined_at,verified_at "
            "FROM memories WHERE trust_tier='quarantined' ORDER BY updated DESC,id LIMIT 100"
        ).fetchall()
        return [
            {
                'id': r[0], 'text': r[1], 'created': r[2], 'updated': r[3],
                'trustTier': r[4], 'sourceOrigin': r[5], 'quarantined': True,
                'quarantineReason': r[6], 'quarantinedAt': r[7], 'verifiedAt': r[8],
            }
            for r in rows
        ]

    def review_quarantined_memory(self, ident, *, action='delete', corrected_text=''):
        """Allow explicit user review, safe correction, or deletion of a quarantined record."""
        row = self.db.execute('SELECT id,text,norm FROM memories WHERE id=?', (ident,)).fetchone()
        if row is None:
            raise MemoryError('İncelenecek hafıza kaydı bulunamadı.')
        if action == 'delete':
            self.delete_memory(ident)
            return {'id': ident, 'action': 'deleted'}
        if action == 'correct':
            clean = str(corrected_text or '').strip()
            if not clean:
                raise MemoryError('Düzeltilmiş hafıza metni boş olamaz.')
            if scan_prompt_injection(clean).should_quarantine:
                raise MemoryError('Düzeltilmiş metin hâlâ güvenlik politikası/enjeksiyon kalıbı içeriyor; karantina kaldırılmadı.')
            self.save_memory(clean, ident=ident, source_origin='user', trust_tier=MemoryTrustTier.USER_CONFIRMED)
            return {'id': ident, 'action': 'corrected', 'trustTier': MemoryTrustTier.USER_CONFIRMED.value}
        raise MemoryError('Geçersiz karantina inceleme işlemi.')

    def remember(self, text, automatic=False, voice=False):
        """Save user facts as one transaction; scalar facts replace their slot.

        Human-readable canonical notes are also their portable typed identity.
        Legacy/free notes remain intact unless fully recognized and overlapping
        a new user statement. No model or archive can call this implicitly.
        """
        from .memory_policy import extract_facts
        if not self.settings()['enabled']:
            raise MemoryError('Hafıza kapalı; kayıt oluşturulmadı.')
        if voice and not self.settings()['voice']:
            raise MemoryError('Ses metni saklama izni kapalı; hafıza notu kaydedilmedi.')
        profile=extract_facts(text)
        if profile.question:raise MemoryError(profile.question)
        if not profile.facts or (not automatic and not profile.complete):
            if automatic:raise MemoryError('Kalıcı bilgi güvenle ayrıştırılamadı; kayıt oluşturulmadı.')
            cleaned_text = strip_memory_command_fragments(text) or text
            ident=self.save_memory(cleaned_text)
            return {'ids':[ident],'texts':[cleaned_text],'changed':True}
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            settings=self.settings()
            if not settings['enabled'] or (voice and not settings['voice']):
                raise MemoryError('Hafıza veya ses metni izni kapalı; kayıt oluşturulmadı.')
            return self._remember_facts(
                profile.facts,
                source_origin='auto' if automatic else 'user',
                trust_tier=MemoryTrustTier.AUTO_EXTRACTED if automatic else MemoryTrustTier.USER_CONFIRMED,
            )

    def _remember_facts(self, facts, *, source_origin='user', trust_tier=MemoryTrustTier.USER_CONFIRMED):
        from .memory_policy import stored_facts, Fact, LINUX
        incoming={fact.key:fact for fact in facts}
        rows=self.db.execute("SELECT id,text FROM memories WHERE trust_tier<>'quarantined' ORDER BY updated DESC,id").fetchall()
        original=dict(rows)
        planned=dict(rows)
        # Split only fully understood legacy compounds relevant to this update;
        # never silently discard a remainder of a free-form personal note.
        for ident,old in rows:
            facts=stored_facts(old)
            if len(facts)>1 and any(f.key in incoming for f in facts):
                for index,fact in enumerate(facts):
                    planned[ident if index==0 else uuid.uuid4().hex]=fact.text
        saved=[];effective=[]
        for key,fact in incoming.items():
            matches=[]
            for ident,old in planned.items():
                old_facts=stored_facts(old)
                if len(old_facts)==1 and old_facts[0].key==key:
                    matches.append((ident,old_facts[0]))
            # A generic Linux statement must not erase a known distribution.
            if fact==Fact('os','Linux'):
                specific=next((old for _,old in matches if old.value in LINUX),None)
                if specific:fact=specific
            ident=matches[0][0] if matches else uuid.uuid4().hex
            planned[ident]=fact.text
            for duplicate,_ in matches[1:]:planned.pop(duplicate)
            saved.append(ident);effective.append(fact.text)
        stamp=datetime.now().astimezone().isoformat(timespec='seconds')
        changed=planned!=original
        tier_val = normalize_trust_tier(trust_tier).value
        v_at = stamp if tier_val == MemoryTrustTier.USER_CONFIRMED.value else ''
        for ident in original.keys()-planned.keys():
            self.db.execute('DELETE FROM memories WHERE id=?',(ident,))
            self._fts_delete(ident)
        for ident,new in planned.items():
            scan = scan_prompt_injection(new)
            row_tier = MemoryTrustTier.QUARANTINED.value if scan.should_quarantine else tier_val
            q_reason = scan.summary_tr if scan.should_quarantine else ''
            q_at = stamp if scan.should_quarantine else ''
            norm_new = fold(new)
            self.db.execute('DELETE FROM deleted_memories WHERE norm=?', (norm_new,))
            if ident not in original:
                self.db.execute(
                    'INSERT INTO memories(id,text,norm,created,updated,trust_tier,source_origin,quarantine_reason,quarantined_at,verified_at) '
                    'VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (ident, new, norm_new, stamp, stamp, row_tier, source_origin, q_reason, q_at, '' if scan.should_quarantine else v_at),
                )
                self._fts_upsert(ident, norm_new)
            elif original[ident]!=new:
                self.db.execute(
                    'UPDATE memories SET text=?,norm=?,updated=?,trust_tier=?,source_origin=?,quarantine_reason=?,quarantined_at=?,verified_at=? WHERE id=?',
                    (new, norm_new, stamp, row_tier, source_origin, q_reason, q_at, '' if scan.should_quarantine else v_at, ident),
                )
                self._fts_upsert(ident, norm_new)
        return {'ids':saved,'texts':effective,'changed':changed,
                'updated':any(ident in original and original[ident]!=new for ident,new in planned.items())}

    def forget(self,query,ident=''):
        if ident:matches=[row for row in self.memories() if row['id']==ident]
        else:
            if not query.strip():raise MemoryError('Unutulacak notu belirt.')
            matches=self.memories(query)
            exact=[row for row in matches if fold(row['text'])==fold(query)]
            if exact:matches=exact
        if not matches:raise MemoryError('Bu bilgiyle eşleşen hafıza notu yok; kayıt silinmedi.')
        if len(matches)!=1:raise MemoryError('Birden fazla not eşleşiyor. Hafıza ekranından silmek istediğin notu seç.')
        self.delete_memory(matches[0]['id'])
        return matches[0]['id']

    def delete_memory(self, ident):
        stamp = datetime.now().astimezone().isoformat(timespec='seconds')
        with self.db:
            row = self.db.execute('SELECT norm FROM memories WHERE id=?', (ident,)).fetchone()
            if row and row[0]:
                self.db.execute('INSERT OR REPLACE INTO deleted_memories(norm,deleted_at) VALUES(?,?)', (row[0], stamp))
            self.db.execute('DELETE FROM memories WHERE id=?', (ident,))
            self._fts_delete(ident)

    def memory_scope(self):
        import hashlib,json
        rows=self.db.execute("SELECT id,text,updated FROM memories WHERE trust_tier<>'quarantined' ORDER BY id").fetchall()
        return {'count':len(rows),'revision':hashlib.sha256(json.dumps(rows,ensure_ascii=False).encode()).hexdigest()}

    def clear_memories(self, expected=None):
        stamp = datetime.now().astimezone().isoformat(timespec='seconds')
        with self.db:
            if expected is not None and self.memory_scope()['revision']!=expected:raise MemoryError('Hafıza notları değişti; kapsamı yeniden inceleyip onayla.')
            for (norm_val,) in self.db.execute('SELECT norm FROM memories').fetchall():
                if norm_val:
                    self.db.execute('INSERT OR REPLACE INTO deleted_memories(norm,deleted_at) VALUES(?,?)', (norm_val, stamp))
            self.db.execute('DELETE FROM memories')
            self._fts_clear()
            if self.db.execute('SELECT count(*) FROM memories').fetchone()[0]:raise MemoryError('Hafıza notlarının silindiği doğrulanamadı.')

    def _prune_conversations_locked(self, active_id='', limit=None):
        """Must be called inside an active DB transaction. Keeps newest `limit` conversations
        and ALWAYS protects `active_id`. Cascades message deletion via ON DELETE CASCADE."""
        max_keep = self.MAX_CONVERSATIONS if limit is None else max(1, int(limit))
        rows = self.db.execute(
            'SELECT c.id FROM conversations c WHERE c.archived=0 '
            'ORDER BY c.updated DESC, '
            'COALESCE((SELECT MAX(m.id) FROM messages m WHERE m.conversation=c.id), 0) DESC, '
            'c.rowid DESC'
        ).fetchall()
        ordered = [r[0] for r in rows]
        if len(ordered) <= max_keep:
            return []
        keep = []
        if active_id and active_id in ordered:
            keep.append(active_id)
        for cid in ordered:
            if len(keep) >= max_keep:
                break
            if cid not in keep:
                keep.append(cid)
        keep_set = set(keep)
        evict = [cid for cid in ordered if cid not in keep_set]
        for cid in evict:
            self.db.execute('UPDATE conversations SET archived=1 WHERE id=?', (cid,))
        return evict

    def prune_conversations(self, active_id='', limit=None):
        """Atomically prune oldest conversations beyond MAX_CONVERSATIONS while protecting active_id."""
        with self.db:
            pruned = self._prune_conversations_locked(active_id=active_id, limit=limit)
        self.last_pruned = pruned
        return pruned

    def append_turn(self, conversation, messages, *, active_id=''):
        self.last_pruned = []
        settings = self.settings()
        if not settings['history'] or (not settings['separate'] and not settings['enabled']): return False
        if len(messages) != 2: raise MemoryError('Konuşma kaydı biçimi geçersiz.')
        if any(m.get('source') == 'voice' for m in messages) and not settings['voice']: return False
        if any(credential(m['text']) for m in messages):
            raise MemoryError('Gizli kimlik bilgisi içeren konuşma turu saklanmadı.')
        messages = [{**m, 'text': mask_tokens(m['text'])} for m in messages]
        stamp = datetime.now().astimezone().isoformat(timespec='seconds')
        protected = active_id or conversation
        with self.db:
            self.db.execute('INSERT INTO conversations(id,title,updated,archived) VALUES(?,?,?,0) ON CONFLICT(id) DO UPDATE SET updated=excluded.updated, archived=0', (conversation,messages[0]['text'][:80],stamp))
            for m in messages:
                if m['role'] not in ('user','assistant'): raise MemoryError('Konuşma rolü geçersiz.')
                saved=self.db.execute('INSERT INTO messages(conversation,role,text,norm,stamp,status,source,sources) VALUES(?,?,?,?,?,?,?,?)',
                                (conversation,m['role'],m['text'][:200000],fold(m['text'][:200000]),m.get('time',''),m.get('status',''),m.get('source','typed'),json.dumps(m.get('sources',[])[:MAX_MESSAGE_SOURCES])))
                if m['role'] == 'assistant' and (m.get('operationDetails') or m.get('searchWarning')):
                    from .diagnostics import sanitize_export
                    warning = sanitize_export(m.get('searchWarning'), private=True)[:1000]
                    details = [sanitize_export(item, private=True)[:500]
                               for item in m.get('operationDetails', [])[:80] if isinstance(item, str)]
                    self.db.execute('INSERT INTO message_export_metadata VALUES(?,?,?)',
                                    (saved.lastrowid, warning, json.dumps(details)))
                if m['role']=='assistant' and m.get('operation_turn') and m.get('turn_id'):
                    self.db.execute('INSERT OR IGNORE INTO operation_turns VALUES(?,?)',(m['turn_id'],saved.lastrowid))
            self.last_pruned = self._prune_conversations_locked(active_id=protected)
        return True

    INTERRUPTED_STATUS = 'Yarım kaldı'
    PENDING_STATUS_PREFIXES = ('Yanıt bekleniyor', 'Sağlayıcı uyandırılıyor', 'Sağlayıcıya bağlanılıyor', 'Tercih edilen sağlayıcıya bağlanılıyor')

    @classmethod
    def _is_placeholder(cls, text, status):
        return not str(text or '').strip() and str(status or '').startswith(cls.PENDING_STATUS_PREFIXES)

    def begin_turn(self, conversation, messages, *, active_id=''):
        """Write the user message and an assistant placeholder as soon as a turn starts (write-ahead).

        The assistant row is linked to its turn id, so finish_turn later updates it in place; if the app stops,
        the conversation still holds the question and shows the turn as interrupted.
        """
        if len(messages) != 2 or not messages[1].get('turn_id'):
            raise MemoryError('Konuşma kaydı biçimi geçersiz.')
        first = [dict(messages[0]), dict(messages[1], operation_turn=True)]
        return self.append_turn(conversation, first, active_id=active_id)

    def finish_turn(self, conversation, turn, messages, *, active_id=''):
        """Store a turn's final answer, status and sources in the row begin_turn wrote (or append the pair)."""
        self.last_pruned = []
        if len(messages) != 2:
            raise MemoryError('Konuşma kaydı biçimi geçersiz.')
        settings = self.settings()
        if not settings['history'] or (not settings['separate'] and not settings['enabled']):
            return False
        answer = messages[1]
        text = str(answer.get('text') or '')[:200000]
        if credential(text) or credential(str(messages[0].get('text') or '')):
            raise MemoryError('Gizli kimlik bilgisi içeren konuşma turu saklanmadı.')
        text = mask_tokens(text)
        row = self.db.execute(
            "SELECT m.id FROM operation_turns o JOIN messages m ON m.id=o.message "
            "WHERE o.turn=? AND m.conversation=? AND m.role='assistant'", (str(turn), conversation)).fetchone()
        if row is None:
            return self.append_turn(conversation, messages, active_id=active_id)
        stamp = datetime.now().astimezone().isoformat(timespec='seconds')
        with self.db:
            self.db.execute(
                'UPDATE messages SET text=?,norm=?,status=?,sources=? WHERE id=?',
                (text, fold(text), str(answer.get('status') or ''),
                 json.dumps(list(answer.get('sources') or [])[:MAX_MESSAGE_SOURCES]), row[0]))
            if answer.get('operationDetails') or answer.get('searchWarning'):
                from .diagnostics import sanitize_export
                warning = sanitize_export(answer.get('searchWarning'), private=True)[:1000]
                details = [sanitize_export(item, private=True)[:500]
                           for item in answer.get('operationDetails', [])[:80] if isinstance(item, str)]
                self.db.execute('INSERT OR REPLACE INTO message_export_metadata VALUES(?,?,?)',
                                (row[0], warning, json.dumps(details)))
            self.db.execute('UPDATE conversations SET updated=? WHERE id=?', (stamp, conversation))
        return True

    def discard_turn(self, conversation, turn):
        """Remove a still-unanswered placeholder pair that a resumed turn replaces (never a finished answer)."""
        row = self.db.execute(
            "SELECT m.id,m.text,m.status FROM operation_turns o JOIN messages m ON m.id=o.message "
            "WHERE o.turn=? AND m.conversation=? AND m.role='assistant'", (str(turn), conversation)).fetchone()
        if row is None or not self._is_placeholder(row[1], row[2]):  # only an unanswered placeholder is removed
            return False
        with self.db:
            user = self.db.execute(
                "SELECT id FROM messages WHERE conversation=? AND id<? AND role='user' ORDER BY id DESC LIMIT 1",
                (conversation, row[0])).fetchone()
            self.db.execute('DELETE FROM operation_turns WHERE turn=?', (str(turn),))
            self.db.execute('DELETE FROM message_export_metadata WHERE message=?', (row[0],))
            self.db.execute('DELETE FROM messages WHERE id=?', (row[0],))
            if user is not None:
                self.db.execute('DELETE FROM messages WHERE id=?', (user[0],))
            if not self.db.execute('SELECT 1 FROM messages WHERE conversation=? LIMIT 1', (conversation,)).fetchone():
                self.db.execute('DELETE FROM conversations WHERE id=?', (conversation,))
        return True

    def complete_operation(self,conversation,turn,text,status):
        if not self.settings()['history'] or credential(text):
            return False
        text=text[:200000]
        with self.db:
            match=self.db.execute(
                'UPDATE messages SET text=?,norm=?,status=? WHERE conversation=? AND role=\'assistant\' '
                'AND id=(SELECT message FROM operation_turns WHERE turn=?)',
                (text,fold(text),status,conversation,turn))
        return bool(match.rowcount)

    def conversations(self, query='', offset=0):
        # Without a query only active conversations are listed; a search also finds archived ones.
        q = fold(str(query or '')[:240])
        return [{'id': row[0], 'title': row[1], 'updated': row[2], 'archived': bool(row[3])} for row in self.db.execute(
            'SELECT c.id,c.title,c.updated,c.archived FROM conversations c '
            'WHERE (?<>\'\' OR c.archived=0) AND (instr(jarvis_fold(c.title),?)>0 OR EXISTS(SELECT 1 FROM messages m WHERE m.conversation=c.id AND instr(jarvis_fold(m.text),?)>0)) '
            'ORDER BY c.archived ASC, c.updated DESC, COALESCE((SELECT MAX(m.id) FROM messages m WHERE m.conversation=c.id), 0) DESC, c.rowid DESC '
            'LIMIT ? OFFSET ?', (q,q,q,self.MAX_CONVERSATIONS,max(0,int(offset))))]

    def latest_conversation(self):
        """The chat used last, whatever the list on the history page is searched for."""
        row = self.db.execute('SELECT id,title,updated FROM conversations WHERE archived=0 ORDER BY updated DESC, rowid DESC LIMIT 1').fetchone()
        return {'id': row[0], 'title': row[1], 'updated': row[2]} if row else {}

    def open_conversation(self, ident):
        messages = []
        rows = self.db.execute(
            "SELECT role,substr(text,1,12000),stamp,status,source,sources,metadata.warning,metadata.outcomes, "
            "CASE WHEN length(text)>12000 THEN messages.id ELSE NULL END, operation.turn "
            "FROM messages LEFT JOIN message_export_metadata AS metadata ON metadata.message=messages.id "
            "LEFT JOIN operation_turns AS operation ON operation.message=messages.id "
            "WHERE conversation=? ORDER BY messages.id ASC", (ident,)
        ).fetchall()
        for role,text,stamp,status,source,raw_sources,warning,outcomes,full_text_id,turn_id in rows:
            if role not in ('user','assistant') or not isinstance(text,str):
                raise MemoryError('Konuşma kaydı biçimi geçersiz; mevcut veriler değiştirilmedi.')
            try:
                sources = json.loads(raw_sources)
            except (ValueError, TypeError):
                raise MemoryError('Konuşma kaydı biçimi geçersiz; mevcut veriler değiştirilmedi.') from None
            if not isinstance(sources,list): raise MemoryError('Kaynak bağlantısı kaydı geçersiz.')
            sources = [dict({'title':x['title'][:200], 'url':x['url'][:2048]},
                            **{k:str(x[k])[:160] for k in ('published','modified','crawled','retrieved','verification','data_time','provider','provenance') if k in x}) for x in sources[:MAX_MESSAGE_SOURCES]
                       if isinstance(x,dict) and isinstance(x.get('title'),str) and isinstance(x.get('url'),str)]
            if role == 'assistant' and self._is_placeholder(text, status):
                # The app stopped before this turn finished: keep the question and say so instead of a stuck bubble.
                status = self.INTERRUPTED_STATUS
                text = 'Bu istek tamamlanmadan Yaver kapandı veya bağlantı kesildi; sonucu doğrulanmadı.'
            message={'role':role,'text':text,'time':stamp,'status':status,'source':source,'sources':sources}
            if role == 'assistant' and turn_id:
                message['turn_id'] = turn_id
            if full_text_id is not None:
                message['fullTextId'] = full_text_id
                message['status'] = ' · '.join(filter(None, (status, 'Uzun ileti görünümde kısaltıldı')))
            if warning:
                message['searchWarning'] = warning
            if outcomes:
                try:
                    saved_outcomes = json.loads(outcomes)
                except (ValueError, TypeError):
                    saved_outcomes = []
                if isinstance(saved_outcomes, list):
                    message['operationDetails'] = [item for item in saved_outcomes[:80] if isinstance(item, str)]
            if (role == 'assistant' and not status.startswith('Tamamlanamadı') and sources
                    and all(s.get('provenance') in ('page_read','publisher_feed') for s in sources)):
                message['researchVerified']=True
            messages.append(message)
        return messages

    def conversation_full_texts(self, ident, ids):
        message_ids = tuple(dict.fromkeys(i for i in ids[:100] if type(i) is int and i > 0))
        if not message_ids:
            return {}
        bindings = ','.join('?' for _ in message_ids)
        rows = self.db.execute(
            f'SELECT id,text FROM messages WHERE conversation=? AND id IN ({bindings})',
            (ident, *message_ids),
        )
        return dict(rows)

    def delete_conversation(self, ident):
        with self.db: self.db.execute('DELETE FROM conversations WHERE id=?', (ident,))

    def history_scope(self):
        import hashlib
        rows=self.db.execute('SELECT id,title,updated,archived FROM conversations ORDER BY id').fetchall()
        msg_count=self.db.execute('SELECT count(*) FROM messages').fetchone()[0]
        archived=sum(1 for r in rows if r[3])
        return {'count':len(rows),'active':len(rows)-archived,'archived':archived,'messages':msg_count,
                'revision':hashlib.sha256(json.dumps([[list(r[:3]) for r in rows],msg_count],ensure_ascii=False).encode()).hexdigest()}

    def clear_conversations(self, expected=None):
        with self.db:
            if expected is not None and self.history_scope()['revision']!=expected:
                raise MemoryError('Konuşma geçmişi değişti; kapsamı yeniden inceleyip onayla.')
            self.db.execute('DELETE FROM messages')
            self.db.execute('DELETE FROM conversations')
            if self.db.execute('SELECT count(*) FROM conversations').fetchone()[0] or self.db.execute('SELECT count(*) FROM messages').fetchone()[0]:
                raise MemoryError('Konuşma geçmişinin silindiği doğrulanamadı.')

    def context(self, query, conversation='', *, project_id='', app=''):
        """Notes and past messages for this request. `app` is the window in front: a note that names it applies even
        when the request does not repeat the name (idea: Freefall's per-app notes, MIT)."""
        from .memory_policy import automatic_note
        now_iso = datetime.now().astimezone().isoformat(timespec='seconds')
        deleted_norms = {
            r[0] for r in self.db.execute('SELECT norm FROM deleted_memories').fetchall()
            if r and r[0] and len(r[0]) >= 4
        }
        superseded_norms = {
            r[0] for r in self.db.execute("SELECT norm FROM memories WHERE superseded_by<>''").fetchall()
            if r and r[0] and len(r[0]) >= 4
        }
        retired_norms = deleted_norms | superseded_norms
        active_norms = {
            r[0] for r in self.db.execute("SELECT norm FROM memories WHERE superseded_by='' AND trust_tier<>'quarantined'").fetchall()
            if r and r[0]
        }
        # Extract distinctive clauses, alphanumeric tokens, and ordinary Turkish fact signatures from
        # deleted/superseded memories that do NOT exist in any active memory so paraphrases and
        # changed preferences in old chat history can never resurrect retired facts.
        active_blob = ' '.join(active_norms)
        active_tokens = set(re.findall(r'[a-z0-9]{3,}', active_blob))
        _generic_tr = {
            'ben', 'benim', 'beni', 'bana', 'sen', 'senin', 'bir', 'iki', 'veya', 'ile', 'icin',
            'gibi', 'daha', 'cok', 'az', 'en', 'olan', 'olarak', 'var', 'yok', 'bu', 'su', 'o',
            'favori', 'tercih', 'tercihim', 'seviyorum', 'severim', 'sevdigim', 'kullaniyorum',
            'kullanirim', 'yasiyorum', 'oturuyorum', 'calisiyorum', 'adim', 'adi', 'isim', 'ismi',
            'renk', 'rengim', 'proje', 'kodum', 'kodu', 'not', 'notum', 'hatirla', 'unutma',
            'sistem', 'bilgisayar', 'masa', 'masaustu', 'degil', 'artik', 'hep', 'her', 'zaman',
            'oldu', 'oldugunu', 'olduguna', 'yeni', 'eski', 'genel', 'bilgi', 'hakkinda',
        }
        deleted_markers = set(retired_norms)
        retired_token_sets: list[set[str]] = []
        retired_unique_values: set[str] = set()
        for dn in retired_norms:
            for part in re.split(r'\s+ve\s+|[,;:]', dn):
                seg = part.strip()
                if len(seg) >= 10 and seg not in active_blob:
                    deleted_markers.add(seg)
            for tok in re.findall(r'[a-z0-9]+(?:-[a-z0-9]+)+|[a-z]+\d+[a-z0-9]*|\d+[a-z]+[a-z0-9]*', dn):
                if len(tok) >= 5 and any(c.isalpha() for c in tok) and any(c.isdigit() for c in tok) and tok not in active_blob:
                    deleted_markers.add(tok)
            raw_words = [w for w in re.findall(r'[a-z0-9]{3,}', dn) if w not in _generic_tr]
            # Keep stems (first 5 chars for longer Turkish inflected words) that are absent from active memories
            exclusive_words = [w for w in raw_words if w not in active_tokens and (len(w) < 5 or not any(at.startswith(w[:5]) for at in active_tokens))]
            if exclusive_words:
                retired_token_sets.append(set(exclusive_words))
                # Distinctive non-active leaf value (e.g. 'pamuk', 'mor', 'bursa', 'kahve', 'emacs')
                if len(exclusive_words) <= 2:
                    for ew in exclusive_words:
                        if len(ew) >= 3:
                            retired_unique_values.add(ew)

        def memory_copy(role, text):
            # Keep history intact without reviving a deleted or superseded note through its
            # original message, paraphrased replies, profile-list responses, or stale summaries.
            if ((role == 'user' and (remember_intent(text) or automatic_note(text)))
                    or (role == 'assistant' and text.startswith(('Kalıcı hafızanda kayıtlı bilgiler:',
                        'Hafızaya kaydettim:', 'Hafızandaki bilgileri güncelledim:',
                        'Bu bilgiler zaten hafızanda kayıtlı;')))):
                return True
            if deleted_markers or retired_token_sets or retired_unique_values:
                folded_msg = fold(text)
                if any(dm in folded_msg for dm in deleted_markers):
                    return True
                msg_words = set(re.findall(r'[a-z0-9]{3,}', folded_msg))
                if msg_words:
                    def _word_matches(target: str) -> bool:
                        if target in msg_words:
                            return True
                        if len(target) >= 4:
                            stem = target[: min(len(target), 5)]
                            return any(mw.startswith(stem) for mw in msg_words)
                        return False

                    for tset in retired_token_sets:
                        matched = sum(1 for t in tset if _word_matches(t))
                        if (len(tset) == 1 and matched == 1) or (len(tset) >= 2 and matched >= 2):
                            return True
                    # Single distinctive deleted value combined with memory/personal cue in paraphrased message
                    if retired_unique_values and any(
                        cue in folded_msg for cue in ('hatirliyor', 'not et', 'kaydet', 'tercih', 'favori', 'sever', 'seviyor', 'adi ', 'adiniz', 'yasiyor', 'rengi', 'kodu')
                    ):
                        if any(_word_matches(uv) for uv in retired_unique_values):
                            return True
            return False

        def recall_eligible(text, trust_tier, valid_until='', superseded_by='', scope_type='global', scope_id=''):
            if not guide_preference_applies(text, query):
                return False
            if trust_tier not in RECALLABLE_TRUST_TIERS:
                return False
            if superseded_by:
                return False
            if not self._is_temporally_valid(valid_until, now_iso):
                return False
            if scope_type == 'conversation' and scope_id != str(conversation or ''):
                return False
            if scope_type == 'project' and scope_id != str(project_id or ''):
                return False
            # Defense-in-depth live scan before prompt construction or token-budget allocation
            if scan_prompt_injection(text).should_quarantine:
                return False
            return True

        settings = self.settings()
        if not settings['enabled']:
            return []
        stopwords = {'yaver','jarvis','gecen','hafta','hatirliyor','musun','bugun','nedir','nasil','neden','hangi','hakkinda','kullaniyorum','bir','ve','mi','mu','bu','ne'}
        tokens = list(dict.fromkeys(x for x in re.findall(r'\w+', fold(query)) if len(x) > 1 and x not in stopwords))[:8]
        tier_rank = (
            "CASE trust_tier "
            "WHEN 'user_confirmed' THEN 0 "
            "WHEN 'auto_extracted' THEN 1 "
            "WHEN 'external_research' THEN 2 "
            "WHEN 'legacy_unverified' THEN 3 "
            "ELSE 9 END"
        )
        explicit_items = []
        # Response preferences apply independently of literal word overlap.
        prefixes = ['Yanıt uzunluğu: ', 'Yanıt dili: ']
        if re.search(r'komut|terminal|shell|linux|dosya|dizin|klasor|pacman|\b(?:ls|cd|apt)\b', fold(query)):
            prefixes += ['Komut tercihi: ', 'Terminal kabuğu: ']
        where = ' OR '.join('substr(text,1,?)=?' for _ in prefixes)
        params = [item for prefix in prefixes for item in (len(prefix), prefix)]
        for ident, text, updated, tier, origin, vu, sup_by, st, sid in self.db.execute(
            f"SELECT id,text,updated,trust_tier,source_origin,valid_until,superseded_by,scope_type,scope_id FROM memories WHERE trust_tier<>'quarantined' AND superseded_by='' AND ({where}) ORDER BY {tier_rank} ASC, updated DESC LIMIT 8",
            params,
        ):
            if not recall_eligible(text, tier, vu, sup_by, st, sid):
                continue
            explicit_items.append({'type': 'explicit_memory', 'id': ident, 'updated': updated, 'trust': tier, 'source': origin, 'scope': st, 'text': text[:800]})
            if len(explicit_items) >= 4:
                break
        app_words = [w for w in re.findall(r'[a-z0-9]{3,}', fold(app)) if w not in _APP_ID_WORDS]
        if app_words:
            names_app = re.compile(r'(?<![a-z0-9])(?:' + '|'.join(app_words) + r')(?![a-z0-9])')
            found = 0
            for ident, text, updated, tier, origin, vu, sup_by, st, sid in self.db.execute(
                "SELECT id,text,updated,trust_tier,source_origin,valid_until,superseded_by,scope_type,scope_id FROM memories "
                f"WHERE trust_tier<>'quarantined' AND superseded_by='' AND ({' OR '.join('instr(jarvis_fold(text),?)>0' for _ in app_words)}) "
                f"ORDER BY {tier_rank} ASC, updated DESC LIMIT 12", app_words,
            ):
                if found >= 2 or len(explicit_items) >= 5:
                    break
                if (names_app.search(fold(text)) and recall_eligible(text, tier, vu, sup_by, st, sid)
                        and not any(item['id'] == ident for item in explicit_items)):
                    explicit_items.append({'type': 'explicit_memory', 'id': ident, 'updated': updated, 'trust': tier, 'source': origin, 'scope': st, 'text': text[:800]})
                    found += 1
        if tokens:
            matched_rows = []
            if self._fts_ready:
                safe_fts_terms = [re.sub(r'[^a-z0-9]', '', t) for t in tokens]
                safe_fts_terms = [t for t in safe_fts_terms if len(t) >= 2]
                if safe_fts_terms:
                    fts_expr = ' OR '.join(f'"{t}"*' for t in safe_fts_terms[:8])
                    try:
                        matched_rows = self.db.execute(
                            'SELECT m.id,m.text,m.updated,m.trust_tier,m.source_origin,m.valid_until,m.superseded_by,m.scope_type,m.scope_id '
                            'FROM memories_fts f JOIN memories m ON m.id=f.id '
                            f"WHERE memories_fts MATCH ? AND m.trust_tier<>'quarantined' AND m.superseded_by='' "
                            f'ORDER BY {tier_rank} ASC, bm25(memories_fts) ASC, m.updated DESC LIMIT 12',
                            (fts_expr,),
                        ).fetchall()
                    except sqlite3.Error:
                        matched_rows = []
            if len(matched_rows) < 6:
                seen_ids = {r[0] for r in matched_rows}
                where = ' OR '.join('instr(jarvis_fold(text),?)>0' for _ in tokens)
                for row in self.db.execute(
                    f"SELECT id,text,updated,trust_tier,source_origin,valid_until,superseded_by,scope_type,scope_id FROM memories WHERE trust_tier<>'quarantined' AND superseded_by='' AND ({where}) ORDER BY {tier_rank} ASC, updated DESC LIMIT 12",
                    tokens,
                ):
                    if row[0] not in seen_ids:
                        matched_rows.append(row)
                        seen_ids.add(row[0])
            for ident, text, updated, tier, origin, vu, sup_by, st, sid in matched_rows:
                if len(explicit_items) >= 6:
                    break
                if not recall_eligible(text, tier, vu, sup_by, st, sid):
                    continue
                if not any(item.get('id') == ident for item in explicit_items):
                    explicit_items.append({'type': 'explicit_memory', 'id': ident, 'updated': updated, 'trust': tier, 'source': origin, 'scope': st, 'text': text[:800]})

        conv_items = []
        seen_conv_keys = set()
        if settings['history']:
            for role, text in reversed(self.db.execute('SELECT role,text FROM messages WHERE conversation=? ORDER BY id DESC LIMIT 8', (conversation,)).fetchall()):
                if memory_copy(role, text):
                    continue
                if scan_prompt_injection(text).should_quarantine:
                    continue
                ckey = (role, fold(text[:160]))
                if ckey in seen_conv_keys:
                    continue
                seen_conv_keys.add(ckey)
                conv_items.append({'type': 'conversation', 'role': role, 'text': text[:700]})
            if tokens:
                # Another conversation is related only when it shares at least two distinctive words with the
                # request (one common word such as "oyun" or "hava" must not pull unrelated chats into context).
                sig = [t for t in tokens if len(t) >= 3] or tokens
                need = min(2, len(sig))
                score = ' + '.join('(instr(jarvis_fold(text),?)>0)' for _ in sig)
                for role, text in self.db.execute('SELECT role,text FROM messages WHERE conversation<>? AND (' + score + ')>=? ORDER BY (' + score + ') DESC, id DESC LIMIT 4', [conversation, *sig, need, *sig]):
                    if memory_copy(role, text) or not guide_preference_applies(text, query):
                        continue
                    if scan_prompt_injection(text).should_quarantine:
                        continue
                    ckey = (role, fold(text[:160]))
                    if ckey in seen_conv_keys:
                        continue
                    seen_conv_keys.add(ckey)
                    conv_items.append({'type': 'related_history', 'role': role, 'text': text[:700]})

        # Relevance-aware bounded budget: cap explicit memories (<=35% when conversation exists)
        # so large volumes of old memories NEVER crowd out current conversation continuity.
        bounded, size = [], 0
        mem_cap = self.MAX_EXPLICIT_MEMORY_CONTEXT_CHARS if conv_items else self.MAX_CONTEXT_CHARS
        mem_size = 0
        for item in explicit_items:
            item_len = len(json.dumps(item, ensure_ascii=False))
            if mem_size + item_len > mem_cap or size + item_len > self.MAX_CONTEXT_CHARS:
                continue
            bounded.append(item)
            mem_size += item_len
            size += item_len
        for item in conv_items:
            item_len = len(json.dumps(item, ensure_ascii=False))
            if size + item_len > self.MAX_CONTEXT_CHARS:
                break
            bounded.append(item)
            size += item_len
        return bounded

    def close(self): self.db.close()

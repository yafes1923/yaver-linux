"""How long Yaver keeps each of its own records, and what happens to the rest.

Every table and every growing file has one line in RECORDS; a test reads the source and fails when a new one has none. Most
records already bound themselves where they are written. The few that did not are listed in MOVES: what is over the limit goes
whole into an archive, is read back there, and only then leaves its table. Nothing is thrown away here, and put_back() undoes it.
What belongs to the owner (chats, notes, documents, produced files, backups) is never touched automatically.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
from typing import Any, Callable
import zlib

from .db_recovery import connect_readonly

ARCHIVE = "record-archive.sqlite3"
MARK = ".record-sweep"
EVERY_S = 24 * 3600.0
AT_ONCE = 500  # rows of one record in one round, so nobody waits for a long history

BOUND, FIXED, OWNER, LEDGER, MOVED = "bound", "fixed", "owner", "ledger", "moved"
# table -> (kind, limit or reason)
RECORDS: dict[str, tuple[str, str]] = {
    "tasks": (BOUND, "200 finished, open ones stay"),
    "effect_fences": (LEDGER, "one id per system change: an old plan must never run twice"),
    "task_scopes": (BOUND, "120 tasks"),
    "authorization_audit": (BOUND, "1000 decisions"),
    "owner_words": (BOUND, "120 chats"),
    "owner_standing_bans": (OWNER, "a ban said for good stays; 300 of single chats"),
    "automation_tasks": (OWNER, "until the owner deletes the task"),
    "automation_runs": (BOUND, "with its task; 200 per task with the automation archive"),
    "automation_steps": (BOUND, "with its run"),
    "runs": (OWNER, "the automation archive itself"),
    "automation_login_events": (MOVED, "with its task; a row that is gone would start the task again for an old login"),
    "guardian_config": (FIXED, "one row per setting"),
    "guardian_findings": (BOUND, "300"),
    "guardian_issues": (MOVED, "resolved ones: 1000 and at least 30 days; open ones always"),
    "guardian_baselines": (BOUND, "120"),
    "guardian_permissions": (MOVED, "ended ones: 200 and at least 90 days; those in force always"),
    "guardian_deleted_history": (MOVED, "500 names of deleted events"),
    "file_scan_cache": (BOUND, "200000 rows"),
    "kde_changes": (BOUND, "newest changes that can be undone"),
    "operational_lessons": (BOUND, "120"),
    "task_contexts": (BOUND, "40 chats"),
    "task_checkpoints": (BOUND, "newest per owner"),
    "task_steps": (BOUND, "the last turn of the newest 40 chats"),
    "artifact_registry": (OWNER, "one row per file Yaver made"),
    "monthly_usage": (LEDGER, "one row per month"),
    "usage_events": (BOUND, "newest calls"),
    "indexed_roots": (OWNER, "folders the owner chose"),
    "indexed_documents": (OWNER, "one row per document in those folders"),
    "excluded_documents": (OWNER, "one row per document the owner left out"),
    "documents_fts": (OWNER, "search text of the documents"),
    "document_links": (OWNER, "links between the documents"),
    "learning_settings": (FIXED, "one row per setting"),
    "learning_episodes": (BOUND, "cleaned by learning upkeep"),
    "learning_episode_feedback": (BOUND, "goes with its episode"),
    "learned_lessons": (BOUND, "cleaned by learning upkeep"),
    "learned_lessons_fts_word": (BOUND, "with its lesson"),
    "learned_lessons_fts_tri": (BOUND, "with its lesson"),
    "deleted_tombstones": (BOUND, "by age"),
    "learned_skills": (OWNER, "until the owner deletes the skill"),
    "desktop_method_profiles": (BOUND, "cleaned by learning upkeep"),
    "guardian_behavior_profiles": (FIXED, "one row per measure and kind of work"),
    "learning_maintenance_runs": (MOVED, "200"),
    "improvement_proposals": (OWNER, "until the owner decides"),
    "autonomous_research_runs": (BOUND, "newest per category"),
    "research_dedup_topics": (BOUND, "cleared with the research"),
    "bundled_skill_state": (FIXED, "one row per built-in skill"),
    "learning_episodes_set_aside": (OWNER, "can be put back"),
    "settings": (FIXED, "one row per setting"),
    "memories": (OWNER, "the owner's notes"),
    "deleted_memories": (OWNER, "keeps a deleted note from coming back"),
    "conversations": (OWNER, "archived over 50, never deleted by itself"),
    "messages": (OWNER, "with its chat"),
    "operation_turns": (OWNER, "with its message"),
    "message_export_metadata": (OWNER, "with its message"),
    "memories_fts": (OWNER, "search text of the notes"),
    "usage": (LEDGER, "one row per month"),
    "exa_usage": (LEDGER, "one row per month"),
    "objects": (BOUND, "cache: by age and number"),
    "serper_ledger": (FIXED, "one row"),
    "calls": (LEDGER, "one row per paid call; paid calls are off unless the owner turns them on"),
    "probe": (FIXED, "written and deleted by the setup check"),
    "events": (BOUND, "500"),
    "records": (OWNER, "the archive of this module"),
    "yaver_recovery": (LEDGER, "one row per recovery of a broken database; removed when backups are deleted"),
}


@dataclass(frozen=True)
class Move:
    """Rows of ``table`` that match ``where`` and are neither among the newest ``keep`` of them nor younger than ``days``."""
    files: tuple[str, ...]  # the first one that exists, below the profile
    table: str
    key: str
    order: str
    where: str = "1"
    keep: int = 0
    days: float = 0.0
    iso: bool = True  # how the table writes a moment


MOVES = (
    Move(("actions/tasks.sqlite3", "tasks.sqlite3"), "guardian_issues", "key", "last_seen", "status = 'resolved'", 1000, 30),
    Move(("actions/tasks.sqlite3", "tasks.sqlite3"), "guardian_permissions", "id", "max(created_at, revoked_at, expires_at)", "status != 'active'", 200, 90),
    Move(("actions/tasks.sqlite3", "tasks.sqlite3"), "guardian_deleted_history", "key", "deleted_at", keep=500),
    Move(("learning/learning.sqlite3", "learning.sqlite3"), "learning_maintenance_runs", "id", "created_at", keep=200, iso=False),
    Move(("actions/tasks.sqlite3", "tasks.sqlite3"), "automation_login_events", "rowid", "login_at", "task_id NOT IN (SELECT id FROM automation_tasks)"),
)


@dataclass(frozen=True)
class Lines:
    """A file that only grows by lines. ``first``: the oldest line stays too (it says since when)."""
    files: tuple[str, ...]
    keep: int
    first: bool = False


FILES = (
    Lines(("agent/admin/audit.jsonl", "admin/audit.jsonl"), 2000),
    Lines(("learning/observation_48h.jsonl",), 2000, True),
)
# Other places that add to a file, and why they need no line in FILES.
APPENDS = {
    "controller.py": "YAVER_TOOL_TRACE, a file the owner names for a test",
    "desktop_notifications.py": "a lock without content",
    "providers/quota_state.py": "a lock without content",
    "agent/automation.py": "a lock without content",
}


def add_line(path: Path, line: str) -> None:
    """Adds one line; a round that shortens the file at this moment is waited for, so the line is not lost."""
    while True:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                same = os.stat(path).st_ino == os.fstat(fd).st_ino
            except FileNotFoundError:
                same = False
            if same:
                os.write(fd, (line.rstrip("\n") + "\n").encode("utf-8"))
                return
        finally:
            os.close(fd)


class RecordArchive:
    def __init__(self, profile: Path) -> None:
        self.profile = Path(profile)
        self.path = self.profile / ARCHIVE

    def _connect(self):
        if self.path.is_symlink():
            raise OSError("Kayıt arşivi sembolik bağlantı olamaz.")
        os.close(os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600))
        conn = sqlite3.connect(str(self.path), timeout=5.0, isolation_level=None)
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA synchronous=FULL")  # the original leaves right after this
        conn.execute("PRAGMA secure_delete=ON")  # what the owner clears does not stay in the file as free space
        conn.execute("CREATE TABLE IF NOT EXISTS records (source TEXT NOT NULL, key TEXT NOT NULL, moved_at REAL NOT NULL, packed BLOB NOT NULL, PRIMARY KEY (source, key))")
        return closing(conn)

    def _open(self, files: tuple[str, ...]) -> Path | None:
        return next((p for name in files if (p := self.profile / name).is_file() and not p.is_symlink()), None)

    def _write(self, source: str, rows: dict[str, Any]) -> None:
        """Written, committed and read back; raises when anything differs. The key ends with what is in the row: a round that is done
        again writes the same one once more, and a later record under an old name does not push the first one out."""
        texts = {k: json.dumps(v, ensure_ascii=False).encode() for k, v in rows.items()}
        packed = {f"{k}#{hashlib.sha256(text).hexdigest()[:16]}": zlib.compress(text, 6) for k, text in texts.items()}
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.executemany("INSERT OR REPLACE INTO records VALUES (?,?,?,?)", [(source, k, time.time(), blob) for k, blob in packed.items()])
            conn.execute("COMMIT")
            for k, blob in packed.items():
                kept = conn.execute("SELECT packed FROM records WHERE source = ? AND key = ?", (source, k)).fetchone()
                if kept is None or kept[0] != blob:
                    raise OSError("Kayıt arşivi doğrulanamadı; asıl kayıtlar yerinde bırakıldı.")

    # ---- what is over the limit
    def _over(self, move: Move, now: float) -> tuple[str, dict[str, Any]]:
        before = now - move.days * 86400
        limit = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(before)) if move.iso else before
        young = f" AND {move.order} < :before AND {move.order} != ''" if move.days else ""  # without a date nobody knows how old it is
        return (f"FROM {move.table} WHERE {move.where}{young} AND {move.key} NOT IN (SELECT {move.key} FROM {move.table} WHERE {move.where} "
                f"ORDER BY {move.order} DESC, rowid DESC LIMIT :keep)", {"before": limit, "keep": move.keep})

    def plan(self, *, now: float | None = None) -> dict[str, int]:
        """How many rows and lines a round would move. Reads only."""
        now = time.time() if now is None else now
        out: dict[str, int] = {}
        for move in MOVES:
            if (db := self._open(move.files)) is None:
                continue
            try:
                with closing(connect_readonly(db, timeout=2.0)) as conn:
                    what, values = self._over(move, now)
                    out[move.table] = int(conn.execute(f"SELECT COUNT(*) {what}", values).fetchone()[0])
            except sqlite3.Error:
                continue  # a table this version has not made yet
        for lines in FILES:
            if (path := self._open(lines.files)) is not None:
                out[path.name] = max(0, len(path.read_bytes().splitlines()) - lines.keep - lines.first)
        return {k: n for k, n in out.items() if n}

    def sweep(self, *, now: float | None = None) -> dict[str, int]:
        """One round. A record that cannot be moved stays where it is; the others go on."""
        now = time.time() if now is None else now
        moved: dict[str, int] = {}
        for name in self.plan(now=now):
            move = next((m for m in MOVES if m.table == name), None)
            try:
                n = self._move(move, now) if move is not None else self._cut(next(f for f in FILES if any(p.endswith(name) for p in f.files)))
            except (OSError, sqlite3.Error):
                continue
            if n:
                moved[name] = n
        return moved

    def _move(self, move: Move, now: float) -> int:
        with closing(sqlite3.connect(str(self._open(move.files)), timeout=5.0, isolation_level=None)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE")
            try:
                what, values = self._over(move, now)
                rows = conn.execute(f"SELECT rowid AS _rowid, * {what} ORDER BY {move.order} LIMIT {AT_ONCE}", values).fetchall()
                whole = {f"{r[move.key] if move.key != 'rowid' else '|'.join(str(v) for v in tuple(r)[1:])}": {k: r[k] for k in r.keys() if k != "_rowid"} for r in rows}
                if len(whole) != len(rows):
                    raise OSError("Aynı anahtarla iki kayıt; hiçbiri taşınmadı.")
                self._write(move.table, whole)
                conn.executemany(f"DELETE FROM {move.table} WHERE rowid = ?", [(r["_rowid"],) for r in rows])
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return len(rows)

    def _cut(self, lines: Lines) -> int:
        path = self._open(lines.files)
        while True:
            with open(path, "rb") as held:
                fcntl.flock(held.fileno(), fcntl.LOCK_EX)
                if os.stat(path).st_ino == os.fstat(held.fileno()).st_ino:  # another round may have put a new file here while this one waited
                    return self._cut_held(path, lines)

    def _has_record(self, source: str, key: str) -> bool:
        if not self.path.is_file() or self.path.is_symlink():
            return False
        with self._connect() as conn:
            return conn.execute("SELECT 1 FROM records WHERE source = ? AND key = ?", (source, key)).fetchone() is not None

    def _cut_held(self, path: Path, lines: Lines) -> int:
        cursor_path = path.with_name(f".{path.name}.cut")
        st = os.stat(path)
        whole = path.read_bytes()
        rows = whole.splitlines(keepends=True)
        head = rows[:1] if lines.first else []
        old = rows[len(head):max(len(head), len(rows) - lines.keep)]
        if not old:
            cursor_path.unlink(missing_ok=True)
            return 0

        # Crash recovery: if a prior cut already committed its chunk to the archive before os.replace, finish truncating it once.
        if cursor_path.exists() and not cursor_path.is_symlink():
            try:
                cur = json.loads(cursor_path.read_text(encoding="utf-8"))
                cnt = int(cur.get("count", 0))
                if (
                    int(cur.get("ino", -1)) == int(st.st_ino)
                    and 0 < cnt <= len(old)
                    and hashlib.sha256(b"".join(old[:cnt])).hexdigest() == cur.get("sha256")
                    and self._has_record(path.name, str(cur.get("key") or ""))
                ):
                    tmp = path.with_name(f".{path.name}.tmp")
                    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "wb") as fh:
                        fh.writelines([*head, *rows[len(head) + cnt:]])
                        fh.flush()
                        os.fsync(fh.fileno())
                    os.replace(tmp, path)
                    cursor_path.unlink(missing_ok=True)
                    rows = rows[len(head) + cnt:]
                    old = rows[:max(0, len(rows) - lines.keep)]
                    if not old:
                        return 0
                    st = os.stat(path)
                    rows = [*head, *rows]
            except (OSError, ValueError, TypeError, sqlite3.Error):
                pass
            cursor_path.unlink(missing_ok=True)

        row_list = [x.decode("utf-8", "replace") for x in old]
        payload_bytes = json.dumps(row_list, ensure_ascii=False).encode()
        chunk_key = f"lines#{hashlib.sha256(payload_bytes).hexdigest()[:16]}"
        cursor_payload = json.dumps(
            {
                "ino": int(st.st_ino),
                "count": len(old),
                "sha256": hashlib.sha256(b"".join(old)).hexdigest(),
                "key": chunk_key,
            }
        ).encode("utf-8")
        with os.fdopen(os.open(cursor_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "wb") as cfh:
            cfh.write(cursor_payload)
            cfh.flush()
            os.fsync(cfh.fileno())

        self._write(path.name, {"lines": row_list})
        tmp = path.with_name(f".{path.name}.tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "wb") as fh:
            fh.writelines([*head, *rows[len(rows) - lines.keep:]])
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        cursor_path.unlink(missing_ok=True)
        return len(old)

    def due(self, *, now: float | None = None) -> bool:
        try:
            return not 0 <= (time.time() if now is None else now) - (self.profile / MARK).stat().st_mtime < EVERY_S
        except OSError:
            return True

    def due_sweep(self, *, now: float | None = None) -> dict[str, int]:
        """A round once a day. The archive is made only when there is something to move."""
        now = time.time() if now is None else now
        if not self.due(now=now):
            return {}
        mark = self.profile / MARK
        mark.touch(mode=0o600)
        os.utime(mark, (now, now))
        return self.sweep(now=now)

    # ---- the way back
    def count(self) -> dict[str, int]:
        if not self.path.is_file():
            return {}
        with self._connect() as conn:
            return dict(conn.execute("SELECT source, COUNT(*) FROM records GROUP BY source"))

    def rows(self, source: str, *, limit: int = 100, skip: int = 0) -> list[Any]:
        if not self.path.is_file():
            return []
        with self._connect() as conn:
            return [json.loads(zlib.decompress(blob)) for (blob,) in conn.execute(
                "SELECT packed FROM records WHERE source = ? ORDER BY moved_at DESC, key DESC LIMIT ? OFFSET ?", (source, limit, skip))]

    def put_back(self, table: str) -> int:
        """Everything of one table back in its place; a row that exists again by now is left as it is. What the table does not take
        any more (it has changed since) stays in the archive. Returns how many are back."""
        move, back = next(m for m in MOVES if m.table == table), []
        came = 0
        if not self.path.is_file() or (db := self._open(move.files)) is None:
            return 0
        with closing(sqlite3.connect(str(db), timeout=5.0, isolation_level=None)) as conn, self._connect() as archive:
            conn.execute("BEGIN IMMEDIATE")  # no round of another process in between
            try:
                columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
                for key, blob in archive.execute("SELECT key, packed FROM records WHERE source = ? ORDER BY moved_at DESC", (table,)).fetchall():
                    row = json.loads(zlib.decompress(blob))
                    if not set(row) <= columns:
                        continue
                    there = f"SELECT 1 FROM {table} WHERE {' AND '.join(f'{c} IS ?' for c in row)}", tuple(row.values())
                    if conn.execute(*there).fetchone() is None:
                        try:
                            conn.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
                        except sqlite3.IntegrityError:
                            continue  # not taken, or another one stands there under the same name
                        came += 1
                    back.append((key, there))
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("BEGIN IMMEDIATE")  # and out of the archive only what is seen to stand in the table
            archive.execute("BEGIN IMMEDIATE")
            archive.executemany("DELETE FROM records WHERE source = ? AND key = ?", [(table, key) for key, there in back if conn.execute(*there).fetchone()])
            archive.execute("COMMIT")
            conn.execute("ROLLBACK")
        return came

    def forget(self, table: str, which: Callable[[dict[str, Any]], bool] = lambda _row: True) -> int:
        """The owner deleted this history: the archived part goes as well."""
        if not self.path.is_file():
            return 0
        with self._connect() as conn:
            gone = [(table, key) for key, blob in conn.execute("SELECT key, packed FROM records WHERE source = ?", (table,))
                    if which(json.loads(zlib.decompress(blob)))]
            conn.execute("BEGIN IMMEDIATE")
            conn.executemany("DELETE FROM records WHERE source = ? AND key = ?", gone)
            conn.execute("COMMIT")
        return len(gone)


def profile_of(runtime_dir: Path) -> Path:
    """The profile a service belongs to; the action services live in its "actions" folder."""
    path = Path(runtime_dir)
    return path.parent if path.name == "actions" else path

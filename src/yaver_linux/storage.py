"""Bounded event metadata only; conversations and OAuth data are never stored."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
import sqlite3

from .db_recovery import LiveConnection, delete_backups, ensure_private_file, open_or_recover
from .security import redact
from .diagnostics import sanitize
from .sensitive_text import mask_personal


# The same event again within this time counts up on its own row; after a quieter spell it is a new row.
REPEAT_WINDOW = timedelta(hours=24)
# What the owner did or allowed keeps one row each: when each one happened matters there.
_ONE_ROW_EACH = frozenset({"sohbet", "güvenlik", "ayar", "hesap", "görev", "paket", "kontrol_devri"})


class EventStore:
    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if directory.is_symlink():
            raise ValueError("İşlem kaydı dizini sembolik bağlantı olamaz.")
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
        path = directory / "events.sqlite3"
        if path.is_symlink():
            raise ValueError("İşlem kaydı dosyası sembolik bağlantı olamaz.")
        ensure_private_file(path)
        self._path = path
        self.db = open_or_recover(path, lambda: self._open(path), "Sistem olayları kaydı")
        os.chmod(path, 0o600)
        for suffix in ("-wal", "-shm"):
            sidecar = Path(f"{path}{suffix}")
            if sidecar.exists() and not sidecar.is_symlink():
                try:
                    os.chmod(sidecar, 0o600)
                except OSError:
                    pass
        self._writes = 0

    @staticmethod
    def _open(path: Path) -> sqlite3.Connection:
        def setup(db: sqlite3.Connection) -> None:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")

        db = LiveConnection(path, setup)
        try:
            db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, time TEXT, kind TEXT, detail TEXT)")
            # Columns are only added: rows from before stay as they are, and an older Yaver still reads and writes the file.
            have = {row[1] for row in db.execute("PRAGMA table_info(events)")}
            if "count" not in have:
                db.execute("ALTER TABLE events ADD COLUMN count INTEGER NOT NULL DEFAULT 1")
            if "first_time" not in have:
                db.execute("ALTER TABLE events ADD COLUMN first_time TEXT NOT NULL DEFAULT ''")
            db.commit()
        except BaseException:
            db.close()
            raise
        return db

    def add(self, kind: str, detail: str) -> None:
        """`time` is when it was last seen. Only the very same kind and text is a repeat: a different error is a new row."""
        now = datetime.now(timezone.utc)
        stamp = now.isoformat(timespec="seconds")
        text = mask_personal(redact(sanitize(detail)))
        repeat = None
        if kind not in _ONE_ROW_EACH and not str(kind).startswith("sesli_onay"):
            repeat = self.db.execute(
                "SELECT id FROM events WHERE kind=? AND detail=? AND time>=? AND time<=? ORDER BY id DESC LIMIT 1",
                (kind, text, (now - REPEAT_WINDOW).isoformat(timespec="seconds"), stamp),
            ).fetchone()
        if repeat:
            # A fresh id puts it on top, so what still happens is neither buried nor pruned as old.
            self.db.execute(
                "UPDATE events SET count=count+1, first_time=CASE first_time WHEN '' THEN time ELSE first_time END, time=?,"
                " id=(SELECT MAX(id) FROM events)+1 WHERE id=?", (stamp, repeat[0]))
        else:
            self.db.execute("INSERT INTO events(time,kind,detail,first_time) VALUES(?,?,?,?)", (stamp, kind, text, stamp))
        self.db.execute("DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 500)")
        self.db.commit()

    def recent(self) -> list[dict]:
        return [
            {"time": t, "kind": k, "detail": d, "count": n, "first_time": f or t}
            for t, k, d, n, f in self.db.execute("SELECT time,kind,detail,count,first_time FROM events ORDER BY id DESC LIMIT 100")
        ]

    def clear(self) -> None:
        delete_backups(self._path)  # önce: silinemiyorsa kayıt silinmiş gibi görünmez
        self.db.execute("DELETE FROM events")
        self.db.commit()
        delete_backups(self._path)  # arada başka bir süreç kaydı kurtarıp yedeklediyse

    def close(self) -> None:
        try:
            self.db.execute("DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 500)")
            self.db.commit()
        except sqlite3.Error:
            pass
        self.db.close()

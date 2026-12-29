"""Bounded event metadata only; conversations and OAuth data are never stored."""

from datetime import datetime, timezone
from pathlib import Path
import os
import sqlite3

from .db_recovery import LiveConnection, delete_backups, ensure_private_file, open_or_recover
from .security import redact
from .diagnostics import sanitize
from .sensitive_text import mask_personal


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
            db.commit()
        except BaseException:
            db.close()
            raise
        return db

    def add(self, kind: str, detail: str) -> None:
        self.db.execute(
            "INSERT INTO events(time,kind,detail) VALUES(?,?,?)",
            (datetime.now(timezone.utc).isoformat(timespec="seconds"), kind, mask_personal(redact(sanitize(detail)))),
        )
        self.db.execute("DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 500)")
        self.db.commit()

    def recent(self) -> list[dict]:
        return [
            {"time": t, "kind": k, "detail": d}
            for t, k, d in self.db.execute("SELECT time,kind,detail FROM events ORDER BY id DESC LIMIT 100")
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

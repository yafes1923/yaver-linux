"""Bounded event metadata only; conversations and OAuth data are never stored."""

from datetime import datetime, timezone
from pathlib import Path
import os
import sqlite3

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
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        self.db = sqlite3.connect(path)
        os.chmod(path, 0o600)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, time TEXT, kind TEXT, detail TEXT)")
        self.db.commit()
        for suffix in ("-wal", "-shm"):
            sidecar = Path(f"{path}{suffix}")
            if sidecar.exists() and not sidecar.is_symlink():
                try:
                    os.chmod(sidecar, 0o600)
                except OSError:
                    pass
        self._writes = 0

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
        self.db.execute("DELETE FROM events")
        self.db.commit()

    def close(self) -> None:
        try:
            self.db.execute("DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 500)")
            self.db.commit()
        except sqlite3.Error:
            pass
        self.db.close()

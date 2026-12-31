"""Older automation runs, moved out of `tasks.sqlite3` and kept readable.

The task database keeps the newest runs of every task. Older finished ones move here whole (with their steps), packed small.
Nothing is lost on the way: a run leaves the task database only after it is written and read back from here, and a move that
was cut in between is simply done again (`run_id` is the key). An archive goes only with its task, when the owner deletes that.
"""
from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from typing import Any
import zlib

from ..db_recovery import connect_readonly

FILE_NAME = "automation-archive.sqlite3"
KEEP_RUNS = 200     # newest runs of a task that stay in the task database
MOVE_AT_ONCE = 200  # a long history from before moves in small parts, so no run waits for it
_OPEN = ("running", "awaiting_approval")  # still needed by the task itself, however old


class AutomationArchive:
    def __init__(self, tasks_db: Path) -> None:
        self.path = Path(tasks_db).with_name(FILE_NAME)

    def _connect(self):
        if self.path.is_symlink():
            raise OSError("Otomasyon arşivi sembolik bağlantı olamaz.")
        os.close(os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600))
        conn = sqlite3.connect(str(self.path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=DELETE")  # written rarely; no side files to look after
        conn.execute("PRAGMA synchronous=FULL")     # the original is deleted right after this
        conn.execute("""CREATE TABLE IF NOT EXISTS runs (
            run_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, started_at TEXT NOT NULL, packed BLOB NOT NULL)""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_archive_task ON runs(task_id, started_at DESC)")
        return closing(conn)

    def move_old_runs(self, main: sqlite3.Connection, task_id: str, *, keep: int = KEEP_RUNS) -> int:
        """`main` is an open connection to the task database, outside a transaction. Returns how many runs moved."""
        newest = "SELECT run_id FROM automation_runs WHERE task_id = :t ORDER BY started_at DESC, rowid DESC LIMIT :k"
        old = (f"SELECT * FROM automation_runs WHERE task_id = :t AND status NOT IN {_OPEN} AND run_id NOT IN ({newest})"
               " ORDER BY started_at, rowid LIMIT :n")
        values = {"t": task_id, "k": max(1, int(keep)), "n": MOVE_AT_ONCE}
        if main.execute(old, dict(values, n=1)).fetchone() is None:
            return 0
        main.execute("BEGIN IMMEDIATE")  # one mover at a time: the window and the background timer share this file
        try:
            packed = {}
            for row in main.execute(old, values).fetchall():
                steps = main.execute("SELECT * FROM automation_steps WHERE run_id = ? ORDER BY step_index", (row["run_id"],))
                whole = {"run": dict(row), "steps": [dict(s) for s in steps]}
                packed[row["run_id"]] = (task_id, row["started_at"], zlib.compress(json.dumps(whole, ensure_ascii=False).encode(), 6))
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.executemany("INSERT OR REPLACE INTO runs VALUES (?,?,?,?)", [(k, *v) for k, v in packed.items()])
                conn.execute("COMMIT")
                for run_id, (_, _, blob) in packed.items():
                    kept = conn.execute("SELECT packed FROM runs WHERE run_id = ?", (run_id,)).fetchone()
                    if kept is None or kept["packed"] != blob:
                        raise OSError("Otomasyon arşivi geri okunamadı; eski çalışmalar yerinde bırakıldı.")
            main.executemany("DELETE FROM automation_steps WHERE run_id = ?", [(k,) for k in packed])
            main.executemany("DELETE FROM automation_runs WHERE run_id = ?", [(k,) for k in packed])
            main.execute("COMMIT")
        except BaseException:
            main.execute("ROLLBACK")
            raise
        return len(packed)

    def _read(self, sql: str, values: tuple = ()) -> list[sqlite3.Row]:
        if not self.path.is_file() or self.path.is_symlink():
            return []
        with closing(connect_readonly(self.path, timeout=5.0)) as conn:
            conn.row_factory = sqlite3.Row
            return conn.execute(sql, values).fetchall()

    def index(self, task_id: str = "", limit: int = 100) -> list[tuple[str, str]]:
        """(started_at, run_id) of the newest archived runs."""
        where, values = ("WHERE task_id = ? ", (task_id,)) if task_id else ("", ())
        return [(r["started_at"], r["run_id"]) for r in self._read(
            f"SELECT started_at, run_id FROM runs {where}ORDER BY started_at DESC, run_id DESC LIMIT ?", (*values, int(limit)))]

    def get(self, run_id: str) -> dict[str, Any] | None:
        """{"run": row, "steps": [rows]} exactly as they were in the task database."""
        rows = self._read("SELECT packed FROM runs WHERE run_id = ?", (run_id,))
        return json.loads(zlib.decompress(rows[0]["packed"])) if rows else None

    def count(self, task_id: str = "") -> int:
        rows = self._read("SELECT COUNT(*) AS n FROM runs" + (" WHERE task_id = ?" if task_id else ""), (task_id,) if task_id else ())
        return int(rows[0]["n"]) if rows else 0

    def forget_task(self, task_id: str) -> None:
        if self.path.is_file():
            with self._connect() as conn:
                conn.execute("DELETE FROM runs WHERE task_id = ?", (task_id,))

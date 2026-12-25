"""What a running task has done so far, written step by step.

A checkpoint is saved when a turn closes. If the process dies before that (a crash, a power cut, `kill -9`), only these
rows tell what was done and where it stopped. Each step is written before it starts and again when its result is known.
A step that changes something and has no result is reported as "unknown", never as done or as not done.

The rows live in `task-context.db`, only until the turn closes; the checkpoint takes over from there.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from .task_context import (
    MAX_CONVERSATIONS,
    TaskContextStore,
    classify_side_effect_kind,
    is_task_continuation,
    sanitize_context_text,
)

_IRREVERSIBLE = ("send", "install", "publish", "delete")


def _started(pid: int) -> str:
    """Start time of a process: a process number alone comes back after a restart."""
    try:
        return Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="ignore").rpartition(")")[2].split()[19]
    except (OSError, IndexError):
        return ""


@lru_cache(maxsize=1)
def _boot() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
    except OSError:
        return ""


def owner() -> str:
    return f"{_boot()}:{os.getpid()}:{_started(os.getpid())}"


def _alive(name: str) -> bool:
    boot, _, rest = str(name).partition(":")
    pid, _, started = rest.partition(":")
    if boot != _boot() or not pid.isdigit():
        return False
    return bool(started) and _started(int(pid)) == started and TaskContextStore._pid_is_alive(int(pid))


def in_doubt(step: dict[str, Any]) -> str:
    target = f" ({step['targets'][0]})" if step["targets"] else ""
    return (f"{step['title']}{target}: başladı, sonucu bilinmiyor. "
            "Yeniden yapmadan önce yapılmış olup olmadığını denetle.")


class StepJournal:
    def __init__(self, store: TaskContextStore) -> None:
        self.store = store
        self._owner = owner()
        self._conn = None  # stays open: closing the last connection copies the whole log into the file, after every single step
        with store._lock:
            conn = store._connect()
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS task_steps (
                        step_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_scope TEXT NOT NULL,
                        conversation_id TEXT NOT NULL,
                        turn_id TEXT NOT NULL DEFAULT '',
                        owner TEXT NOT NULL,
                        capability TEXT NOT NULL,
                        title TEXT NOT NULL DEFAULT '',
                        targets TEXT NOT NULL DEFAULT '[]',
                        changes INTEGER NOT NULL DEFAULT 0,
                        state TEXT NOT NULL DEFAULT 'running',
                        summary TEXT NOT NULL DEFAULT '',
                        plan TEXT NOT NULL DEFAULT '',
                        mode TEXT NOT NULL DEFAULT '',
                        started_at REAL NOT NULL,
                        ended_at REAL NOT NULL DEFAULT 0
                    )
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_task_steps_conv ON task_steps (user_scope, conversation_id)")
                conn.commit()
            finally:
                conn.close()

    def _write(self, action, *, lasting: bool = False):
        with self.store._lock:
            if self._conn is None:
                self.store._ensure_secure_file()
                self._conn = sqlite3.connect(str(self.store.db_path), timeout=5.0, check_same_thread=False)
                self._conn.row_factory = sqlite3.Row
                self._conn.execute("PRAGMA journal_mode=WAL")
            conn = self._conn
            try:
                conn.execute(f"PRAGMA synchronous={'FULL' if lasting else 'NORMAL'}")  # FULL: on the disk before the change itself starts
                value = action(conn)
                conn.commit()
                return value
            except sqlite3.Error:
                self._drop()  # the next step starts with a new connection
                raise

    def _drop(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            conn.close()

    def release(self) -> None:
        with self.store._lock:
            self._drop()

    def begin(self, conversation_id: str, *, turn_id: str = "", capability: str, title: str = "",
              targets: tuple[str, ...] = (), changes: bool = False, plan: list | None = None, mode: str = "") -> int:
        cid = str(conversation_id or "").strip()
        if not cid:
            return 0
        clean = [sanitize_context_text(str(t), max_len=240)[0] for t in list(targets)[:6]]
        steps = [{"step": str(p.get("step") or p.get("title") or "")[:200], "status": str(p.get("status") or "")[:20]}
                 for p in (plan or [])[:20] if isinstance(p, dict)]

        def write(conn):
            if turn_id:
                conn.execute("DELETE FROM task_steps WHERE user_scope=? AND conversation_id=? AND owner=? AND turn_id!=?",
                             (self.store.user_scope, cid, self._owner, str(turn_id)))
            return conn.execute(
                "INSERT INTO task_steps (user_scope, conversation_id, turn_id, owner, capability, title, targets, changes, plan,"
                " mode, started_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (self.store.user_scope, cid, str(turn_id or ""), self._owner, str(capability)[:80], str(title or capability)[:120],
                 json.dumps([t for t in clean if t], ensure_ascii=False), int(bool(changes)),
                 json.dumps(steps, ensure_ascii=False) if steps else "", str(mode or "")[:32], time.time())).lastrowid
        return int(self._write(write, lasting=changes) or 0)

    def end(self, step_id: int, *, ok: bool, summary: str = "") -> None:
        if step_id:
            text = sanitize_context_text(str(summary or "")[:600], max_len=240)[0]  # an answer may be a whole file
            self._write(lambda conn: conn.execute("UPDATE task_steps SET state=?, summary=?, ended_at=? WHERE step_id=?",
                                                  ("done" if ok else "failed", text, time.time(), int(step_id))))

    def _read(self, where: str, args: tuple) -> list[dict[str, Any]]:
        rows = self._write(lambda conn: conn.execute(f"SELECT * FROM task_steps WHERE user_scope=? {where} ORDER BY step_id",
                                                     (self.store.user_scope, *args)).fetchall())
        out = []
        for row in rows:
            step = dict(row)
            for key in ("targets", "plan"):
                try:
                    step[key] = json.loads(step[key] or "[]")
                except ValueError:
                    step[key] = []
            out.append(step)
        return out

    def steps(self, conversation_id: str) -> list[dict[str, Any]]:
        return self._read("AND conversation_id=?", (str(conversation_id or ""),))

    def doubts(self, conversation_id: str) -> list[str]:
        """Changes that were started and never answered."""
        return [in_doubt(s) for s in self.steps(conversation_id) if s["changes"] and s["state"] == "running"]

    def close(self, conversation_id: str) -> None:
        """The turn ended in the ordinary way: its result is in the context or the checkpoint."""
        self._write(lambda conn: conn.execute("DELETE FROM task_steps WHERE user_scope=? AND conversation_id=?",
                                              (self.store.user_scope, str(conversation_id or ""))))

    def recover(self) -> list[str]:
        """Turn the steps of a dead process into checkpoints. Nothing is started again by itself."""
        groups: dict[str, list[dict[str, Any]]] = {}
        for step in self._read("AND owner!=?", (self._owner,)):
            if not _alive(step["owner"]):
                groups.setdefault(step["conversation_id"], []).append(step)
        made = []
        for cid, steps in groups.items():
            try:
                checkpoint = self._checkpoint(cid, steps)
            except Exception as exc:
                self.store._record_error("step_journal_recover", exc, conversation_id=cid)
                continue  # the rows stay for the next start
            last = steps[-1]["step_id"]
            self._write(lambda conn, c=cid, n=last, o=tuple({s["owner"] for s in steps}): conn.execute(
                f"DELETE FROM task_steps WHERE user_scope=? AND conversation_id=? AND step_id<=? AND owner IN ({','.join('?' * len(o))})",
                (self.store.user_scope, c, n, *o)))
            if checkpoint:
                made.append(checkpoint)
        self._write(lambda conn: conn.execute(  # the same number of chats as the context keeps
            "DELETE FROM task_steps WHERE user_scope=? AND conversation_id NOT IN (SELECT conversation_id FROM task_steps WHERE user_scope=?"
            " GROUP BY conversation_id ORDER BY MAX(step_id) DESC LIMIT ?)", (self.store.user_scope, self.store.user_scope, MAX_CONVERSATIONS)))
        return made

    def _checkpoint(self, cid: str, steps: list[dict[str, Any]]) -> str:
        plan = next((s["plan"] for s in reversed(steps) if s["plan"]), [])
        if not plan and len(steps) < 3 and not any(s["changes"] for s in steps):
            return ""  # one or two looks for a question are no unfinished task
        context = self.store.load(cid)
        goals = [g for g in context.get("objectives") or [] if isinstance(g, str) and g.strip()]
        goal = next((g for g in reversed(goals) if not is_task_continuation(g)), goals[-1] if goals else "")
        before = self.store.load_latest_checkpoint(cid, statuses=("resumed", "in_progress"))
        if before and before.get("goal"):
            goal = str(before["goal"])
        if not goal:
            return ""
        done = [s for s in steps if s["changes"] and s["state"] == "done"]
        unknown = [in_doubt(s) for s in steps if s["changes"] and s["state"] == "running"]
        halted = [f"{s['title']}: yarım kaldı." for s in steps if not s["changes"] and s["state"] == "running"]
        doc = self.store.save_checkpoint(
            cid, goal=goal, checkpoint_id=str((before or {}).get("checkpoint_id") or ""),
            task_id=str(context.get("active_task_id") or ""), status="interrupted", interruption_reason="app_restart",
            mode=steps[-1]["mode"],
            completed_steps=[p["step"] for p in plan if p.get("status") == "completed" and p.get("step")]
            + [s["summary"] or " ".join([s["title"], *s["targets"][:1]]) for s in done],
            pending_steps=unknown + halted + [p["step"] for p in plan if p.get("status") != "completed" and p.get("step")],
            completed_side_effects=[
                {"action": s["capability"], "kind": kind, "target": (s["targets"] or [""])[0],
                 "summary_tr": s["summary"] or s["title"], "irreversible": kind in _IRREVERSIBLE}
                for s in done if (kind := classify_side_effect_kind(s["capability"])) in ("write", *_IRREVERSIBLE)],
            failed_methods=[{"method": s["capability"], "error_tr": s["summary"]} for s in steps if s["state"] == "failed"],
            verified_findings=[s["summary"] for s in steps if not s["changes"] and s["state"] == "done" and s["summary"]][-6:],
            metadata={"steps_seen": len(steps), "last_step_at": steps[-1]["ended_at"] or steps[-1]["started_at"]},
        )
        return str(doc.get("checkpoint_id") or "")


def run_step(agent, spec, params: dict[str, Any], ctx: dict[str, Any], handle, *, plan: list | None = None):
    """Run one tool. Both engines go through here, so every step leaves its trace before and after."""
    journal = getattr(agent, "step_journal", None)
    if journal is None:
        return spec.handler(params, ctx, handle)
    keeper = getattr(agent, "undo_keeper", None)

    def note(action, *args, **kwargs):
        try:
            return action(*args, **kwargs)
        except Exception as exc:  # a full disk must not stop the task; the missing trace is reported
            journal.store._record_error("step_journal", exc, conversation_id=str(ctx.get("conversation_id") or ""))
            return 0

    from .turn_outcome import record_targets
    mode = ctx.get("mode")
    step = note(journal.begin, str(ctx.get("conversation_id") or ""), turn_id=str(ctx.get("turn_id") or ""),
                capability=spec.name, title=spec.title_tr, changes=not spec.read_only, plan=plan,
                targets=note(record_targets, params, capability=spec.name,
                                                    workspace_root=str(ctx.get("workspace_root") or "")) or (), mode=str(getattr(mode, "value", mode) or ""))
    kept, change = None, keeper is not None and not spec.read_only
    if change:
        try:
            kept = keeper.before(spec.name, params, title=spec.title_tr, root=str(ctx.get("workspace_root") or ""))
        except Exception as exc:
            journal.store._record_error("undo_keeper", exc, conversation_id=str(ctx.get("conversation_id") or ""))
            if spec.name.startswith("admin."):  # the system is not changed without a note of how to come back
                refused = "İşlem öncesi durum kaydı yazılamadı; sistem değişikliği yapılmadı. Disk alanını denetle ve yeniden dene."
                note(journal.end, step, ok=False, summary=refused)
                return {"ok": False, "verified": False, "error": refused, "summary": refused}
    try:
        out = spec.handler(params, ctx, handle)
    except BaseException as exc:
        note(journal.end, step, ok=False, summary=f"{type(exc).__name__}: {exc}")
        if kept is not None:
            note(keeper.after, kept, {"ok": False})
        raise
    if kept is not None:
        note(keeper.after, kept, out)
    if isinstance(out, dict):
        note(journal.end, step, ok=bool(out.get("ok", True)), summary=str(out.get("summary") or out.get("error") or ""))
    else:
        note(journal.end, step, ok=True, summary=str(out or ""))
    return out

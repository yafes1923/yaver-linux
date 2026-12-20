"""Kota dolunca bekleyen sohbet görevleri.

İzinli sağlayıcıların hepsi kota sınırındayken istek kaybolmaz: burada saklanır ve kota yenilenince aynı sohbette
sürdürülür (Yaver yeniden başlatılmış olsa da). Kayıt yetki taşımaz; sürdürülen görev o anki mod ve onaylarla çalışır.
Geçmişi kapalı sohbetlerin görevi diske yazılmaz, yalnız süreç açıkken bekler.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

MAX_TASKS = 5
MAX_ATTEMPTS = 6
MAX_AGE_S = 8 * 24 * 3600.0


class QuotaWaitStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._tasks: list[dict[str, Any]] = self._read()

    def _read(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        rows = data.get("tasks") if isinstance(data, dict) else None
        out = []
        for r in rows if isinstance(rows, list) else []:
            try:
                out.append({"id": str(r["id"]), "query": str(r["query"]), "conversation": str(r["conversation"]),
                            "due": float(r["due"]), "created": float(r["created"]), "handoff": str(r.get("handoff") or ""),
                            "attempts": int(r.get("attempts") or 0), "persist": True})
            except (KeyError, TypeError, ValueError):
                continue
        return out[:MAX_TASKS]

    def _write(self) -> None:
        rows = [t for t in self._tasks if t["persist"]]
        tmp = ""
        try:
            if not rows:
                self.path.unlink(missing_ok=True)
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".quota-wait-", dir=str(self.path.parent))  # 0600
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"version": 1, "tasks": rows}, fh, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError:
            if tmp:
                Path(tmp).unlink(missing_ok=True)

    def add(self, query: str, conversation: str, due: float, *, handoff: str = "", persist: bool = True) -> dict | None:
        """Yeni görev ya da aynı görevin yeniden beklemesi; liste doluysa veya deneme hakkı bittiyse None."""
        now = time.time()
        self.prune(now)
        for t in self._tasks:
            if t["query"] == query and t["conversation"] == conversation:
                if t["attempts"] >= MAX_ATTEMPTS:
                    self.remove(t["id"])
                    return None
                t.update(due=float(due), handoff=handoff or t["handoff"], persist=persist)
                self._write()
                return t
        if len(self._tasks) >= MAX_TASKS:
            return None
        task = {"id": uuid.uuid4().hex, "query": query, "conversation": conversation, "due": float(due), "created": now,
                "handoff": handoff, "attempts": 0, "persist": persist}
        self._tasks.append(task)
        self._write()
        return task

    def prune(self, now: float) -> None:
        kept = [t for t in self._tasks if now - t["created"] < MAX_AGE_S]
        if len(kept) != len(self._tasks):
            self._tasks = kept
            self._write()

    def next(self) -> dict | None:
        return min(self._tasks, key=lambda t: (t["due"], t["created"]), default=None)

    def update(self, ident: str, **values) -> None:
        for t in self._tasks:
            if t["id"] == ident:
                t.update(values)
                self._write()

    def remove(self, ident: str) -> None:
        self._keep(lambda t: t["id"] != ident)

    def drop_conversations(self, conversations) -> None:
        self._keep(lambda t: t["conversation"] not in conversations)

    def clear(self) -> int:
        count = len(self._tasks)
        self._keep(lambda t: False)
        return count

    def _keep(self, wanted) -> None:
        kept = [t for t in self._tasks if wanted(t)]
        if len(kept) != len(self._tasks):
            self._tasks = kept
            self._write()

    def __len__(self) -> int:
        return len(self._tasks)

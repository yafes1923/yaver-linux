"""What is on the desktop while a task runs: one memory for the runner, the model and the user's questions in between.

It is fed by the screen share itself, which delivers a frame only when something was drawn. A still screen costs nothing, no
model is asked, nothing is stored on disk, and it ends with the task."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import logging
import threading
import time

EVERY_S, SMALL_S = .06, .4  # frames that follow each other closely are one change; a blinking caret or a clock can wait
KEPT = 40


@dataclass
class Event:
    number: int
    at: float
    kind: str  # opened | closed | front | title
    window: int
    app: str
    title: str
    before: str = ""

    def text(self) -> str:
        what = {"opened": "opened", "closed": "closed", "front": "came to the front", "title": f'was "{self.before[:80]}" before'}[self.kind]
        return f'window "{self.title[:100]}" ({self.app}) {what}'


@dataclass
class Scene:
    desk: object
    events: deque = field(default_factory=lambda: deque(maxlen=KEPT))
    windows: dict[int, tuple[str, str]] = field(default_factory=dict)  # number -> (app, title)
    front: int = 0
    looks: int = 0
    _number: int = 0
    _seen: bool = False

    def __post_init__(self) -> None:
        self._end, self._news = threading.Event(), threading.Condition()
        self._thread: threading.Thread | None = None

    def goes_on_from(self, left: tuple[dict[int, tuple[str, str]], int] | None) -> None:
        """Nobody looks between two turns: the first look tells what changed since the last one."""
        if left and left[0]:
            (self.windows, self.front), self._seen = left, True

    def __enter__(self) -> "Scene":
        self._thread = threading.Thread(target=self._run, name="yaver-scene", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self._end.set()
        with self._news:
            self._news.notify_all()
        if self._thread is not None:
            self._thread.join(1.0)

    def _run(self) -> None:
        last = None
        while not self._end.is_set():
            try:
                self.look()
                last, much = self.desk.drawn(last, 1.0)  # returns with the next frame, or after a second of stillness
                small = time.monotonic() + SMALL_S
                while not much and time.monotonic() < small and not self._end.is_set():
                    newer, much = self.desk.drawn(last, small - time.monotonic())
                    last = newer if much or not newer else (newer[0], last[1])  # small changes add up against the same picture
            except Exception as exc:  # only the memory of events is missing then; every step looks for itself
                logging.getLogger(__name__).warning("motor sahnesi: %s: %s", type(exc).__name__, exc)
                return
            self._end.wait(EVERY_S)

    def look(self) -> None:
        """Compare the windows with those of the last look."""
        rows = self.desk.windows()
        if not rows:
            return
        now, front = {number: (app, title) for number, app, title in rows}, self.desk.front().window
        with self._news:
            self.looks += 1
            if self._seen:
                for number, (app, title) in now.items():
                    old = self.windows.get(number)
                    if old is None:
                        self._add("opened", number, app, title)
                    elif old[1] != title:
                        self._add("title", number, app, title, old[1])
                for number, (app, title) in self.windows.items():
                    if number not in now:
                        self._add("closed", number, app, title)
                if front and front != self.front and front in now:
                    self._add("front", front, *now[front])
            self.windows, self.front, self._seen = now, front or self.front, True
            self._news.notify_all()

    def _add(self, kind: str, window: int, app: str, title: str, before: str = "") -> None:
        last = self.events[-1] if self.events else None
        self._number += 1
        if kind == "title" and last and last.kind == "title" and last.window == window and time.monotonic() - last.at < 2:
            last.title, last.at, last.number = title, time.monotonic(), self._number  # a page that is still loading names itself in steps
            return
        self.events.append(Event(self._number, time.monotonic(), kind, window, app, title, before))

    def mark(self) -> int:
        with self._news:
            return self._number

    def since(self, mark: int) -> list[Event]:
        with self._news:
            return [e for e in self.events if e.number > mark]

    def wait(self, mark: int, timeout_s: float) -> bool:
        """Something about the windows happened after the mark."""
        with self._news:
            return self._news.wait_for(lambda: self._number > mark or self._end.is_set(), timeout_s) and self._number > mark

    def told(self, mark: int, window: int) -> str:
        """The lines for the model: what is not plain from the window it is shown anyway."""
        events = self.since(mark)
        gone = {e.window for e in events if e.kind == "closed"}
        told = [e for e in events if e.window != window and (e.kind != "title" or e.window not in gone)]
        return "\n".join(e.text() for e in told[-6:])

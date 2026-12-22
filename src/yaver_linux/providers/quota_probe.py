"""Is a subscription's quota back earlier than the service had said? While Yaver works on the paid API, a few
tiny questions every few hours settle it. A full Antigravity quota was seen to let single questions through (8 of 18): that is no renewal and
not used, so every one of them must be answered. The question is fixed: nothing of the user's work is in it."""
from __future__ import annotations

import threading
import time

from PySide6.QtCore import QObject, Qt, Signal

AGAIN_S, TIMES = 6 * 3600.0, 5
CONNECT_S = 25.0


def due(ledger, provider: str, model: str, last: float, wait: float = AGAIN_S, now: float | None = None) -> bool:
    """A wall is asked about only when neither the service nor this question confirmed it in the last `wait` seconds."""
    now = time.time() if now is None else now
    hit, info = ledger.is_exhausted(provider, model=model, now=now)
    return hit and now - max(float(info.get("recorded_at") or 0), last) >= wait


class QuotaProbe(QObject):
    finished = Signal(bool)  # the subscription answered
    _over = Signal(bool)

    def __init__(self, provider, parent=None, brain=None):
        super().__init__(parent)
        self.provider, self._brain = provider, brain
        self.running = self.opened = False
        self._cancel = threading.Event()
        self._over.connect(self._end, Qt.ConnectionType.QueuedConnection)

    def start(self, model: str) -> None:
        """On the provider's thread."""
        if self.running:
            return
        from ..motor.side_brain import SideBrain
        from .side_talk import side_talk
        self.running, self._cancel = True, threading.Event()
        self.opened = not self.provider.ready
        if self.opened:
            self.provider.connect_service()
        talk = side_talk(self.provider)
        threading.Thread(target=self._ask, args=(talk, (self._brain or SideBrain)(talk, model, self._cancel)), daemon=True).start()

    def stop(self) -> None:
        self._cancel.set()

    def _ask(self, talk, brain) -> None:
        answered = False
        try:
            until = time.monotonic() + CONNECT_S
            while not talk.alive and time.monotonic() < until and not self._cancel.is_set():
                time.sleep(.1)
            if talk.alive and not self._cancel.is_set():
                answered = all("".join(brain.write('TASK\nSay only: done "ok"')).strip() for _ in range(TIMES)) and not self._cancel.is_set()
        except Exception:  # a full quota, no network: the wall simply stays
            pass
        try:
            self._over.emit(answered)
        except RuntimeError:  # Yaver was closed meanwhile
            pass

    def _end(self, answered: bool) -> None:
        self.running = False
        self.finished.emit(answered)

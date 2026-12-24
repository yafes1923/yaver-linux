"""What Yaver is doing right now, told once for every place that shows it.

The names and colours are the owner's table for the desktop orb (`status_orb.STATE_SPECS`). Inside the application two
states are told apart that the orb shows as "İşlem yapıyor": looking at the screen, and waiting for it to change.
Nothing is guessed from texts: the kind comes from the name of the tool that really started."""
from __future__ import annotations

import time
from typing import Any

from PySide6.QtCore import Property, QObject, QTimer, Signal

from .rich_content import progress_kind
from .status_orb import STATE_SPECS, ControllerOrbSource, OrbStateMachine

ACTIVITY_SPECS: dict[str, tuple[str, str]] = {
    **STATE_SPECS,
    "looking": ("Ekrana bakıyor", "#2DD4BF"),
    "waiting": ("Ekranı bekliyor", "#8B9CF6"),
}
_KIND_STATE = {"look": "looking", "wait": "waiting"}
WORKING = frozenset(("thinking", "processing", "looking", "waiting"))
STEADY_MS = 280  # a tool can take 30 ms; a state seen for less than this only flickers


class Activity(QObject):
    changed = Signal()

    def __init__(self, controller: Any, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._c = controller
        self.source = ControllerOrbSource(controller, self)
        self._machine = OrbStateMachine()
        self._state, self._detail, self._since = "idle", "", 0.0
        self._shown_at = 0.0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._evaluate)
        self.source.changed.connect(self._evaluate)
        self.source.turnFinished.connect(self._turn_finished)
        self.source.errorRaised.connect(lambda: (self._machine.error(time.monotonic()), self._evaluate()))
        self.source.activityStarted.connect(lambda: (self._machine.activity_started(), self._evaluate()))
        if hasattr(controller, "toolTextChanged"):
            controller.toolTextChanged.connect(self._evaluate)
        self._evaluate()

    def _turn_finished(self, outcome: str) -> None:
        self._machine.turn_finished(str(outcome or ""), time.monotonic())
        self._evaluate()

    def _evaluate(self) -> None:
        now = time.monotonic()
        state = self._machine.evaluate(self.source.inputs(), now)
        text = str(getattr(self._c, "toolText", "") or "") if state == "processing" else ""
        if text:
            state = _KIND_STATE.get(progress_kind(text), state)
        wait = self._machine.next_deadline(now)
        due = None if wait is None else int(wait * 1000) + 30
        left = STEADY_MS - (now - self._shown_at) * 1000
        if state != self._state and state in WORKING and self._state in WORKING and left > 0:
            state, text = self._state, self._detail  # the newest state is shown when this one has been readable
            due = int(left) + 1 if due is None else min(due, int(left) + 1)
        if due is not None:
            self._timer.start(max(1, due))
        if (state, text) == (self._state, self._detail):
            return
        if state in WORKING and self._state not in WORKING:
            self._since = time.time() * 1000
        if state != self._state:
            self._shown_at = now
        self._state, self._detail = state, text
        self.changed.emit()

    @Property(str, notify=changed)
    def state(self) -> str: return self._state
    @Property(str, notify=changed)
    def label(self) -> str: return ACTIVITY_SPECS[self._state][0]
    @Property(str, notify=changed)
    def color(self) -> str: return ACTIVITY_SPECS[self._state][1]
    @Property(str, notify=changed)
    def detail(self) -> str: return self._detail
    @Property(bool, notify=changed)
    def working(self) -> bool: return self._state in WORKING
    @Property(float, notify=changed)
    def since(self) -> float: return self._since

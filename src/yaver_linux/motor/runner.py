"""Runs a program step by step while it may still be arriving. Every step is checked against the screen as it is at that
moment; the first one that does not hold ends the program, and the rest is never tried.

The runner sends nothing to the desktop itself. `Desk.act` is Yaver's own tool gate, with its rules, approvals and refusals."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
import time
from typing import Any, Protocol

from ..agent.boundaries import PUBLISH_TEXT_RE, _pressed_boundary
from .fields import FIELD_TR
from .program import MOVES, ProgramError, Step
from .world import Ambiguous, Element, Reading, World, fold

FIND_S = 4.0  # how long a target may take to appear after a step that changes the screen
QUIET_S = 1.8  # a screen that has stood still for so long will not bring the target any more
IDLE_LIMIT = 2  # clicks in a row that changed nothing


class Desk(Protocol):
    def read(self) -> Reading: ...
    def windows(self) -> list[tuple[int, str, str]]: ...
    def act(self, capability: str, params: dict[str, Any]) -> tuple[bool, str]: ...
    def mark(self) -> Any: ...
    def changed(self, mark: Any, timeout_s: float) -> bool: ...
    def settled(self) -> None: ...
    def spot(self, x: int, y: int) -> tuple[int, int]: ...  # a point of the picture, on the screen
    def picture(self) -> tuple[str, str] | None: ...
    def stopped(self) -> str: ...


@dataclass
class Outcome:
    status: str = "ran"  # ran | done | ask | failed | stopped
    text: str = ""
    look: bool = False
    acted: bool = False
    said: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    log: list[str] = field(default_factory=list)
    first_action_s: float | None = None


def pressed_name(element: Element, x: int) -> str:
    """The words a press at x means, for the limits on buttons that send, buy or delete.

    A short line may be several buttons in a row; when one of them under x is such a button, that is the name."""
    if element.text == FIELD_TR:
        return ""
    words = element.text.split()
    if element.width and 1 < len(words) <= 5:
        left, step = element.x - element.width / 2, element.width / max(1, len(element.text))
        ends, at = [], 0
        for word in words:
            at = element.text.index(word, at)
            ends.append((left + at * step - 6, left + (at + len(word)) * step + 6))
            at += len(word)
        for size in range(len(words), 0, -1):
            for i in range(len(words) - size + 1):
                name = " ".join(words[i:i + size])
                if ends[i][0] <= x <= ends[i + size - 1][1] and (
                        _pressed_boundary({"purpose": name}, None, "") or PUBLISH_TEXT_RE.fullmatch(name)):
                    return name
    return element.text[:160]


class _Failed(Exception):
    pass


class Runner:
    def __init__(self, desk: Desk, world: World | None = None, *, say: Callable[[str], None] = lambda text: None,
                 clock: Callable[[], float] = time.monotonic, ways=None):
        self.desk, self.world, self.say, self.clock = desk, world or World(), say, clock
        self._stale = True  # the screen may differ from the last reading
        self._idle = 0
        self.ways, self._pressed = ways, None  # (reading, words) of the last click, until the next page is seen
        self._entered: int | str = ""
        self.last = Outcome()
        self.picture = False  # the model has the picture of this very screen

    @property
    def stale(self) -> bool:
        return self._stale

    def look(self) -> World:
        self.world.update(self.desk.read())
        self._stale = False
        if self._pressed and self.world.reading.title:
            (before, words), now = self._pressed, self.world.reading
            if now.window == before.window and now.title != before.title:
                self.ways.learned(now.app, before.title, words, now.title)
                self._pressed = None
        return self.world

    def _stop_if_asked(self) -> None:
        if reason := self.desk.stopped():
            raise InterruptedError(reason)

    def _until(self, wanted: Callable[[], Any], timeout_s: float) -> Any:
        """wanted() on the newest screen; read again only when the picture changed."""
        now = self.clock()
        end, moved = now + timeout_s, now
        mark = self.desk.mark()
        if self._stale:
            self.look()
        while not (found := wanted()):
            now = self.clock()
            left = min(end, moved + QUIET_S) - now
            if left <= 0:
                return found
            self._stop_if_asked()
            mark, before = self.desk.mark(), mark
            if self.desk.changed(before, min(.25, left)):
                self.look()
                moved = self.clock()
        return found

    def _target(self, target: int | str) -> Element:
        moved = self._stale
        if isinstance(target, int):
            # A number belongs to a screen the model has seen: it is there now or it is gone.
            element = self._until(lambda: self.world.get(target), .6 if moved else 0)
            if element is None:
                raise _Failed(f"{target} numaralı öğe artık ekranda yok")
            return element
        try:
            element = self._until(lambda: self.world.find(target), FIND_S if moved else 1.0)
        except Ambiguous as exc:
            raise _Failed(f'"{target}" birden çok yerde var: {exc}') from None
        if element is None:
            raise _Failed(f'"{target}" ekranda görünmüyor')
        return element

    def _act(self, capability: str, params: dict[str, Any]) -> str:
        self._stop_if_asked()
        ok, text = self.desk.act(capability, params)
        if not ok:
            raise _Failed(text[:300] or "işlem yapılamadı")
        return text

    def _place(self) -> dict[str, Any]:
        now = self.world.reading
        return {"app_id": now.app, "window_id": now.window} if now.window else {}

    def _click(self, step: Step) -> bool:
        if step.point:
            if not self.picture or self._stale:
                raise _Failed("nokta yalnız az önce gösterilen görüntüde geçerli; look ile yenisini iste")
            place = {"x": step.point[0], "y": step.point[1], "coordinate_space": "image"}
            x, y = self.desk.spot(*step.point)
            element = min((e for e in self.world.elements.values() if abs(e.y - y) <= 16 and abs(e.x - x) <= max(16, e.width / 2 + 8)),
                          key=lambda e: abs(e.x - x), default=None)
        else:
            element = self._target(step.target)
            place = {"x": element.x if isinstance(step.target, int) else element.middle_of(step.target), "y": element.y}
            x = place["x"]
        if element and (name := pressed_name(element, x)):
            place["purpose"] = name
        mark = self.desk.mark()
        self._pressed = None
        self._act("desktop.click", {**place, **self._place()})
        if self.ways and place.get("purpose"):
            self._pressed = self.world.reading, place["purpose"] if isinstance(step.target, int) or step.point else str(step.target)
        return self.desk.changed(mark, .7)

    def _step(self, step: Step) -> str:
        """What came of it, in a few words. Raises when it did not hold."""
        verb = step.verb
        if verb in MOVES:
            self._pressed = None  # what comes next may be the work of this step
        if verb == "click":
            moved = self._click(step)
            self._idle = 0 if moved else self._idle + 1
            if self._idle >= IDLE_LIMIT:
                raise _Failed("art arda tıklamalar ekranda hiçbir şeyi değiştirmedi")
            return "ekran değişti" if moved else "ekran değişmedi"
        if verb == "type":
            if step.target != "" and step.target != self._entered:
                self._click(step)
            elif self._stale:
                self.look()
            mark = self.desk.mark()
            self._act("desktop.type_text", {"text": step.text, **self._place()})
            if not self.desk.changed(mark, .6):
                raise _Failed("yazılan metin ekranda görünmedi; imleç bir yazı alanında değil")
            return "yazıldı"
        if verb == "key":
            if self._stale:
                self.look()
            mark = self.desk.mark()
            self._act("desktop.press_key", {"key": step.target, **self._place()})
            return "ekran değişti" if self.desk.changed(mark, .4) else "ekran değişmedi"
        if verb == "scroll":
            if step.target in ("top", "bottom"):
                return self._step(Step("key", "ctrl+Home" if step.target == "top" else "ctrl+End"))
            if self._stale:
                self.look()
            mark = self.desk.mark()
            self._act("desktop.scroll", {"direction": step.target, "steps": max(1, round(step.amount * 7)), "capture_after": False,
                                         **self._place()})
            if not self.desk.changed(mark, .4):
                raise _Failed("kaydırma ekranı değiştirmedi; sayfanın sonu olabilir")
            return "kaydı"
        if verb == "open":
            address = "://" in str(step.target)
            mark = self.desk.mark()
            self._act("desktop.open_url" if address else "desktop.launch_app", {"url" if address else "app": step.target})
            self.desk.changed(mark, 2.0)
            return "açıldı"
        if verb == "window":
            wanted = fold(str(step.target))
            found = [w for w in self.desk.windows() if wanted in fold(f"{w[2]} {w[1]}")]
            if len(found) != 1:
                raise _Failed(f'"{step.target}" adıyla {len(found)} pencere var' + "".join(f"; {w[2][:60]}" for w in found[:5]))
            self._act("desktop.activate_window", {"window_id": found[0][0]})
            self.desk.settled()
            return "öne geldi"
        if verb in ("wait", "need"):
            if not self._until(lambda: self.world.has(str(step.target)), step.amount or (FIND_S if self._stale else 0)):
                raise _Failed(f'"{step.target}" görünmedi')
            return "göründü"
        raise ProgramError(f"yürütülemeyen adım: {verb}")

    def run(self, steps: Iterable[Step]) -> Outcome:
        out, started = Outcome(), self.clock()
        self.last = out  # also there when the program breaks off half way
        number = 0
        step: Step | None = None
        try:
            for step in steps:
                number += 1
                self._stop_if_asked()
                if step.verb == "say":
                    self.say(step.text)
                    out.said.append(step.text)
                    continue
                if step.verb == "note":
                    out.notes.append(step.text)
                    continue
                if step.verb == "look":
                    out.look = True
                    continue
                if step.verb in ("done", "ask", "pass"):
                    out.status, out.text = step.verb, step.text
                    break
                out.acted = True
                if out.first_action_s is None:
                    out.first_action_s = self.clock() - started
                try:
                    result = self._step(step)
                except (_Failed, ProgramError, InterruptedError):
                    raise
                except Exception:
                    out.log.append(f"{step} -> yarıda kesildi, yapılmış olabilir")
                    raise
                self._entered = step.target if step.verb == "click" else ""  # the field a `type` right after this means
                if step.verb in MOVES:
                    self._stale = True
                out.log.append(f"{step} -> {result}")
        except InterruptedError as exc:
            out.status, out.text = "stopped", str(exc)
        except (_Failed, ProgramError) as exc:
            # A program that does not parse fails before the bad line reaches the desktop.
            out.status, out.text = "failed", str(exc)
            out.log.append(f"{step if isinstance(exc, _Failed) else 'satır'} -> OLMADI: {exc}")
            self._stale = True
        return out

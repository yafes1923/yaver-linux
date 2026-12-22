"""Runs a program step by step while it may still be arriving. Every step is checked against the screen as it is at that
moment; the first one that does not hold ends the program, and the rest is never tried.

The runner sends nothing to the desktop itself. `Desk.act` is Yaver's own tool gate, with its rules, approvals and refusals."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
import re
import time
from typing import Any, Protocol

from ..agent.boundaries import PUBLISH_TEXT_RE, _DESKTOP_BUY_RE, _DESKTOP_DELETE_RE, _pressed_boundary
from ..safety_constitution import _DISPATCH_LABEL_RE
from .fields import FIELD_TR
from .program import MOVES, ProgramError, Step
from .world import Ambiguous, Element, Reading, World, fold

FIND_S = 4.0  # how long a target may take to appear after a step that changes the screen
QUIET_S = 1.8  # a screen that has stood still for so long will not bring the target any more
PAGES = 4  # pages behind the present one whose words the model still gets
IDLE_LIMIT = 2  # clicks in a row that changed nothing


class Desk(Protocol):
    def read(self) -> Reading: ...
    def windows(self) -> list[tuple[int, str, str]]: ...
    def act(self, capability: str, params: dict[str, Any]) -> tuple[bool, str]: ...
    def mark(self) -> Any: ...
    def changed(self, mark: Any, timeout_s: float) -> bool: ...
    def settled(self) -> None: ...
    def refused(self) -> str: ...  # who refused the last act: user | policy | "" (it just did not work)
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


# What a model calls a picture without words. It is judged by the words of the button it stands for.
_ICONS = tuple((re.compile(rf"(?i)(?<!\w)(?:{words})(?!\w)"), button) for words, button in (
    (r"g[öo]nder|send|post|submit|publish|share|payla[şs]|yay[ıi][mn]la|(?:ka[ğg][ıi]t|paper)\s*(?:u[çc]ak|plane)", "Gönder"),
    (r"sil|delete|remove|trash|bin|[çc][öo]p(?:\s+kutusu)?", "Sil"),
    (r"sat[ıi]n\s+al|[öo]de(?:me\s+yap)?|buy|pay|checkout|order", "Satın al")))


def _limited(name: str) -> bool:
    return bool(_pressed_boundary({"purpose": name}, None, "") or PUBLISH_TEXT_RE.fullmatch(name.strip()) or _DISPATCH_LABEL_RE.fullmatch(name))


def _one_label(words: list[str]) -> bool:
    """Buttons in a row each begin with a capital ("Kaydet Sil"); one button goes on in small letters ("Dosyayı sil")."""
    return not any(w[:1].isupper() for w in words[1:]) and (len(words) > 1 or words[0][:1].isupper())


def pressed_name(element: Element, x: int, said: str = "") -> str:
    """The words a press at x means, for the limits on buttons that send, buy or delete.

    A line may be several buttons in a row, or the model may name half of one: any such button under x is the name."""
    if element.text == FIELD_TR:
        return ""
    if said and _limited(said):
        return said[:160]
    if not said and x == element.x and _limited(element.text):
        return element.text[:160]
    words, spans, at = element.text.split(), [], 0
    letter = element.width / max(1, len(element.text))
    left, slack = element.x - element.width / 2, letter + 6
    for word in words:
        at = element.text.index(word, at)
        spans.append((left + at * letter - slack, left + (at + len(word)) * letter + slack))
        at += len(word)
    cut = len(element.text) >= 160 or not element.width  # where each word stands is not known
    # Pressed by its number, a short line is pressed as a whole: a sending or deleting button in it counts wherever it stands.
    whole = not said and x == element.x and len(words) <= 4
    for size in range(min(5, len(words)), 0, -1):
        for i in range(len(words) - size + 1):
            run = words[i:i + size]
            name = " ".join(run)
            if not (cut or whole or spans[i][0] <= x <= spans[i + size - 1][1]) or not _limited(name):
                continue
            if _DESKTOP_DELETE_RE.fullmatch(name) or _DESKTOP_BUY_RE.fullmatch(name) or PUBLISH_TEXT_RE.fullmatch(name) or _one_label(run):
                return name
    if said or not _limited(element.text):
        return (said or element.text)[:160]
    # Several buttons that only together read like a deleting one: the word under x is the one pressed.
    return next((w for w, (a, b) in zip(words, spans) if a <= x <= b), element.text)[:160]


def icon_name(said: str) -> str:
    """What a named point means for the limits."""
    return next((button for rule, button in _ICONS if rule.search(said)), said[:160])


def name_at(elements: Iterable[Element], x: int, y: int) -> str:
    """The same for a bare point. A button is wider than its words, so one that sends or deletes counts from further away."""
    def off(e: Element) -> float:
        return max(0.0, abs(e.x - x) - e.width / 2)
    near = sorted((e for e in elements if abs(e.y - y) <= 24 and off(e) <= 100), key=lambda e: (off(e) + abs(e.y - y), e.number))
    names = [pressed_name(e, round(min(max(x, e.x - e.width / 2), e.x + e.width / 2))) for e in near]
    if limited := next((n for n in names if n and _limited(n)), ""):
        return limited
    return next((n for e, n in zip(near, names) if off(e) <= 8 and abs(e.y - y) <= 16), "")


class _Failed(Exception):
    pass


class _Refused(Exception):
    """The user said no, or did not answer. That ends the task: no other way to the same thing is tried."""


class Runner:
    def __init__(self, desk: Desk, world: World | None = None, *, say: Callable[[str], None] = lambda text: None,
                 clock: Callable[[], float] = time.monotonic, ways=None):
        self.desk, self.world, self.say, self.clock = desk, world or World(), say, clock
        self._stale = True  # the screen may differ from the last reading
        self._idle = 0
        self.ways, self._pressed = ways, None  # (reading, words) of the last click, until the next page is seen
        self._entered: int | str = ""
        self.last = Outcome()
        self.pages: dict[str, str] = {}  # the last pages of this task: title -> its words
        self.refusals: list[str] = []  # what the policy did not allow; never forgotten during the task
        self.picture = False  # the model has the picture of this very screen

    @property
    def stale(self) -> bool:
        return self._stale

    def look(self) -> World:
        before, words = self.world.reading, self.world.words(1200)
        self.world.update(self.desk.read())
        self._stale = False
        if before.lines and before.title != self.world.reading.title:
            self.pages.pop(before.title, None)
            self.pages[before.title] = words
            while len(self.pages) > PAGES:
                del self.pages[next(iter(self.pages))]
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
            self._stop_if_asked()
            by = self.desk.refused()
            if by == "user":
                raise _Refused(text[:300])
            if by == "policy":
                self.refusals.append(f"{params.get('purpose') or capability}: {text[:200]}")
                self.picture = False
            raise _Failed(text[:300] or "işlem yapılamadı")
        return text

    def _place(self) -> dict[str, Any]:
        now = self.world.reading
        return {"app_id": now.app, "window_id": now.window} if now.window else {}

    def _click(self, step: Step) -> bool:
        if step.point:
            if self.refusals:
                raise _Failed("politika bir adımı reddettikten sonra yazısız noktaya tıklanmaz")
            if not self.picture or self._stale:
                raise _Failed("nokta yalnız az önce gösterilen görüntüde geçerli; look ile yenisini iste")
            place = {"x": step.point[0], "y": step.point[1], "coordinate_space": "image"}
            x, y = self.desk.spot(*step.point)
            name = name_at(self.world.elements.values(), x, y)
            if not (name and _limited(name)):
                name = icon_name(step.text)  # what the model says it is, unless the words there say more
        else:
            element = self._target(step.target)
            place = {"x": element.x if isinstance(step.target, int) else element.middle_of(step.target), "y": element.y}
            name = pressed_name(element, place["x"], "" if isinstance(step.target, int) else str(step.target))
        if name:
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
                except (_Failed, _Refused, ProgramError, InterruptedError):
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
        except _Refused as exc:
            out.status, out.text = "refused", str(exc)
            out.log.append(f"{step} -> ONAYLANMADI")
        except (_Failed, ProgramError) as exc:
            # A program that does not parse fails before the bad line reaches the desktop.
            out.status, out.text = "failed", str(exc)
            out.log.append(f"{step if isinstance(exc, _Failed) else 'satır'} -> OLMADI: {exc}")
            self._stale = True
        return out

"""Runs a program step by step while it may still be arriving. Every step is checked against the screen as it is at that
moment; the first one that does not hold ends the program, and the rest is never tried.

The runner sends nothing to the desktop itself. `Desk.act` is Yaver's own tool gate, with its rules, approvals and refusals."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace, dataclass, field
from difflib import SequenceMatcher
import os
import re
import time
from typing import Any, Protocol

from ..agent.boundaries import CHAT_APPS_RE, CHAT_PAGE_RE, PUBLISH_TEXT_RE, _DESKTOP_BUY_RE, _DESKTOP_DELETE_RE, _pressed_boundary
from ..agent.tab_ownership import BROWSER_RE
from ..safety_constitution import _DISPATCH_LABEL_RE
from .chains import page_key
from .fields import FIELD_TR
from .program import MOVES, ProgramError, Step
from .tour import Tour, reading_s
from .world import Ambiguous, Element, Reading, World, fold

FIND_S = 4.0  # how long a target may take to appear after a step that changes the screen
QUIET_S = 1.8  # a screen that has stood still for so long will not bring the target any more
LOADED_S = .6  # the same for a page that is there: a new title, words on it, and nothing moves
PAGES = 4  # pages behind the present one whose words the model still gets
_MOVED_TR = "okunduğundan beri değişti; tıklanmadı"  # said by the desktop, before anything was pressed
IDLE_LIMIT = 2  # clicks in a row that changed nothing


class Desk(Protocol):
    def read(self) -> Reading: ...
    def front(self) -> Reading: ...
    def glance(self, front: Reading, x: int, y: int, width: int) -> list[tuple]: ...
    def windows(self) -> list[tuple[int, str, str]]: ...
    def act(self, capability: str, params: dict[str, Any]) -> tuple[bool, str]: ...
    def mark(self) -> Any: ...
    def changed(self, mark: Any, timeout_s: float) -> bool: ...
    def settled(self) -> None: ...
    def differs(self, mark: Any) -> bool: ...  # the window is not as it was, now
    def stirred(self, mark: Any) -> bool: ...  # anything at all is different
    def written(self, front: Reading, mark: Any) -> list[str]: ...  # the lines where something changed since the mark
    def named(self, front: Reading, words: str) -> tuple | None: ...  # where the program itself says this control is
    def refused(self) -> str: ...  # who refused the last act: user | policy | "" (it just did not work)
    def label_at(self, now: Reading, x: int, y: int) -> str: ...  # the program's own name for the thing there
    def hint_at(self, now: Reading, x: int, y: int) -> str: ...  # what appears when the pointer rests there
    def spot(self, x: int, y: int) -> tuple[int, int]: ...  # a point of the picture, on the screen
    def picture(self) -> tuple[str, str] | None: ...
    def stopped(self) -> str: ...
    def show(self, at: tuple[int, int, int], text: str, seconds: float, app: str) -> tuple[bool, str]: ...  # x, y, width
    def only_the_user(self) -> str: ...  # why nothing can be done here before the user has answered a permission window
    def while_writing(self) -> None: ...  # the user is in Yaver's own window: nothing is done until they are back or have spoken
    def rest(self, seconds: float) -> None: ...  # until it was read, or heard to the end


@dataclass
class Outcome:
    status: str = "ran"  # ran | done | ask | failed | stopped
    text: str = ""
    look: bool = False
    missing: bool = False  # it only named something that is not on the page: a wrong guess, not trouble
    acted: bool = False
    pointed: bool = False  # it found the place in the picture
    said: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    log: list[str] = field(default_factory=list)
    first_action_s: float | None = None


# What a model calls a picture without words. It is judged by the words of the button it stands for.
_ICONS = tuple((re.compile(rf"(?i)(?<!\w)(?:{words})(?!\w)"), button) for words, button in (
    (r"g[öo]nder|send|post|submit|publish|share|payla[şs]|yay[ıi][mn]la|(?:ka[ğg][ıi]t|paper)\s*(?:u[çc]ak|plane)", "Gönder"),
    (r"sil|delete|remove|trash|bin|[çc][öo]p(?:\s+kutusu)?", "Sil"),
    (r"sat[ıi]n\s+al|[öo]de(?:me\s+yap)?|buy|pay|checkout|order", "Satın al")))


# A name that says nothing about what the thing does.
_VAGUE_RE = re.compile(r"(?i)(?:(?:bu|[şs]u|o|bir|sa[ğg](?:daki|a)?|sol(?:daki|a)?|yukar[ıi]|a[şs]a[ğg][ıi]|up|down|left|right|k[üu][çc][üu]k|mavi|ye[şs]il|k[ıi]rm[ıi]z[ıi]|the|a|an|unknown|bilinmeyen|"
                       r"i[şs]aretsiz)\s+)*(?:simge(?:si)?|ikon(?:u)?|d[üu][ğg]me(?:si)?|buton(?:u)?|icon|button|\W+|ok|arrow|i[şs]aret(?:i)?)")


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


PAGE_PX = 90  # more than a field: several lines were selected
_REPLACES_RE = re.compile(r"(?i)\b(?:t[üu]m[üu]n?[üu]?|hepsi\w*|tamam[ıi]\w*|b[üu]t[üu]n|i[çc]eri[ğg]i\w*|yerine|sil\w*|temizle\w*|de[ğg]i[şs]tir\w*|yeniden\s+yaz\w*|"
                          r"d[üu]zelt\w*|[çc]evir\w*|replace|rewrite|all)\b")


class _Failed(Exception):
    pass


class _Missing(_Failed):
    pass


class Refused(Exception):
    """The user said no, or did not answer. That ends the task: no other way to the same thing is tried."""


class Runner:
    def __init__(self, desk: Desk, world: World | None = None, *, say: Callable[[str], None] = lambda text: None,
                 clock: Callable[[], float] = time.monotonic, ways=None, tour: Tour | None = None,
                 tell: Callable[[str], None] = lambda text: None, typed: set[int] | None = None):
        self.desk, self.world, self.say, self.clock = desk, world or World(), say, clock
        self.tour, self.tell = tour, tell  # tell: into the chat and the voice, at once
        self._stale = True  # the screen may differ from the last reading
        self._form: bool | None = None  # since that reading: nothing done, only fields filled in (True), or anything else (False)
        self._read_at: Any = None  # the screen as it was when it was read
        self._idle = 0
        self._dead: dict[tuple[int, str, str], tuple[int, str]] = {}  # words of a page that were pressed and did nothing: how often, as shown
        self.ways, self._pressed = ways, None  # (reading, words) of the last click, until the next page is seen
        self._typed_in = typed if typed is not None else set()  # windows that hold words of this chat that nobody sent yet
        self.wrote: set[int] = set()  # windows this chat wrote into
        self.request = ""  # the user's words
        self._whole = 0  # the window whose whole text is selected
        self.exact = False  # a known way: words are pressed where they stood, or where they are all of one single line of the page
        self._entered: int | str = ""
        self._left = ""  # the page the last step was done on
        self.last = Outcome()
        self.steps: list[str] | None = None  # the record of the task in hand: written while it runs, for the turn after an interruption
        self.pages: dict[str, str] = {}  # the last pages of this task: title -> its words
        self.refusals: list[str] = []  # what the policy did not allow; never forgotten during the task
        self.picture = False  # the model has the picture of this very screen
        self.front: Reading | None = None  # who is in front, when a step was done without reading the whole page
        self.trail: list[dict[str, Any]] = []  # what this task did, for `chains`

    @property
    def stale(self) -> bool:
        return self._stale

    def look(self) -> World:
        before, words = self.world.reading, self.world.words(1200)
        self._read_at = self.desk.mark()
        self.world.update(self.desk.read(), filled=self._form is True)
        self._stale, self.front, self._form = False, None, None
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
            loaded = len(self.world.elements) >= 5 and self.world.reading.title != self._left
            left = min(end, moved + (LOADED_S if loaded else QUIET_S)) - now
            if left <= 0:
                return found
            self._stop_if_asked()
            mark, before = self.desk.mark(), mark
            if self.desk.changed(before, min(.25, left)):
                self.look()
                moved = self.clock()
        return found

    def _target(self, target: int | str) -> Element:
        if not self._stale and self.desk.differs(self._read_at):
            self._stale = True  # something moved while the model was writing: no place of the old screen is used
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
            raise _Missing(f'"{target}" ekranda görünmüyor')
        return element

    def _act(self, capability: str, params: dict[str, Any]) -> str:
        self._stop_if_asked()
        ok, text = self.desk.act(capability, params)
        if not ok:
            self._stop_if_asked()
            by = self.desk.refused()
            if by == "user":
                raise Refused(text[:300])
            if by == "policy":
                self.refusals.append(f"{params.get('purpose') or capability}: {text[:200]}")
                self.picture = False
            raise _Failed(text[:300] or "işlem yapılamadı")
        self._form = self._form is not False and capability == "desktop.type_text" and "\n" not in params["text"]
        return text

    @staticmethod
    def _as_shown(element: Element, words: str) -> str:
        """The kept words are folded; the gate and the user get them as they stand on the screen."""
        flat = fold(element.text)
        at = flat.find(fold(words)) if len(flat) == len(element.text) else -1
        return element.text[at:at + len(fold(words))] if at >= 0 else element.text

    def _remembered(self, words: str) -> Element | None:
        """The words where they were pressed before on this very page. Only that strip is read; None: read the whole page."""
        front = self.desk.front
        end = self.clock() + FIND_S
        while True:
            now, mark = front(), self.desk.mark()
            spot = self.ways.spot(page_key(now.app, now.title), words) if now.window and self.ways is not None else None
            if spot is None or now.lines[0][2:] != tuple(spot[2:4]):
                return self._named(now, words) if now.window and not self.exact else None
            left, top = now.lines[0][:2]
            lines = self.desk.glance(now, left + spot[0], top + spot[1], 12 * len(words))
            at = [Element(0, text, x, y, width=w) for x, y, text, w in lines if fold(words) in fold(text)]
            at = [e for e in at if abs(e.middle_of(words) - left - spot[0]) <= 24 and abs(e.y - top - spot[1]) <= 14]
            if len(at) == 1:
                self.front = now
                return at[0]
            self._stop_if_asked()
            if self.exact and lines:
                return None  # something else stands there: the page moved, and reading all of it says where to
            # The page may still be loading; one that has stood still will not show it any more.
            if self.clock() >= end or not self.desk.changed(mark, .3):
                return None

    def _alone(self, words: str) -> Element | None:
        """A notice on top moves a whole page down. The words count elsewhere only as a line of their own that is there once."""
        wanted = fold(words)

        def only() -> Element | None:
            same = [e for e in self.world.elements.values() if fold(e.text) == wanted]
            return same[0] if len(same) == 1 else None
        self._stale = True
        return self._until(only, .6)

    def _named(self, now: Reading, words: str) -> Element | None:
        """The same through the program's own list of controls: it says where, and the words must stand there on the screen too."""
        at = self.desk.named(now, words)
        if at is None:
            return None
        lines = self.desk.glance(now, at[0], at[1], max(at[3], 12 * len(words)))
        seen = [line for line in lines if fold(words) in fold(line[2]) and abs(line[0] - at[0]) <= at[3] / 2 + 8 and abs(line[1] - at[1]) <= 40]
        if len(seen) != 1:
            return None
        self.front = now
        return Element(0, seen[0][2], seen[0][0], seen[0][1], width=seen[0][3], note=at[4], own=at[5])

    def _spare_the_document(self) -> None:
        """All of a page is selected: the next letter would erase it. Free in what this chat wrote itself, and when the user asked for it."""
        window, self._whole = self._whole, 0
        if window and window not in self.wrote and not _REPLACES_RE.search(self.request):
            raise _Missing("bu belgede senin yazmadığın bir metin var ve tamamı seçili; üstüne yazılmadı. Yeni belge için önce key ctrl+n, "
                          "sona eklemek için key ctrl+End")

    def _other_text(self, text: str, mark: Any) -> str:
        """What a field holds when it is more than what was written: the rest of an old name, a completion nobody asked for."""
        words, front = fold(text), self.desk.front()
        if not 3 <= len(words) <= 80 or "\n" in text or not front.window or BROWSER_RE.search(front.app):
            return ""
        seen = self.desk.written(front, mark)
        if len(digits := re.sub(r"\D", "", text)) >= 3 and not re.search(r"[^\W\d_]", text):
            # Numbers are compared digit by digit: a lost key gives another sum, and it looks just as right.
            held = [(re.sub(r"\D", "", line), line) for line in seen]
            near = [line for d, line in held if len(d) >= 2 and SequenceMatcher(None, d, digits, autojunk=False).ratio() > .5]
            return near[0][:120] if near and not any(digits in d for d, _line in held) else ""
        lines = [line for line in seen if words in fold(line)]
        if not lines or any(re.search(rf"(?<![\w.]){re.escape(words)}(?![\w.])", fold(line)) for line in lines):
            return ""
        return lines[0][:120]

    def _in_front(self) -> None:
        """Before input that names no place: which window gets it. Its words are read only in a browser, where the tab counts."""
        if not self._stale:
            return
        now = self.desk.front()
        if now.window and not BROWSER_RE.search(now.app):
            self.front = now
        else:
            self.look()

    def _proved(self, said: str, x: int, y: int) -> str:
        """What the thing without words is, for the limits. The model's word for it is one sign of several: the program's own name comes
        first, and where a wrong guess could send or delete something, a sign that does not come from the model is required."""
        name = icon_name(said)
        if _limited(name):
            return name  # the strictest reading stands
        now = self.world.reading
        if (own := self.desk.label_at(now, x, y)) and not _VAGUE_RE.fullmatch(own.strip()):  # "button", or a sign of an icon font, says nothing
            return icon_name(own)
        if not self._risky(said, y):
            return name
        if (hint := self.desk.hint_at(now, x, y)) and not _VAGUE_RE.fullmatch(hint.strip()):
            return icon_name(hint)
        if not hint and self.desk.refused() == "user":
            raise Refused("Simgenin ipucuna bakılmadı.")
        raise _Failed(f'"{said}" simgesinin ne yaptığı doğrulanamadı (adı ve ipucu yok) ve bu sayfada gönderme veya silme olabilir; basılmadı. '
                      "Aynı işi yazılı bir düğmeyle yap veya kullanıcıya sor")

    def _risky(self, said: str, y: int) -> bool:
        """Something was typed in this window, it is a messenger, a sending or deleting button stands in the same row, or the model itself
        is not sure."""
        now = self.world.reading
        return (now.window in self._typed_in or bool(CHAT_APPS_RE.search(now.app) or CHAT_PAGE_RE.search(now.title)) or bool(_VAGUE_RE.fullmatch(said.strip()))
                or any(abs(e.y - y) <= 40 and _limited(pressed_name(e, e.x)) for e in self.world.elements.values()))

    def _place(self) -> dict[str, Any]:
        now = self.front or self.world.reading
        return {"app_id": now.app, "window_id": now.window} if now.window else {}

    def _click(self, step: Step, again: bool = True) -> bool:
        icon = False
        if step.point:
            if self.refusals:
                raise _Failed("politika bir adımı reddettikten sonra yazısız noktaya tıklanmaz")
            if not self.picture or self._stale:
                raise _Failed("nokta yalnız az önce gösterilen görüntüde geçerli; look ile yenisini iste")
            place = {"x": step.point[0], "y": step.point[1], "coordinate_space": "image"}
            x, y = self.desk.spot(*step.point)
            name = name_at(self.world.elements.values(), x, y)
            if not (name and _limited(name)):
                name = self._proved(step.text, x, y)
        else:
            known = self._remembered(step.target) if (self._stale or self.exact) and isinstance(step.target, str) else None
            if self.exact and known is None:
                known = self._alone(step.target) if isinstance(step.target, str) else None
            if self.exact and known is None:
                raise _Missing(f'"{step.target}" bilinen yerinde değil')
            element = known or self._target(step.target)
            fields = [e for e in self.world.elements.values() if e.text == FIELD_TR and e.own and fold(e.own) == fold(element.text).strip(" :*")]
            if known is None and element.text != FIELD_TR and len(fields) == 1:
                element, step = fields[0], replace(step, target=fields[0].number)  # the label of an empty field stands for the field
            place = {"x": element.x if isinstance(step.target, int) else element.middle_of(step.target), "y": element.y}
            name = pressed_name(element, place["x"], "" if isinstance(step.target, int) else self._as_shown(element, step.target) if self.exact else str(step.target))
            if element.own and not _limited(name) and _limited(element.own):
                name = element.own  # the words say one thing and the program another: the stricter one counts
            icon = element.note.startswith("simge")
        if name:
            place["purpose"] = name
        mark = self.desk.mark()
        self._pressed = None
        now = self.front or self.world.reading
        self._left = now.title
        words = place.get("purpose", "") if isinstance(step.target, int) or step.point else str(step.target)
        form, page = self._form, (now.window, now.title)
        if self._dead.get((*page, fold(words)), (0, ""))[0] >= IDLE_LIMIT:
            raise _Failed(f'"{words[:80]}" bu sayfada basılınca bir şey yapmıyor (bağlantı değil, büyük olasılıkla başlık); yeniden basılmadı. '
                          "Altındaki bir bağlantıyı kullan veya ekranda görünenle yanıtla")
        try:
            self._act("desktop.click", {**place, **self._place()})
        except _Failed as exc:
            if not again or step.point or self.exact or _MOVED_TR not in str(exc):
                raise
            # A list was still opening. Nothing was pressed: the same thing is looked for on the picture that has come to rest.
            self.desk.settled()
            self._stale = True
            self.look()
            return self._click(step, again=False)
        if not step.point and element.text == FIELD_TR:
            self._form = form  # into an empty field: still the same page
        if self.ways and place.get("purpose"):
            self._pressed = now, words
        self._remember(now, words, None if step.point or icon else (place["x"], place["y"]))
        moved = self.desk.changed(mark, .7)
        if not moved:
            self.trail.pop()  # it led nowhere, so it is no part of the way
            if words and not step.point:
                self._dead[(*page, fold(words))] = self._dead.get((*page, fold(words)), (0, ""))[0] + 1, words
        else:
            self._alive(page)
        return moved

    def without_effect(self) -> list[str]:
        """What was pressed on the page in front and did nothing, also before it was left and opened again."""
        now = self.world.reading
        return [shown for (window, title, _), (_n, shown) in self._dead.items() if (window, title) == (now.window, now.title)]

    def _alive(self, page: tuple[int, str]) -> None:
        """Something changed on this page, so what did nothing before may work now."""
        if any(key[:2] == page for key in self._dead) and (now := self.desk.front()).window == page[0] and now.title == page[1]:
            self._dead = {key: n for key, n in self._dead.items() if key[:2] != page}

    def _remember(self, now: Reading, words: str, at: tuple[int, int] | None) -> None:
        page = page_key(now.app, now.title)
        kept = {"verb": "click", "words": words, "app": now.app, "page": page, "safe": False}
        frame = self.front or (self.desk.front() if self.ways is not None and at else None)
        if frame is not None and frame.lines and frame.window == now.window and 2 <= len(words) <= 60 and words != FIELD_TR and not _limited(words):
            left, top, width, height = frame.lines[0]
            kept |= {"spot": (at[0] - left, at[1] - top, width, height), "safe": True}
            if self.ways is not None:
                self.ways.pressed(page, words, kept["spot"])
        self.trail.append(kept)

    def bring(self, number: int, title: str) -> str:
        """A window the request itself names comes to the front without asking a model."""
        self._stale = True
        try:
            self._act("desktop.activate_window", {"window_id": number})
        except _Failed as exc:
            return f'window "{title[:80]}" -> OLMADI: {exc}'
        self.desk.settled()
        return f'window "{title[:80]}" -> öne geldi'

    def _tour_step(self, step: Step) -> str:
        if self.tour is None:
            raise _Failed("bu görev canlı tanıtım değil")
        if step.verb == "parts":
            self.tour.plan(step.text)
            return f"{len(self.tour.parts)} bölüm"
        if step.verb == "part":
            try:
                title = self.tour.enter(int(step.target))
            except ValueError as exc:
                raise _Failed(str(exc)) from None
            if title:
                self.tell(f"\n\n**{self.tour.now}. {title}**\n\n")
            return "başladı"
        if step.point:
            if not self.picture or self._stale:
                raise _Failed("nokta yalnız az önce gösterilen görüntüde geçerli; look ile yenisini iste")
            at = (*self.desk.spot(*step.point), 40)
        else:
            element = self._target(step.target)
            words = "" if isinstance(step.target, int) else str(step.target)
            letters = element.width / max(1, len(element.text))
            at = (element.middle_of(words) if words else element.x, element.y, round(letters * len(words)) if words else element.width)
        mark = self.desk.mark()
        self.tour.window = self.world.reading.window
        self.tour.say(step.text)
        self.tell(step.text + "\n\n")
        shown, why = self.desk.show(at, step.text, reading_s(step.text), self.world.reading.app)
        self.desk.while_writing()
        self._stop_if_asked()
        self.tour.heard()
        if self.desk.differs(mark):
            self._stale = True  # the user did something meanwhile; the next place is looked for on the new screen
        return "anlatıldı" if shown else f"anlatıldı, çerçeve gösterilemedi: {why[:80]}"

    def _step(self, step: Step) -> str:
        """What came of it, in a few words. Raises when it did not hold."""
        verb = step.verb
        if verb in ("parts", "part", "show"):
            return self._tour_step(step)
        if verb in MOVES:
            self._pressed = None  # what comes next may be the work of this step
        if verb == "click":
            moved = self._click(step)
            self._idle = 0 if moved else self._idle + 1
            if self._idle >= IDLE_LIMIT:
                raise _Failed("art arda tıklamalar ekranda hiçbir şeyi değiştirmedi; basılan yazı bağlantı olmayabilir, "
                              "altındaki bir bağlantıyı kullan veya ekranda görünenle yanıtla")
            return "ekran değişti" if moved else "ekran değişmedi"
        if verb == "type":
            if step.target != "" and step.target != self._entered:
                self._click(step)
                self._whole = 0
            else:
                self._in_front()
            self._spare_the_document()
            mark = self.desk.mark()
            self.wrote.add((self.front or self.world.reading).window)
            self._typed_in.add((self.front or self.world.reading).window)  # before it is sent: also when it shows late or the answer is an error
            self._act("desktop.type_text", {"text": step.text, **self._place()})
            if not self.desk.changed(mark, .6) and not self.desk.stirred(mark):
                raise _Failed("yazılan metin ekranda görünmedi; imleç bir yazı alanında değil")
            if other := self._other_text(step.text, mark):
                raise _Failed(f'yazıldı ama alanda şimdi "{other}" duruyor; içindekini değiştirmek için önce key ctrl+a, sonra yeniden type')
            self._dead.clear()
            return "yazıldı"
        if verb == "key":
            self._in_front()
            if re.fullmatch(r"delete|backspace|ctrl\+(?:x|v)", str(step.target), re.I):
                self._spare_the_document()
            mark = self.desk.mark()
            if re.fullmatch(r"ctrl\+(?:shift\+)?v|shift\+insert", str(step.target), re.I):
                self._typed_in.add((self.front or self.world.reading).window)
            self._act("desktop.press_key", {"key": step.target, **self._place()})
            moved = self.desk.changed(mark, .4)
            if moved:
                self._dead.clear()
            self._whole = (self.front or self.world.reading).window if str(step.target).casefold() == "ctrl+a" and self.desk.spread(mark) > PAGE_PX else 0
            return "ekran değişti" if moved else "ekran değişmedi"
        if verb == "scroll":
            if step.target in ("top", "bottom"):
                return self._step(Step("key", "ctrl+Home" if step.target == "top" else "ctrl+End"))
            self._in_front()
            mark = self.desk.mark()
            self._act("desktop.scroll", {"direction": step.target, "steps": max(1, round(step.amount * 7)), "capture_after": False,
                                         **self._place()})
            if not self.desk.changed(mark, .4):
                raise _Failed("kaydırma ekranı değiştirmedi; sayfanın sonu olabilir")
            return "kaydı"
        if verb == "open":
            address = "://" in str(step.target)
            mark = self.desk.mark()
            if str(step.target)[:1] in ("/", "~"):
                path = os.path.realpath(os.path.expanduser(str(step.target)))
                if not path.startswith(os.path.expanduser("~") + os.sep):
                    raise _Missing("bu yol ev klasörünün dışında; programı aç ve yolu orada yaz")
                self._act("desktop.open_path", {"path": path, **({"app": step.text} if step.text else {})})
            else:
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
            now = self.desk.front() if self._stale else None
            if now is not None and now.window and not BROWSER_RE.search(now.app) and fold(str(step.target)) in fold(now.title):
                self.front = now
                return "göründü"
            if not self._until(lambda: self.world.has(str(step.target)), step.amount or (FIND_S if self._stale else 0)):
                raise _Missing(f'"{step.target}" görünmedi')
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
                    out.said.append(step.text)
                    if self.tour is not None:
                        self.tour.say(step.text)
                        self.tell(step.text + "\n\n")
                        self.desk.rest(reading_s(step.text))
                        self.desk.while_writing()
                        self._stop_if_asked()
                        self.tour.heard()
                    else:
                        self.say(step.text)
                    continue
                if step.verb == "note":
                    out.notes.append(step.text)
                    continue
                if step.verb == "look":
                    out.look = True
                    continue
                if step.verb in ("done", "ask", "pass"):
                    if step.verb == "done" and self.tour is not None:
                        try:
                            self.tour.leave()
                        except ValueError as exc:
                            raise _Failed(str(exc)) from None
                    out.status, out.text = step.verb, step.text
                    break
                out.acted = True
                if out.first_action_s is None:
                    out.first_action_s = self.clock() - started
                try:
                    result = self._step(step)
                except (_Failed, Refused, ProgramError, InterruptedError):
                    raise
                except Exception:
                    out.log.append(f"{step} -> yarıda kesildi, yapılmış olabilir")
                    raise
                self._entered = step.target if step.verb == "click" else ""  # the field a `type` right after this means
                if step.verb in MOVES:
                    self._stale = True
                if step.verb not in ("click", "show", "part", "parts"):
                    now = self.front or self.world.reading
                    self.trail.append({"verb": step.verb, "words": str(step.target), "app": now.app, "amount": step.amount,
                                       "page": page_key(now.app, now.title), "safe": step.verb == "scroll" and step.target in ("down", "up")})
                out.pointed = out.pointed or step.point is not None
                out.log.append(f"{step} -> {result}")
                if self.steps is not None:
                    self.steps.append(out.log[-1])
        except InterruptedError as exc:
            out.status, out.text = "stopped", str(exc)
        except Refused as exc:
            out.status, out.text = "refused", str(exc)
            out.log.append(f"{step} -> ONAYLANMADI")
        except (_Failed, ProgramError) as exc:
            # A program that does not parse fails before the bad line reaches the desktop.
            out.status, out.text, out.missing = "failed", str(exc), isinstance(exc, _Missing)
            out.log.append(f"{step if isinstance(exc, _Failed) else 'satır'} -> OLMADI: {exc}")
            self._stale = True
        return out

"""What is on the screen now, as numbered elements.

An element keeps its number from one reading to the next, and a number is never given to another element. A step that a
model wrote for an earlier screen therefore finds the same thing or nothing, but never something else."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import unicodedata

from .fields import FIELD_TR

_FOLD = str.maketrans({"İ": "i", "I": "i", "ı": "i"})
_NEAR = 14  # pixels: the reader places the same words a little differently each time


def fold(text: str) -> str:
    """For comparison only: one spelling for the Turkish i letters, no case, single spaces."""
    return " ".join(str(text or "").translate(_FOLD).casefold().split())


def bare(text: str) -> str:
    """fold() without the marks on letters: the reader sees "Kişi" as "Kiși" once and "Dūşünüyor" as "Duşünüyor" the next time."""
    return "".join(c for c in unicodedata.normalize("NFKD", fold(text)) if not unicodedata.combining(c))


def _key(text: str, own: str) -> str:
    """What an element is known by. Empty fields all look the same, so their label tells them apart."""
    return bare(f"{text} {own}" if text == FIELD_TR else text)


@dataclass(frozen=True)
class Reading:
    """One look at the front window: who it is, and its words with the point to click."""
    window: int = 0
    app: str = ""
    title: str = ""
    lines: tuple[tuple, ...] = ()  # (x, y, words[, width[, note, own name]]); x and y are the middle


@dataclass
class Element:
    number: int
    text: str
    x: int
    y: int
    new: bool = True
    width: int = 0
    note: str = ""  # what the program says about it: an icon, a switch that is on
    own: str = ""  # the program's own name for it, which may differ from the words

    def middle_of(self, words: str) -> int:
        """x of these words inside a longer line; a line may hold several links."""
        whole, part = fold(self.text), fold(words)
        at = whole.find(part)
        if not self.width or at < 0 or len(part) == len(whole):
            return self.x
        return round(self.x - self.width / 2 + self.width * (at + len(part) / 2) / len(whole))


class Ambiguous(LookupError):
    pass


@dataclass
class World:
    reading: Reading = field(default_factory=Reading)
    elements: dict[int, Element] = field(default_factory=dict)
    _next: int = 1

    def update(self, reading: Reading, *, filled: bool = False) -> None:
        """filled: since the last reading only words were written into its fields, so it is the same page unless little of it is left."""
        old = list(self.elements.values()) if reading.window == self.reading.window else []
        same_page = reading.title == self.reading.title or self._mostly_there(reading, old, .4 if filled else .7)
        by_text: dict[str, list[Element]] = {}
        for element in old:
            by_text.setdefault(_key(element.text, element.own), []).append(element)
        count: dict[str, int] = {}
        for _x, _y, text, *more in reading.lines:
            key = _key(text, more[2] if len(more) > 2 else "")
            count[key] = count.get(key, 0) + 1
        now: dict[int, Element] = {}
        for x, y, text, *more in sorted(reading.lines, key=lambda line: (line[1], line[0])):
            width, note, own = (*more, *(0, "", "")[len(more):])
            key = _key(text, own)
            same = by_text.get(key, [])
            known = next((e for e in same if abs(e.x - x) <= _NEAR and abs(e.y - y) <= _NEAR), None)
            if known is None and same_page and len(same) == 1 and count[key] == 1:
                known = same[0]  # the page was scrolled or the layout moved: still the only one with these words
            if known is None:
                known = Element(self._next, text, x, y, width=width, note=note, own=own)
                self._next += 1
            else:
                same.remove(known)
                known = Element(known.number, text, x, y, new=note != known.note, width=width, note=note, own=own)
            now[known.number] = known
        self.reading, self.elements = reading, now

    @staticmethod
    def _mostly_there(reading: Reading, old: list[Element], share: float) -> bool:
        """A page may only rename itself (a counter, "saved", a greeting) while its words stay."""
        before, now = {bare(e.text) for e in old}, {bare(line[2]) for line in reading.lines}
        return len(before) >= 5 and len(before & now) >= max(len(before), len(now)) * share

    def get(self, number: int) -> Element | None:
        return self.elements.get(number)

    def find(self, text: str) -> Element | None:
        """The one element that says this. Several equally good ones are an error; none is guessed."""
        wanted = fold(text)
        if not wanted:
            return None
        whole = re.compile(rf"(?<!\w){re.escape(wanted)}(?!\w)")
        plain = bare(text)
        for matches in ([e for e in self.elements.values() if fold(e.text) == wanted],
                        [e for e in self.elements.values() if whole.search(fold(e.text))],
                        [e for e in self.elements.values() if plain and bare(e.text) == plain]):
            if len(matches) == 1:
                return matches[0]
            if matches:
                raise Ambiguous(", ".join(f'{e.number} "{e.text[:50]}"' for e in matches[:8]))
        return None

    def has(self, text: str) -> bool:
        try:
            return fold(text) in fold(self.reading.title) or self.find(text) is not None
        except Ambiguous:
            return True

    def words(self, limit: int) -> str:
        """The page without numbers, for later. The mark keeps a line of the page from passing for a heading of the prompt."""
        text = "\n".join("> " + e.text[:120] for e in sorted(self.elements.values(), key=lambda e: (e.y, e.x)) if len(e.text) > 3)
        return text[:limit]

    def render(self, limit: int = 3000, *, only_new: bool = False) -> str:
        """Rows as on the screen: `12 Donanım | 13 Yazılım`, new elements with a star. Too long: the start and the end stay."""
        rows: list[list[Element]] = []
        for element in sorted(self.elements.values(), key=lambda e: (e.y, e.x)):
            if only_new and not element.new:
                continue
            if rows and abs(rows[-1][0].y - element.y) <= 8:
                rows[-1].append(element)
            else:
                rows.append([element])
        lines = [" | ".join(f"{'*' if e.new and not only_new else ''}{e.number} {e.text[:120]}{f' ({e.note})' if e.note else ''}" for e in sorted(row, key=lambda e: e.x))
                 for row in rows]
        if sum(len(line) + 1 for line in lines) <= limit:
            return "\n".join(lines)
        head: list[str] = []
        tail: list[str] = []
        used = 0
        for line in lines:
            if used + len(line) + 1 > limit * .8:
                break
            head.append(line)
            used += len(line) + 1
        for line in reversed(lines[len(head):]):
            if used + len(line) + 1 > limit:
                break
            tail.insert(0, line)
            used += len(line) + 1
        return "\n".join([*head, f"… ({len(lines) - len(head) - len(tail)} satır gösterilmedi)", *tail])

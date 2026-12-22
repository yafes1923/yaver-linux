"""The engine's step language: one short line per step, so that a step can run while the model still writes the next one.

    click 12                 the element with this number in the last reading (or: click "Donanım")
    click @640,410 "send icon"  a point on the picture that was just shown, for things without words
    type 14 "Linux"          into that element (or: type "Linux" where the cursor is)
    key Enter
    scroll down 2
    open https://ornek.org   a page in the user's browser (or: open "KCalc", a program)
    window "Kate"            bring an open window to the front, by words of its title or its program
    wait "Sonuçlar" 5        until this text is there, at most so many seconds
    need "Arama Sonuçları"   go on only if this text is there
    look                     the model wants the picture as well
    note "Konu 1: ..."       a fact to keep; the next screen replaces this one
    ask "Hangi bölüm?"       a question to the user
    say "Buldum, okuyorum."  a word in between; the work goes on
    parts "A | B | C"        the sections of a live tour (tour.py), in order
    part 2                   from here on the second one
    show 14 "Burada ..."     frame that place, say the sentence, wait until it was heard; presses nothing
    done "Bitti."            the answer; ends the task
    pass                     not a task for the screen; ends the program

Everything else is refused before anything is sent to the desktop."""
from __future__ import annotations

from dataclasses import dataclass
import json
import re

MAX_STEPS = 16
MAX_TEXT = 4000
_VERB = re.compile(r"\s*(?:[-*]\s+|\d+[.)]\s+)?([a-z]+)\b[ \t]*(.*?)\s*$", re.S)
_KEY = re.compile(r"(?i)(?:(?:ctrl|control|alt|shift|super|meta)\s*\+\s*){0,3}(?:[a-z0-9]|f(?:[1-9]|1[0-2])|enter|return|tab|escape|esc|space|backspace|"
                  r"delete|insert|home|end|page_?up|page_?down|up|down|left|right|[-+=/.,])")
#: The same language for providers that can hold a model to a grammar (Lark).
GRAMMAR = r"""start: step (NL step)* NL?
step: "click " (target | POINT " " STRING) | "type " (target " ")? STRING | "key " KEY | "scroll " DIRECTION (" " NUMBER)? | "open " (URL | STRING (" " STRING)?)
    | "window " STRING | "wait " STRING (" " NUMBER)? | "need " STRING | "look" | "pass" | "note " STRING | "say " STRING | "ask " STRING | "done " STRING
    | "parts " STRING | "part " NUMBER | "show " (target | POINT) " " STRING
target: NUMBER | STRING
NL: "\n"
NUMBER: /[0-9]{1,4}/
POINT: /@[0-9]{1,4},[0-9]{1,4}/
KEY: /[A-Za-z0-9_+]{1,40}/
DIRECTION: "up" | "down" | "top" | "bottom"
URL: /https?:\/\/[^\s"]{1,1900}/
STRING: /"([^"\\\n]|\\["\\\/nt])*"/
"""
PART_END = "\f"  # the model closed one message and may open another in the same reply
ENDS = frozenset({"done", "ask", "pass"})
#: These may load another page or view; the runner waits for the screen before it looks for the next target.
# Names a model gives to keys that only write a character.
_SIGNS = {"slash": "/", "divide": "/", "asterisk": "*", "multiply": "*", "plus": "+", "minus": "-", "equal": "=", "equals": "=",
          "period": ".", "comma": ","}
MOVES = frozenset({"click", "key", "open", "scroll", "window"})


class ProgramError(ValueError):
    pass


@dataclass(frozen=True)
class Step:
    verb: str
    target: int | str = ""  # element number, or the text on it
    text: str = ""
    amount: float = 0.0

    @property
    def point(self) -> tuple[int, int] | None:
        m = re.fullmatch(r"@(\d{1,4}),(\d{1,4})", self.target) if isinstance(self.target, str) else None
        return (int(m.group(1)), int(m.group(2))) if m else None

    def __str__(self) -> str:
        parts = [self.verb]
        if self.target != "":
            parts.append(str(self.target) if isinstance(self.target, int) or self.point or self.verb in ("key", "open", "scroll")
                         else json.dumps(self.target, ensure_ascii=False))
        if self.text:
            parts.append(json.dumps(self.text, ensure_ascii=False))
        if self.amount:
            parts.append(f"{self.amount:g}")
        return " ".join(parts)


def _quoted(rest: str) -> tuple[str, str]:
    """The quoted text at the start and what follows it. A line that was cut inside the quotes is an error."""
    if not rest.startswith('"'):
        raise ProgramError("metin tırnak içinde olmalı")
    try:
        value, end = json.JSONDecoder(strict=False).raw_decode(rest)
        after = rest[end:].strip()
        if not after or after[0] == '"' or re.fullmatch(r"[\d.]+", after):
            return value, after
    except ValueError:
        pass
    # Models leave a quotation mark inside the text: then the last one on the line closes it.
    m = re.match(r'"(.*)"(\s*[\d.]*)$', rest, re.S)
    if m is None:
        raise ProgramError("tırnak kapanmıyor")
    return m.group(1).replace("\\n", "\n").replace('\\"', '"'), m.group(2).strip()


def _words(text: str) -> str:
    """Words on the screen. A point in quotation marks would pass as words and miss what is asked of a point."""
    if re.fullmatch(r"\s*@\s*\d+\s*,\s*\d+\s*", text):
        raise ProgramError('nokta tırnaksız ve adıyla yazılır: click @x,y "gönder simgesi"')
    return text.strip()[:200]


def _number(raw: str, default: float, low: float, high: float) -> float:
    if not raw:
        return default
    try:
        return min(high, max(low, float(raw)))
    except ValueError:
        raise ProgramError(f"sayı bekleniyordu: {raw[:20]}") from None


def _nothing_after(rest: str) -> None:
    if rest:
        raise ProgramError(f"fazladan yazı: {rest[:40]}")


def parse_line(line: str) -> Step | None:
    """One line to one step; None for an empty line or a code fence."""
    line = line.strip()
    if not line or line.startswith(("```", "#")):
        return None
    m = _VERB.match(line)
    verb, rest = (m.group(1), m.group(2)) if m else ("", "")
    if verb == "click":
        if m := re.fullmatch(r"\[?(\d{1,4})\]?", rest):
            return Step(verb, int(m.group(1)))
        if m := re.match(r"(@\d{1,4},\d{1,4})(?:\s+(?=\")|$)", rest):
            if not rest[m.end():]:
                raise ProgramError('noktanın ne olduğu yazılmalı: click @x,y "gönder simgesi"')
            text, after = _quoted(rest[m.end():])
            _nothing_after(after)
            if not text.strip():
                raise ProgramError("noktanın adı boş")
            return Step(verb, m.group(1), text.strip()[:120])
        text, after = _quoted(rest)
        _nothing_after(after)
        if not text.strip():
            raise ProgramError("tıklanacak yazı boş")
        return Step(verb, _words(text))
    if verb == "type":
        target: int | str = ""
        if m := re.match(r"\[?(\d{1,4})\]?\s+(?=\")", rest):
            target, rest = int(m.group(1)), rest[m.end():]
        elif rest.startswith("@"):
            raise ProgramError("noktaya önce click @x,y \"alanın adı\" ile tıkla, sonra type yaz")
        text, after = _quoted(rest)
        if target == "" and after.startswith('"'):  # type "Ara" "Linux": into the field with this name
            target, (text, after) = _words(text), _quoted(after)
        _nothing_after(after)
        if not text or len(text) > MAX_TEXT:
            raise ProgramError("yazılacak metin boş veya çok uzun")
        return Step(verb, target, text)
    if verb == "key":
        key = rest.strip('"').replace(" ", "")
        if sign := _SIGNS.get(key.casefold()):
            return Step("type", "", sign)
        if not _KEY.fullmatch(key):
            raise ProgramError(f"tuş tanınmadı: {rest[:30]}")
        return Step(verb, key)
    if verb == "scroll":
        m = re.fullmatch(r"(up|down|top|bottom)(?:\s+([\d.]+))?", rest)
        if m is None:
            raise ProgramError("scroll up|down [sayfa]")
        return Step(verb, m.group(1), amount=_number(m.group(2) or "", 1, .2, 10))
    if verb == "open":
        value, program = rest, ""
        if rest.startswith('"'):
            value, after = _quoted(rest)
            if after.strip().startswith('"') and value.strip()[:1] in "/~":
                program, after = _quoted(after.strip())
            _nothing_after(after)
        if not value.strip() or "\n" in value or len(value) > 2000:
            raise ProgramError("açılacak adres veya uygulama yok")
        return Step(verb, value.strip(), program.strip()[:80])
    if verb in ("wait", "need", "window"):
        text, after = _quoted(rest)
        if not text.strip():
            raise ProgramError("beklenecek yazı boş")
        return Step(verb, text.strip()[:200], amount=_number(after, 5, .2, 20) if verb == "wait" else 0)
    if verb == "show":
        target: int | str = ""
        if m := re.match(r"\[?(\d{1,4})\]?\s+(?=\")|(@\d{1,4},\d{1,4})\s+(?=\")", rest):
            target, rest = int(m.group(1)) if m.group(1) else m.group(2), rest[m.end():]
        text, after = _quoted(rest)
        if target == "":
            target, (text, after) = _words(text), _quoted(after)
        _nothing_after(after)
        if not target or not text.strip():
            raise ProgramError('show 14 "ne işe yaradığı"')
        return Step(verb, target, " ".join(text.split())[:600])
    if verb == "part":
        if not re.fullmatch(r"\d{1,2}", rest):
            raise ProgramError("part ve bölüm numarası")
        return Step(verb, int(rest))
    if verb == "parts":
        text, after = _quoted(rest)
        _nothing_after(after)
        return Step(verb, text=text[:MAX_TEXT])
    if verb in ("look", "pass"):
        _nothing_after(rest)
        return Step(verb)
    if verb in ("say", "note", "ask", "done"):
        text, after = _quoted(rest) if rest.startswith('"') else (rest, "")
        _nothing_after("" if after == "." else after)  # a full stop behind the quotes: words for the user, nothing that is done
        if not text.strip():
            raise ProgramError("metin boş")
        return Step(verb, text=text.strip()[:MAX_TEXT])
    if re.match(r"[^\W\d_a-zçğıöşü]", line) and line[-1] in ".!?…:":
        return Step("say", text=line[:MAX_TEXT])  # a sentence in between; steps always start with a small letter
    raise ProgramError(f"bilinmeyen adım: {line[:60]}")


class LineFeed:
    """Turns arriving text into steps. A line counts when it is complete, never before: "click 1" may become "click 12"."""

    def __init__(self) -> None:
        self._rest = ""
        self.count = 0
        self.ended = False
        self._last: Step | None = None
        self._new_part = False

    def _take(self, line: str) -> list[Step]:
        step = None if self.ended else parse_line(line)
        if step is None:
            return []
        repeated, self._new_part = self._new_part and step == self._last, False
        self._last = step
        if repeated:
            return []  # the next message starts by saying the last step again; inside one message a repetition is meant
        self.count += 1
        if self.count > MAX_STEPS:
            raise ProgramError(f"bir seferde en çok {MAX_STEPS} adım")
        self.ended = step.verb in ENDS
        return [step]

    @staticmethod
    def _open_quote(line: str) -> bool:
        return len(re.findall(r'(?<!\\)"', line)) % 2 == 1

    def feed(self, text: str) -> list[Step]:
        if PART_END in text:
            before, _, after = text.partition(PART_END)
            steps = self.feed(before) + self.close()
            self._new_part = self._last is not None
            return steps + self.feed(after)
        self._rest += text
        steps: list[Step] = []
        while "\n" in self._rest:
            line, _, rest = self._rest.partition("\n")
            while self._open_quote(line) and "\n" in rest:  # a real line break inside a quoted text
                more, _, rest = rest.partition("\n")
                line += "\n" + more
            if self._open_quote(line):
                break
            self._rest = rest
            steps += self._take(line)
        return steps

    def close(self) -> list[Step]:
        line, self._rest = self._rest, ""
        return self._take(line)


def parse(text: str) -> list[Step]:
    feed = LineFeed()
    return feed.feed(str(text or "")) + feed.close()

"""A known way for a request of the same shape: "open the Hardware section" helps with "open the Software section".

The names that were pressed become open places, and so does quoted text. Only a hash of what is left is kept, never the words.
An open place is filled with the words of the new request itself; they must stand exactly once on the very same page to be pressed."""
from __future__ import annotations

from collections.abc import Iterator
import hashlib
import re

from .world import fold

PLACE, QUOTE = "\0", "\1"
_QUOTED_RE = re.compile(r"(?<!\w)'[^'\n]+'(?!\w)|\"[^\"\n]+\"|“[^”\n]+”|‘[^’\n]+’")
_WORD_RE = re.compile(r"\w+")
MOST_WORDS, MOST_NAME = 26, 4  # longer requests are rarely said twice


def shape(task: str) -> str:
    return _QUOTED_RE.sub(QUOTE, fold(task))


def key(pattern: str) -> str:
    return hashlib.sha256(("alike\n" + pattern).encode()).hexdigest()[:32]


def _filled(text: str, spans: list[tuple[int, int]]) -> str | None:
    """The text with these words left open; None when too little of it stays to mean the same thing."""
    out, at = "", 0
    for a, b in sorted(spans):
        if a < at or (at and not _WORD_RE.search(text[at:a])):
            return None  # two open places side by side: where one name ends would be a guess
        out, at = out + text[at:a] + PLACE, b
    out += text[at:]
    return out if len(_WORD_RE.findall(out)) >= 2 else None


def pattern_of(task: str, names: list[str]) -> tuple[str, list[tuple[int, int]]] | None:
    """(pattern, where each name stood) for the names pressed on the way. A name must be whole words of the request, said once."""
    text = shape(task)
    if len(_WORD_RE.findall(text)) > MOST_WORDS:
        return None
    spans = []
    for name in dict.fromkeys(map(fold, names)):
        found = [m.span() for m in re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)", text)]
        if len(found) != 1 or len(_WORD_RE.findall(name)) > MOST_NAME:
            return None
        spans.append(found[0])
    pattern = _filled(text, spans) if 1 <= len(spans) <= 2 else None
    return (pattern, spans) if pattern else None


def readings(task: str) -> Iterator[tuple[str, tuple[str, ...]]]:
    """Every way to leave one or two names of this request open: (pattern, the names in the order they stand)."""
    text = shape(task)
    words = [m.span() for m in _WORD_RE.finditer(text)]
    if not 3 <= len(words) <= MOST_WORDS:
        return
    spans = [(words[i][0], words[j][1]) for i in range(len(words)) for j in range(i, min(i + MOST_NAME, len(words)))
             if QUOTE not in text[words[i][0]:words[j][1]]]
    for i, one in enumerate(spans):
        if pattern := _filled(text, [one]):
            yield pattern, (text[slice(*one)],)
        for two in spans[i + 1:]:
            if two[0] > one[1] and (pattern := _filled(text, [one, two])):
                yield pattern, (text[slice(*one)], text[slice(*two)])

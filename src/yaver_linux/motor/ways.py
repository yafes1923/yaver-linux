"""Which words led from one page to the next. Kept in this process only: never written down, gone when Yaver closes.

The model is told the ways that start on the page it is on, so a way gone before is written as one program. It stays a hint:
the runner presses only words that are on the screen, and every press passes the gate as always."""
from __future__ import annotations

from collections import OrderedDict
import re

from ..agent.boundaries import PUBLISH_TEXT_RE, _pressed_boundary
from ..agent.contracts import detect_runtime_prompt_injection
from .fields import FIELD_TR
from .world import fold

_PAGES, _PER_PAGE, _TOLD = 200, 12, 8
_COUNT_RE = re.compile(r"^\(\d+\+?\)\s*")  # "(3) Inbox": the number of unread things is not part of the name


def page_name(app: str, title: str) -> tuple[str, str]:
    return app, _COUNT_RE.sub("", fold(title))


_page = page_name


class Ways:
    def __init__(self):
        self._from: OrderedDict[tuple[str, str], OrderedDict[str, tuple[str, str]]] = OrderedDict()
        self._spots: OrderedDict[tuple[str, str], tuple[int, int, int, int]] = OrderedDict()

    def pressed(self, page: str, words: str, spot: tuple[int, int, int, int]) -> None:
        """Where these words stood on this page: (x, y) in a window of (width, height)."""
        self._spots[page, fold(words)] = spot
        self._spots.move_to_end((page, fold(words)))
        while len(self._spots) > _PAGES * 2:
            self._spots.popitem(last=False)

    def spot(self, page: str, words: str) -> tuple[int, int, int, int] | None:
        return self._spots.get((page, fold(words)))

    def learned(self, app: str, title: str, words: str, after: str) -> None:
        here, there = _page(app, title), _page(app, after)
        words = " ".join(words.split())
        if not (here[1] and there[1]) or here == there or not 2 <= len(words) <= 60 or words == FIELD_TR:
            return
        if detect_runtime_prompt_injection(f"{words}\n{after}"):
            return  # orders written on a page are not carried into a later task
        if PUBLISH_TEXT_RE.search(words) or _pressed_boundary({"purpose": words}, None, ""):
            return  # what sends, buys or deletes is never suggested
        ways = self._from.setdefault(here, OrderedDict())
        ways.pop(words, None)
        ways[words] = there
        self._from.move_to_end(here)
        while len(ways) > _PER_PAGE:
            ways.popitem(last=False)
        while len(self._from) > _PAGES:
            self._from.popitem(last=False)

    def told(self, app: str, title: str) -> str:
        """The ways from this page, the latest first, each with what was pressed on the page behind it."""
        lines = []
        for words, there in reversed(self._from.get(_page(app, title), {}).items()):
            then = [f'"{w}"' for w, goal in reversed(self._from.get(there, {}).items()) if goal != _page(app, title)]
            lines.append(f'"{words}"' + (f" -> there {', '.join(then[:4])}" if then else ""))
        return "\n".join(lines[:_TOLD])

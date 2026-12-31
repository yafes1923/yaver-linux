"""Where a password, a card number or a key stands on the screen, so that a picture leaves for a model without it.

Two witnesses, and either is enough: the program, which calls a field a password field or gives it such a name, and the words that
were read last (`sensitive_text`). Nothing that is found here is kept, logged or told: only rectangles come out."""
from __future__ import annotations

import re
import time

_SHOWING, _VISIBLE = 25, 30
_SECRET_NAME_RE = re.compile(
    r"(?i)(?<!\w)(?:parola\w*|şifre(?!le|li|siz)\w*|sifre(?!le|li|siz)\w*|pass(?:word|code|phrase)\w*|pin(?:\s*(?:kodu|code))?|cvv2?|cvc2?|güvenlik\s+kodu|security\s+code|"
    r"kart\s+(?:no|numaras[ıi])\w*|card\s+number|(?:tek\s+kullan[ıi]ml[ıi]k|do[ğg]rulama|onay)\s+kod\w*|one[- ]time\s+code|otp|"
    r"api[ _-]?(?:key|anahtar[ıi]?)|gizli\s+anahtar\w*|secret(?:\s+key)?|private\s+key|(?:access|refresh|auth)\s+token)(?!\w)")
_WRITE = frozenset({"text", "entry", "password text", "paragraph", "document text", "combo box", "spin button", "spin box"})
_NODES, _AT_ONCE, _BUDGET_S = 1500, 128, .45


def _on(state, bit: int) -> bool:
    return bool(state and state[bit // 32] >> (bit % 32) & 1)


def _top_of(tops: list[tuple], title: str, box: dict, extents) -> tuple | None:
    """The one top of the program that is this window. Qt puts the name of the program behind the title it gives to KWin ("Renkler — Sistem
    Ayarları") and not into the tree ("Renkler "), and System Settings has its side bar and a hidden page as tops of their own."""
    same = [t for t in tops if t[2] == title]
    if len(same) == 1 or len(tops) == 1:
        return (same or tops)[0]
    if same:
        return None
    named = [t for t in tops if t[2].strip() and re.fullmatch(re.escape(t[2].strip()) + r" (?:—|–|-) [^—–]+", title)]
    if len(named) != 1 or not box:
        return None
    inside = extents(*named[0][:2])  # as wide as the window, and lower by no more than a title bar
    fits = inside and 0 <= box["width"] - inside["width"] <= 24 and 0 <= box["height"] - inside["height"] <= 72
    return named[0] if fits else None


def names_a_secret(name: str) -> bool:
    return bool(_SECRET_NAME_RE.search(str(name or "")))


def fields_in(bridge, window: dict, cancel=None, budget: float = _BUDGET_S) -> tuple[list[tuple[int, int, int, int]], bool]:
    """(boxes on the desktop of the visible secret fields of one window, whether all of it was looked at)."""
    box, pid, end = window.get("bounds") or {}, window.get("pid"), time.monotonic() + budget
    if bridge is None or not pid or not box:
        return [], False
    app = next((a for a in bridge.list_applications(cancel_event=cancel) if bridge._process_of(a) == int(pid)), None)
    if app is None:
        return [], False
    tops = [(bus, path, str(bridge._get_prop(bus, path, "org.a11y.atspi.Accessible", "Name") or ""))
            for bus, path in bridge._get_children(app["bus_name"], app["path"])]
    top = _top_of(tops, str(window.get("title") or ""), box, bridge.get_extents)
    if top is None:
        return [], False
    dx, dy = bridge.title_bar({"bus_name": top[0], "path": top[1]}, (int(box["width"]), int(box["height"])))
    found, layer, seen, first = [], [top[:2]], 0, True
    while layer and seen < _NODES and time.monotonic() < end and not (cancel and cancel.is_set()):
        now, layer = layer[:_AT_ONCE], layer[_AT_ONCE:]
        seen += len(now)
        states = bridge.read_many([(*at, "state") for at in now])
        now = [at for at, state in zip(now, states) if state and (first or _on(state, _SHOWING) and _on(state, _VISIBLE))]
        first = False
        roles = [str(r or "").casefold() for r in bridge.read_many([(*at, "role") for at in now])]
        writes = [n for n, role in enumerate(roles) if role in _WRITE]
        said = bridge.read_many([(*now[n], what) for n in writes for what in ("name", "description")])
        secret = [n for i, n in enumerate(writes) if "password" in roles[n] or names_a_secret(f"{said[2 * i] or ''} {said[2 * i + 1] or ''}")]
        for place in bridge.read_many([(*now[n], "extents") for n in secret]):
            if place and place["width"] > 2 and place["height"] > 2:
                found.append((int(box["x"] + dx + place["x"]), int(box["y"] + dy + place["y"]), int(place["width"]), int(place["height"])))
        counts = bridge.read_many([(*at, "count") for at in now])
        for refs in bridge.read_many([(*at, "children") for at, count in zip(now, counts) if 0 < int(count or 0) <= 400]):
            layer += refs or []
    return found, not layer


def words_in(lines) -> list[tuple[int, int, int, int]]:
    """The boxes of the lines (x, y, width, height, text) that hold a secret. "Parola:" on the left of a value or
    above it counts for the value too."""
    from ..sensitive_text import beside_a_label, contains_secret
    out = []
    for x, y, w, h, text in lines:
        if contains_secret(text):
            out.append((x, y, w, h))
            continue
        left = [q for q in lines if q[0] + q[2] <= x + 4 and x - q[0] - q[2] <= 160 and abs(q[1] + q[3] / 2 - y - h / 2) <= max(6, h / 2)]
        above = [q for q in lines if q[1] < y - 4 and 8 < y + h / 2 - q[1] - q[3] / 2 <= 60 and abs(q[0] - x) <= 40]
        if any(beside_a_label(q[4], text) for q in ([max(left, key=lambda q: q[0])] if left else []) + above):
            out.append((x, y, w, h))
    return out

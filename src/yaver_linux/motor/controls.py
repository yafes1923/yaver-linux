"""What the front program itself says about its controls: names of icons, empty fields, switches and whether they are on.

Read from its accessibility tree in one go, only the branches that show. It adds to what is read on the screen and never replaces it:
where a control stands is checked against the words on the screen, and a tree that does not fit them is not used at all."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
import time

from .fields import FIELD_TR
from .world import fold

_NODES, _BUDGET_S, _CROWD = 700, .25, 400
_ENABLED, _CHECKED, _EDITABLE, _SELECTED, _SENSITIVE, _SHOWING, _VISIBLE = 8, 4, 7, 23, 24, 25, 30
_PRESSED = 20
_SWITCH = frozenset({"check box", "radio button", "toggle button", "switch", "check menu item", "radio menu item"})
_PRESS = _SWITCH | {"push button", "button", "push button menu", "link", "menu", "menu item", "page tab", "combo box", "list item", "tree item",
                    "table cell", "icon", "slider", "spin button"}
_WRITE = frozenset({"text", "entry", "password text", "paragraph", "document text"})


@dataclass(frozen=True)
class Control:
    x: int  # the corner, inside the window
    y: int
    width: int
    height: int
    name: str
    role: str
    on: bool | None = None  # a switch: is it on
    enabled: bool = True
    empty: bool = False  # a field with nothing in it


def _on(state, bit: int) -> bool:
    return bool(state and state[bit // 32] >> (bit % 32) & 1)


def tree_of(bridge, window: dict, cancel=None) -> tuple[tuple[int, int], list[Control]]:
    """(size of the window's inside, its visible controls). Nothing when the program does not publish them."""
    call, nothing = bridge._call_qt, ((0, 0), [])
    pid, title = window.get("pid"), str(window.get("title") or "")
    if bridge.refuse_app is not None and bridge.refuse_app(str(window.get("app_id") or window.get("wm_class") or "")):
        return nothing
    top = None
    for app in bridge.list_applications(cancel_event=cancel):
        ok, owner = call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetConnectionUnixProcessID", [app["bus_name"]])
        if not ok or not pid or int(owner or 0) != int(pid):
            continue
        bridge._check_not_auth_app(app["name"])
        tops = [(bus, path, str(bridge._get_prop(bus, path, "org.a11y.atspi.Accessible", "Name") or "")) for bus, path in
                bridge._get_children(app["bus_name"], app["path"])]
        same = [t for t in tops if t[2] == title]
        top = same[0] if len(same) == 1 else tops[0] if len(tops) == 1 else None
        break
    if top is None:
        return nothing
    inside = bridge.get_extents(top[0], top[1])
    if not inside:
        return nothing
    end, found, seen = time.monotonic() + _BUDGET_S, [], 0
    queue = [(top[0], top[1], 0)]
    while queue and seen < _NODES and time.monotonic() < end and not (cancel and cancel.is_set()):
        bus, path, depth = queue.pop(0)
        seen += 1
        ok, state = call(bus, path, "org.a11y.atspi.Accessible", "GetState")
        if not ok or (depth and not (_on(state, _SHOWING) and _on(state, _VISIBLE))):
            continue
        role = bridge._get_role(bus, path).casefold()
        if "password" in role:
            continue
        if role in _PRESS or (role in _WRITE and _on(state, _EDITABLE)):
            box = bridge.get_extents(bus, path)
            if box and box["width"] >= 6 and box["height"] >= 6:
                name = str(bridge._get_prop(bus, path, "org.a11y.atspi.Accessible", "Name") or "") or \
                    str(bridge._get_prop(bus, path, "org.a11y.atspi.Accessible", "Description") or "")
                writes = role in _WRITE or (role in ("combo box", "spin button") and _on(state, _EDITABLE))
                found.append(Control(box["x"] - inside["x"], box["y"] - inside["y"], box["width"], box["height"],
                                     " ".join(name.replace("&", "").split())[:120], "field" if writes else role,
                                     (_on(state, _CHECKED) or _on(state, _PRESSED)) if role in _SWITCH else _on(state, _SELECTED) or None,
                                     _on(state, _ENABLED) or _on(state, _SENSITIVE),
                                     writes and not bridge._get_text(bus, path, 40).strip("\ufffc \n")))
        if int(bridge._get_prop(bus, path, "org.a11y.atspi.Accessible", "ChildCount") or 0) <= _CROWD:  # a sheet has a thousand million cells
            queue += [(b, p, depth + 1) for b, p in bridge._get_children(bus, path)]
    return (inside["width"], inside["height"]), found


def _inside(line, box, slack: int = 3) -> bool:
    return box[0] - slack <= line[0] <= box[0] + box[2] + slack and box[1] - slack <= line[1] <= box[1] + box[3] + slack


def inside_of(frame, size) -> tuple[int, int]:
    """Where the inside of a window begins: below its title bar."""
    side = max(0, (frame[2] - size[0]) // 2)
    return frame[0] + side, frame[1] + max(0, frame[3] - size[1] - side)


def _corner(frame, size, controls: list[Control], lines) -> tuple[int, int] | None:
    """The same, as the words of the controls themselves show it."""
    guess = inside_of(frame, size)
    count = Counter(fold(line[2]) for line in lines)
    places = {fold(line[2]): line for line in lines}
    named = [(c, places[fold(c.name)]) for c in controls if len(c.name) > 2 and count.get(fold(c.name)) == 1]
    if len(named) < 2:
        return guess if not named or _inside(named[0][1], (guess[0] + named[0][0].x, guess[1] + named[0][0].y, named[0][0].width, named[0][0].height)) else None
    for corner in (guess, (frame[0], frame[1])):
        fits = sum(_inside(line, (corner[0] + c.x, corner[1] + c.y, c.width, c.height)) for c, line in named)
        if fits * 4 >= len(named) * 3:
            return corner
    return None


def named(frame, size, controls: list[Control], words: str) -> tuple | None:
    """The one control with exactly this name, as a line of the screen; it still has to be seen there."""
    left, top = inside_of(frame, size)
    same = [c for c in controls if fold(c.name) == fold(words) and c.role != "field" and c.enabled]
    if len(same) != 1:
        return None
    c = same[0]
    return left + c.x + c.width // 2, top + c.y + c.height // 2, c.name, c.width, _note(c), c.name


_FRAME_RE = re.compile(r"(?:[^\w]|[vVxXoO0_]){1,6}")
FRAME_TR = "pencere düğmeleri"


def frame_named(lines: list[tuple], frame: tuple[int, int, int, int]) -> list[tuple]:
    """The signs in the corner of the window minimise, maximise and close it: a "×" there is no key of the program."""
    def framed(line) -> bool:
        return frame[1] - 2 <= line[1] <= frame[1] + 40 and min(line[0] - frame[0], frame[0] + frame[2] - line[0]) <= 150 and bool(
            _FRAME_RE.fullmatch(line[2].replace(" ", "")))
    return [(*line[:2], FRAME_TR, line[3] if len(line) > 3 else 0, "küçült, büyüt, kapat; programın içi değil") if framed(line) else line for line in lines]


def _note(c: Control) -> str:
    marks = []
    if c.role in _SWITCH:
        marks.append("açık" if c.on else "kapalı")
    elif c.on:
        marks.append("seçili")
    if not c.enabled:
        marks.append("etkin değil")
    return ", ".join(marks)


def merged(lines: list[tuple], frame: tuple[int, int, int, int], size: tuple[int, int], controls: list[Control]) -> list[tuple]:
    """The words read on the screen with what the program says about them: (x, y, words, width, note, own name)."""
    corner = _corner(frame, size, controls, lines) if controls else None
    if corner is None:
        return lines
    boxes = [(c, (corner[0] + c.x, corner[1] + c.y, c.width, c.height)) for c in controls]
    boxes = [(c, b) for c, b in boxes if b[0] >= frame[0] - 2 and b[1] >= frame[1] - 2 and b[0] + b[2] <= frame[0] + frame[2] + 2
             and b[1] + b[3] <= frame[1] + frame[3] + 2]
    out, taken, dropped = [], set(), set()
    for i, line in enumerate(lines):
        half = (line[3] if len(line) > 3 else 0) / 2
        # One line of the reader may be several buttons in a row; the program knows where each of them stands.
        row = [(n, c, b) for n, (c, b) in enumerate(boxes) if c.role != "field" and len(c.name) > 1 and b[1] <= line[1] <= b[1] + b[3]
               and line[0] - half - 6 <= b[0] + b[2] / 2 <= line[0] + half + 6 and fold(c.name) in fold(line[2])]
        if len(row) > 1 and len({fold(c.name) for _n, c, _b in row}) == len(row) and sum(len(c.name) for _n, c, _b in row) >= .7 * len(line[2].replace(" ", "")):
            dropped.add(i)
    for i, line in enumerate(lines):
        if i in dropped:
            continue
        at = [(b[2] * b[3], n) for n, (c, b) in enumerate(boxes) if _inside(line, b, 0)]
        if not at:
            out.append(line)
            continue
        n = min(at)[1]
        c, b = boxes[n]
        if line[2] == FIELD_TR and c.role != "field":
            if not c.name or b[2] * b[3] > 400 * 160:
                out.append(line)
            continue  # the empty face of a button is no field: the button itself follows below
        taken.add(n)
        fits = lambda words: fold(c.name) in fold(words) or fold(words) in fold(c.name)  # noqa: E731
        if line[2] != FIELD_TR and c.role != "field" and not fits(line[2]) and any(_inside(o, b, 0) and fits(o[2]) for o in lines if o is not line):
            out.append(line)  # a heading above the row that has this name
            continue
        if line[2] == FIELD_TR:
            out.append((*line[:4], c.name, c.name))
        elif c.role == "field":
            out.append((*line[:4], f"yazı alanı{': ' + c.name if c.name and fold(c.name) not in fold(line[2]) else ''}", ""))
        else:
            out.append((*line[:4], _note(c), c.name))
    for n, (c, b) in enumerate(boxes):
        middle = b[0] + b[2] // 2, b[1] + b[3] // 2
        if n in taken or not (c.name or c.empty) or b[2] * b[3] > 400 * 160 and not c.empty:
            continue
        if c.role != "field" and any(_inside((*middle,), o, 0) and o[2] * o[3] < b[2] * b[3] for m, (_c, o) in enumerate(boxes) if m != n):
            continue  # something smaller lies on it
        if c.role == "field":
            if c.empty:
                out.append((*middle, FIELD_TR, b[2], c.name, c.name))
        else:
            words = fold(c.name) in {fold(line[2]) for i, line in enumerate(lines) if i in dropped} or any(i in dropped and _inside(lines[i], (b[0] - 400, b[1], b[2] + 800, b[3])) for i in dropped)
            out.append((*middle, c.name, min(b[2], 12 * len(c.name)), ", ".join(filter(None, ["" if words else "simge", _note(c)])), c.name))
    return out

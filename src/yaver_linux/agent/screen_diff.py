"""What is different between two frames of the shared screen. Pure pixel arithmetic: nothing is stored or sent.

A frame that shows the same thing decodes to the same pixels (the stream has a constant quantizer), so a small threshold
separates "nothing happened here" from any new letter."""
from __future__ import annotations

from typing import Any

import numpy as np

CELL = 16
_PAD = 12


def gray(image: Any) -> np.ndarray:
    """QImage -> height x width array of its own memory."""
    from PySide6.QtGui import QImage

    img = image.convertToFormat(QImage.Format.Format_Grayscale8)
    data = np.frombuffer(img.constBits(), dtype=np.uint8, count=img.sizeInBytes()).reshape(img.height(), img.bytesPerLine())
    return data[:, :img.width()].copy()


def box_of(item: dict) -> tuple[int, int, int, int] | None:
    """(left, top, right, bottom) of a recognised line."""
    points = item.get("box") or []
    if len(points) < 4:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return int(min(xs)), int(min(ys)), int(max(xs)) + 1, int(max(ys)) + 1


def looks_pressable(image: np.ndarray, box: tuple[int, int, int, int]) -> bool:
    """Whether the words in `box` stand in the middle of a small surface of their own, as on a button. Fields and lists begin at the left,
    links and running text have no surface. It says nothing about buttons drawn as bare words."""
    left, top, right, bottom = box
    high, wide = image.shape
    size, middle = bottom - top, ((left + right) // 2, (top + bottom) // 2)
    if size < 6 or right - left < 4 or left < 3 or right > wide - 3 or top < 2 or bottom > high - 2:
        return False
    data = image.astype(np.int16)
    ring = np.concatenate([data[top:bottom, max(0, left - 4):left - 1].ravel(), data[top:bottom, right + 1:right + 4].ravel()])
    fill = int(np.median(ring))
    if np.mean(np.abs(ring - fill) <= 6) < .7:
        return False

    def reach(line: np.ndarray, most: int) -> int:
        """Steps until the surface ends, -1 when it does not end in reach."""
        off = np.flatnonzero(np.abs(line[:most] - fill) > 6)
        return int(off[0]) if len(off) else -1
    along = [left + (right - left) * k // 4 for k in (1, 3)]  # above and below the words, away from round ends
    column = [reach(data[top - 1::-1, x], 2 * size) for x in along] + [reach(data[bottom:, x], 2 * size) for x in along]
    if min(column) < 0 or max(column[:2]) - min(column[:2]) > 3 or max(column[2:]) - min(column[2:]) > 3:
        return False
    row = [reach(data[middle[1], left - 2::-1], wide), reach(data[middle[1], right + 1:], wide)]
    if min(row) < 0:
        return False
    if abs(row[0] - row[1]) > max(6, .2 * sum(row)):
        # A picture beside the words ends the row early. The strip under the upper edge has none: it gives the surface, and words and
        # picture together have to stand in its middle.
        under = max(0, top - 1 - min(column[:2]) + 2)
        x0 = along[0] - reach(data[under, along[0]::-1], wide)
        x1 = along[1] + reach(data[under, along[1]:], wide)
        if x0 > along[0] or x1 < along[1] or x0 > left or x1 < right:
            return False
        held = np.flatnonzero((np.abs(data[top:bottom, x0 + 3:x1 - 2] - fill) > 6).any(axis=0))
        if not len(held) or abs(int(held[0]) - (x1 - x0 - 6 - int(held[-1]))) > max(6, .2 * (x1 - x0 - int(held[-1]) + int(held[0]))):
            return False
        first, last = x0 + 3 + int(held[0]), x0 + 3 + int(held[-1])  # the ends of picture and words; from there to the real sides
        sides = reach(data[middle[1], first - 2::-1], wide), reach(data[middle[1], last + 2:], wide)
        if min(sides) < 0:
            return False
        row = [left - first + sides[0], last - right + 1 + sides[1]]
    # The edge has to run along the whole side: the line of words above a paragraph is broken by gaps.
    x0, x1, y0, y1 = left - 2 - row[0], right + 1 + row[1], top - 1 - column[0], bottom + column[2]
    inner = np.s_[x0 + (x1 - x0) // 6:x1 - (x1 - x0) // 6]
    return all(np.mean(np.abs(data[y, inner] - fill) > 6) > .9 for y in (y0, y1) if 0 <= y < high) and all(
        np.mean(np.abs(data[middle[1] - 2:middle[1] + 3, x] - fill) > 6) > .9 for x in (x0, x1) if 0 <= x < wide)


def _meets(a, b, gap: int = 0) -> bool:
    return a[0] < b[2] + gap and b[0] < a[2] + gap and a[1] < b[3] + gap and b[1] < a[3] + gap


def _join(a, b):
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def scrolled_by(old: np.ndarray, new: np.ndarray) -> int:
    """Rows the content went down (negative: up) between two frames of one window, 0 when it did not simply scroll."""
    high, wide = new.shape
    if old.shape != new.shape or high < 200 or wide < 160:
        return 0
    middle = np.s_[:, wide // 4:wide // 4 + wide // 32 * 16]
    a, b = (f[middle].reshape(high, 16, -1).mean(axis=2) for f in (old, new))
    size, votes = 32, []
    for top in range(size, high - 2 * size, max(size, high // 14)):
        patch = b[top:top + size]
        if patch.std(axis=0).max() < 6:
            continue  # blank: it would match anywhere
        windows = np.lib.stride_tricks.sliding_window_view(a, size, axis=0)  # rows x 16 x size
        error = np.abs(windows - patch.T[None]).mean(axis=(1, 2))
        best = int(error.argmin())
        if error[best] < 1.5:
            votes.append(top - best)
    moved = [v for v in votes if v]
    if not moved:
        return 0
    common = max(set(moved), key=moved.count)
    return common if moved.count(common) >= max(2, len(votes) // 3) else 0


def reusable(old: np.ndarray, new: np.ndarray, items: list[dict]) -> tuple[list[dict], list[tuple[int, int, int, int]]] | None:
    """(lines known to be on the new frame, parts to read) from the lines of the old one; None = read all of it."""
    boxes = [(item, box) for item in items if (box := box_of(item))]
    parts = changed_regions(old, new, [box for _i, box in boxes])
    if parts is not None:
        return [item for item, box in boxes if not any(_meets(box, part) for part in parts)], parts
    dy = scrolled_by(old, new)
    if not dy:
        return None
    high, wide = new.shape
    still = np.abs(old.astype(np.int16) - new) <= 12
    moved = np.zeros_like(still)
    # Another place in the 8-pixel blocks of the stream gives slightly other pixels, so this one is judged less strictly.
    a, b = (np.s_[:high - dy], np.s_[dy:]) if dy > 0 else (np.s_[-dy:], np.s_[:high + dy])
    moved[b] = np.abs(old[a].astype(np.int16) - new[b]) <= 28
    known = []
    for item, (left, top, right, bottom) in boxes:
        for shift, good in ((0, still), (dy, moved)):
            if 0 <= top + shift and bottom + shift <= high and good[top + shift:bottom + shift, left:right].all():
                known.append(item if not shift else {**item, "box": [[x, y + shift] for x, y in item["box"]]})
                break
    parts = changed_regions(old, new, [box_of(item) for item in known], differs=~(still | moved), max_share=0.6)
    if parts is None:
        return None
    return [item for item in known if not any(_meets(box_of(item), part) for part in parts)], parts


def still_there(old: np.ndarray, new: np.ndarray, items: list[dict], found: list[dict]) -> list[dict]:
    """Lines of the old frame that a second reading of their part missed. The reader overlooks a word in a small picture now and
    then; where no pixel changed, the words did not either."""
    taken = [box for item in found if (box := box_of(item))]
    kept = []
    for item in items:
        left, top, right, bottom = box_of(item) or (0, 0, 0, 0)
        # Without its rim: the box of a line reaches a little into the frame of a field next to it.
        inner = np.s_[top + 3:bottom - 3, left + 3:right - 3]
        if right - left < 10 or bottom - top < 10 or old.shape != new.shape or old[inner].size == 0:
            continue
        if any(_meets((left, top, right, bottom), box, -4) for box in taken):
            continue
        if (np.abs(old[inner].astype(np.int16) - new[inner]) <= 12).all():
            kept.append(item)
    return kept


def changed_regions(old: np.ndarray, new: np.ndarray, lines: list[tuple[int, int, int, int]], *, max_share: float = 0.45,
                    max_regions: int = 6, differs: np.ndarray | None = None) -> list[tuple[int, int, int, int]] | None:
    """Parts to read again, each holding every known line it touches. [] = same picture; None = read all of it."""
    if old.shape != new.shape or not old.size:
        return None
    high, wide = new.shape
    if differs is None:
        differs = np.abs(old.astype(np.int16) - new) > 12
    if not differs.any():
        return []
    rows, cols = (high + CELL - 1) // CELL, (wide + CELL - 1) // CELL
    padded = np.zeros((rows * CELL, cols * CELL), dtype=bool)
    padded[:high, :wide] = differs
    cells = {(int(r), int(c)) for r, c in np.argwhere(padded.reshape(rows, CELL, cols, CELL).any(axis=(1, 3)))}
    if len(cells) > max_share * rows * cols:
        return None
    regions = []
    while cells:
        todo = [cells.pop()]
        top, left = bottom, right = todo[0]
        while todo:
            r, c = todo.pop()
            top, bottom, left, right = min(top, r), max(bottom, r), min(left, c), max(right, c)
            near = [(r + dr, c + dc) for dr in (-2, -1, 0, 1, 2) for dc in (-3, -2, -1, 0, 1, 2, 3) if (r + dr, c + dc) in cells]
            cells.difference_update(near)
            todo += near
        regions.append((max(0, left * CELL - _PAD), max(0, top * CELL - _PAD),
                        min(wide, (right + 1) * CELL + _PAD), min(high, (bottom + 1) * CELL + _PAD)))
    grown = True
    while grown:
        grown, merged = False, []
        for region in regions:
            for line in lines:
                if _meets(region, line) and _join(region, line) != region:
                    region, grown = _join(region, line), True
            for i, other in enumerate(merged):
                if _meets(region, other):
                    merged[i], grown = _join(region, other), True
                    break
            else:
                merged.append(region)
        regions = merged
    regions = [(max(0, a - 2), max(0, b - 2), min(wide, c + 2), min(high, d + 2)) for a, b, c, d in regions]
    if len(regions) > max_regions or sum((c - a) * (d - b) for a, b, c, d in regions) > max_share * wide * high:
        return None
    return regions


def same_place(old: np.ndarray, new: np.ndarray, left: int, top: int, right: int, bottom: int) -> bool:
    """Does this rectangle still show the same thing? A blinking caret or another shade of the button is still the same."""
    if old.shape != new.shape:
        return False
    high, wide = old.shape
    cut = np.s_[max(0, top):min(high, bottom), max(0, left):min(wide, right)]
    a, b = old[cut].astype(np.int16), new[cut].astype(np.int16)
    if not a.size:
        return False
    a, b = a - int(np.median(a)), b - int(np.median(b))
    differs, ink = int((np.abs(a - b) > 32).sum()), int((np.abs(a) > 24).sum())
    if ink < a.size * 0.01:  # an empty field or a plain area
        return differs < a.size * 0.1
    return differs <= ink * 0.35

"""Empty boxes to write into. They hold no words, so reading alone does not find them."""
from __future__ import annotations

FIELD_TR = "▭ boş alan"
_EDGE = 7  # grey steps between a border and what is beside it
_MIN_W, _MIN_H, _MAX_H = 90, 18, 620
_NEAR = 5


def _edges(picture):
    """Long straight horizontal borders as (y, x0, x1), from the top."""
    import numpy as np
    step = np.abs(np.diff(picture.astype(np.int16), axis=0)) >= _EDGE
    found = []
    for y in np.flatnonzero(step.sum(axis=1) >= _MIN_W):
        row = np.flatnonzero(np.diff(np.concatenate(([0], step[y].view(np.int8), [0]))))
        found += [(int(y), int(a), int(b)) for a, b in zip(row[::2], row[1::2]) if b - a >= _MIN_W]
    return found


def label_of(box: tuple[int, int, int, int], lines: list[tuple[int, int, int, int, str]]) -> str:
    """The words of a form that belong to this empty box: right above its left edge, else before it on the same row."""
    x, y, w, h = box
    above = [(y - (ly + lh), text) for lx, ly, lw, lh, text in lines if abs(lx - x) <= 24 and -4 <= y - (ly + lh) <= 34 and len(text) <= 60]
    before = [(x - (lx + lw), text) for lx, ly, lw, lh, text in lines if -4 <= x - (lx + lw) <= 180 and y - 4 <= ly + lh / 2 <= y + min(h, 60) + 4 and len(text) <= 60]
    return min(above or before, default=(0, ""))[1].strip(" :*")


def _framed(picture):
    """(x, y, width, height) of every area with a border on all four sides, whatever is in it."""
    import numpy as np
    edges = _edges(picture)
    for i, (top, x0, x1) in enumerate(edges):
        for bottom, a, b in edges[i + 1:]:
            height = bottom - top
            if height > _MAX_H:
                break
            if height < _MIN_H or abs(a - x0) > _NEAR or abs(b - x1) > _NEAR:
                continue
            sides = picture[top + 4:bottom - 3]
            left = np.abs(np.diff(sides[:, max(0, x0 - 3):x0 + 5].astype(np.int16), axis=1)).max(axis=1)
            right = np.abs(np.diff(sides[:, max(0, x1 - 5):x1 + 3].astype(np.int16), axis=1)).max(axis=1)
            if min((left >= _EDGE).mean(), (right >= _EDGE).mean()) > .8:
                yield x0, top, x1 - x0, height
            break  # the next border below with these ends closes this box, whatever is in it


def _ink(area):
    """Which points of an area are drawn on its ground."""
    import numpy as np
    return np.abs(area.astype(np.int16) - int(np.median(area))) > 10 if area.size else np.zeros((1, 1), bool)


def empty_boxes(picture, words: list[tuple[int, int, int, int]], limit: int = 12) -> list[tuple[int, int, int, int]]:
    """(x, y, width, height) of framed, even areas with no words in them. picture: grey, rows x columns."""
    # One even colour: a caret or an icon in a corner is allowed, a paragraph or a photo is not.
    boxes = [(x, y, w, h) for x, y, w, h in _framed(picture)
             if (inside := picture[y + 4:y + h - 3, x + 5:x + w - 5]).size and float(_ink(inside).mean()) < .004]
    out: list[tuple[int, int, int, int]] = []
    for x, y, w, h in boxes:
        # In it, not only at its border: the tail of the "Ş" above a field reaches a pixel or two into it.
        if any(x < wx + ww and wx < x + w and min(y + h, wy + wh) - max(y, wy) > min(wh, h) / 3 for wx, wy, ww, wh in words):
            continue
        if all(abs(x - o[0]) > _NEAR or abs(y - o[1]) > _NEAR for o in out):
            out.append((x, y, w, h))
    return out[:limit]


def field_at(picture, x: int, y: int) -> tuple[int, int, int, int] | None:
    """The smallest framed area around this point."""
    return min((b for b in _framed(picture) if b[0] <= x <= b[0] + b[2] and b[1] <= y <= b[1] + b[3]), key=lambda b: b[2] * b[3], default=None)


def _tick_box(picture, x: int, y: int) -> bool:
    """A small empty square or ring with this point in it."""
    import numpy as np
    x0, y0 = max(0, x - 14), max(0, y - 14)
    ink = _ink(picture[y0:y + 15, x0:x + 15])
    rows, columns = np.flatnonzero(ink.any(axis=1)), np.flatnonzero(ink.any(axis=0))
    if not len(rows) or not len(columns):
        return False
    high, wide = rows[-1] - rows[0] + 1, columns[-1] - columns[0] + 1
    middle = ink[rows[0] + high // 4:rows[-1] + 1 - high // 4, columns[0] + wide // 4:columns[-1] + 1 - wide // 4]
    return 10 <= high <= 26 and abs(high - wide) <= 3 and not middle.any()


def belongs_to_form(picture, box: tuple[int, int, int, int]) -> bool:
    """Whether words (left, top, right, bottom) without a surface of their own are part of filling in a form: they stand in a field or an open
    list, name the field below or beside them, or the box to tick before them. Such a press moves the caret or chooses, it sends nothing."""
    left, top, right, bottom = box
    middle = (top + bottom) // 2
    for x, y, w, h in _framed(picture):
        inside = x <= left and right <= x + w and y - 3 <= top and bottom <= y + h + 3
        if inside and left - x <= 40 and (h <= 60 or w <= 480 or not _ink(picture[bottom + 6:y + h - 3, x + 5:x + w - 5]).mean() > .004):
            return True
        if not inside and (abs(x - left) <= 24 and -4 <= y - bottom <= 34 or -4 <= x - right <= 180 and y - 4 <= middle <= y + min(h, 60) + 4):
            return True
    return any(_tick_box(picture, x, middle) for x in range(max(0, left - 34), max(0, left - 11), 4))


def sign_at(picture, x: int, y: int) -> bool:
    """Something without words is drawn here: more than a caret, and no field, arrow of a list or box to tick."""
    import numpy as np
    ink = _ink(picture[max(0, y - 12):y + 13, max(0, x - 12):x + 13])
    if np.count_nonzero(ink.any(axis=0)) < 6 or np.count_nonzero(ink.any(axis=1)) < 6 or _tick_box(picture, x, y):
        return False
    around = field_at(picture, x, y)
    if around is None or around[3] > 60 and around[2] > 480:
        return True
    # Inside a field the arrow of a list is flat; a paper plane or a tick stands as high as it is wide, and message boxes hold them.
    fx, fy, fw, fh = around
    ink = _ink(picture[max(fy + 4, y - 16):min(fy + fh - 4, y + 17), max(fx + 4, x - 16):min(fx + fw - 4, x + 17)])
    return np.count_nonzero(ink.any(axis=0)) >= 12 and np.count_nonzero(ink.any(axis=1)) >= 12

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


def empty_boxes(picture, words: list[tuple[int, int, int, int]], limit: int = 12) -> list[tuple[int, int, int, int]]:
    """(x, y, width, height) of framed, even areas with no words in them. picture: grey, rows x columns."""
    import numpy as np
    edges, boxes = _edges(picture), []
    for i, (top, x0, x1) in enumerate(edges):
        for bottom, a, b in edges[i + 1:]:
            height = bottom - top
            if height > _MAX_H:
                break
            if height < _MIN_H or abs(a - x0) > _NEAR or abs(b - x1) > _NEAR:
                continue
            inside = picture[top + 4:bottom - 3, x0 + 5:x1 - 5]
            # One even colour: a caret or an icon in a corner is allowed, a paragraph or a photo is not.
            if inside.size and float((np.abs(inside.astype(np.int16) - int(np.median(inside))) > 10).mean()) < .004:
                sides = picture[top + 4:bottom - 3]
                left = np.abs(np.diff(sides[:, max(0, x0 - 3):x0 + 5].astype(np.int16), axis=1)).max(axis=1)
                right = np.abs(np.diff(sides[:, max(0, x1 - 5):x1 + 3].astype(np.int16), axis=1)).max(axis=1)
                if min((left >= _EDGE).mean(), (right >= _EDGE).mean()) > .8:
                    boxes.append((x0, top, x1 - x0, height))
            break  # the next border below with these ends closes this box, whatever is in it
    out: list[tuple[int, int, int, int]] = []
    for x, y, w, h in boxes:
        # In it, not only at its border: the tail of the "Ş" above a field reaches a pixel or two into it.
        if any(x < wx + ww and wx < x + w and min(y + h, wy + wh) - max(y, wy) > min(wh, h) / 3 for wx, wy, ww, wh in words):
            continue
        if all(abs(x - o[0]) > _NEAR or abs(y - o[1]) > _NEAR for o in out):
            out.append((x, y, w, h))
    return out[:limit]

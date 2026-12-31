"""Is this picture visible in that screenshot? Used to prove that a pasted image really appeared in the editor.

A coarse search over the sizes a page may show the picture in names a few places; each is then compared in detail. An editor
often shows only the upper or lower part of a tall picture, so the halves are searched too."""
from __future__ import annotations

import numpy as np

from .. import _native

_COARSE, _FINE = 360, 640  # widths the screenshot is searched and compared at
_SMALLEST = 40  # narrower copies (at the coarse width) carry too little detail to tell one picture from another
_SURE = 0.84


def _grey(image, width: int) -> np.ndarray:
    from PIL import Image
    if image.mode in ("RGBA", "LA", "P"):
        image = image.convert("RGBA")
        image = Image.alpha_composite(Image.new("RGBA", image.size, (255, 255, 255, 255)), image)
    size = (width, max(8, round(width * image.height / image.width)))
    return np.asarray(image.convert("L").resize(size, Image.Resampling.BOX), dtype=np.float32)


def _shrink(grey: np.ndarray, w: int, h: int) -> np.ndarray:
    from PIL import Image
    return np.asarray(Image.fromarray(grey).resize((w, h), Image.Resampling.BOX), dtype=np.float32)


def _edges(grey: np.ndarray) -> np.ndarray:
    """Outlines instead of brightness: a dark window on a dark page still has its own shape."""
    out = np.zeros_like(grey)
    out[:, 1:] += np.abs(np.diff(grey, axis=1))
    out[1:, :] += np.abs(np.diff(grey, axis=0))
    return np.minimum(out, 48.0)


def _smooth_fft_len(n: int) -> int:
    """Smallest 2/3/5-smooth integer >= n so numpy rfft2/irfft2 avoids slow prime transforms."""
    cur = max(16, int(n))
    while True:
        x = cur
        for p in (2, 3, 5):
            while x % p == 0:
                x //= p
        if x == 1:
            return cur
        cur += 1


class _Area:
    def __init__(self, grey: np.ndarray):
        self.h, self.w = grey.shape
        self._grey_ref = grey
        self._native_handle = _native.screen_area_new(grey)
        self.shape = None
        self.spectrum = None
        self.sums = None
        self.squares = None
        if self._native_handle is None:
            self._init_python(grey)

    def _init_python(self, grey: np.ndarray) -> None:
        pixels32 = (grey - grey.mean()).astype(np.float32)
        pixels64 = pixels32.astype(np.float64)
        self.shape = (_smooth_fft_len(2 * self.h), _smooth_fft_len(2 * self.w))
        self.spectrum = np.fft.rfft2(pixels32, self.shape)
        self.sums = np.pad(pixels64, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
        self.squares = np.pad(pixels64 ** 2, ((1, 0), (1, 0))).cumsum(0).cumsum(1)

    def close(self) -> None:
        handle = getattr(self, "_native_handle", None)
        if handle is not None:
            self._native_handle = None
            _native.screen_area_free(handle)

    def __del__(self) -> None:
        self.close()

    def best(self, part: np.ndarray) -> tuple[float, int, int]:
        """Highest correlation of `part` in this area, and where."""
        th, tw = part.shape
        if th > self.h or tw > self.w:
            return 0.0, 0, 0
        if self._native_handle is not None:
            native_res = _native.screen_area_best(self._native_handle, part)
            if native_res is not None:
                return native_res
            self.close()
        if self.spectrum is None:
            self._init_python(self._grey_ref)
        if part.std() < 2:
            return 0.0, 0, 0  # too large, or a plain area that would match anything
        part32 = (part - part.mean()).astype(np.float32, copy=False)
        found = np.fft.irfft2(self.spectrum * np.conj(np.fft.rfft2(part32, self.shape)), self.shape)
        found = found[: self.h - th + 1, : self.w - tw + 1]

        def box(t):
            return t[th:, tw:] - t[:-th, tw:] - t[th:, :-tw] + t[:-th, :-tw]
        spread = np.sqrt(np.maximum(box(self.squares) - box(self.sums) ** 2 / (th * tw), th * tw * 1.0) * float((part32.astype(np.float64) ** 2).sum()))
        score = found / spread
        y, x = np.unravel_index(int(score.argmax()), score.shape)
        return float(score[y, x]), int(x), int(y)


def _find_best_patch(area_grey: np.ndarray, part: np.ndarray) -> tuple[float, int, int]:
    native_res = _native.screen_find_patch(area_grey, part)
    if native_res is not None:
        return native_res
    return _Area(area_grey).best(part)


def visible_in(picture, screenshot) -> bool:
    """`picture` and `screenshot` are PIL images; the picture may be shown smaller than it is, never distorted."""
    coarse, fine = _grey(screenshot, _COARSE), _grey(screenshot, _FINE)
    area, source = _Area(_edges(coarse)), _grey(picture, _FINE)
    try:
        ratio, times = picture.height / picture.width, _FINE / _COARSE
        widest = min(screenshot.width, picture.width) * _COARSE / screenshot.width
        places, width = [], float(_SMALLEST)
        pending: list[tuple[np.ndarray, float, float, float]] = []
        while width <= widest * 1.04:
            w, h = round(width), round(width * ratio)
            if h >= 12:
                small = _edges(_shrink(source, w, h))
                for top, bottom in ((0, h), (0, h // 2), (h - h // 2, h)) if h >= 48 else ((0, h),):
                    pending.append((small[top:bottom], width, top / h, bottom / h))
            width *= 1.11
        batch_res = _native.screen_area_best_batch(area._native_handle, [p[0] for p in pending]) if area._native_handle is not None else None
        if batch_res is not None:
            for (score, x, y), (_part, width, top_r, bot_r) in zip(batch_res, pending):
                places.append((score, width, x, y, top_r, bot_r))
        else:
            for part_arr, width, top_r, bot_r in pending:
                score, x, y = area.best(part_arr)
                places.append((score, width, x, y, top_r, bot_r))
        tried: list[tuple[float, float, float]] = []
        for score, width, x, y, top, bottom in sorted(places, reverse=True):
            spot = (width, x, y)
            if score < 0.3 or len(tried) >= 5:
                break
            if any(abs(width / t[0] - 1) < 0.05 and abs(x - t[1]) + abs(y - t[2]) < 8 for t in tried):
                continue
            tried.append(spot)
            for change in (1.0, 0.99, 1.01, 0.98, 1.02, 0.97, 1.03, 0.96, 1.04):
                w = round(width * times * change)
                exact = _shrink(source, w, round(w * ratio))
                part = exact[round(top * len(exact)): round(bottom * len(exact))]
                left, up = max(0, round(x * times) - 16), max(0, round(y * times) - 16)
                around = fine[up: up + part.shape[0] + 32, left: left + w + 32]
                if around.shape[0] >= part.shape[0] and around.shape[1] >= w and _find_best_patch(around, part)[0] >= _SURE:
                    return True
        return False
    finally:
        area.close()

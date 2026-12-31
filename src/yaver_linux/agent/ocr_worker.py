"""Isolated, idle-retiring RapidOCR subprocess worker.

Architectural justification (measured in live telemetry):
- Running RapidOCR in-process loads ONNXRuntime + OpenCV + PP-OCRv6 models into the main Qt GUI
  process native heap (+143 MiB permanent RSS that glibc malloc_trim cannot return to the OS).
- Moving RapidOCR into a short-lived isolated subprocess keeps main GUI RSS overhead at 0.0 MiB,
  reuses the warm ONNX session across burst calls (~5x faster), isolates native crashes, and
  returns 100% of native memory to the OS upon idle retirement or close.
"""
from __future__ import annotations

import base64
from collections import OrderedDict
import hashlib
import json
import logging
import os
import sys
import time


def _threads() -> int:
    """Use 2 threads on 2-core hosts (almost 2x faster than 1, same accuracy) and up to 4 on larger CPUs; cap during gameplay."""
    import os
    allowed = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 2)
    cap = 4
    gaming = False
    try:
        from ..workload_state import is_gaming_active
        if is_gaming_active():
            cap = 2
            gaming = True
    except Exception:
        pass
    if allowed <= 2:
        return 1 if gaming else max(1, allowed)
    return max(1, min(cap, allowed // 2))


def _configure_bounded_cpu_env() -> None:
    """Keep ONNXRuntime/OpenMP from spinning all host CPU cores on desktop screenshots."""
    os.environ.setdefault("OMP_NUM_THREADS", "2")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
    os.environ.setdefault("MKL_NUM_THREADS", "2")
    os.environ.setdefault("OMP_WAIT_POLICY", "PASSIVE")


def _image_dims(png_or_size: bytes | tuple[int, int]) -> tuple[int, int]:
    if isinstance(png_or_size, tuple):
        return int(png_or_size[0]), int(png_or_size[1])
    if len(png_or_size) < 24 or not png_or_size.startswith(b"\x89PNG\r\n\x1a\n"):
        return 736, 736
    w, h = (int.from_bytes(png_or_size[i:i + 4], "big") for i in (16, 20))
    return w, h


def _detection_side(png_bytes: bytes | tuple[int, int]) -> int:
    """Shortest side the text detector works on. Its default, 736, blew a 260x48 button crop up to 3986x736: 430 ms
    instead of 12, and white words on a red button were missed. Twice the real size reads interface text better."""
    width, height = _image_dims(png_bytes)
    return max(64, min(736, 2 * min(width, height)))


def _aim_detector(detector, png_bytes: bytes | tuple[int, int]) -> None:
    """Large screens are searched at 0.55x max side (clamped to 736..1440 px) while text recognition still reads full-resolution crops.
    Keep `min`-side scaling on thin strips (`min < 160`) so partial horizontal dirty bands never shrink text below readable height."""
    width, height = _image_dims(png_bytes)
    if max(width, height) > 736 and min(width, height) >= 160:
        detector.limit_type, detector.limit_side_len = "max", max(736, min(1440, round(max(width, height) * 0.55)))
    else:
        detector.limit_type, detector.limit_side_len = "min", _detection_side((width, height))


def _box_bounds(box) -> tuple[float, float, float, float] | None:
    if not box:
        return None
    xs = [float(p[0]) for p in box]
    ys = [float(p[1]) for p in box]
    return min(xs), min(ys), max(xs), max(ys)


def _box_intersects(box, rect: tuple[int, int, int, int]) -> bool:
    b = _box_bounds(box)
    if b is None:
        return True
    x0, y0, x1, y1 = rect
    return not (b[2] <= x0 or b[0] >= x1 or b[3] <= y0 or b[1] >= y1)


def _merge_rects(rects: list[tuple[int, int, int, int]]) -> list[tuple[int, int, int, int]]:
    cur = list(rects)
    while True:
        merged: list[tuple[int, int, int, int]] = []
        changed = False
        for r in sorted(cur, key=lambda t: (t[1], t[0])):
            x0, y0, x1, y1 = r
            placed = False
            for i, (ax0, ay0, ax1, ay1) in enumerate(merged):
                if not (x1 < ax0 or x0 > ax1 or y1 < ay0 or y0 > ay1):
                    merged[i] = (min(ax0, x0), min(ay0, y0), max(ax1, x1), max(ay1, y1))
                    placed = True
                    changed = True
                    break
            if not placed:
                merged.append(r)
        cur = merged
        if not changed:
            return cur


def _dirty_rects(prev_img, cur_img, prev_items: list[dict], *, max_area_ratio: float = 0.35) -> list[tuple[int, int, int, int]] | None:
    """Changed rectangles between two same-size frames, expanded to avoid slicing text lines; None means run full-frame OCR."""
    import cv2
    import numpy as np

    if prev_img is None or cur_img is None or prev_img.shape != cur_img.shape:
        return None
    h, w = cur_img.shape[:2]
    if h < 240 or w < 400:
        return None
    diff = cv2.absdiff(prev_img, cur_img)
    mask = (np.max(diff, axis=2) > 4).astype(np.uint8) * 255 if diff.ndim == 3 else (diff > 4).astype(np.uint8) * 255
    if not np.any(mask):
        return []
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (32, 10))
    dil = cv2.dilate(mask, kernel)
    num_labels, _, stats, _ = cv2.connectedComponentsWithStats(dil)
    pad_x, pad_y = 14, 6
    raw_rects: list[tuple[int, int, int, int]] = []
    for i in range(1, num_labels):
        x, y, rw, rh, _area = (int(v) for v in stats[i])
        if rw < 4 or rh < 4:
            continue
        x0, y0 = max(0, x - pad_x), max(0, y - pad_y)
        x1, y1 = min(w, x + rw + pad_x), min(h, y + rh + pad_y)
        if not prev_items and (y1 - y0) <= 160:
            x0, x1 = 0, w
        raw_rects.append((x0, y0, x1, y1))
    if not raw_rects:
        return []
    if len(raw_rects) > 6:
        return None
    for x0, y0, x1, y1 in raw_rects:
        if (x1 - x0) >= int(w * 0.50) and (y1 - y0) >= 200:
            return None

    item_boxes = [b for item in prev_items if (b := _box_bounds(item.get("box"))) is not None]
    item_pad_x, item_pad_y = 8, 4
    rects = _merge_rects(raw_rects)
    for _ in range(8):
        expanded: list[tuple[int, int, int, int]] = []
        grew = False
        for x0, y0, x1, y1 in rects:
            nx0, ny0, nx1, ny1 = x0, y0, x1, y1
            for b0, b1, b2, b3 in item_boxes:
                if not (b2 <= nx0 or b0 >= nx1 or b3 <= ny0 or b1 >= ny1):
                    cx0 = min(nx0, max(0, int(b0) - item_pad_x))
                    cy0 = min(ny0, max(0, int(b1) - item_pad_y))
                    cx1 = max(nx1, min(w, int(b2) + item_pad_x))
                    cy1 = max(ny1, min(h, int(b3) + item_pad_y))
                    if (cx0, cy0, cx1, cy1) != (nx0, ny0, nx1, ny1):
                        nx0, ny0, nx1, ny1 = cx0, cy0, cx1, cy1
                        grew = True
            expanded.append((nx0, ny0, nx1, ny1))
        merged = _merge_rects(expanded)
        if not grew and merged == rects:
            break
        rects = merged

    if not rects or len(rects) > 3:
        return None if rects else []
    for x0, y0, x1, y1 in rects:
        if (x1 - x0) >= int(w * 0.50) and (y1 - y0) >= 200:
            return None
    dirty_area = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in rects)
    if dirty_area > int(w * h * max_area_ratio):
        return None
    return rects


def _extract_items(res, offset_x: int = 0, offset_y: int = 0) -> list[dict]:
    lines = list(getattr(res, "txts", None) or [])
    scores = list(getattr(res, "scores", None) or [])
    raw_boxes = getattr(res, "boxes", None)
    items: list[dict] = []
    for idx, txt in enumerate(lines):
        if not txt:
            continue
        entry: dict = {"text": str(txt)}
        if idx < len(scores):
            try:
                entry["score"] = round(float(scores[idx]), 4)
            except Exception:
                pass
        if raw_boxes is not None and idx < len(raw_boxes):
            try:
                pts = raw_boxes[idx]
                entry["box"] = [[round(float(p[0]) + offset_x, 1), round(float(p[1]) + offset_y, 1)] for p in pts]
            except Exception:
                pass
        items.append(entry)
    return items


def _sort_items(items: list[dict]) -> list[dict]:
    def key(item: dict) -> tuple[int, float]:
        b = _box_bounds(item.get("box"))
        if b is None:
            return (10**9, 0.0)
        return (int(round(b[1] / 12.0)), b[0])
    return sorted(items, key=key)


class LineMemory:
    """Reads every text line of the screen once. Recognition is 70-85% of the time of a full-screen read, and between two
    looks at a page nearly all lines are pixel for pixel the same (2026-12-22: 3.1 s for a screen that had not changed).
    Only a line whose pixels are known is taken from here, so the text is what the recognizer said for these pixels."""

    def __init__(self, recognizer, limit: int = 3000) -> None:
        self._read, self._limit = recognizer, limit
        self._known: OrderedDict[tuple, tuple[str, float]] = OrderedDict()

    def __getattr__(self, name):
        return getattr(self._read, name)

    def __call__(self, args):
        images = args.img if isinstance(args.img, list) else None
        if not images or args.return_word_box:
            return self._read(args)
        keys = [
            (
                im.shape,
                hashlib.blake2b(
                    memoryview(im) if getattr(im, "flags", None) and im.flags["C_CONTIGUOUS"] else im.tobytes(),
                    digest_size=16,
                ).digest(),
            )
            for im in images
        ]
        missing = [i for i, key in enumerate(keys) if key not in self._known]
        found = {keys[i]: self._known[keys[i]] for i in range(len(keys)) if keys[i] in self._known}
        out = None
        if missing:
            args.img = [images[i] for i in missing]
            out = self._read(args)
            if out.txts is None or len(out.txts) != len(missing):
                args.img = images
                return self._read(args)
            found.update((keys[i], (out.txts[n], out.scores[n])) for n, i in enumerate(missing))
        else:
            from rapidocr.ch_ppocr_rec.typings import TextRecOutput
            out = TextRecOutput(elapse=0.0)
        for key in keys:
            self._known[key] = found[key]
            self._known.move_to_end(key)
        while len(self._known) > self._limit:
            self._known.popitem(last=False)
        out.imgs = images
        out.txts = tuple(found[key][0] for key in keys)
        out.scores = tuple(found[key][1] for key in keys)
        out.word_results = tuple(None for _ in keys)
        return out


def _load(threads: int):
    from rapidocr import RapidOCR
    try:
        engine = RapidOCR(params={
            "Global.use_cls": False,
            "EngineConfig.onnxruntime.intra_op_num_threads": threads,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            # The pool never gives back what one large screen needed: 566 MB held after a 1080p read instead of 190, at the same
            # speed and with the same text (2026-12-22).
            "EngineConfig.onnxruntime.enable_cpu_mem_arena": False,
            # Lines read together are padded to the longest: a third more time for the same text (2026-12-22).
            "Rec.rec_batch_num": 1,
        })
    except TypeError:
        engine = RapidOCR()
    # Loaded here, not inside the first read: the detector size of a read was not applied to that one.
    for load in ("_load_det_model", "_load_rec_model"):
        if callable(getattr(engine, load, None)):
            getattr(engine, load)()
    if getattr(engine, "text_rec", None) is not None:
        if list(getattr(engine.text_rec, "rec_image_shape", ())) == [3, 48, 320]:
            # Short crops are padded to this width; 128 halves short-label latency while longer lines keep their own width.
            engine.text_rec.rec_image_shape = [3, 48, 128]
        engine.text_rec = LineMemory(engine.text_rec)
    return engine


def _give_back() -> None:
    """A read leaves about 40 MB of freed memory in the allocator; it goes back after the answer is out (184 MB -> 144, same speed and
    text on the next read, 2026-12-22)."""
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def main() -> int:
    _configure_bounded_cpu_env()
    try:
        from ..workload_state import apply_background_priority
        apply_background_priority(nice_inc=12)
    except Exception:
        pass
    logging.getLogger("RapidOCR").setLevel(logging.WARNING)
    engine = None
    engine_threads = 0
    cache: OrderedDict[str, tuple[str, list[dict]]] = OrderedDict()
    cache_limit = 32
    last_frame: tuple | None = None

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        req_id = ""
        try:
            req = json.loads(line)
            req_id = str(req.get("id") or "")
            op = str(req.get("op") or "")
            if op == "close":
                cache.clear()
                last_frame = None
                engine = None
                print(json.dumps({"id": req_id, "ok": True}, ensure_ascii=False), flush=True)
                break
            if op == "warm":
                if engine is None:
                    engine_threads = _threads()
                    engine = _load(engine_threads)
                print(json.dumps({"id": req_id, "ok": True}), flush=True)
                continue
            if op != "ocr":
                print(json.dumps({"id": req_id, "ok": False, "error": f"Bilinmeyen OCR işlemi: {op}"}, ensure_ascii=False), flush=True)
                continue
            b64 = str(req.get("png_b64") or "")
            png_bytes = base64.b64decode(b64, validate=True)
            region = req.get("region")
            region_key = tuple(int(v) for v in region) if isinstance(region, list) and len(region) == 4 else None
            regions = req.get("regions")
            regions_key = tuple(tuple(int(v) for v in r) for r in regions[:12] if isinstance(r, (list, tuple)) and len(r) == 4) if isinstance(regions, list) and regions else None
            digest = hashlib.sha256(png_bytes).hexdigest() + (f":{region_key}" if region_key else (f":{regions_key}" if regions_key else ""))
            cached = cache.get(digest)
            if cached is not None:
                cache.move_to_end(digest)
                raw_text, items = cached
                print(
                    json.dumps(
                        {
                            "id": req_id,
                            "ok": True,
                            "backend": "rapidocr_isolated",
                            "mode": "cache",
                            "text": raw_text,
                            "items": items,
                            "duration_ms": 0,
                            "cache_hit": True,
                        },
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
                continue
            t0 = time.monotonic()
            target_threads = _threads()
            if engine is None or (engine_threads and target_threads < engine_threads):
                engine, engine_threads = _load(target_threads), target_threads
            detector = getattr(engine, "text_det", None)
            items: list[dict] = []
            mode = "full"
            if regions_key:
                import io
                from PIL import Image
                import numpy as np
                with Image.open(io.BytesIO(png_bytes)) as src_im:
                    rgb = src_im.convert("RGB")
                    iw, ih = rgb.size
                    for x0, y0, x1, y1 in regions_key:
                        x0, y0 = max(0, x0), max(0, y0)
                        x1, y1 = min(iw, x1), min(ih, y1)
                        if x1 - x0 < 8 or y1 - y0 < 8:
                            continue
                        crop_arr = np.asarray(rgb.crop((x0, y0, x1, y1)))
                        if hasattr(detector, "limit_side_len"):
                            _aim_detector(detector, (x1 - x0, y1 - y0))
                        res = engine(crop_arr)
                        items.extend(_extract_items(res, offset_x=x0, offset_y=y0))
                mode = "region"
            else:
                try:
                    import cv2
                    import numpy as np
                    cur_img = cv2.imdecode(np.frombuffer(png_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
                except Exception:
                    cur_img = None
                if cur_img is not None and region_key is not None:
                    h, w = cur_img.shape[:2]
                    rx, ry, rw, rh = region_key
                    x0, y0 = max(0, min(w - 1, rx)), max(0, min(h - 1, ry))
                    x1, y1 = max(x0 + 1, min(w, rx + max(1, rw))), max(y0 + 1, min(h, ry + max(1, rh)))
                    crop = cur_img[y0:y1, x0:x1]
                    if hasattr(detector, "limit_side_len"):
                        _aim_detector(detector, (crop.shape[1], crop.shape[0]))
                    res = engine(crop)
                    items = _extract_items(res, offset_x=x0, offset_y=y0)
                    mode = "region"
                elif cur_img is not None and last_frame is not None and last_frame[0].shape == cur_img.shape:
                    prev_img, prev_items = last_frame
                    dirty = _dirty_rects(prev_img, cur_img, prev_items)
                    if dirty is not None:
                        mode = "diff"
                        if not dirty:
                            items = list(prev_items)
                        else:
                            kept = [it for it in prev_items if not any(_box_intersects(it.get("box"), r) for r in dirty)]
                            fresh: list[dict] = []
                            for x0, y0, x1, y1 in dirty:
                                crop = cur_img[y0:y1, x0:x1]
                                if hasattr(detector, "limit_side_len"):
                                    _aim_detector(detector, (crop.shape[1], crop.shape[0]))
                                res = engine(crop)
                                fresh.extend(_extract_items(res, offset_x=x0, offset_y=y0))
                            items = _sort_items(kept + fresh)
                        last_frame = (cur_img, items)
                    else:
                        if hasattr(detector, "limit_side_len"):
                            _aim_detector(detector, (cur_img.shape[1], cur_img.shape[0]))
                        res = engine(cur_img)
                        items = _extract_items(res)
                        last_frame = (cur_img, items)
                else:
                    if hasattr(detector, "limit_side_len"):
                        _aim_detector(detector, (cur_img.shape[1], cur_img.shape[0]) if cur_img is not None else png_bytes)
                    res = engine(cur_img if cur_img is not None else png_bytes)
                    items = _extract_items(res)
                    if cur_img is not None:
                        last_frame = (cur_img, items)
            raw_text = "\n".join(str(it["text"]) for it in items if it.get("text"))
            cache[digest] = (raw_text, items)
            if len(cache) > cache_limit:
                cache.popitem(last=False)
            elapsed_ms = int(round((time.monotonic() - t0) * 1000))
            print(
                json.dumps(
                    {
                        "id": req_id,
                        "ok": True,
                        "backend": "rapidocr_isolated",
                        "mode": mode,
                        "text": raw_text,
                        "items": items,
                        "duration_ms": elapsed_ms,
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
            res = None
            _give_back()
        except Exception as exc:
            print(json.dumps({"id": req_id, "ok": False, "error": str(exc)[:240]}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

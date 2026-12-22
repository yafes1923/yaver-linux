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
    """Four read a screen about a third faster than two, with the same text (2026-12-20); cap to 2 during gameplay."""
    import os
    allowed = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 2)
    cap = 4
    try:
        from ..workload_state import is_gaming_active
        if is_gaming_active():
            cap = 2
    except Exception:
        pass
    return max(1, min(cap, allowed // 2))


def _configure_bounded_cpu_env() -> None:
    """Keep ONNXRuntime/OpenMP from spinning all host CPU cores on desktop screenshots."""
    os.environ.setdefault("OMP_NUM_THREADS", "2")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
    os.environ.setdefault("MKL_NUM_THREADS", "2")
    os.environ.setdefault("OMP_WAIT_POLICY", "PASSIVE")


def _detection_side(png_bytes: bytes) -> int:
    """Shortest side the text detector works on. Its default, 736, blew a 260x48 button crop up to 3986x736: 430 ms
    instead of 12, and white words on a red button were missed. Twice the real size reads interface text better."""
    if len(png_bytes) < 24 or not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return 736
    width, height = (int.from_bytes(png_bytes[i:i + 4], "big") for i in (16, 20))
    return max(64, min(736, 2 * min(width, height)))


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
            digest = hashlib.sha256(png_bytes).hexdigest()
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
            regions = req.get("regions")
            items = []
            lines = []
            if isinstance(regions, list) and regions:
                import io
                from PIL import Image
                import numpy as np
                with Image.open(io.BytesIO(png_bytes)) as src_im:
                    rgb = src_im.convert("RGB")
                    iw, ih = rgb.size
                    for reg in regions[:12]:
                        if not isinstance(reg, (list, tuple)) or len(reg) != 4:
                            continue
                        x0, y0, x1, y1 = (int(v) for v in reg)
                        x0, y0 = max(0, x0), max(0, y0)
                        x1, y1 = min(iw, x1), min(ih, y1)
                        if x1 - x0 < 8 or y1 - y0 < 8:
                            continue
                        crop_arr = np.asarray(rgb.crop((x0, y0, x1, y1)))
                        if hasattr(detector, "limit_side_len"):
                            detector.limit_side_len = max(64, min(736, 2 * min(x1 - x0, y1 - y0)))
                        res = engine(crop_arr)
                        r_lines = list(getattr(res, "txts", None) or [])
                        r_scores = list(getattr(res, "scores", None) or [])
                        r_boxes = getattr(res, "boxes", None)
                        for idx, txt in enumerate(r_lines):
                            if not txt:
                                continue
                            lines.append(str(txt))
                            entry = {"text": str(txt)}
                            if idx < len(r_scores):
                                try:
                                    entry["score"] = round(float(r_scores[idx]), 4)
                                except Exception:
                                    pass
                            if r_boxes is not None and idx < len(r_boxes):
                                try:
                                    pts = r_boxes[idx]
                                    entry["box"] = [[round(float(p[0]) + x0, 1), round(float(p[1]) + y0, 1)] for p in pts]
                                except Exception:
                                    pass
                            items.append(entry)
            else:
                if hasattr(detector, "limit_side_len"):
                    detector.limit_side_len = _detection_side(png_bytes)
                res = engine(png_bytes)
                lines = list(getattr(res, "txts", None) or [])
                scores = list(getattr(res, "scores", None) or [])
                raw_boxes = getattr(res, "boxes", None)
                for idx, txt in enumerate(lines):
                    if not txt:
                        continue
                    entry = {"text": str(txt)}
                    if idx < len(scores):
                        try:
                            entry["score"] = round(float(scores[idx]), 4)
                        except Exception:
                            pass
                    if raw_boxes is not None and idx < len(raw_boxes):
                        try:
                            pts = raw_boxes[idx]
                            entry["box"] = [[round(float(p[0]), 1), round(float(p[1]), 1)] for p in pts]
                        except Exception:
                            pass
                    items.append(entry)
            raw_text = "\n".join(str(x) for x in lines if x)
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
                        "text": raw_text,
                        "items": items,
                        "duration_ms": elapsed_ms,
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
            res = raw_boxes = None
            _give_back()
        except Exception as exc:
            print(json.dumps({"id": req_id, "ok": False, "error": str(exc)[:240]}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

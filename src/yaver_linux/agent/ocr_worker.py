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
    width, height = (int.from_bytes(png_bytes[i:i + 4], "big") for i in (16, 20))
    return max(64, min(736, 2 * min(width, height)))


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
                print(json.dumps({"id": req_id, "ok": True}, ensure_ascii=False), flush=True)
                break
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
                from rapidocr import RapidOCR
                try:
                    engine = RapidOCR(params={
                        "Global.use_cls": False,
                        "EngineConfig.onnxruntime.intra_op_num_threads": target_threads,
                        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                    })
                except TypeError:
                    engine = RapidOCR()
                engine_threads = target_threads
            detector = getattr(engine, "text_det", None)
            if hasattr(detector, "limit_side_len"):
                detector.limit_side_len = _detection_side(png_bytes)
            res = engine(png_bytes)
            lines = list(getattr(res, "txts", None) or [])
            scores = list(getattr(res, "scores", None) or [])
            raw_boxes = getattr(res, "boxes", None)
            items = []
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
        except Exception as exc:
            print(json.dumps({"id": req_id, "ok": False, "error": str(exc)[:240]}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

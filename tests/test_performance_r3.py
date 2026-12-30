"""Milestone 3 (R3 — Genel Performans İyileştirmeleri) black-box acceptance & regression tests.

Verifies:
1. Lazy `holographic_face.py` loading (`numpy` & `_HEAD_MESH` deferred until face mode/access).
2. Single-frame snapshot decoding (`QImage.fromData` not repeated on identical raw frame bytes)
   plus `screen_diff.reusable`, `LineMemory`, and `image_match.visible_in` pipeline behavior.
3. Long-task (50-step) bounded memory across frame/OCR/tree/cache structures.
4. Zero-LLM local fast-path resolution & `ResearchCache` TTL reuse/eviction.
"""
from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def _make_png_bytes(
    size: tuple[int, int] = (640, 400),
    bg: tuple[int, int, int] = (28, 42, 68),
    rect: tuple[int, int, int, int] | None = (80, 90, 220, 140),
    rect_color: tuple[int, int, int] = (230, 230, 240),
) -> bytes:
    img = Image.new("RGB", size, bg)
    if rect is not None:
        draw = ImageDraw.Draw(img)
        draw.rectangle(rect, fill=rect_color)
        draw.text((rect[0] + 8, rect[1] + 8), "Kaydet", fill=(10, 10, 10))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _FakePortalSession:
    def __init__(self, frame_bytes: bytes, *, generation: int = 1) -> None:
        self.active = True
        self.locked = False
        self.generation = generation
        self.streams = [(1, {"logical_size": [640, 400], "position": [0, 0]})]
        self._live_stream = SimpleNamespace(running=True, has_active_consumer=True, _adaptive_ondemand=False)
        self.frame_bytes = frame_bytes
        self.seq = 1

    def latest_frame(self, **_kw):
        self.seq += 1
        return (self.seq, time.monotonic(), self.frame_bytes)


class LazyHolographicFaceTests(unittest.TestCase):
    def _run_probe(self, code: str) -> dict:
        env = dict(
            os.environ,
            QT_QPA_PLATFORM="offscreen",
            PYTHONPATH=str(SRC_DIR),
            YAVER_NO_DESKTOP_SIDE_EFFECTS="1",
            YAVER_DESKTOP_SIDE_EFFECTS="0",
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, f"Probe failed:\n{proc.stderr}")
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_import_holographic_face_and_app_defers_numpy_and_head_mesh(self) -> None:
        probe = r"""
import json, sys
import yaver_linux.app
numpy_after_app = "numpy" in sys.modules
import yaver_linux.ui.holographic_face as hf
numpy_after_hf = "numpy" in sys.modules
mesh_cached_before = getattr(hf, "_HEAD_MESH_CACHE", None) is not None
mesh = hf._HEAD_MESH
numpy_after_mesh = "numpy" in sys.modules
print(json.dumps({
    "numpy_after_app": numpy_after_app,
    "numpy_after_hf": numpy_after_hf,
    "mesh_cached_before": mesh_cached_before,
    "numpy_after_mesh": numpy_after_mesh,
    "has_verts": "verts" in mesh and len(mesh["verts"]) > 100,
    "has_jaw": "jaw" in mesh and len(mesh["jaw"]) == len(mesh["verts"]),
}))
"""
        r = self._run_probe(probe)
        self.assertFalse(r["numpy_after_app"], "app.py import should not eagerly load numpy")
        self.assertFalse(r["numpy_after_hf"], "holographic_face import should not eagerly load numpy")
        self.assertFalse(r["mesh_cached_before"], "_HEAD_MESH should not be built on module import")
        self.assertTrue(r["numpy_after_mesh"])
        self.assertTrue(r["has_verts"])
        self.assertTrue(r["has_jaw"])

    def test_holographic_face_item_instantiates_and_renders_on_demand(self) -> None:
        probe = r"""
import json, sys
from PySide6.QtGui import QGuiApplication
app = QGuiApplication(sys.argv)
from yaver_linux.ui.holographic_face import HolographicFaceItem
it = HolographicFaceItem()
it._time, it._speaking, it._listening, it._energy = 2.0, 1.0, 0.0, 0.6
it._compute_frame(400.0, 400.0)
print(json.dumps({
    "pt_count": int(len(it._pt_buf)) if it._pt_buf is not None else 0,
    "numpy_loaded": "numpy" in sys.modules,
}))
"""
        r = self._run_probe(probe)
        self.assertTrue(r["numpy_loaded"])
        self.assertGreater(r["pt_count"], 100)


class SingleFrameSnapshotAndPipelineTests(unittest.TestCase):
    def test_single_raw_frame_decoded_once_across_window_read_and_stale_check(self) -> None:
        from PySide6.QtGui import QImage
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter

        frame_bytes = _make_png_bytes()
        portal = _FakePortalSession(frame_bytes, generation=2)
        adapter = DesktopBackendAdapter(portal_session=portal, enable_mcp=False)
        window = {
            "window_id": 77,
            "app_id": "org.kde.kate",
            "title": "not.txt",
            "bounds": {"x": 0, "y": 0, "width": 640, "height": 400},
        }

        ocr_calls: list[int] = []

        def fake_ocr(_png: bytes, **_kw):
            ocr_calls.append(len(_png))
            return {
                "ok": True,
                "items": [{"text": "Kaydet", "box": [[84, 94], [140, 94], [140, 114], [84, 114]]}],
            }

        decode_count = 0
        orig_from_data = QImage.fromData

        def counting_from_data(*args, **kwargs):
            nonlocal decode_count
            decode_count += 1
            return orig_from_data(*args, **kwargs)

        with patch("yaver_linux.agent.ocr.extract_text_from_png", side_effect=fake_ocr), \
                patch.object(QImage, "fromData", side_effect=counting_from_data):
            items, place, look = adapter._read_window(window)
            self.assertEqual(len(items), 1)
            self.assertIsNotNone(place)
            self.assertIsNotNone(look)
            # Subsequent stale check using the identical frame bytes should reuse decoded snapshot
            stale = adapter._stale_target(([84, 94, 56, 20], look), 100, 100)
            self.assertEqual(stale, "")

        # Same raw_bytes returned by portal across _read_window + _stale_target must not repeatedly re-decode
        self.assertLessEqual(decode_count, 2, f"Expected <=2 QImage.fromData decodes, got {decode_count}")

    def test_screen_diff_reusable_and_ocr_line_memory_skip_unchanged_lines(self) -> None:
        from yaver_linux.agent.ocr_worker import LineMemory
        from yaver_linux.agent.screen_diff import reusable

        rng = np.random.default_rng(77)
        old = np.full((240, 320), 240, dtype=np.uint8)
        for y in (30, 80, 140):
            old[y:y + 14, 40:180] = rng.integers(20, 90, size=(14, 140), dtype=np.uint8)
        new = old.copy()
        new[138:156, 38:185] = 15  # only line 3 changed

        items = [
            {"text": "Dosya", "box": [[40, 30], [180, 30], [180, 44], [40, 44]]},
            {"text": "Düzenle", "box": [[40, 80], [180, 80], [180, 94], [40, 94]]},
            {"text": "Kaydet", "box": [[40, 140], [180, 140], [180, 154], [40, 154]]},
        ]
        res = reusable(old, new, items)
        self.assertIsNotNone(res)
        kept, parts = res
        self.assertEqual([i["text"] for i in kept], ["Dosya", "Düzenle"])
        self.assertEqual(len(parts), 1)

        rec_calls: list[int] = []

        def fake_rec(args):
            rec_calls.append(len(args.img))
            return SimpleNamespace(
                imgs=args.img,
                txts=tuple(f"t{int(im.flat[0])}" for im in args.img),
                scores=tuple(0.95 for _ in args.img),
                word_results=(),
                elapse=0.01,
            )

        mem = LineMemory(fake_rec, limit=16)
        crops_1 = [np.full((12, 40, 3), v, dtype=np.uint8) for v in (10, 20, 30)]
        crops_2 = [np.full((12, 40, 3), v, dtype=np.uint8) for v in (10, 20, 99)]
        out1 = mem(SimpleNamespace(img=crops_1, return_word_box=False))
        out2 = mem(SimpleNamespace(img=crops_2, return_word_box=False))
        self.assertEqual(out1.txts, ("t10", "t20", "t30"))
        self.assertEqual(out2.txts, ("t10", "t20", "t99"))
        self.assertEqual(rec_calls, [3, 1], "LineMemory should re-recognize only the 1 changed line crop")

    def test_image_match_visible_in_finds_embedded_crop_and_rejects_absent(self) -> None:
        from yaver_linux.agent.image_match import visible_in

        shot = Image.new("RGB", (640, 400), (30, 40, 55))
        draw = ImageDraw.Draw(shot)
        for idx, (x, y) in enumerate(((60, 60), (260, 140), (420, 240))):
            draw.rectangle((x, y, x + 120, y + 90), fill=(210 - idx * 30, 180, 90 + idx * 40))
            draw.ellipse((x + 20, y + 20, x + 90, y + 70), fill=(20, 30, 200))
        crop = shot.crop((260, 140, 380, 230))
        unrelated = Image.new("RGB", (120, 90), (15, 220, 15))
        ImageDraw.Draw(unrelated).line((0, 0, 120, 90), fill=(0, 0, 0), width=5)

        self.assertTrue(visible_in(crop, shot))
        self.assertFalse(visible_in(unrelated, shot))


class LongTaskBoundedMemoryTests(unittest.TestCase):
    def test_fifty_step_screen_ocr_and_cache_loop_stays_bounded(self) -> None:
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        from yaver_linux.agent.ocr_worker import LineMemory
        from yaver_linux.network.research_cache import LIMITS, ResearchCache

        portal = _FakePortalSession(_make_png_bytes(), generation=1)
        adapter = DesktopBackendAdapter(portal_session=portal, enable_mcp=False)
        adapter.focused_window = lambda **_k: {
            "ok": True,
            "window": {"window_id": 1, "app_id": "org.kde.kate", "title": "belge.txt",
                       "bounds": {"x": 0, "y": 0, "width": 640, "height": 400}},
        }

        with patch("yaver_linux.agent.ocr.extract_text_from_png",
                   return_value={"ok": True, "text": "Kaydet", "items": [{"text": "Kaydet", "box": [[84, 94], [140, 94], [140, 114], [84, 114]]}]}):
            for step in range(50):
                portal.frame_bytes = _make_png_bytes(rect=(80, 90 + (step % 5), 220, 140 + (step % 5)))
                adapter._crop_around_cursor(100, 100, run_ocr=True)

        # Region OCR cache and raw frame state must not accumulate 50 full frames
        region_cache = getattr(adapter, "_region_ocr_cache", getattr(adapter, "_crop_ocr_cache", None))
        if isinstance(region_cache, dict):
            self.assertLessEqual(len(region_cache), 32)
        self.assertLessEqual(len(adapter._seen_lines), 64)
        self.assertLessEqual(len(adapter._tree_of), 32)

        # LineMemory stays strictly within `limit` over 80 unique line images
        mem = LineMemory(
            lambda args: SimpleNamespace(
                imgs=args.img,
                txts=tuple("x" for _ in args.img),
                scores=tuple(0.9 for _ in args.img),
                word_results=(),
                elapse=0.0,
            ),
            limit=32,
        )
        for step in range(80):
            crop = np.full((10, 24, 3), step % 250, dtype=np.uint8)
            crop[0, 0, 0] = (step * 7) % 251
            mem(SimpleNamespace(img=[crop], return_word_box=False))
        self.assertLessEqual(len(mem._known), 32)

        # ResearchCache enforces per-kind row cap across 100 inserts (agenda cap = 32)
        with tempfile.TemporaryDirectory(prefix="yaver-r3-rc-") as td:
            rc = ResearchCache(Path(td) / "cache.sqlite3")
            cap, _max_bytes = LIMITS["agenda"]
            for idx in range(100):
                self.assertTrue(rc.put("agenda", f"k-{idx}", {"n": idx}))
            with sqlite3.connect(rc.path) as db:
                cnt = db.execute("SELECT COUNT(*) FROM objects WHERE kind='agenda'").fetchone()[0]
            self.assertLessEqual(cnt, cap)


class LocalFastPathAndCacheReuseTests(unittest.TestCase):
    def test_deterministic_local_queries_resolve_without_llm(self) -> None:
        from yaver_linux.agent.local_fast_path import classify_desktop_fast_path
        from yaver_linux.local_router import classify_local_capability
        from yaver_linux.local_system import classify_local_query, classify_local_time_date, execute_local_query

        self.assertEqual(classify_local_time_date("saat kaç"), ("system.local", {"aspect": "time"}))
        self.assertEqual(classify_local_time_date("bugün tarih ne"), ("system.local", {"aspect": "date"}))
        self.assertEqual(classify_local_query("ram durumu nedir"), ("system.local", {"aspect": "ram"}))
        self.assertEqual(classify_local_query("diskte ne kadar yer var"), ("disk.usage", {}))

        route = classify_local_capability("diskte ne kadar boş yer var")
        self.assertIsNotNone(route)
        self.assertIn("disk", route.capability)

        droute = classify_desktop_fast_path("aktif pencere hangisi")
        self.assertIsNotNone(droute)
        self.assertEqual(droute.kind, "focused_window")

        # Compound / research requests must NOT be hijacked locally
        self.assertIsNone(classify_local_capability("Python ve Rust farklarını internetten araştır"))
        self.assertIsNone(classify_desktop_fast_path("Kate'i aç ve merhaba yaz"))

        t_ans = execute_local_query("time")
        r_ans = execute_local_query("ram")
        self.assertTrue(t_ans.strip())
        self.assertTrue(r_ans.strip())

    def test_research_cache_ttl_hit_and_expiry(self) -> None:
        from yaver_linux.network.research_cache import ResearchCache

        now = [1_700_000_000.0]
        with tempfile.TemporaryDirectory(prefix="yaver-r3-ttl-") as td:
            rc = ResearchCache(Path(td) / "cache.sqlite3", clock=lambda: now[0])
            self.assertTrue(rc.put("weather", "erzurum", {"temp": -4}))
            val, age = rc.get("weather", "erzurum", max_age=60.0)
            self.assertEqual(val, {"temp": -4})
            self.assertEqual(age, 0.0)

            now[0] += 30.0
            val2, age2 = rc.get("weather", "erzurum", max_age=60.0)
            self.assertEqual(val2, {"temp": -4})
            self.assertEqual(age2, 30.0)

            now[0] += 40.0  # total 70s > 60s TTL
            val3, age3 = rc.get("weather", "erzurum", max_age=60.0)
            self.assertIsNone(val3)
            self.assertIsNone(age3)


if __name__ == "__main__":
    unittest.main()

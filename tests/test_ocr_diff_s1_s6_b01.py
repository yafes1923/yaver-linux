from __future__ import annotations

import importlib.util
from types import SimpleNamespace
import unittest

from yaver_linux.agent.ocr_worker import _aim_detector, _dirty_rects, _merge_rects


class TestOcrDiffS1S6B01(unittest.TestCase):
    def test_merge_rects_transitively_merges_to_fixed_point(self) -> None:
        # Three staggered rects where r0 overlaps r2 and r1 overlaps r2 after merge
        rects = [(10, 10, 50, 50), (60, 45, 100, 90), (45, 35, 65, 60)]
        merged = _merge_rects(rects)
        self.assertEqual(merged, [(10, 10, 100, 90)])

    def test_aim_detector_uses_min_side_for_thin_wide_strips(self) -> None:
        det = SimpleNamespace(limit_type="", limit_side_len=0)
        _aim_detector(det, (1366, 60))
        self.assertEqual(det.limit_type, "min")
        self.assertGreaterEqual(det.limit_side_len, 64)

        det_full = SimpleNamespace(limit_type="", limit_side_len=0)
        _aim_detector(det_full, (1366, 768))
        self.assertEqual(det_full.limit_type, "max")
        self.assertEqual(det_full.limit_side_len, 751)

        det_fhd = SimpleNamespace(limit_type="", limit_side_len=0)
        _aim_detector(det_fhd, (1920, 1080))
        self.assertEqual((det_fhd.limit_type, det_fhd.limit_side_len), ("max", 1056))

        det_qhd = SimpleNamespace(limit_type="", limit_side_len=0)
        _aim_detector(det_qhd, (2560, 1440))
        self.assertEqual((det_qhd.limit_type, det_qhd.limit_side_len), ("max", 1408))

    @unittest.skipUnless(importlib.util.find_spec("cv2") and importlib.util.find_spec("numpy"), "cv2/numpy yok")
    def test_dirty_rects_does_not_slice_staggered_two_column_prev_items(self) -> None:
        import numpy as np

        a = np.full((768, 1366, 3), 240, dtype=np.uint8)
        b = a.copy()
        # Edit only one line in the right column
        b[180:200, 730:980] = 30
        prev_items = [
            {"text": "Sağ 2", "box": [[710, 130], [970, 130], [970, 158], [710, 158]]},
            {"text": "Sol 2", "box": [[40, 150], [345, 150], [345, 179], [40, 179]]},
            {"text": "Sağ 3", "box": [[710, 174], [990, 174], [990, 204], [710, 204]]},
            {"text": "Sağ 4", "box": [[710, 220], [960, 220], [960, 249], [710, 249]]},
        ]
        rects = _dirty_rects(a, b, prev_items)
        self.assertIsNotNone(rects)
        self.assertEqual(len(rects), 1)
        x0, y0, x1, y1 = rects[0]
        # Bounded to right column & contains Sağ 3 without touching Sağ 2, Sol 2, or Sağ 4
        self.assertGreater(x0, 350)
        self.assertLessEqual(x0, 710)
        self.assertGreaterEqual(x1, 990)
        self.assertGreater(y0, 158)
        self.assertLess(y1, 220)

    @unittest.skipUnless(importlib.util.find_spec("cv2") and importlib.util.find_spec("numpy"), "cv2/numpy yok")
    def test_dirty_rects_falls_back_to_full_for_modal_scattered_and_large_area(self) -> None:
        import numpy as np

        a = np.full((768, 1366, 3), 240, dtype=np.uint8)

        # Wide/tall modal dialog (>= 50% width and >= 200 px height) -> None (mode="full")
        modal = a.copy()
        modal[260:500, 300:1060] = 50
        self.assertIsNone(_dirty_rects(a, modal, [{"text": "a", "box": [[10, 10], [50, 10], [50, 30], [10, 30]]}]))

        # >6 scattered point changes -> None (mode="full")
        dots = a.copy()
        for idx in range(8):
            y = 40 + idx * 90
            x = 80 if idx % 2 == 0 else 900
            dots[y:y + 8, x:x + 8] = 10
        self.assertIsNone(_dirty_rects(a, dots, []))

        # >35% changed area -> None
        big = a.copy()
        big[0:320, 0:1366] = 10
        self.assertIsNone(_dirty_rects(a, big, []))


if __name__ == "__main__":
    unittest.main()

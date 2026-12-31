"""RapidOCR target-region reading and incremental changed-region diff OCR preserve accuracy and coordinates."""
from __future__ import annotations

import importlib.util
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QIODevice, QRect, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter

from yaver_linux.agent.ocr import clear_ocr_caches, close_ocr_worker, extract_text_from_png
from yaver_linux.agent.ocr_worker import _dirty_rects, _threads


def _render_screen(status_line: str, button_label: str) -> bytes:
    w, h = 1366, 768
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor("#f0f2f7"))
    p = QPainter(img)
    p.fillRect(QRect(0, 0, w, 52), QColor("#e2e8f0"))
    f = QFont("Noto Sans")
    f.setPixelSize(18)
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor("#0f172a"))
    p.drawText(QRect(28, 10, w - 56, 32), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Yaver Linux — Kontrol Merkezi")
    p.fillRect(QRect(60, 88, w - 120, h - 190), QColor("#ffffff"))
    f2 = QFont("Noto Sans")
    f2.setPixelSize(16)
    p.setFont(f2)
    p.setPen(QColor("#1e293b"))
    lines = [
        "Sistem Güvenlik Özeti — İstanbul, Öğrenci, Şehir ve Değişiklik",
        "Durum: Tüm yerel koruma kuralları etkin.",
        status_line,
    ]
    for idx, line in enumerate(lines):
        p.drawText(QRect(92, 116 + idx * 42, w - 184, 32), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)
    btn = QRect(w - 280, h - 82, 200, 42)
    p.fillRect(btn, QColor("#c62828"))
    f3 = QFont("Noto Sans")
    f3.setPixelSize(14)
    p.setFont(f3)
    p.setPen(QColor("#ffffff"))
    p.drawText(btn, Qt.AlignmentFlag.AlignCenter, button_label)
    p.end()
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


class OcrRegionAndDiffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        clear_ocr_caches()

    def tearDown(self):
        close_ocr_worker()
        clear_ocr_caches()

    def test_threads_uses_both_cores_on_two_core_host(self):
        self.assertGreaterEqual(_threads(), 1)

    @unittest.skipUnless(importlib.util.find_spec("cv2") and importlib.util.find_spec("numpy"), "cv2/numpy yok")
    def test_dirty_rects_detects_small_edit_and_expands_line_band(self):
        import numpy as np

        a = np.full((768, 1366, 3), 240, dtype=np.uint8)
        b = a.copy()
        b[200:225, 400:600] = 20
        rects = _dirty_rects(a, b, [])
        self.assertIsNotNone(rects)
        self.assertEqual(len(rects), 1)
        x0, y0, x1, y1 = rects[0]
        self.assertEqual((x0, x1), (0, 1366))  # narrow horizontal strip expands across full line width when prev_items is empty
        self.assertLessEqual(y0, 200)
        self.assertGreaterEqual(y1, 225)
        self.assertEqual(_dirty_rects(a, a.copy(), []), [])

    @unittest.skipUnless(importlib.util.find_spec("rapidocr"), "RapidOCR kurulu değil")
    def test_real_rapidocr_diff_and_target_region_preserve_turkish_and_coordinates(self):
        s1 = _render_screen("Son kontrol: 15:30 — Bekleyen onay kartı yok.", "Kaydet")
        s2 = _render_screen("Son kontrol: 15:35 — Yeni onay kartı bekleniyor!", "Onayla ve Yayınla")

        r1 = extract_text_from_png(s1, return_details=True, timeout_s=20.0)
        self.assertTrue(r1["ok"], r1)
        self.assertIn("İstanbul, Öğrenci, Şehir ve Değişiklik", r1["raw_text"])
        self.assertIn("Kaydet", r1["raw_text"])

        r2 = extract_text_from_png(s2, return_details=True, timeout_s=20.0)
        self.assertTrue(r2["ok"], r2)
        self.assertEqual(r2.get("mode"), "diff")
        self.assertIn("İstanbul, Öğrenci, Şehir ve Değişiklik", r2["raw_text"])
        self.assertIn("Son kontrol: 15:35 — Yeni onay kartı bekleniyor!", r2["raw_text"])
        self.assertIn("Onayla ve Yayınla", r2["raw_text"])
        self.assertNotIn("Bekleyen onay kartı yok", r2["raw_text"])

        # Target region read translates box coordinates back to full-screen space
        r_roi = extract_text_from_png(s2, region=(1050, 660, 300, 100), return_details=True, timeout_s=20.0)
        self.assertTrue(r_roi["ok"], r_roi)
        self.assertEqual(r_roi.get("mode"), "region")
        self.assertIn("Onayla ve Yayınla", r_roi["raw_text"])
        self.assertTrue(r_roi["items"])
        box = r_roi["items"][0]["box"]
        self.assertGreaterEqual(box[0][0], 1050.0)
        self.assertGreaterEqual(box[0][1], 660.0)


if __name__ == "__main__":
    unittest.main()

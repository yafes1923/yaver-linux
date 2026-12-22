"""Küçük bölge OCR'ı (2026-12-22): 260x48'lik düğme kesiti 430 ms sürüyor ve kırmızı düğmenin yazısı okunmuyordu."""
import importlib.util
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QIODevice, QRect, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter

from yaver_linux.agent.boundaries import PUBLISH_TEXT_RE
from yaver_linux.agent.ocr_worker import _aim_detector, _detection_side


def button(text, width=260, height=48):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#f0f2f7"))
    p, font, rect = QPainter(image), QFont("Noto Sans"), QRect(70, 10, 120, 28)
    font.setPixelSize(13)
    p.setFont(font)
    p.fillRect(rect, QColor("#c62828"))
    p.setPen(QColor("white"))
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
    p.end()
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buf, "PNG")
    return bytes(buf.data())


class SmallCropTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_small_crops_are_not_blown_up(self):
        self.assertEqual(_detection_side(button("x")), 96)
        self.assertEqual(_detection_side(button("x", 900, 1000)), 736)
        self.assertEqual(_detection_side(button("x", 200, 20)), 64)

    def test_a_large_screen_is_searched_smaller_and_never_below_the_known_good_side(self):
        from types import SimpleNamespace
        for size, wanted in (((2560, 1440), ("max", 1920)), ((1600, 950), ("max", 1240)), ((900, 740), ("max", 895)),
                             ((1600, 700), ("min", 736)), ((260, 48), ("min", 96))):
            detector = SimpleNamespace()
            _aim_detector(detector, button("x", *size))
            self.assertEqual((detector.limit_type, detector.limit_side_len), wanted, size)

    @unittest.skipUnless(importlib.util.find_spec("rapidocr"), "OCR bileşeni kurulu değil")
    def test_words_on_a_red_button_are_read(self):
        from yaver_linux.agent.ocr import extract_text_from_png

        extract_text_from_png(button("Hazır"))
        for word in ("Gönder", "Yayınla", "Paylaş"):
            self.assertRegex(extract_text_from_png(button(word))["raw_text"], PUBLISH_TEXT_RE, word)

    def test_github_submit_button_is_a_publish_button(self):
        self.assertRegex("Submit new issue", PUBLISH_TEXT_RE)


if __name__ == "__main__":
    unittest.main()

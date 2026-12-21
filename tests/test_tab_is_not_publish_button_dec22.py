"""Sekmeye geçmek yayın sayılmaz (2026-12-22): "Konu aç | Forum" adlı sekme için gereksiz onay kartı çıkıyordu."""
import unittest
from unittest.mock import patch

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage

from yaver_linux.agent.boundaries import _seen_boundary
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter


def png():
    image = QImage(1920, 1080, QImage.Format.Format_RGB32)
    image.fill(0)
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buf, "PNG")
    return bytes(buf.data())


class TabStripTests(unittest.TestCase):
    def boundary(self, y, bounds, text="Konu aç"):
        b = DesktopBackendAdapter(enable_mcp=False)
        b._resolve_target_app = lambda app: app
        b.focused_target = lambda *_a, **_k: {"app_id": "brave-browser", "title": "Konu aç | Forum - Brave", "bounds": bounds}
        b._acquire_authorized_raw_frame = lambda **_k: {"ok": True, "raw_bytes": png(), "logical_size": (1920, 1080)}
        items = [{"text": text, "box": [[90, 14], [170, 14], [170, 34], [90, 34]]}]
        with patch("yaver_linux.agent.ocr.extract_text_from_png", return_value={"items": items}):
            seen = b.read_click_target("desktop.click", {"app_id": "brave-browser", "x": 860, "y": y})
        return _seen_boundary(seen, "Taslağımı yayınla")

    WINDOW = {"x": 500, "y": 15, "width": 910, "height": 1000}

    def test_switching_to_a_tab_needs_no_card(self):
        self.assertIsNone(self.boundary(36, self.WINDOW))

    def test_the_button_on_the_page_still_asks(self):
        self.assertEqual(self.boundary(900, self.WINDOW).kind, "publish")

    def test_full_screen_page_has_no_exempt_strip(self):
        self.assertEqual(self.boundary(30, {"x": 0, "y": 0, "width": 1920, "height": 1080}).kind, "publish")

    def test_a_plain_send_word_still_asks_everywhere(self):
        self.assertEqual(self.boundary(36, self.WINDOW, "Gönder").kind, "publish")


if __name__ == "__main__":
    unittest.main()

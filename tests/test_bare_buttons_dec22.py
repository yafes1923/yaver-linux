"""On a page that holds what Yaver wrote, a button drawn as bare words or as a sign is asked for too; fields and their labels are not."""
import time
from types import SimpleNamespace
import unittest
from unittest import mock

import test_press_effect_dec22  # noqa: F401  (starts the offscreen application)
from PySide6.QtCore import QBuffer, QByteArray, QRect
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter

from test_gate_evidence_dec22 import APP, WINDOW, backend
from yaver_linux.agent.effect import press_boundary

BLUE, INK, LINE = QColor("#1d4ed8"), QColor("#111111"), QColor("#9aa0a8")


class Page:
    """A drawn page and what a reader finds on it."""

    def __init__(self):
        self.image, self.items = QImage(900, 700, QImage.Format.Format_RGB32), []
        self.image.fill(QColor("#ffffff"))
        self.p = QPainter(self.image)
        self.p.setFont(QFont("Noto Sans", 11))

    def words(self, text, x, y, ink=BLUE):
        box = QFontMetrics(self.p.font()).tightBoundingRect(text).translated(x, y)
        self.p.setPen(ink)
        self.p.drawText(x, y, text)
        self.items.append((text, box))
        return box.center().x(), box.center().y()

    def frame(self, x, y, w, h):
        self.p.setPen(LINE)
        self.p.drawRect(x, y, w, h)
        return x + w // 2, y + h // 2

    def asks(self, at, said="formu doldur", typed=("Ada Lovelace",), window=WINDOW, later=0.0, title=""):
        if self.p.isActive():
            self.p.end()
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QBuffer.OpenModeFlag.WriteOnly)
        self.image.save(buffer, "PNG")
        b = backend(window=window)
        b._to_logical_xy = lambda x, y, _s: (x, y)
        b.portal_input = SimpleNamespace(_stream_position=(0, 0))
        b.atspi_bridge = SimpleNamespace(label_at=lambda *_a, **_k: "")
        for text in typed:
            b._note_typed_page(APP, window, text)
        if title:
            b.focused_target = lambda *_a, **_k: {**window, "title": title}
        b._acquire_authorized_raw_frame = lambda **_k: {"ok": True, "raw_bytes": bytes(data), "logical_size": (900, 700), "monitor_pos": (0, 0)}

        def read(_png, *, crop_box=None, return_details=False):
            x0, y0, w, h = crop_box or (0, 0, 900, 700)
            near = [(t, r.translated(-x0, -y0)) for t, r in self.items if r.intersects(QRect(x0, y0, w, h))]
            return {"items": [{"text": t, "box": [[r.left(), r.top()], [r.right(), r.top()], [r.right(), r.bottom()], [r.left(), r.bottom()]]} for t, r in near]}
        b._read_window = lambda *_a, **_k: (read(b"")["items"], None, None)
        self.backend = b
        now = time.monotonic() + later
        with mock.patch("yaver_linux.agent.ocr.extract_text_from_png", read), mock.patch("yaver_linux.agent.desktop_backend.time.monotonic", lambda: now):
            seen = b.read_click_target("desktop.click", {"x": at[0], "y": at[1], "app_id": APP})
        return press_boundary({}, seen, said) is not None


class BareTest(unittest.TestCase):
    def test_words_without_a_surface(self):
        for name in ("Veröffentlichen", "投稿する", "Hadi başlayalım"):
            page = Page()
            self.assertTrue(page.asks(page.words(name, 300, 400)), name)
            self.assertFalse(page.asks(page.words(name, 300, 400), typed=()) if page.p.isActive() else page.asks((310, 396), typed=()), name)

    def test_known_or_asked_names_stay_free(self):
        page = Page()
        at = page.words("Önizle", 300, 400)
        self.assertFalse(page.asks(at))
        page = Page()
        self.assertFalse(page.asks(page.words("Uygula", 300, 400), said="uygula düğmesine bas"))

    def test_a_sign_without_words(self):
        page = Page()
        page.p.setBrush(BLUE)
        page.p.drawPolygon([__import__("PySide6.QtCore").QtCore.QPoint(*c) for c in ((400, 390), (424, 400), (400, 410))])
        self.assertTrue(page.asks((408, 400)))

    def test_a_sign_whose_hint_the_host_has_read(self):
        page = Page()
        page.p.fillRect(400, 390, 20, 20, BLUE)
        for hint, asks in (("Kalın", False), ("Absenden", True)):
            page.asks((410, 400))
            real = page.backend
            with mock.patch("test_bare_buttons_dec22.backend", lambda real=real, hint=hint, **_k: (real.note_hint(7, 410, 400, hint), real)[1]):
                self.assertEqual(page.asks((410, 400)), asks, hint)

    def test_empty_ground_and_a_caret(self):
        page = Page()
        page.p.fillRect(400, 390, 2, 20, INK)
        self.assertFalse(page.asks((401, 400)))
        self.assertFalse(page.asks((600, 600)))


class FieldTest(unittest.TestCase):
    def test_fields_and_their_labels(self):
        page = Page()
        label = page.words("Şehir", 100, 192, INK)
        page.frame(100, 200, 420, 38)
        held = page.words("Kategori", 112, 224, INK)
        body = page.frame(100, 300, 600, 200)
        hint = page.words("Bir şeyler", 112, 324, INK)
        row = page.words("Telefon", 100, 566, INK)
        page.frame(190, 545, 300, 36)
        for at in (label, held, body, hint, row, (505, 219)):
            self.assertFalse(page.asks(at), at)

    def test_an_open_list(self):
        page = Page()
        page.frame(100, 200, 260, 170)
        entries = [page.words(n, 114, 230 + i * 34, INK) for i, n in enumerate(("Linux", "Donanım", "Yazılım", "Genel"))]
        for at in entries:
            self.assertFalse(page.asks(at))

    def test_a_box_to_tick(self):
        page = Page()
        page.frame(100, 300, 14, 14)
        self.assertFalse(page.asks(page.words("Bildirim al", 124, 313, INK)))
        self.assertFalse(page.asks((107, 307)))

    def test_running_text_and_our_own(self):
        page = Page()
        self.assertFalse(page.asks(page.words("Diskin sıcaklığı oyun oynarken çok yükseliyor", 100, 400, INK)))
        page = Page()
        self.assertFalse(page.asks(page.words("Ada Lovelace", 100, 400, INK)))

    def test_the_browser_itself(self):
        page = Page()
        page.p.fillRect(20, 44, 18, 18, INK)
        self.assertFalse(page.asks((29, 53), window={**WINDOW, "bounds": {**WINDOW["bounds"], "height": 650}}))
        self.assertTrue(page.asks((29, 53)))  # a full screen page has no such bar


class RenamedPageTest(unittest.TestCase):
    def button(self, *, shows=True):
        page = Page()
        page.p.setPen(BLUE)
        page.p.setBrush(BLUE)
        page.p.drawRoundedRect(QRect(200, 480, 150, 36), 6, 6)
        page.p.setPen(QColor("#ffffff"))
        at = page.words("Bitti", 258, 503, QColor("#ffffff"))
        if shows:
            page.words("Ada Lovelace", 100, 300, INK)
        return page, at

    def test_a_page_that_changed_its_name_and_waited(self):
        for later in (10, 400):
            page, at = self.button()
            self.assertTrue(page.asks(at, title="Bambaşka - Brave", later=later), later)

    def test_a_page_without_our_text_later_is_another_page(self):
        page, at = self.button(shows=False)
        self.assertFalse(page.asks(at, title="Bambaşka - Brave", later=400))


if __name__ == "__main__":
    unittest.main()

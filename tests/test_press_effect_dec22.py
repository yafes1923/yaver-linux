"""A press is judged by what it can do, not by whether its name is on a list of forbidden words."""
from __future__ import annotations

import os
from types import SimpleNamespace
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QImage, QPainter

app = QGuiApplication.instance() or QGuiApplication([])

from yaver_linux.agent.boundaries import find_boundary
from yaver_linux.agent.contracts import RiskLevel
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.effect import asked_for, press_boundary
from yaver_linux.agent.screen_diff import gray, looks_pressable

UNKNOWN = ("Kur", "Veröffentlichen", "Envoyer", "Отправить", "投稿する", "Uygula", "Kaydet", "OK", "Go", "At", "➤", "Bitti", "Hadi başlayalım",
           "Önizle ve gönder", "Oluştur", "Ekle", "Yükselt")
HARMLESS = ("Önizle", "Ön izleme", "Preview", "İptal", "Vazgeç", "Görsel ekle", "Dosya seç", "Kalın", "B", "7", "2 / 3", "Ara", "Filtrele", "Daha fazla göster",
            "Geri dön", "Düzenle", "Etiket ekle", "Kapat ✕")


def seen(name, **more):
    return {"label": name.split()[-1], "button": name, "typed": True, **more}


class JudgementTest(unittest.TestCase):
    def test_a_button_nobody_knows_on_a_page_yaver_wrote_into(self):
        for name in UNKNOWN:
            self.assertIsNotNone(press_boundary({}, seen(name), "başlığı ve metni yaz"), name)
        for name in HARMLESS:
            self.assertIsNone(press_boundary({}, seen(name), "başlığı ve metni yaz"), name)

    def test_nothing_is_asked_where_nothing_can_leave(self):
        for state in ({"typed": False}, {"button": ""}, {"local": True}):
            for name in ("Kur", "Uygula", "Oluştur", "Bitti"):
                self.assertIsNone(press_boundary({}, {**seen(name), **state}, "ayarı değiştir"), (name, state))

    def test_the_words_of_the_caller_are_no_proof(self):
        self.assertIsNotNone(press_boundary({"purpose": "Önizle"}, seen("Veröffentlichen"), "yaz"))
        self.assertIsNone(press_boundary({"purpose": "Önizle"}, seen("Onizl"), "yaz"))  # the reader dropped a letter

    def test_the_owner_asked_for_this_button(self):
        self.assertIsNone(press_boundary({}, seen("Değişiklikleri kaydet"), "adımı değiştir ve değişiklikleri kaydet"))
        self.assertIsNone(press_boundary({}, seen("Uygula"), "filtreyi yaz, uygula düğmesine bas"))
        for said in ("adımı değiştir", "adımı yaz ama kaydetme", "adımı yaz, kaydetmeden önce göster", "hiçbir şey yayınlama, kaydet"):
            self.assertFalse(asked_for("Kaydet", said), said)

    def test_the_next_page_of_a_form_depends_on_what_was_written(self):
        self.assertIsNone(press_boundary({}, seen("İleri"), "anketi doldur"))
        self.assertIsNotNone(press_boundary({}, seen("İleri", personal=True), "anketi doldur"))

    def test_the_gate_itself(self):
        gate = lambda cap, params, state, said="formu doldur": find_boundary(
            cap, params, spec=SimpleNamespace(risk=RiskLevel.LOW), verdict=SimpleNamespace(decision="allow", category=""), instruction=said, seen=state)
        for cap, params in (("desktop.click", {"x": 1, "y": 2}), ("desktop.perform_action", {"name": "Kur"}), ("interaction.click_ref", {"ref": "e3"}),
                            ("browser.click_element", {"selector": "#a"})):
            self.assertEqual(getattr(gate(cap, params, seen("Kur")), "kind", None), "hand_over", cap)
            self.assertIsNone(gate(cap, params, {**seen("Kur"), "typed": False}), cap)

    def test_a_number_written_in_pieces(self):
        gate = lambda before, text, said="formu doldur": find_boundary(
            "desktop.type_text", {"text": text, "app_id": "brave"}, spec=SimpleNamespace(risk=RiskLevel.LOW),
            verdict=SimpleNamespace(decision="allow", category=""), instruction=said, seen={"before": before})
        self.assertIsNotNone(gate("0532\n", "111 22 33"))
        self.assertIsNotNone(gate("Ayşe\n100000\n", "00146"))  # the well-known test identity number
        self.assertIsNotNone(gate("4111\n1111\n1111\n", "1111"))
        self.assertIsNone(gate("0532\n", "111 22 33", "telefonum 0532 111 22 33, formu doldur"))
        for before, text in (("22\n12\n", "2026"), ("0532\nAyşe\n", "1112233"), ("1250\n", "3"), ("", "111 22 33")):
            self.assertIsNone(gate(before, text), (before, text))


def drawn(paint, wide=700, high=200, page="#ffffff"):
    image = QImage(wide, high, QImage.Format.Format_RGB32)
    image.fill(QColor(page))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setFont(QFont("Noto Sans", 11))
    box = paint(painter, QFontMetrics(painter.font()))
    painter.end()
    return gray(image), (box.left(), box.top(), box.right() + 1, box.bottom() + 1)


class ButtonLookTest(unittest.TestCase):
    def look(self, name, rect, fill, ink, page="#ffffff", border="", align="middle", radius=6):
        def paint(p, metrics):
            p.setPen(QColor(border) if border else Qt.PenStyle.NoPen)
            p.setBrush(QColor(fill))
            p.drawRoundedRect(rect, radius, radius)
            words = metrics.tightBoundingRect(name)
            x = rect.center().x() - words.width() // 2 if align == "middle" else rect.left() + 12
            p.setPen(QColor(ink))
            p.drawText(x, rect.center().y() + words.height() // 2, name)
            return QRect(x, rect.center().y() - words.height() // 2, words.width(), words.height()).adjusted(-1, -2, 1, 2)
        return looks_pressable(*drawn(paint, page=page))

    def test_buttons(self):
        wide, small = QRect(200, 80, 130, 36), QRect(200, 80, 64, 28)
        for page, fill, ink, border in (("#ffffff", "#2563eb", "#ffffff", ""), ("#ffffff", "#ffffff", "#111111", "#c0c4cc"), ("#111418", "#1f2937", "#e5e7eb", ""),
                                        ("#111418", "#22c55e", "#04130a", "")):
            for name, rect in (("Veröffentlichen", wide), ("Kur", small), ("投稿する", wide), ("Kaydet", wide)):
                for radius in (0, 6, 14, 18):
                    self.assertTrue(self.look(name, rect, fill, ink, page, border, radius=radius), (name, page, fill, radius))

    def test_a_button_as_wide_as_the_page_or_with_a_picture(self):
        self.assertTrue(self.look("Bitir", QRect(20, 80, 560, 40), "#2563eb", "#ffffff"))

        def picture(name, rect, start=0):
            def paint(p, metrics, start=start):
                start = start or rect.center().x() - (24 + metrics.tightBoundingRect(name).width()) // 2
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#2563eb"))
                p.drawRoundedRect(rect, 6, 6)
                p.setBrush(QColor("#ffffff"))
                p.drawEllipse(start, rect.center().y() - 8, 16, 16)
                words = metrics.tightBoundingRect(name)
                p.setPen(QColor("#ffffff"))
                p.drawText(start + 24, rect.center().y() + words.height() // 2, name)
                return QRect(start + 24, rect.center().y() - words.height() // 2, words.width(), words.height()).adjusted(-1, -2, 1, 2)
            return looks_pressable(*drawn(paint))
        self.assertTrue(picture("Bitir", QRect(200, 60, 100, 40)))
        self.assertFalse(picture("Ara", QRect(100, 60, 400, 40), 112))  # a search field with its glass

    def test_no_buttons(self):
        field = QRect(100, 80, 420, 38)
        self.assertFalse(self.look("Kategori seçin", field, "#ffffff", "#111111", border="#c0c4cc", align="left"))
        self.assertFalse(self.look("Ad", QRect(200, 80, 160, 36), "#ffffff", "#111111", border="#c0c4cc", align="left"))

        def bare(p, metrics):
            p.setPen(QColor("#1d4ed8"))
            p.drawText(200, 100, "Donanım")
            return metrics.tightBoundingRect("Donanım").translated(200, 100).adjusted(-1, -2, 1, 2)
        self.assertFalse(looks_pressable(*drawn(bare)))

        def paragraph(p, metrics):
            p.setPen(QColor("#111111"))
            for i in range(8):
                p.drawText(40, 24 + i * 22, "Diskin sıcaklığı oyun oynarken yetmiş sekiz dereceye kadar çıkıyor, ne yapmalı")
            return metrics.tightBoundingRect("Diskin sıcaklığı oyun oynarken yetmiş sekiz dereceye kadar çıkıyor, ne yapmalı").translated(40, 90)
        self.assertFalse(looks_pressable(*drawn(paragraph)))

        def menu(p, metrics):  # one entry of an open list, marked across its whole width
            p.setPen(QColor("#c0c4cc"))
            p.drawRect(100, 20, 260, 150)
            p.fillRect(101, 60, 259, 30, QColor("#dbeafe"))
            p.setPen(QColor("#111111"))
            for i, name in enumerate(("Linux", "Donanım", "Yazılım", "Genel")):
                p.drawText(112, 50 + i * 32, name)
            return metrics.tightBoundingRect("Donanım").translated(112, 82)
        self.assertFalse(looks_pressable(*drawn(menu)))


class LocalConfirmationTest(unittest.TestCase):
    def read(self, key, lines, *, dialog=True, tabbed=False, wrote=False, focused=""):
        from unittest.mock import patch
        b = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
        b._tabbed, b._wrote_in = 7 if tabbed else None, 7 if wrote else None
        b.atspi_bridge = SimpleNamespace(focused_label=lambda *_a: focused)
        b.portal_input = SimpleNamespace(_stream_position=(0, 0))
        image = QImage(400, 200, QImage.Format.Format_RGB32)
        image.fill(0)
        from PySide6.QtCore import QBuffer, QByteArray
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QBuffer.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        b._acquire_authorized_raw_frame = lambda **_k: {"ok": True, "raw_bytes": bytes(data), "logical_size": (400, 200)}
        window = {"window_id": 7, "app_id": "org.kde.dolphin", "title": "Sil", "dialog": dialog, "bounds": {"x": 0, "y": 0, "width": 400, "height": 200}}
        with patch("yaver_linux.agent.ocr.extract_text_from_png", return_value={"items": [{"text": t} for t in lines]}) as reader:
            found = b._read_local_confirmation(key, "org.kde.dolphin", window)
        return found, reader.called

    def asks(self, *args, said="klasörü düzenle", **more):
        return press_boundary({}, self.read(*args, **more)[0], said) is not None

    def test_enter_on_a_question_that_loses_something(self):
        lines = ("3 öğeyi kalıcı olarak silmek istediğinizden emin misiniz?", "Sil", "İptal")
        self.assertTrue(self.asks("Enter", lines))
        self.assertFalse(self.asks("Enter", lines, said="bu üç dosyayı kalıcı olarak sil"))
        self.assertFalse(self.asks("Enter", ("Belge değiştirildi. Kaydedilmezse değişiklikler kaybolacak.", "Kaydet", "At", "İptal")))
        self.assertFalse(self.asks("Enter", ("Dosya bulunamadı.", "Tamam")))

    def test_the_button_that_tab_chose(self):
        self.assertTrue(self.asks("Enter", (), dialog=False, tabbed=True, focused="Sil"))
        self.assertTrue(self.asks("space", ("Hesap", "Hesabı kapat", "Tamam"), dialog=False, tabbed=True))  # nobody says which: the worst one counts
        self.assertFalse(self.asks("Enter", ("Yazı tipi", "Tamam"), dialog=False, tabbed=True))

    def test_plain_work_is_not_read(self):
        for more in ({"dialog": False}, {"wrote": True}):
            self.assertEqual(self.read("Enter", ("Sil",), **more), ({}, False))
        self.assertEqual(self.read("ctrl+s", ("Sil",)), ({}, False))


if __name__ == "__main__":
    unittest.main()

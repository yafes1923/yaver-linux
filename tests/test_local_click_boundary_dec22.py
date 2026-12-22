"""A coordinate click in any app is judged by what the screen and the program call the control, not by the model's words."""
from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest import mock

from yaver_linux.agent.boundaries import _pressed_boundary, _seen_boundary, find_boundary, text_at_point
from yaver_linux.agent.contracts import RiskLevel
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter


def _box(x0, x1, y0=10, y1=30):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


class TextUnderThePointTests(unittest.TestCase):
    def test_a_delete_phrase_is_read_whole_wherever_it_is_clicked(self):
        for line, points in (("Kalıcı olarak sil", (5, 60, 110)), ("Dosyayı sil", (5, 110)), ("Delete permanently", (5, 100)),
                             ("Satın al", (5, 110)), ("Çöpü boşalt", (5, 110))):
            for x in points:
                label = text_at_point([{"box": _box(0, 120), "text": line}], x, 20, button=True)
                self.assertIsNotNone(_pressed_boundary({}, {"label": label}, "pencereyi düzenle"), f"{line} @ {x}: {label!r}")

    def test_clearing_a_field_is_not_a_deletion(self):
        for line in ("Arama metnini sil", "Son karakteri sil", "Delete previous word"):
            for x in (5, 60, 115):
                label = text_at_point([{"box": _box(0, 120), "text": line}], x, 20, button=True)
                self.assertIsNone(_pressed_boundary({}, {"label": label}, ""), f"{line} @ {x}: {label!r}")

    def test_neighbouring_buttons_and_running_text_are_not_delete(self):
        merged = [{"box": _box(0, 200), "text": "Kes Kopyala Taşı Sil"}]
        for x in (5, 60, 130):
            self.assertIsNone(_pressed_boundary({}, {"label": text_at_point(merged, x, 20, button=True)}, ""))
        self.assertIsNotNone(_pressed_boundary({}, {"label": text_at_point(merged, 190, 20, button=True)}, ""))
        prose = [{"box": _box(0, 700), "text": "Bu belgede eski kayıtları nasıl sil komutuyla kaldıracağınızı anlatıyoruz"}]
        self.assertEqual(text_at_point(prose, 330, 20, button=True), "")


class LocalAppReaderTests(unittest.TestCase):
    def _backend(self, *, name="", items=(), app="org.kde.dolphin", frame_ok=True):
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        from PySide6.QtGui import QImage

        image = QImage(400, 300, QImage.Format.Format_RGB32)
        image.fill(0xFFEEEEEE)
        raw = QByteArray()
        buf = QBuffer(raw)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buf, "PNG")
        window = {"app_id": app, "title": "Pencere", "window_id": 7, "bounds": {"x": 50, "y": 40, "width": 300, "height": 200}}
        self.label_at = mock.Mock(return_value=name)
        self.ocr = mock.patch("yaver_linux.agent.ocr.extract_text_from_png", return_value={"items": list(items)})
        self.ocr.start()
        self.addCleanup(self.ocr.stop)
        return self._bind(window, raw, frame_ok)

    def _bind(self, window, raw, frame_ok):
        backend = mock.Mock()
        backend._resolve_target_app.side_effect = lambda a: a
        backend.focused_target.return_value = window
        backend.atspi_bridge.label_at = self.label_at
        backend._acquire_authorized_raw_frame.return_value = {
            "ok": frame_ok, "raw_bytes": bytes(raw), "logical_size": (400, 300), "monitor_pos": (10, 0)}
        backend._to_logical_xy.side_effect = lambda x, y, _s: (x, y)
        backend._live_element.return_value = ("Sil", "")
        backend.portal_input._stream_position = (10, 0)
        backend._question_around.side_effect = lambda *a: DesktopBackendAdapter._question_around(backend, *a)
        backend._read_local_control.side_effect = lambda *a: DesktopBackendAdapter._read_local_control(backend, *a)
        return backend

    def _judge(self, backend, params, *, asked="pencereyi büyüt", cap="desktop.click"):
        seen = DesktopBackendAdapter.read_click_target(backend, cap, params)
        spec = SimpleNamespace(risk=RiskLevel.MEDIUM, reversible=True, requires_approval_in_root=False)
        return find_boundary(cap, params, spec=spec, verdict=SimpleNamespace(category="", decision="allow", reason_tr=""),
                             instruction=asked, seen=seen)

    def test_unnamed_click_on_a_delete_button_is_asked(self):
        point = {"x": 100, "y": 90}
        found = self._judge(self._backend(name="Kalıcı olarak sil"), point)
        self.assertEqual(found.kind, "irreversible")
        self.assertEqual(self.label_at.call_args.args[2:], (60, 50))  # window coordinates, on a monitor that starts at x=10
        ocr_only = [{"box": _box(90, 170, 14, 34), "text": "Dosyayı sil"}]
        self.assertEqual(self._judge(self._backend(items=ocr_only), point).kind, "irreversible")

    def test_a_harmless_program_name_does_not_hide_what_the_screen_says(self):
        items = [{"box": _box(80, 180, 14, 34), "text": "Kalıcı olarak sil"}]
        self.assertEqual(self._judge(self._backend(name="Tamam", items=items), {"x": 100, "y": 90}).kind, "irreversible")

    def test_unnamed_click_on_send_in_a_mail_program_is_asked(self):
        for name in ("Gönder", "Şimdi gönder", "Send"):
            self.assertEqual(self._judge(self._backend(name=name, app="org.gnome.Geary"), {"x": 100, "y": 90}).kind, "publish", name)

    def test_simple_clicks_make_no_card(self):
        for name in ("Yeni klasör", "Kes", "Tamam", "Paylaş", "Gönderilenler", "Arama metnini sil", "Uygula", ""):
            self.assertIsNone(self._judge(self._backend(name=name), {"x": 100, "y": 90}), name)
        self.assertIsNone(self._judge(self._backend(name="Sil"), {"x": 100, "y": 90}, asked="şu dosyayı sil"))
        self.assertIsNone(self._judge(self._backend(frame_ok=False), {"x": 100, "y": 90}))
        self.assertIsNone(self._judge(self._backend(name="Sil"), {"x": 100, "y": 90, "button": "right"}))

    def test_element_index_without_a_name_is_read_too(self):
        found = self._judge(self._backend(), {"snapshot_id": "s", "element_index": 3}, cap="desktop.perform_action")
        self.assertEqual(found.kind, "irreversible")

    def test_reader_never_breaks_a_click(self):
        backend = self._backend()
        backend._to_logical_xy.side_effect = RuntimeError("kırpım yok")
        self.assertEqual(DesktopBackendAdapter.read_click_target(backend, "desktop.click", {"x": 1, "y": 1}), {})
        backend = self._backend(items=[{"box": _box(80, 180, 14, 34), "text": "Dosyayı sil"}])
        self.label_at.side_effect = RuntimeError("veri yolu yok")
        self.assertEqual(self._judge(backend, {"x": 100, "y": 90}).kind, "irreversible")


class SeenBoundaryTests(unittest.TestCase):
    def test_local_share_menu_is_free_and_web_share_is_not(self):
        self.assertIsNone(_seen_boundary({"label": "Paylaş", "local": True}, ""))
        self.assertIsNotNone(_seen_boundary({"label": "Paylaş"}, ""))
        self.assertIsNotNone(_seen_boundary({"label": "Send"}, ""))


if __name__ == "__main__":
    unittest.main()

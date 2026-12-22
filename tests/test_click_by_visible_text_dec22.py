"""Tıklama hedefi yazıyla verilir: yerini Yaver o anki ekranda bulur, belirsizse hiçbir yere basmaz."""
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from yaver_linux.agent.desktop_backend import DesktopBackendAdapter

WINDOW = {"window_id": 7, "app_id": "brave", "title": "Forum", "bounds": {"x": 0, "y": 0, "width": 800, "height": 600}}


def line(text, x, y, w=100, h=20, score=0.95):
    return {"text": text, "score": score, "box": [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]}


class Fake(DesktopBackendAdapter):
    def __init__(self, screens):
        self.screens, self.reads = list(screens), 0
        self.portal_session = SimpleNamespace(active=True, generation=1)
        self._last_observed_window_title = {}
        self.portal_input = SimpleNamespace(_stream_position=(0, 0))
        self._typed_pages, self._typed_text, self._typed_titles, self._typed_personal = {}, {}, {}, set()

    native_windows = False

    def _resolve_target_app(self, app_id=""):
        return app_id or "brave"

    def focused_target(self, *a, **k):
        return dict(WINDOW)

    def _read_window(self, window, cancel_event=None, only=None):
        self.reads += 1
        items = self.screens.pop(0) if len(self.screens) > 1 else self.screens[0]
        return items, lambda x, y, w, h: [int(x), int(y), int(w), int(h)], None

    def _sleep_cancelable(self, *a, **k):
        return True


class ByText(unittest.TestCase):
    def test_the_middle_of_the_text_is_the_place(self):
        got = Fake([[line("Ara", 100, 50, 40), line("Linux konuları", 100, 200)]]).click_target({"target_text": "Ara"})
        self.assertEqual((got["x"], got["y"], got["coordinate_space"]), (120, 60, "global"))

    def test_misread_turkish_letters_still_match(self):
        for seen, wanted in (("Yayimla", "Yayımla"), ("Degiştir", "Değiştir"), ("GÖRÜNTÜ", "Görüntü"), ("İPTAL", "iptal"), ("ISPARTA", "Isparta")):
            self.assertNotIn("error", Fake([[line(seen, 0, 0)]]).click_target({"target_text": wanted}, wait_ms=0), seen)

    def test_it_waits_until_the_text_is_there(self):
        b = Fake([[line("Yükleniyor", 0, 0)], [line("Yükleniyor", 0, 0)], [line("Gelişmiş arama", 10, 30)]])
        self.assertNotIn("error", b.click_target({"target_text": "Gelişmiş arama"}, wait_ms=5000))
        self.assertEqual(b.reads, 3)

    def test_two_places_mean_no_click_and_both_are_named(self):
        got = Fake([[line("Sil", 10, 10, 30), line("Sil", 10, 90, 30)]]).click_target({"target_text": "Sil"}, wait_ms=0)
        self.assertIn("2 yerde", got["error"])
        self.assertIn("25,20", got["error"])

    def test_text_that_is_not_there_is_an_error(self):
        self.assertIn("görünmüyor", Fake([[line("Ana sayfa", 0, 0)]]).click_target({"target_text": "Ara"}, wait_ms=0)["error"])

    def test_a_click_without_any_target_does_nothing(self):
        self.assertIn("error", Fake([[]]).click_target({"button": "left"}))
        self.assertEqual(Fake([[]]).click_target({"x": 1, "y": 2}), {"x": 1, "y": 2})

    def test_only_the_change_is_sent_the_second_time(self):
        b = Fake([[line("Başlık", 0, 0), line("Ara", 0, 40)], [line("Başlık", 0, 0), line("3 sonuç", 0, 80)]])
        self.assertEqual(b.visible_text(), ["50,10 Başlık", "50,50 Ara"])
        self.assertEqual(b.visible_text(only_new=True), ["50,90 3 sonuç"])

    def test_nothing_is_read_when_the_screen_is_not_shared_or_the_window_is_private(self):
        b = Fake([[line("Bakiye", 0, 0)]])
        b.portal_session.active = False
        self.assertEqual(b.visible_text(), [])
        b.portal_session.active = True
        with mock.patch("yaver_linux.safety_constitution.is_sensitive_or_financial_window", return_value=(True, "")):
            self.assertEqual(b.visible_text(), [])
        self.assertEqual(b.reads, 0)

    def test_a_batch_stops_at_the_step_whose_target_is_missing(self):
        b = Fake([[line("Ana sayfa", 0, 0)]])
        b.portal_click = mock.Mock(return_value={"ok": True, "verified": True})
        b.portal_type_text = mock.Mock(return_value={"ok": True, "verified": True})
        with mock.patch("yaver_linux.agent.desktop_backend.DesktopInputLease", mock.MagicMock()):
            got = b.portal_run_batch(steps=[{"action": "click", "args": {"target_text": "Ara", "timeout_ms": 120}},
                                            {"action": "type_text", "args": {"text": "linux"}}], cancel_event=threading.Event())
        self.assertFalse(got["ok"])
        b.portal_click.assert_not_called()
        b.portal_type_text.assert_not_called()

    def test_new_words_from_the_user_stop_the_chain_after_the_current_step(self):
        b = Fake([[line("Ara", 0, 0)]])
        b.portal_press_key = mock.Mock(side_effect=lambda **k: (b.user_spoke(), {"ok": True, "verified": True})[1])
        b.read_click_target = lambda *a: {}
        with mock.patch("yaver_linux.agent.desktop_backend.DesktopInputLease", mock.MagicMock()):
            got = b.portal_run_batch(steps=[{"action": "press_key", "args": {"key": "tab"}}] * 3)
        self.assertEqual(b.portal_press_key.call_count, 1)
        self.assertIn("kalan 2 adım", got["steps"][-1]["error"])

    def test_a_named_publish_button_is_judged_by_its_name_even_when_unread(self):
        b = Fake([[line("Ana sayfa", 0, 0)]])
        b.click_target = lambda p, **k: {"error": "yok"}
        self.assertEqual(b.read_click_target("desktop.click", {"app_id": "brave", "target_text": "Konuyu gönder"})["label"], "Konuyu gönder")


if __name__ == "__main__":
    unittest.main()

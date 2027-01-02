"""Jan 2 audit: a reply must not go out unasked, and "vazgeç" must end the task it is said about."""
from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from yaver_linux.agent import boundaries as B

PREPARE = "bu konuya bir cevap hazırla ama gönderme"


class ReplyButtonTests(unittest.TestCase):
    def test_a_reply_button_asks_when_nobody_asked_for_a_reply(self):
        for label in ("Yanıtla", "Cevapla", "Cevap yaz", "Yorum yap", "Mesaj at", "Reply", "Comment", "Post", "Share", "Submit", "Yan\u200bıtla"):
            self.assertIsNotNone(B._seen_boundary({"label": label}, PREPARE), label)
            self.assertIsNotNone(B._browser_boundary("browser.click_element", {"selector": "#btn-3", "label": label}, "konuyu oku"), label)

    def test_a_requested_private_message_needs_no_question_a_public_post_one(self):
        self.assertIsNone(B._seen_boundary({"label": "Mesaj at"}, "Ali'ye merhaba diye mesaj gönder"))
        self.assertIsNotNone(B._seen_boundary({"label": "Yorum yap"}, "bu videoya güzel olmuş diye yorum yap"))

    def test_other_controls_stay_free(self):
        for label in ("Yanıtlar", "Yorumlar (12)", "Posts", "Son mesajlar", "Yorumları göster", "Shared files", "Ara"):
            self.assertIsNone(B._seen_boundary({"label": label}, "konuyu oku"), label)
        self.assertIsNone(B._seen_boundary({"label": "Share", "local": True}, "resmi aç"))  # a menu of a local program
        self.assertIsNone(B._browser_boundary("browser.click_element", {"selector": ".post-title a", "label": "Kurulum rehberi"}, "konuyu oku"))

    def test_the_two_words_of_a_button_are_read_together(self):
        line = [{"text": "Yorum yap", "box": [[100, 100], [200, 100], [200, 120], [100, 120]]}]
        self.assertEqual([B.text_at_point(line, x, 110) for x in (110, 190)], ["Yorum yap"] * 2)


class CancelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from yaver_linux.controller import Controller
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.c = Controller(Path(folder.name), auto_connect=False)
        self.addCleanup(self.c.close)
        self.engine = self.c._desktop_engine

    def warm(self):
        running = mock.patch.object(type(self.engine), "running", new_callable=mock.PropertyMock, return_value=True)
        running.start(); self.addCleanup(running.stop)

    def test_a_given_up_task_does_not_come_back_with_the_next_message(self):
        self.warm()
        self.engine._last_question = {"initial_request": "dosyaları sil", "question": "Hangisi?", "asked_at": time.monotonic()}
        with mock.patch.object(self.c, "_dispatch_desktop_engine_task") as started:
            self.assertTrue(self.c.sendMessage("vazgeç"))
            self.assertIn("iptal edildi", self.c._messages[-1]["text"])
            self.assertIsNone(self.engine.get_pending_question())
        started.assert_not_called()

    def test_a_warm_idle_engine_does_not_swallow_the_cancellation_of_the_chat(self):
        self.warm()
        self.c._busy = True
        try:
            with mock.patch.object(self.c, "_cancel_active_turn", return_value="confirmed") as cancelled:
                self.assertTrue(self.c.sendMessage("iptal"))
            cancelled.assert_called_once()
        finally:
            self.c._busy = False

    def _stop_with_package(self, cancellable):
        package = SimpleNamespace(busy=True, active=True, cancel=mock.Mock(return_value=cancellable))
        kept, self.c._packages = self.c._packages, package
        self.engine._busy = True
        try:
            with mock.patch.object(self.engine, "stop") as stop:
                return self.c._cancel_active_turn(keep_voice_session=True, reason="ui_stop_response"), stop.called
        finally:
            self.engine._busy = False
            self.c._packages = kept

    def test_stop_reaches_the_desktop_task_while_a_package_is_installed(self):
        self.assertEqual(self._stop_with_package(False), ("non_cancellable_package", True))

    def test_planning_a_package_is_no_reason_to_refuse_the_stop(self):
        outcome, stopped = self._stop_with_package(True)
        self.assertNotEqual(outcome, "non_cancellable_package")
        self.assertTrue(stopped)


if __name__ == "__main__":
    unittest.main()

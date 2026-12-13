"""Yönlendir (2026-12-12): a mid-task instruction is never silently dropped.

Root cause: only Codex `turn/steer` was supported. When steering was unavailable (ACP/OpenAI API, the gap
between continuation rounds, or a refused steer) a message that did not start with a fixed cue word fell
through to the busy check and was rejected without any feedback.
"""
import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QCoreApplication


class RedirectTests(unittest.TestCase):
    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        self._td = tempfile.TemporaryDirectory(prefix="jarvis-redir-")
        from yaver_linux.controller import Controller
        self.c = Controller(Path(self._td.name), auto_connect=False)
        c = self.c
        c._busy = True
        c._turn_id = "turn-1"
        c._turn_query = "Techolay için Linux rehberi taslağı hazırla"
        c._messages.append({"role": "user", "text": c._turn_query, "time": "", "status": "", "turn_id": "turn-1"})
        c._messages.append({"role": "assistant", "text": "", "time": "", "status": "Yanıt bekleniyor", "turn_id": "turn-1"})
        c._assistant_index = len(c._messages) - 1
        self.cancelled = []
        self.resumed = []
        c._cancel_active_turn = lambda **kw: self.cancelled.append(kw)
        c._resume_redirection = lambda text, scope, deadline: self.resumed.append(text)

    def tearDown(self):
        self.c.close()
        self._td.cleanup()

    def test_redirect_available_without_native_steering(self):
        self.c._native_turn_id = ""
        self.assertTrue(self.c.canRedirectTurn)

    def test_plain_instruction_without_cue_word_is_applied_not_dropped(self):
        self.c._native_turn_id = ""
        self.assertTrue(self.c.sendMessage("görselleri eşit boyutta yap ve kaynak bağlantısı ekle"))
        self.assertEqual(self.cancelled[0].get("reason"), "user_redirect")
        self.assertEqual(self.resumed, ["görselleri eşit boyutta yap ve kaynak bağlantısı ekle"])

    def test_refused_steer_falls_back_to_redirect(self):
        c = self.c
        c._native_turn_id = c._turn_id
        from unittest import mock
        steered = []
        c.provider.steer_turn = lambda *a, **k: steered.append(a) or False
        with mock.patch.object(type(c._runtime), "active", new_callable=mock.PropertyMock, return_value=True):
            self.assertTrue(c.sendMessage("başlığa yıl ekle"))
        self.assertEqual(len(steered), 1, "native steering is tried first")
        self.assertEqual(self.resumed, ["başlığa yıl ekle"])


if __name__ == "__main__":
    unittest.main()

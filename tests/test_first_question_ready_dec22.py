"""Açılıştaki ilk soru beklemez (2026-12-22): kotası dolu kayıtlı sağlayıcı yerine kullanılabilir abonelik önceden
bağlanır; bağlanırken yazılan ikinci mesaj kaybolmaz."""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication


class FirstQuestionTests(unittest.TestCase):
    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        td = tempfile.TemporaryDirectory(prefix="yaver-ilk-")
        self.addCleanup(td.cleanup)
        from yaver_linux.controller import Controller
        self.c = c = Controller(Path(td.name), auto_connect=False)
        self.addCleanup(c.close)
        self.routed = []
        self.wall = (True, {"reset_ts": time.time() + 9999})
        c._current_provider_quota_wall = lambda: self.wall
        c._preroute_exhausted_provider = lambda: self.routed.append(1)

    def choice(self, target):
        self.c._quota_fallback_choice = lambda *a: SimpleNamespace(target_provider=target) if target else None

    def test_available_subscription_is_connected_before_the_first_question(self):
        self.choice("codex")
        self.c._prewarm_available_subscription()
        self.assertEqual(self.routed, [1])

    def test_paid_api_is_never_opened_ahead_of_a_question(self):
        for target in ("openai_api", None):
            self.choice(target)
            self.c._prewarm_available_subscription()
        self.assertEqual(self.routed, [])

    def test_nothing_happens_while_quota_remains_or_work_runs(self):
        self.choice("codex")
        self.wall = (False, {})
        self.c._prewarm_available_subscription()
        self.wall = (True, {})
        self.c._busy = True
        self.c._prewarm_available_subscription()
        self.c._busy = False
        self.assertEqual(self.routed, [])

    def waiting(self):
        c = self.c
        c._messages[:] = [{"role": "user", "text": "Fork nedir?", "time": "", "status": ""},
                          {"role": "assistant", "text": "", "time": "", "status": "Sağlayıcıya bağlanılıyor", "turn_id": "defer-1"}]
        c._deferred_typed_command = ("Fork nedir?", c._conversation_id, c.provider, c._mode)

    def test_second_message_joins_the_waiting_question(self):
        self.waiting()
        self.assertTrue(self.c.sendMessage("Peki pull request nedir?"))
        self.assertEqual(self.c._deferred_typed_command[0], "Fork nedir?\nPeki pull request nedir?")
        self.assertEqual(self.c._messages[0]["text"], self.c._deferred_typed_command[0])
        self.assertEqual(len(self.c._messages), 2)

    def test_cancel_word_is_not_appended(self):
        self.waiting()
        self.c.sendMessage("iptal")
        self.assertNotIn("iptal", str(self.c._messages[0]["text"]))


if __name__ == "__main__":
    unittest.main()

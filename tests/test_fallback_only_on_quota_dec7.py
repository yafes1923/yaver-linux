"""Owner report (Dec 7): "Kota olmasına rağmen ChatGPT'yi kullanmayıp Gemini'ye geçti."

The setting reads "Kota dolunca otomatik yedek sağlayıcıya geç", but a transient Codex throttle
(HTTP 429 / "too many requests" -> model_rate_limit) also switched the conversation to Gemini, and with no
server reset time the return to Codex then waited the full 10-minute cooldown although the subscription
quota was available. Only a real quota failure (model_quota) may switch providers automatically.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

app = QCoreApplication.instance() or QGuiApplication([])


class FallbackOnlyOnQuotaTests(unittest.TestCase):
    def setUp(self):
        from yaver_linux.controller import Controller
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.ctrl = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
        self.ctrl.preferences.set(chatProvider="codex", autoFallbackEnabled=True)
        c = self.ctrl
        c._messages = [{"role": "user", "text": "selam"}, {"role": "assistant", "text": ""}]
        c._assistant_index = 1
        c._busy = True
        c._turn_id = "t1"
        c._turn_requested_provider = "t1"

    def tearDown(self):
        self.ctrl.close()
        self.tmp.cleanup()

    def _fail(self, category, message):
        self.ctrl.provider.failure_category = category
        with patch.object(type(self.ctrl), "_try_auto_fallback", return_value=True) as fb:
            self.ctrl._provider_error(message)
        return fb

    def test_transient_rate_limit_does_not_switch_provider(self):
        fb = self._fail("model_rate_limit", "Model sağlayıcısının istek hız sınırına ulaşıldı.")
        fb.assert_not_called()
        self.assertEqual(self.ctrl._chat_provider, "codex")

    def test_real_quota_failure_still_switches(self):
        fb = self._fail("model_quota", "Yapay zekâ modelinin kullanım sınırına ulaşıldı.")
        fb.assert_called_once()


if __name__ == "__main__":
    unittest.main()

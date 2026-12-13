"""An inline ACP quota banner is a quota failure even when the prompt result carries a usage block.

Root cause (2026-12-13, live owner profile, agy v1.5.30): Gemini answered a THT forum turn with only
"⚠ Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 1h24m2s." and a
`usage` object. `_prompt_completed` treated the banner as a quota failure only when `usage` was missing, so the raw
English banner became the reply, the turn was marked completed and the opt-in provider fallback never ran.
"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider

BANNER = "⚠ Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 1h24m2s."


def _chunk(text):
    return {"jsonrpc": "2.0", "method": "session/update",
            "params": {"sessionId": "sid-1", "update": {"sessionUpdate": "agent_message_chunk",
                                                         "content": {"type": "text", "text": text}}}}


class InlineQuotaWithUsageTests(unittest.TestCase):
    def _provider(self):
        prov = AntigravityAcpProvider()
        prov.ready = True
        prov.authenticated = True
        prov.session_id = "sid-1"
        prov.busy = True
        prov.configured_model = "gemini-4-hydrogen-medium"
        self.deltas, self.completed, self.errors = [], [], []
        prov.delta.connect(self.deltas.append)
        prov.completed.connect(self.completed.append)
        prov.error.connect(self.errors.append)
        self.addCleanup(prov.close)
        return prov

    def test_banner_only_turn_with_usage_is_a_quota_failure(self):
        prov = self._provider()
        prov._dispatch(_chunk(BANNER))
        prov._prompt_completed({"stopReason": "end_turn", "usage": {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0}})
        self.assertEqual(prov.failure_category, "model_quota")
        self.assertNotIn("completed", self.completed)
        self.assertFalse(any("Individual quota" in d for d in self.deltas))
        self.assertTrue(prov.active_model_quota_info("gemini-4-hydrogen-medium"))

    def test_banner_only_turn_with_nonzero_usage_is_still_a_quota_failure(self):
        prov = self._provider()
        prov._dispatch(_chunk(BANNER))
        prov._prompt_completed({"stopReason": "end_turn", "usage": {"totalTokens": 5321}})
        self.assertEqual(prov.failure_category, "model_quota")
        self.assertNotIn("completed", self.completed)

    def test_real_answer_mentioning_quota_is_not_a_failure(self):
        prov = self._provider()
        prov._dispatch(_chunk("Disk kotası (quota reached uyarısı) için `quota -s` komutunu kullan."))
        prov._prompt_completed({"stopReason": "end_turn", "usage": {"totalTokens": 900}})
        self.assertEqual(self.completed, ["completed"])
        self.assertNotEqual(prov.failure_category, "model_quota")



class QuotaFailureOrderFallbackTests(unittest.TestCase):
    """Providers emit completed("failed") before error(...): the fallback must not depend on the error arriving first."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtGui import QGuiApplication
        self.app = QCoreApplication.instance() or QGuiApplication([])
        from yaver_linux.controller import Controller
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.ctrl = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
        self.ctrl.preferences.set(chatProvider="antigravity_acp", autoFallbackEnabled=True)
        c = self.ctrl
        c._messages = [{"role": "user", "text": "THT taslağına devam et"}, {"role": "assistant", "text": ""}]
        c._assistant_index = 1
        c._busy = True
        c._turn_id = "t1"
        c._turn_requested_provider = "t1"
        c._turn_query = "THT taslağına devam et"

    def tearDown(self):
        self.ctrl.close()
        self.tmp.cleanup()

    def test_failed_completion_with_quota_category_switches_provider(self):
        from unittest.mock import patch
        self.ctrl.provider.failure_category = "model_quota"
        self.ctrl.provider.last_failure = "Gemini kullanım sınırına ulaşıldı."
        with patch.object(type(self.ctrl), "_try_auto_fallback", return_value=True) as fb:
            self.ctrl._completed("failed")
        fb.assert_called_once()
        self.assertNotEqual(self.ctrl._messages[1].get("status"), "failed")

    def test_other_failures_finish_the_turn(self):
        from unittest.mock import patch
        self.ctrl.provider.failure_category = "provider_error"
        with patch.object(type(self.ctrl), "_try_auto_fallback", return_value=True) as fb:
            self.ctrl._completed("failed")
        fb.assert_not_called()


if __name__ == "__main__":
    unittest.main()

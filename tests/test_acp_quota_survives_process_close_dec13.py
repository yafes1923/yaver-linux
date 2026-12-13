"""A known Gemini quota reset time survives the ACP process closing (2026-12-13 17:57 live owner run).

Root cause: after a quota fallback the idle ACP process is closed; `_reset_state` cleared `_model_quota_limits`,
so `can_return_to_preferred` saw no limit once the 10-minute cooldown passed and Yaver returned to Gemini 23
minutes before the announced 18:20 reset, hit the quota again and fell back to Codex a second time. The limit is
an account/model fact: only sign-out or an account change clears it; an expired entry still lapses on its own.
"""
import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider
from yaver_linux.providers.fallback import can_return_to_preferred

MID = "gemini-4-hydrogen-medium"


class AcpQuotaSurvivesCloseTests(unittest.TestCase):
    def _provider(self, until):
        prov = AntigravityAcpProvider()
        prov.configured_model = MID
        prov._model_quota_limits[MID] = {"model_id": MID, "reset_ts": until}
        self.addCleanup(prov.close)
        return prov

    def _can_return(self, prov):
        return can_return_to_preferred(
            "antigravity_acp", manual_disconnect={}, codex_available=True, codex_provider=None,
            acp_available=True, acp_provider=prov, acp_model=MID)[0]

    def test_process_close_keeps_future_reset(self):
        prov = self._provider(time.time() + 1380)
        prov._reset_state()
        self.assertIn(MID, prov._model_quota_limits)
        self.assertFalse(self._can_return(prov))

    def test_account_invalidation_still_clears(self):
        prov = self._provider(time.time() + 1380)
        prov.invalidate_account_caches()
        self.assertTrue(self._can_return(prov))

    def test_expired_limit_allows_return(self):
        prov = self._provider(time.time() - 5)
        prov._reset_state()
        self.assertTrue(self._can_return(prov))
        self.assertIsNone(prov.active_model_quota_info(MID))


if __name__ == "__main__":
    unittest.main()

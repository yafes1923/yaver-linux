"""The provider's word decides whether quota is left, not a rounded percentage or an old refusal.

2026-12-22: Codex reported 100 % used together with `ordinaryUsageAllowed: true`; Yaver never used what was left. Gemini still had
2 % for the week, but one refusal closed it for five days."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from yaver_linux.providers.codex import CodexProvider
from yaver_linux.providers.fallback import is_acp_gemini_quota_exhausted, is_codex_quota_exhausted
from yaver_linux.providers.quota_state import ProviderQuotaLedger

WEEK = time.time() + 5 * 86400


def snapshot(week, allowed=True, reached=None):
    return {"ordinaryUsageAllowed": allowed, "rateLimits": {
        "primary": {"usedPercent": 1, "windowDurationMins": 300, "resetsAt": time.time() + 9000},
        "secondary": {"usedPercent": week, "windowDurationMins": 10080, "resetsAt": WEEK}, "rateLimitReachedType": reached}}


class CodexTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.codex = CodexProvider()
        self.addCleanup(self.codex.deleteLater)
        self.codex.quota_ledger = self.ledger = ProviderQuotaLedger(Path(folder.name) / "q.json")

    def spent(self):
        return is_codex_quota_exhausted(self.codex)[0]

    def test_a_rounded_hundred_is_no_wall_while_the_server_allows_use(self):
        self.ledger.mark_exhausted("codex", reset_ts=WEEK, source="snapshot")  # what an earlier version wrote
        self.codex._quota(snapshot(100))
        self.assertFalse(self.spent())

    def test_a_notice_without_the_verdict_asks_for_it(self):
        asked = []
        self.codex._request = lambda method, *_a, **_k: asked.append(method)
        self.codex._dispatch({"method": "account/rateLimits/updated", "params": {"rateLimits": snapshot(100)["rateLimits"]}})
        self.assertEqual((asked, self.spent()), (["account/rateLimits/read"], False))
        self.codex._dispatch({"method": "account/rateLimits/updated", "params": {"rateLimits": snapshot(100, reached="rate_limit_reached")["rateLimits"]}})
        self.assertTrue(self.spent())

    def test_what_the_server_forbids_is_a_wall(self):
        for data in (snapshot(100, allowed=False), snapshot(97, reached="rate_limit_reached"), snapshot(100, allowed=None)):
            self.codex._quota(snapshot(10))
            self.codex._quota(data)
            self.assertTrue(self.spent(), data)

    def test_a_refused_request_is_not_repeated_because_of_the_same_words(self):
        self.ledger.mark_exhausted("codex", reset_ts=WEEK, source="turn")
        self.codex._quota(snapshot(100))
        self.assertTrue(self.spent())
        self.codex._quota(snapshot(0))  # a new week
        self.assertFalse(self.spent())


class GeminiTest(unittest.TestCase):
    def test_a_refusal_holds_an_hour_while_quota_is_left(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = ProviderQuotaLedger(Path(folder) / "q.json")
            ledger.mark_exhausted("antigravity_acp", reset_ts=WEEK)
            left = {"gemini-5h": {"remaining_pct": 95}, "gemini-weekly": {"remaining_pct": 2}}
            agy = SimpleNamespace(quota_ledger=ledger, quota_left=lambda: left, _model_quota_limits={
                "gemini-4-hydrogen-medium": {"reset_ts": WEEK, "recorded_at": time.time()}})
            spent = lambda later: is_acp_gemini_quota_exhausted(agy, "gemini-4-hydrogen-medium", now=time.time() + later)[0]
            self.assertTrue(spent(600))
            self.assertFalse(spent(3700))
            left["gemini-weekly"]["remaining_pct"] = 0
            self.assertTrue(spent(3700))
            agy.quota_left = lambda: None  # nothing known: the refusal stands
            self.assertTrue(spent(3700))

    def test_the_real_provider_says_what_is_left(self):
        from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider
        agy = AntigravityAcpProvider()
        self.addCleanup(agy.deleteLater)
        self.assertIsNone(agy.quota_left())
        with tempfile.TemporaryDirectory() as folder:
            agy.quota_ledger = ProviderQuotaLedger(Path(folder) / "q.json")
            agy._quota_read_at = time.time()

            def spent(week):
                agy._quota_buckets = {"gemini-5h": {"remaining_fraction": .95, "reset_in_seconds": 1800},
                                      "gemini-weekly": {"remaining_fraction": week, "reset_in_seconds": 400000}}
                return is_acp_gemini_quota_exhausted(agy, "gemini-4-hydrogen-medium")[0]
            self.assertFalse(spent(.02))
            self.assertFalse(spent(.003))  # less than one percent is not nothing
            self.assertTrue(spent(0))


if __name__ == "__main__":
    unittest.main()

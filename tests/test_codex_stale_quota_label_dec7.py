"""Codex must not stay "quota limited" after the server says usage is allowed (owner report, Dec 7).

Settings showed "Bağlı · Model kotası sınırlı" next to "5 saat: %100 kalan · Haftalık: %12 kalan":
a failed turn left failure_category='model_quota', and the fresh account/rateLimits/read issued right
after the failure (which said usage is allowed) never cleared it. is_codex_quota_exhausted() read the
same sticky flag first, so scheduled tasks could be deferred as "kota tükendi" too.
"""
import os
import unittest

if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QGuiApplication

from yaver_linux.providers.codex import CodexProvider
from yaver_linux.providers.fallback import is_codex_quota_exhausted

app = QCoreApplication.instance() or QGuiApplication([])


def _snapshot(primary_used, secondary_used, *, allowed=True, reached_type=None, by_id=None):
    """Shape of the real Codex 0.174 account/rateLimits/read result (identifiers removed)."""
    limits = {
        "limitId": "codex", "limitName": None, "normalModelSlug": None,
        "primary": {"usedPercent": primary_used, "windowDurationMins": 300, "resetsAt": 1796655748},
        "secondary": {"usedPercent": secondary_used, "windowDurationMins": 10080, "resetsAt": 1796896504},
        "credits": {"hasCredits": False, "unlimited": False, "balance": "0"},
        "individualLimit": None, "spendControlReached": False, "planType": "plus",
        "rateLimitReachedType": reached_type,
    }
    return {
        "ordinaryUsageAllowed": allowed,
        "rateLimits": limits,
        "rateLimitsByLimitId": by_id if by_id is not None else {"codex": dict(limits)},
        "rateLimitResetCredits": {"availableCount": 0, "credits": []},
        "rateLimitUpsell": None,
    }


class StaleCodexQuotaTests(unittest.TestCase):
    def setUp(self):
        self.p = CodexProvider()

    def test_fresh_snapshot_with_usage_allowed_clears_sticky_quota_failure(self):
        self.p.failure_category = "model_quota"
        self.p._quota(_snapshot(0, 88))
        self.assertEqual(self.p.failure_category, "")
        self.assertFalse(self.p._quota_exhausted)
        self.assertEqual(is_codex_quota_exhausted(self.p, now=1796600000), (False, ""))
        self.assertIn("Haftalık: %12 kalan", self.p._quota_remaining_summary)

    def test_exhausted_snapshot_keeps_the_failure_and_reports_exhaustion(self):
        self.p.failure_category = "model_quota"
        self.p._quota(_snapshot(1, 100, allowed=False, reached_type="rate_limit_reached"))
        self.assertEqual(self.p.failure_category, "model_quota")
        self.assertTrue(is_codex_quota_exhausted(self.p, now=1796600000)[0])

    def test_server_exhaustion_is_seen_without_a_failed_turn(self):
        # Read at connect time: weekly window used up, no turn has failed yet.
        self.p._quota(_snapshot(1, 100, allowed=False, reached_type="rate_limit_reached"))
        self.assertEqual(self.p.failure_category, "")
        self.assertTrue(is_codex_quota_exhausted(self.p, now=1796600000)[0])
        # Once the server's reset time has passed the cached snapshot no longer blocks.
        self.assertFalse(is_codex_quota_exhausted(self.p, now=1796896504 + 1)[0])

    def test_another_reached_limit_bucket_is_not_cleared(self):
        other = {"limitId": "codex_other", "normalModelSlug": "gpt-x",
                 "primary": {"usedPercent": 100, "windowDurationMins": 300, "resetsAt": 1796655748},
                 "rateLimitReachedType": "rate_limit_reached"}
        snap = _snapshot(0, 88)
        snap["rateLimitsByLimitId"]["codex_other"] = other
        self.p.failure_category = "model_quota"
        self.p._quota(snap)
        self.assertEqual(self.p.failure_category, "model_quota")

    def test_a_refusal_stays_recorded_while_the_limit_of_its_model_is_used_up(self):
        from unittest import mock
        for source, reached, kept in (("chat", 100, True), ("chat", 20, False), ("snapshot", 100, False)):
            ledger = mock.Mock(is_exhausted=lambda _p, source=source: (True, {"source": source}))
            snap = _snapshot(0, 88)
            snap["rateLimitsByLimitId"]["codex_other"] = {"primary": {"usedPercent": reached}}
            with mock.patch("yaver_linux.providers.quota_state.provider_ledger", lambda _p: ledger):
                self.p._quota(snap)
            self.assertEqual(ledger.clear.called, not kept, (source, reached))

    def test_other_failure_categories_are_untouched(self):
        self.p.failure_category = "network"
        self.p._quota(_snapshot(0, 88))
        self.assertEqual(self.p.failure_category, "network")


if __name__ == "__main__":
    unittest.main()


class StaleQuotaErrorOnAccountCardTests(unittest.TestCase):
    """Live GUI (Dec 7): after a quota failure the account card kept the red "kullanım sınırına ulaşıldı"
    line under "5 saat: %99 kalan · Haftalık: %12 kalan" although the server said usage is allowed."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from yaver_linux.controller import Controller
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.ctrl = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
        self.ctrl.preferences.set(chatProvider="codex", autoFallbackEnabled=False)
        self.p = self.ctrl.provider

    def tearDown(self):
        self.ctrl.close()
        self.tmp.cleanup()

    def _quota_failure(self):
        from yaver_linux.providers.failure import model_failure
        self.p.failure_category, msg = model_failure({"codexErrorInfo": "usageLimitExceeded"})
        self.ctrl._provider_error(msg)
        self.assertIn("kullanım sınırına", self.ctrl.errorMessage)

    def test_fresh_usable_snapshot_clears_the_quota_error_line(self):
        self._quota_failure()
        self.p._quota(_snapshot(1, 88))
        self.assertEqual(self.ctrl.errorMessage, "")

    def test_fresh_usable_snapshot_retires_the_switch_offer_banner(self):
        self._quota_failure()
        self.ctrl._quota_fallback_offer = "ChatGPT (Codex) kullanım sınırına ulaşıldı. İstersen ..."
        self.p._quota(_snapshot(1, 88))
        self.assertEqual(self.ctrl._quota_fallback_offer, "")

    def test_exhausted_snapshot_keeps_the_switch_offer_banner(self):
        self._quota_failure()
        self.ctrl._quota_fallback_offer = "ChatGPT (Codex) kullanım sınırına ulaşıldı. İstersen ..."
        self.p._quota(_snapshot(1, 100, allowed=False, reached_type="rate_limit_reached"))
        self.assertTrue(self.ctrl._quota_fallback_offer)

    def test_disconnect_label_without_a_snapshot_keeps_the_banner_and_error(self):
        self._quota_failure()
        self.ctrl._quota_fallback_offer = "ChatGPT (Codex) kullanım sınırına ulaşıldı. İstersen ..."
        self.p.failure_category = ""
        self.p._quota_exhausted = False
        self.p._quota_remaining_summary = ""
        self.p.quotaChanged.emit("Kota bilgisi bağlantıdan sonra gösterilir")
        self.assertTrue(self.ctrl._quota_fallback_offer)
        self.assertIn("kullanım sınırına", self.ctrl.errorMessage)

    def test_exhausted_snapshot_keeps_the_quota_error_line(self):
        self._quota_failure()
        self.p._quota(_snapshot(1, 100, allowed=False, reached_type="rate_limit_reached"))
        self.assertIn("kullanım sınırına", self.ctrl.errorMessage)

    def test_non_quota_error_is_not_cleared_by_a_quota_snapshot(self):
        self.p.failure_category = "network"
        self.ctrl._provider_error("Ağ bağlantısı kurulamadı.")
        self.p._quota(_snapshot(1, 88))
        self.assertEqual(self.ctrl.errorMessage, "Ağ bağlantısı kurulamadı.")

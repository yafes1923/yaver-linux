"""A failed or held-back security source must be visible and retried soon (2026-12-19)."""
import json
import tempfile
import time
import unittest
from pathlib import Path

from yaver_linux.agent import guardian_feeds as gf
from yaver_linux.central_update_providers import inspect_guardian_feeds_component

ARCH = json.dumps([{"name": "AVG-1", "packages": ["x"], "status": "Vulnerable", "severity": "High", "type": "t",
                    "affected": "1", "fixed": None, "issues": ["CVE-2026-1"]}] * 60).encode()
KEV = json.dumps({"title": "k", "catalogVersion": "2026.12.18", "dateReleased": "2026-12-18T00:00:00Z", "count": 1, "vulnerabilities": [
    {"cveID": f"CVE-2026-{1000 + n}", "vendorProject": "v", "product": "p", "vulnerabilityName": "n", "dateAdded": "2026-12-18",
     "shortDescription": "s", "requiredAction": "r", "dueDate": "2026-12-30", "knownRansomwareCampaignUse": "Unknown"} for n in range(200)]}).encode()


class FeedFreshness(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.kev_ok = False
        self.mgr = gf.GuardianFeedManager(self.dir, fetch_fn=self.fetch)
        self.mgr.update_config({"yara_forge_enabled": False})
        self.mgr._resolve_freshclam = lambda: None

    def fetch(self, url, **_kw):
        if url == gf.ARCH_ADVISORIES_URL:
            return 200, ARCH, {}
        if "cisa" in url and self.kev_ok:
            return 200, KEV, {}
        raise OSError("HTTP 403")

    def test_failed_source_is_marked_and_retried_within_the_hour(self):
        res = self.mgr.update_feeds(force=True)
        st = self.mgr.get_state_raw()
        self.assertTrue(res["ok"])
        self.assertEqual((st["last_status"], st["feeds"]["cisa_kev"]["status"], st["feeds"]["arch_security"]["status"]),
                         ("partial", "error", "ok"))
        self.assertIn("403", st["feeds"]["cisa_kev"]["last_error"])
        now = time.time()
        self.assertFalse(self.mgr.is_update_due(now_ts=now + 1800))
        self.assertTrue(self.mgr.is_update_due(now_ts=now + 3700))
        row = inspect_guardian_feeds_component(self.dir)
        self.assertTrue(row["updatable"])
        self.assertIn("yenilenemedi", row["highlights"][0])

        self.kev_ok = True
        self.mgr.update_feeds(force=True)
        st = self.mgr.get_state_raw()
        self.assertEqual((st["last_status"], st["feeds"]["cisa_kev"]["status"]), ("ok", "ok"))
        self.assertNotIn("last_error", st["feeds"]["cisa_kev"])
        self.assertFalse(self.mgr.is_update_due(now_ts=time.time() + 3700))
        self.assertEqual(inspect_guardian_feeds_component(self.dir)["status"], "Güncel")

    def test_locked_wallet_is_explained_and_cleared(self):
        self.kev_ok = True
        self.mgr.update_feeds(force=True)
        real = self.mgr._signed_but_key_unavailable
        self.mgr._signed_but_key_unavailable = lambda: True
        self.assertEqual(self.mgr.update_feeds(force=True)["reason"], "integrity_key_unavailable")
        self.assertEqual(self.mgr.overdue_tr(), "")
        self.assertIn("KWallet", self.mgr.overdue_tr(now_ts=time.time() + 6 * 3600))
        self.mgr._signed_but_key_unavailable = real
        self.mgr.update_feeds(force=True)
        self.assertEqual(self.mgr.waiting_reason(), "")
        self.assertIn("gecikti", self.mgr.overdue_tr(now_ts=time.time() + 6 * 3600))
        self.assertEqual(self.mgr.overdue_tr(now_ts=time.time() + 4.5 * 3600), "")


if __name__ == "__main__":
    unittest.main()

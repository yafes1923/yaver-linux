"""2026-12-13: an identified accessor is not a proven threat; a directory listing is not a store read."""
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.guardian import GuardianService
from yaver_linux.agent.guardian_alerts import (
    enrich_issue_for_ui, format_guardian_notification_body, format_guardian_spoken_text, is_confirmed_threat,
)


def _cookie_issue(mask: int) -> dict:
    return {
        "rule_id": "realtime_cookie_access", "domain": "security", "severity": "critical",
        "finding_class": "confirmed", "title_tr": "Tarayıcı çerez veya giriş veritabanına şüpheli erişim algılandı",
        "measurements_tr": "Hedef: Brave · Süreç: find", "confidence": "yüksek",
        "evidence": {"category": "browser_cookies", "tag": "brave", "target_name": "Default",
                     "target_dir": "/home/u/.config/BraveSoftware/Brave-Browser", "event_mask": mask,
                     "accessors": [{"pid": 4242, "name": "find", "exe": "/usr/bin/find"}],
                     "content_read": False, "realtime": True},
    }


class AlertBadgeSemanticsTests(unittest.TestCase):
    def test_attributed_access_is_suspected_not_confirmed_threat(self):
        issue = _cookie_issue(0x20)  # IN_OPEN on the Cookies file itself
        self.assertFalse(is_confirmed_threat(issue))
        ui = enrich_issue_for_ui(issue)
        self.assertEqual(ui["threat_badge_tr"], "Şüpheli olay")
        self.assertIn("kesin zararlı olduğu doğrulanmadı", ui["risk_tr"])
        self.assertTrue(ui["can_investigate_jarvis"])
        self.assertTrue(format_guardian_spoken_text(issue).startswith("Şüpheli güvenlik olayı"))
        self.assertNotIn("Kesin", format_guardian_notification_body(issue))

    def test_signature_match_stays_confirmed(self):
        issue = {"rule_id": "malware_signature", "domain": "security", "severity": "critical",
                 "finding_class": "confirmed", "evidence": {"threat_name": "X", "path": "/home/u/a"}}
        self.assertTrue(is_confirmed_threat(issue))
        self.assertEqual(enrich_issue_for_ui(issue)["threat_badge_tr"], "Doğrulanmış tehdit")

    def test_directory_listing_explained_as_low_risk(self):
        ui = enrich_issue_for_ui(_cookie_issue(0x40000020))  # IN_ISDIR | IN_OPEN
        self.assertIn("listeledi", ui["what_happened_tr"])
        self.assertIn("Düşük risk", ui["risk_tr"])

    def test_old_directory_listing_alarm_is_resolved_with_reason(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-badge-") as td:
            g = GuardianService(Path(td) / "rt")
            g.ingest_realtime_finding(_cookie_issue(0x40000020))
            g.ingest_realtime_finding(dict(_cookie_issue(0x20), evidence=dict(
                _cookie_issue(0x20)["evidence"], tag="chromium", target_name="Cookies",
                accessors=[{"pid": 4343, "name": "stealer", "exe": "/home/u/.cache/x/stealer"}])))
            self.assertEqual(len(g.list_issues("active")), 2)
            resolved = g.reevaluate_active_issues({})
            self.assertEqual([r["rule_id"] for r in resolved], ["realtime_cookie_access"])
            left = g.list_issues("active")
            self.assertEqual(len(left), 1)
            self.assertEqual(left[0]["evidence"]["target_name"], "Cookies")

    def test_listing_after_real_access_on_same_store_stays_open(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-badge-") as td:
            g = GuardianService(Path(td) / "rt")
            g.ingest_realtime_finding(dict(_cookie_issue(0x20), evidence=dict(
                _cookie_issue(0x20)["evidence"], target_name="Cookies",
                accessors=[{"pid": 4343, "name": "stealer", "exe": "/home/u/.cache/x/stealer"}])))
            g.ingest_realtime_finding(_cookie_issue(0x40000020))
            self.assertEqual(g.reevaluate_active_issues({}), [])
            self.assertEqual(len(g.list_issues("active")), 1)


if __name__ == "__main__":
    unittest.main()

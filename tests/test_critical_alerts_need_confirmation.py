"""2026-12-24: "Tümünü kaldır" never closes a critical alert unless the user confirmed exactly that alert."""
import json
import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from yaver_linux.agent.guardian import GuardianService
from yaver_linux.automation_bridge import AutomationBridge


class CriticalAlertsNeedConfirmationTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.guardian = GuardianService(Path(folder.name), on_alert=lambda *_: None, dnd_getter=lambda: False)

    def alert(self, key, rule, severity="medium", domain="security", finding="suspected"):
        with self.guardian._connect() as conn:
            conn.execute(
                "INSERT INTO guardian_issues(key,rule_id,domain,severity,title_tr,evidence_json,finding_class,status,first_seen,last_seen) "
                "VALUES(?,?,?,?,'Deneme',?,?,'active','2026-01-01','2026-01-01')",
                (key, rule, domain, severity, json.dumps({"path": "/tmp/deneme"}), finding))

    def mark(self, key):
        return next(i["seen_mark"] for i in self.guardian.list_issues("active") if i["key"] == key)

    def open_keys(self):
        return {i["key"] for i in self.guardian.list_issues("active")}

    def test_ordinary_alerts_close_at_once_as_before(self):
        self.alert("a", "new_listening_port")
        self.alert("b", "persistence_changed")
        got = self.guardian.dismiss_all_issues("security")
        self.assertEqual((got["ok"], got["count"], got["needs_confirmation"]), (True, 2, False))
        self.assertEqual(self.open_keys(), set())

    def test_nothing_closes_while_a_critical_alert_is_unconfirmed(self):
        self.alert("a", "new_listening_port")
        self.alert("k", "malware_clamav_match", "critical", finding="confirmed")
        got = self.guardian.dismiss_all_issues("security")
        self.assertEqual((got["ok"], got["count"], got["needs_confirmation"], [c["key"] for c in got["critical"]]), (False, 0, True, ["k"]))
        self.assertIn("onayınız olmadan", got["summary_tr"])
        self.assertEqual(self.open_keys(), {"a", "k"})

    def test_confirmed_ones_close_and_a_later_one_stays_open(self):
        self.alert("a", "new_listening_port")
        self.alert("k", "malware_clamav_match", "critical", finding="confirmed")
        self.alert("later", "malware_hash_match", "critical", finding="confirmed")
        got = self.guardian.dismiss_all_issues("security", {"k": self.mark("k")})
        self.assertEqual((got["count"], [c["key"] for c in got["critical"]]), (2, ["later"]))
        self.assertIn("1 kritik uyarı açık bırakıldı", got["summary_tr"])
        self.assertEqual(self.open_keys(), {"later"})

    def test_a_new_event_under_the_same_key_is_not_covered_by_the_confirmation(self):
        self.alert("realtime_password_access:kasa", "realtime_password_access", "critical")
        shown = {c["key"]: c["mark"] for c in self.guardian.dismiss_all_issues("security")["critical"]}
        with self.guardian._connect() as conn:  # a second program reads the same store while the question is open
            conn.execute("UPDATE guardian_issues SET evidence_json='{\"process\":\"b\"}', last_seen='2026-01-02', occurrences=occurrences+1")
        got = self.guardian.dismiss_all_issues("security", shown)
        self.assertEqual((got["ok"], got["count"], got["needs_confirmation"]), (False, 0, True))
        self.assertEqual(self.open_keys(), {"realtime_password_access:kasa"})
        self.assertTrue(self.guardian.dismiss_all_issues("security", {c["key"]: c["mark"] for c in got["critical"]})["ok"])

    def test_a_critical_alert_the_page_does_not_hold_is_asked_about_too(self):
        self.alert("old", "malware_clamav_match", "critical", finding="confirmed")
        with self.guardian._connect() as conn:
            conn.execute("UPDATE guardian_issues SET last_seen='2020-01-01'")
        for n in range(120):
            self.alert(f"n{n}", "new_listening_port")
        self.assertNotIn("old", self.open_keys())  # the interface gets the newest hundred
        asked = []

        class Bridge(QObject):
            criticalDismissAsked = Signal(str, "QVariantList", int)
            dismissAllGuardianIssues = AutomationBridge.dismissAllGuardianIssues
            _guardian = self.guardian
            def refresh(self): pass
        bridge = Bridge()
        bridge.criticalDismissAsked.connect(lambda *question: asked.append(question))
        bridge.dismissAllGuardianIssues("security")
        domain, critical, total = asked[0]
        self.assertEqual((domain, [c["key"] for c in critical], total), ("security", ["old"], 121))
        bridge.dismissAllGuardianIssues(domain, critical)
        self.assertEqual((self.open_keys(), len(asked)), (set(), 1))

    def test_critical_by_severity_or_by_what_the_card_shows(self):
        self.alert("suspected", "realtime_cookie_access", "critical")
        self.alert("shown", "malware_hash_match", "high", finding="confirmed")
        self.alert("health", "cpu_temperature_high", "critical", domain="health", finding="confirmed")
        self.alert("plain", "persistence_changed", "high")
        flagged = {i["key"] for i in self.guardian.list_issues("active") if i["critical_alert"]}
        self.assertEqual(flagged, {"suspected", "shown", "health"})
        self.assertTrue(self.guardian.dismiss_all_issues("health")["needs_confirmation"])

    def test_the_interface_can_hand_over_the_confirmed_keys(self):
        meta = AutomationBridge.staticMetaObject
        slots = {bytes(meta.method(i).methodSignature()).decode() for i in range(meta.methodCount())}
        self.assertLessEqual({"dismissAllGuardianIssues(QString)", "dismissAllGuardianIssues(QString,QVariantList)"}, slots)


if __name__ == "__main__":
    unittest.main()

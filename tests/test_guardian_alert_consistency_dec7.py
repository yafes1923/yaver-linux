"""Dec 7 real GUI: (1) after a realtime alert the page still showed the previous scan's 'Aktif bulgu: 0'; (2) an alert
whose opener could not be identified still told the owner to 'terminate it and renew passwords'."""
from __future__ import annotations

import unittest
from unittest import mock

from yaver_linux.agent import guardian_access_client as gc


class StaleScanSummaryTests(unittest.TestCase):
    def test_realtime_alert_clears_the_previous_scan_summary(self):
        from yaver_linux import automation_bridge as ab
        b = __import__('types').SimpleNamespace()
        b._status_message = "Sistem Sağlığı ve Güvenlik taraması — … Aktif bulgu: 0 · Bu taramada: 0 kesin"
        b._scan_summary_shown = b._status_message
        b._speak_fn = None
        b.notificationEmitted = mock.Mock()
        b._speakRequested = mock.Mock()
        with mock.patch.object(ab, "send_kde_notification"):
            ab.AutomationBridge._handle_guardian_alert(b, {"rule_id": "realtime_password_access", "title_tr": "x", "severity": "high",
                                      "alert_kind": "new", "_issue_key": "realtime_password_access:system"}, False)
        self.assertEqual(b._status_message, "")

    def test_other_status_messages_are_kept(self):
        from yaver_linux import automation_bridge as ab
        b = __import__('types').SimpleNamespace()
        b._status_message = "Erişim yardımcısı kuruldu."
        b._scan_summary_shown = "Sistem Sağlığı ve Güvenlik taraması — eski"
        b._speak_fn = None
        b.notificationEmitted = mock.Mock()
        b._speakRequested = mock.Mock()
        with mock.patch.object(ab, "send_kde_notification"):
            ab.AutomationBridge._handle_guardian_alert(b, {"rule_id": "realtime_password_access", "title_tr": "x", "severity": "high",
                                      "alert_kind": "new"}, False)
        self.assertEqual(b._status_message, "Erişim yardımcısı kuruldu.")


class UnknownOpenerAdviceTests(unittest.TestCase):
    def _ev(self, label="system", category="system_secrets", path="/etc/shadow"):
        return {"kind": "open", "time": 1.0, "category": category, "label": label, "path": path,
                "process": {"pid": 5, "exe": "", "comm": "", "uid": None, "gone": True}}

    def test_unknown_opener_is_not_told_to_be_terminated_or_passwords_renewed(self):
        with mock.patch.object(gc.os.path, "exists", return_value=True):
            f = gc.evaluate_event(self._ev(), owner_fn=lambda p: None)
        rec = f["recommended_action_tr"]
        self.assertNotIn("sonlandırın", rec)
        self.assertNotIn("parolalarınızı", rec)
        self.assertIn("sudo", rec)
        self.assertEqual(f["confidence"], "düşük")
        self.assertIn("root", f["possible_cause_tr"])

    def test_identified_unexpected_reader_keeps_the_strong_advice(self):
        with mock.patch.object(gc.os.path, "exists", return_value=True):
            ev = self._ev("keyrings", "password_store", "/home/u/.local/share/keyrings/login.keyring")
            ev["process"] = {"pid": 5, "exe": "/home/u/.cache/x", "comm": "x", "uid": 1000, "gone": False}
            f = gc.evaluate_event(ev, owner_fn=lambda p: None)
        self.assertIn("sonlandırın", f["recommended_action_tr"])


if __name__ == "__main__":
    unittest.main()

"""2026-12-13: a Guardian alert's desktop notification is withdrawn once the alert is no longer active."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux import desktop_notifications as dn


class KeyedNotificationTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="jarvis-notif-")
        self.env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.td.name, "YAVER_DESKTOP_SIDE_EFFECTS": "1"})
        self.env.start()
        identity = mock.patch.object(dn, "_notification_session", return_value="test/:1.40")
        self.identity = identity.start()
        self.addCleanup(identity.stop)

    def tearDown(self):
        self.env.stop()
        self.td.cleanup()

    def test_send_records_id_and_replaces_in_place(self):
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout="41\n")
        with mock.patch.object(dn, "_ACTIVE_ROUTER", None), mock.patch.object(dn.shutil, "which", return_value="/usr/bin/x"), \
                mock.patch.object(dn.subprocess, "run", side_effect=fake_run):
            self.assertTrue(dn.send_desktop_notification("T", "B", replace_key="guardian:k1"))
            self.assertEqual(dn.notification_id_for("guardian:k1"), 41)
            self.assertIn("-p", calls[0])
            self.assertNotIn("-r", calls[0])
            dn.send_desktop_notification("T2", "B2", replace_key="guardian:k1")
            self.assertEqual(calls[1][calls[1].index("-r") + 1], "41")
            dn.send_desktop_notification("plain", "no key")
            self.assertNotIn("-p", calls[2])
        mode = Path(self.td.name, "yaver-linux", "notification-ids.json").stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_reconcile_closes_only_stale_keys_of_prefix(self):
        dn.remember_notification_id("guardian:a", 5)
        dn.remember_notification_id("guardian:b", 6)
        dn.remember_notification_id("automation:x", 7)
        closed_ids = []
        with mock.patch.object(dn, "_close_notification_id", side_effect=lambda i, session: closed_ids.append(i) or True):
            stale = dn.reconcile_keyed_notifications("guardian:", {"guardian:b"})
        self.assertEqual(stale, ["guardian:a"])
        self.assertEqual(closed_ids, [5])
        self.assertEqual(dn.notification_id_for("guardian:b"), 6)
        self.assertEqual(dn.notification_id_for("automation:x"), 7)

    def test_real_delivery_is_never_reached(self):
        # Guard for this module itself: with side effects forced on, every path above is patched.
        with mock.patch.object(dn.subprocess, "run", side_effect=AssertionError("real notify-send")), \
                mock.patch.object(dn.subprocess, "Popen", side_effect=AssertionError("real notify-send")):
            self.test_resolved_issue_withdraws_its_alert()

    def test_owner_or_bus_change_discards_stale_notification_ids(self):
        for identity in ("test/:1.41", "other/:1.40", ""):
            self.identity.return_value = "test/:1.40"
            dn.remember_notification_id("guardian:old", 22)
            self.identity.return_value = identity
            with mock.patch.object(dn, "_close_notification_id") as close:
                self.assertFalse(dn.close_desktop_notification("guardian:old"))
                self.assertNotIn("-r", dn._notify_cmd_keyed(["notify-send"], "guardian:old"))
                self.assertEqual(dn.reconcile_keyed_notifications("guardian:", set()), [])
                close.assert_not_called()
            dn.remember_notification_id("guardian:late", 42, session="test/:1.40")
            self.assertEqual(dn.notification_id_for("guardian:late"), 0)

    def test_no_side_effects_in_test_runs(self):
        with mock.patch.dict(os.environ, {"YAVER_DESKTOP_SIDE_EFFECTS": "0"}):
            dn.remember_notification_id("guardian:a", 5)
            with mock.patch.object(dn, "_close_notification_id") as close:
                self.assertEqual(dn.reconcile_keyed_notifications("guardian:", set()), [])
                close.assert_not_called()

    def test_resolved_issue_withdraws_its_alert(self):
        from yaver_linux.agent.guardian import GuardianService, guardian_notification_key
        from tests.test_alert_badge_semantics_dec13 import _cookie_issue
        g = GuardianService(Path(self.td.name) / "rt")
        # Never reach the owner's desktop: only the id bookkeeping and the withdraw call are under test.
        with mock.patch("yaver_linux.agent.guardian.send_kde_notification", return_value=True):
            g.ingest_realtime_finding(_cookie_issue(0x40000020))
        issue = g.list_issues("active")[0]
        key = guardian_notification_key(issue)
        self.assertTrue(key.startswith("guardian:"))
        self.assertEqual(guardian_notification_key(dict(issue, alert_kind="resolved")), "")
        dn.remember_notification_id(key, 99)
        with mock.patch.object(dn, "_close_notification_id", return_value=True) as close:
            g.reevaluate_active_issues({})
            g.status_summary()
        close.assert_called_once_with(99, "test/:1.40")


if __name__ == "__main__":
    unittest.main()

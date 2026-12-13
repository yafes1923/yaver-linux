"""Alert accuracy (2026-12-12): package-verified persistence changes and system event severity.

Real owner findings that drove these tests:
- `pacman -Syu` upgraded kdeconnect at 19:25:13Z and Guardian raised an active "high / confirmed"
  persistence alarm for `/etc/xdg/autostart/org.kde.kdeconnect.daemon.desktop` at the same second,
  although the file is package-owned and its SHA-256 matches the package mtree.
- Sistem Olayları showed a child unit failure (`dbus-:1.2-org.kde.KSplash@1.service`) logged by the
  user manager as "user@1000 servisi başarısız" (Kritik), and unknown `err` priority lines as Kritik.
"""
import gzip
import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.agent import realtime_guardian as rg
from yaver_linux import system_events as se


def _write_pkg_db(root: Path, pkg: str, ver: str, rel_path: str, content: bytes) -> Path:
    local = root / "local" / f"{pkg}-{ver}"
    local.mkdir(parents=True)
    digest = hashlib.sha256(content).hexdigest()
    line = f"./{rel_path} time=1.0 mode=644 size={len(content)} sha256digest={digest}\n"
    with gzip.open(local / "mtree", "wt") as fh:
        fh.write("#mtree\n" + line)
    (local / "desc").write_text(f"%NAME%\n{pkg}\n\n%VERSION%\n{ver}\n")
    return local


class PackageVerifiedFileTests(unittest.TestCase):
    def test_file_matching_package_mtree_is_verified(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            target = root / "etc" / "xdg" / "autostart" / "app.desktop"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"[Desktop Entry]\nExec=app\n")
            _write_pkg_db(root / "db", "app", "1.0-1", "etc/xdg/autostart/app.desktop", target.read_bytes())
            with mock.patch.object(rg, "_package_owner", return_value="app"):
                ok = rg.package_file_matches_mtree(
                    str(target), db_root=root / "db", rel_path="etc/xdg/autostart/app.desktop")
            self.assertTrue(ok)

    def test_modified_file_is_not_verified(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            target = root / "app.desktop"
            target.write_bytes(b"[Desktop Entry]\nExec=evil\n")
            _write_pkg_db(root / "db", "app", "1.0-1", "etc/xdg/autostart/app.desktop", b"original")
            with mock.patch.object(rg, "_package_owner", return_value="app"):
                ok = rg.package_file_matches_mtree(
                    str(target), db_root=root / "db", rel_path="etc/xdg/autostart/app.desktop")
            self.assertFalse(ok)

    def test_unowned_file_is_not_verified(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "x.desktop"
            target.write_text("x")
            with mock.patch.object(rg, "_package_owner", return_value=None):
                self.assertFalse(rg.package_file_matches_mtree(str(target)))


class RealtimePersistenceDeferralTests(unittest.TestCase):
    def _guardian(self, findings):
        g = rg.RealtimeGuardianMonitor(on_finding=findings.append, enable_process_watcher=False)
        return g

    def _event(self, g, path: Path):
        wd = 7
        g._wd_map[wd] = {"path": path.parent, "category": "persistence", "tag": "system_autostart",
                         "label_tr": "Sistem otomatik başlatma", "is_dir": True}
        with mock.patch.object(rg, "find_accessors_for_path", return_value=[]):
            g._handle_inotify_event(wd, rg.IN_CREATE, path.name)

    def test_change_during_package_transaction_is_deferred_then_ignored_when_verified(self):
        findings = []
        g = self._guardian(findings)
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "org.kde.kdeconnect.daemon.desktop"
            target.write_text("[Desktop Entry]\n")
            with mock.patch.object(rg, "pacman_transaction_active", return_value=True), \
                    mock.patch.object(rg, "_is_system_package_path", return_value=True):
                self._event(g, target)
                g._process_pending_package_checks()
            self.assertEqual(findings, [], "no alert while pacman still holds its lock")
            with mock.patch.object(rg, "pacman_transaction_active", return_value=False), \
                    mock.patch.object(rg, "package_explains_change", return_value=(True, "kdeconnect")):
                g._process_pending_package_checks()
        self.assertEqual(findings, [])
        self.assertEqual(g._stats["package_verified_ignored"], 1)

    def test_unverified_change_after_transaction_still_alerts_without_overclaiming(self):
        findings = []
        g = self._guardian(findings)
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "evil.desktop"
            target.write_text("[Desktop Entry]\nExec=/tmp/x\n")
            with mock.patch.object(rg, "pacman_transaction_active", return_value=True), \
                    mock.patch.object(rg, "_is_system_package_path", return_value=True):
                self._event(g, target)
            with mock.patch.object(rg, "pacman_transaction_active", return_value=False), \
                    mock.patch.object(rg, "package_explains_change", return_value=(False, "")):
                g._process_pending_package_checks()
        self.assertEqual(len(findings), 1)
        f = findings[0]
        self.assertEqual(f["rule_id"], "realtime_persistence_event")
        # No attributable process: a real change, but its origin is unverified — not a confirmed attack.
        self.assertEqual(f["finding_class"], "suspected")
        self.assertEqual(f["severity"], "medium")

    def test_user_autostart_change_is_not_deferred(self):
        findings = []
        g = self._guardian(findings)
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "x.desktop"
            target.write_text("[Desktop Entry]\n")
            with mock.patch.object(rg, "pacman_transaction_active", return_value=True), \
                    mock.patch.object(rg, "_is_system_package_path", return_value=False):
                self._event(g, target)
        self.assertEqual(len(findings), 1)

    def test_package_explains_change_requires_recent_package_change(self):
        now = time.time()
        with mock.patch.object(rg, "_package_owner", return_value="kdeconnect"), \
                mock.patch.object(rg, "package_file_matches_mtree", return_value=True):
            with mock.patch.object(rg, "_last_package_change_ts", return_value=now - 5):
                self.assertEqual(rg.package_explains_change("/etc/xdg/autostart/a.desktop", now - 10),
                                 (True, "kdeconnect"))
            with mock.patch.object(rg, "_last_package_change_ts", return_value=now - 86400 * 30):
                self.assertFalse(rg.package_explains_change("/etc/xdg/autostart/a.desktop", now - 10)[0])


class ExistingPersistenceAlarmReconciliationTests(unittest.TestCase):
    def _run(self, explained):
        from yaver_linux.agent.guardian import GuardianService
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(rg, "package_explains_change", return_value=(explained, "kdeconnect")):
            g = GuardianService(Path(td))
            g.ingest_realtime_finding({
                "rule_id": "realtime_persistence_event", "severity": "high", "component": "Sistem Bütünlüğü",
                "title_tr": "Gerçek zamanlı kalıcılık değişikliği algılandı",
                "measurements_tr": "Sistem otomatik başlatma: org.kde.kdeconnect.daemon.desktop",
                "evidence": {"category": "persistence",
                             "target": "/etc/xdg/autostart/org.kde.kdeconnect.daemon.desktop",
                             "event_mask": 256, "accessors": [], "realtime": True},
            })
            done = g.reevaluate_active_issues({})
            return done, g.list_issues("active"), g.list_issues("resolved")

    def test_package_verified_alarm_is_closed_as_false_positive(self):
        done, active, resolved = self._run(True)
        self.assertEqual(active, [])
        self.assertIn("kdeconnect", done[0]["reason_tr"])
        self.assertTrue(resolved[0]["false_positive"])

    def test_unverified_alarm_stays_active(self):
        done, active, _ = self._run(False)
        self.assertEqual(done, [])
        self.assertEqual(len(active), 1)


class SystemEventSeverityTests(unittest.TestCase):
    def test_child_unit_failure_logged_by_user_manager_names_the_child(self):
        c = se._classify_os_event(
            "systemd", "user@1000.service",
            "dbus-:1.2-org.kde.KSplash@1.service: Failed with result 'exit-code'.", "4")
        self.assertIn("KSplash", c["title"])
        self.assertNotIn("user@1000", c["title"])
        self.assertEqual(c["unit"], "dbus-:1.2-org.kde.KSplash@1.service")

    def test_unknown_error_priority_is_not_critical(self):
        c = se._classify_os_event("someapp", "", "something odd happened", "3")
        self.assertNotEqual(c["severity"], "Kritik")
        self.assertFalse(c["known"])

    def test_known_benign_login_and_dbus_noise_is_informational(self):
        cases = [
            ("dbus-broker-launch", "user@1000.service",
             "Ignoring duplicate name 'org.freedesktop.secrets' in service file '/usr/share/dbus-1/services/x.service'", "3"),
            ("plasmalogin-helper", "plasmalogin.service", "gkr-pam: unable to locate daemon control file", "3"),
            ("dbus-broker-launch", "dbus-broker.service",
             "Activation request for 'org.bluez' failed: The systemd unit 'dbus-org.bluez.service' could not be found.", "4"),
            ("org_kde_powerdevil", "user@1000.service",
             'org.kde.powerdevil.chargethresholdhelper.getthreshold failed "Charge thresholds are not supported by the kernel for this hardware"', "4"),
            ("dbus-broker-launch", "user@1000.service",
             "Service file '/usr/share/dbus-1/services/org.kde.dolphin.FileManager1.service' is not named after the D-Bus name 'org.freedesktop.FileManager1'.", "4"),
            ("systemd-resolved", "systemd-resolved.service",
             "mDNS-IPv6: There appears to be another mDNS responder running, or previously systemd-resolved crashed with some outstanding transfers.", "4"),
        ]
        for ident, unit, msg, prio in cases:
            with self.subTest(msg=msg[:40]):
                c = se._classify_os_event(ident, unit, msg, prio)
                self.assertEqual(c["severity"], "Bilgilendirme", c)
                self.assertFalse(c["needs_action"])

    def test_greeter_drm_handover_eacces_is_not_a_modeset_fault(self):
        c = se._classify_os_event("kwin_wayland", "user@957.service", "Atomic commit failed: EACCESS", "4")
        self.assertEqual(c["severity"], "Bilgilendirme")
        self.assertFalse(c["needs_action"])
        # A real modeset failure in the user's own session stays visible.
        c2 = se._classify_os_event("kwin_wayland", "user@1000.service", "Applying output configuration failed!", "4")
        self.assertIn(c2["severity"], ("Uyarı", "Kritik"))

    def test_real_storage_error_remains_critical(self):
        c = se._classify_os_event("kernel", "", "BTRFS error (device nvme0n1p2): bdev /dev/nvme0n1p2 errs: wr 1, rd 0", "3")
        self.assertEqual(c["severity"], "Kritik")
        self.assertTrue(c["needs_action"])


def _journal_line(ts, ident, unit, msg, prio, cursor):
    return json.dumps({
        "__REALTIME_TIMESTAMP": str(int(ts * 1_000_000)), "SYSLOG_IDENTIFIER": ident,
        "_SYSTEMD_UNIT": unit, "MESSAGE": msg, "PRIORITY": prio, "__CURSOR": cursor,
    })


class SystemEventStateTests(unittest.TestCase):
    def _runner(self, journal_lines, failed="", user_failed=""):
        blob = "\n".join(journal_lines)

        def run(argv):
            if argv[:2] == ["/usr/bin/systemctl", "--failed"]:
                return failed
            if argv[:3] == ["/usr/bin/systemctl", "--user", "--failed"]:
                return user_failed
            if "--user" in argv or "-u" in argv:
                return ""
            if "err..emerg" in argv:
                return ""
            return blob
        return run

    def test_failed_unit_no_longer_failed_is_marked_resolved(self):
        now = time.time()
        lines = [_journal_line(now - 3600, "systemd", "user@1000.service",
                               "foo.service: Failed with result 'exit-code'.", "4", "c1")]
        rows = se.read_system_events(runner=self._runner(lines))
        row = next(r for r in rows if "foo" in r["title"])
        self.assertEqual(row["state"], "resolved")
        self.assertNotEqual(row["severity"], "Kritik")

    def test_currently_failed_unit_stays_active_critical(self):
        now = time.time()
        lines = [_journal_line(now - 60, "systemd", "", "foo.service: Failed with result 'exit-code'.", "3", "c1")]
        rows = se.read_system_events(runner=self._runner(lines, failed="● foo.service loaded failed failed Foo\n"))
        crit = [r for r in rows if r["severity"] == "Kritik"]
        self.assertTrue(crit)
        self.assertTrue(all(r["state"] == "active" for r in crit))

    def test_dismissed_event_hidden_until_it_recurs(self):
        now = time.time()
        lines = [_journal_line(now - 100, "kernel", "", "BTRFS error (device sda): csum failed", "3", "c1")]
        rows = se.read_system_events(runner=self._runner(lines))
        key = rows[0]["groupKey"]
        dismissed = {key: rows[0]["lastTs"]}
        self.assertEqual(se.apply_dismissals(rows, dismissed), [])
        lines.append(_journal_line(now - 5, "kernel", "", "BTRFS error (device sda): csum failed", "3", "c2"))
        rows2 = se.read_system_events(runner=self._runner(lines))
        visible = se.apply_dismissals(rows2, dismissed)
        self.assertEqual(len(visible), 1, "a new occurrence after dismissal must reappear")
        self.assertEqual(visible[0]["newSinceDismiss"], 1)


class DismissStoreTests(unittest.TestCase):
    def test_store_persists_and_bounds(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "system-events-dismissed.json"
            store = se.DismissedEventStore(path)
            store.dismiss("a", 10.0)
            store.dismiss_many({"b": 20.0, "c": 30.0})
            again = se.DismissedEventStore(path)
            self.assertEqual(again.marks(), {"a": 10.0, "b": 20.0, "c": 30.0})
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            again.clear()
            self.assertEqual(se.DismissedEventStore(path).marks(), {})


if __name__ == "__main__":
    unittest.main()


class LocalAnalysisTests(unittest.TestCase):
    def _event(self, **kw):
        base = {"title": "Oturumdaki bir alt servis hata ile kapandı (org.kde.KSplash)",
                "unit": "dbus-:1.2-org.kde.KSplash@1.service", "state": "resolved", "severity": "Uyarı",
                "known": True, "count": 1, "lastTs": 1000.0, "lastSeenSec": "12.12.2026 12:58:36",
                "rawEntries": ["[12.12.2026 12:58:36] user@1000.service: dbus-:1.2-org.kde.KSplash@1.service: Failed"]}
        base.update(kw)
        return base

    def test_resolved_unit_is_explained_locally_with_user_scope(self):
        seen = []

        def run(argv):
            seen.append(argv)
            if "show" in argv:
                return "LoadState=not-found\nActiveState=inactive\nSubState=dead\nResult=success\n"
            return "2026-12-12T12:58:36+03:00 host ksplashqml[1]: done\n"
        out = se.analyze_system_event(self._event(), runner=run)
        self.assertTrue(out["conclusive"])
        self.assertIn("model kotası kullanılmadı", out["text"])
        show = next(a for a in seen if "show" in a)
        self.assertIn("--user", show)

    def test_still_failed_unit_needs_model_analysis(self):
        def run(argv):
            if "show" in argv:
                return "LoadState=loaded\nActiveState=failed\nSubState=failed\nResult=exit-code\n"
            return ""
        out = se.analyze_system_event(self._event(state="active", severity="Kritik"), runner=run)
        self.assertFalse(out["conclusive"])

    def test_unknown_active_warning_is_not_concluded_locally(self):
        out = se.analyze_system_event(self._event(unit="", known=False, state="active",
                                                  title="Doğrulanmamış servis uyarısı (x)"),
                                      runner=lambda argv: "")
        self.assertFalse(out["conclusive"])


class ControllerSystemEventFlowTests(unittest.TestCase):
    def setUp(self):
        from PySide6.QtCore import QCoreApplication
        self.app = QCoreApplication.instance() or QCoreApplication([])
        self._td = tempfile.TemporaryDirectory(prefix="jarvis-se-")
        from yaver_linux.controller import Controller
        self.c = Controller(Path(self._td.name), auto_connect=False)
        now = time.time()
        self.rows = [
            {"groupKey": "systemd:failed:foo.service", "unit": "foo.service", "title": "Sistem servisi hata ile kapandı (foo)",
             "severity": "Uyarı", "state": "resolved", "known": True, "count": 1, "lastTs": now - 50,
             "rawTimestamps": [now - 50], "rawEntries": ["x"], "category": "Servis"},
            {"groupKey": "unknown:Servis:Uyarı:bar:sig", "unit": "", "title": "Doğrulanmamış servis uyarısı (bar)",
             "severity": "Uyarı", "state": "active", "known": False, "count": 2, "lastTs": now - 10,
             "rawTimestamps": [now - 20, now - 10], "rawEntries": ["y"], "category": "Servis"},
        ]
        self.c._system_events_cache = (time.monotonic() + 3600, self.rows)

    def tearDown(self):
        self.c.close()
        self._td.cleanup()

    def test_dismiss_one_and_all_persist_across_new_controller(self):
        self.assertTrue(self.c.dismissSystemEvent("systemd:failed:foo.service"))
        self.assertEqual([r["groupKey"] for r in self.c.systemEvents], ["unknown:Servis:Uyarı:bar:sig"])
        self.assertEqual(self.c.systemEventsSummary["hiddenCount"], 1)
        self.assertEqual(self.c.dismissAllSystemEvents("all"), 1)
        self.assertEqual(self.c.systemEvents, [])
        from yaver_linux.controller import Controller
        c2 = Controller(Path(self._td.name), auto_connect=False)
        try:
            c2._system_events_cache = (time.monotonic() + 3600, self.rows)
            self.assertEqual(c2.systemEvents, [], "dismissals survive an application restart")
        finally:
            c2.close()

    def test_conclusive_local_analysis_spends_no_model_call(self):
        sent = []
        self.c._deliver_model = lambda *a, **k: sent.append(a)
        self.c._authenticated = True
        self.c._models = [{"id": "m"}]
        with mock.patch.object(se, "analyze_system_event",
                               return_value={"conclusive": True, "text": "yerel sonuç", "evidence": [], "context": []}):
            self.assertTrue(self.c.inspectSystemEvent(self.rows[0]))
        self.assertEqual(sent, [])
        self.assertEqual(self.c._messages[-1]["text"], "yerel sonuç")

    def test_sleeping_provider_is_woken_instead_of_reported_disconnected(self):
        woke = []
        self.c._retry_auto_reconnect = lambda: woke.append(True)
        self.c._authenticated = False
        self.c._models = []
        self.c._provider_deferred = True
        self.c._hibernated_provider = self.c._chat_provider
        with mock.patch.object(se, "analyze_system_event",
                               return_value={"conclusive": False, "text": "t", "evidence": ["e"], "context": []}):
            self.assertTrue(self.c.inspectSystemEvent(self.rows[1]))
        self.assertEqual(woke, [True])
        self.assertIsNotNone(self.c._deferred_system_event)
        self.assertNotIn("bağlantısı kapalı", self.c._messages[-1]["text"])
        # When the provider becomes ready the analysis continues with the collected evidence.
        sent = []
        self.c._deliver_model = lambda outgoing, ctx, **k: sent.append(outgoing)
        self.c.provider.reset_conversation = lambda: True
        self.c._authenticated = True
        self.c._models = [{"id": "m"}]
        self.c._resume_deferred_typed(self.c._models)
        self.assertEqual(len(sent), 1)
        self.assertIn("yerel_kanitlar", sent[0])
        self.assertEqual(sum(1 for m in self.c._messages if m["role"] == "user"), 1)


class HiddenEventsSummaryTests(ControllerSystemEventFlowTests):
    """After "Tümünü kaldır" the page must not claim the journal holds no events."""

    def test_summary_after_dismiss_all_says_hidden_not_absent(self):
        n = self.c.dismissAllSystemEvents("")
        self.assertGreater(n, 0)
        s = self.c.systemEventsSummary
        self.assertEqual(s["totalCount"], 0)
        self.assertEqual(s["hiddenCount"], n)
        self.assertIn("kaldırıldı", s["status"])
        self.assertNotIn("bulunmuyor", s["status"])
        self.assertIn("değişmedi", s["summary"])

    def test_summary_mentions_hidden_events_when_some_remain_visible(self):
        key = self.c.systemEvents[0]["groupKey"]
        self.assertTrue(self.c.dismissSystemEvent(key))
        s = self.c.systemEventsSummary
        if s["totalCount"]:
            self.assertIn("1 olay görünümden kaldırılmış", s["summary"])

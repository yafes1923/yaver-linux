"""Dec 7: legitimate system readers of /etc/shadow, gshadow and sudoers must not raise Guardian alarms."""
from __future__ import annotations

import unittest
from unittest import mock

from yaver_linux.agent import guardian_access_client as gc

PKG = {
    "/usr/lib/polkit-1/polkit-agent-helper-1": "polkit",
    "/usr/lib/accounts-daemon": "accountsservice",
    "/usr/bin/sshd": "openssh",
    "/usr/bin/pacman": "pacman",
    "/usr/bin/unix_chkpwd": "pam",
    "/usr/bin/sudo": "sudo",
    "/usr/bin/head": "coreutils",
    "/usr/lib/plasmalogin-helper": "plasma-login-manager",
    "/usr/bin/kwalletd6": "kwallet",
}


def _ev(exe: str, path: str = "/etc/shadow") -> dict:
    return {"kind": "open", "time": 1.0, "category": "system_secrets", "label": "system", "path": path,
            "process": {"pid": 9, "exe": exe, "comm": exe.rsplit("/", 1)[-1], "uid": 0}}


class SystemSecretReaderTests(unittest.TestCase):
    def _eval(self, exe: str, path: str = "/etc/shadow"):
        with mock.patch.object(gc.os.path, "exists", return_value=True):
            return gc.evaluate_event(_ev(exe, path), owner_fn=PKG.get)

    def test_polkit_password_helper_reading_shadow_is_silent(self):
        self.assertIsNone(self._eval("/usr/lib/polkit-1/polkit-agent-helper-1"))

    def test_accounts_daemon_sshd_and_pacman_are_expected(self):
        for exe in ("/usr/lib/accounts-daemon", "/usr/bin/sshd", "/usr/bin/pacman"):
            with self.subTest(exe=exe):
                self.assertIsNone(self._eval(exe, "/etc/gshadow"))

    def test_sudo_reading_sudoers_is_silent(self):
        self.assertIsNone(self._eval("/usr/bin/sudo", "/etc/sudoers"))

    def test_root_shell_tool_reading_shadow_is_reported(self):
        f = self._eval("/usr/bin/head")
        self.assertIsNotNone(f)
        self.assertEqual(f["severity"], "high")
        self.assertEqual(f["evidence"]["target_name"], "shadow")
        self.assertFalse(f["evidence"]["content_read"])


    def test_login_manager_unlocking_kwallet_at_login_is_silent(self):
        ev = _ev("/usr/lib/plasmalogin-helper", "/home/u/.local/share/kwalletd/kdewallet.salt")
        ev.update(category="password_store", label="kwallet")
        ev["process"]["uid"] = 1000
        with mock.patch.object(gc.os.path, "exists", return_value=True):
            self.assertIsNone(gc.evaluate_event(ev, owner_fn=PKG.get))

    def test_login_manager_is_not_trusted_for_ssh_keys(self):
        ev = _ev("/usr/lib/plasmalogin-helper", "/home/u/.ssh/id_ed25519")
        ev.update(category="ssh_keys", label="ssh")
        with mock.patch.object(gc.os.path, "exists", return_value=True):
            self.assertIsNotNone(gc.evaluate_event(ev, owner_fn=PKG.get))


if __name__ == "__main__":
    unittest.main()


class StaleAccessAlarmReevaluationTests(unittest.TestCase):
    """An access alarm raised before a reader was recognised is closed as a false alarm on the next scan."""

    def _run(self, exe, pkg):
        import tempfile
        from pathlib import Path
        from yaver_linux.agent.guardian import GuardianService
        owners = dict(PKG, **{exe: pkg})
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(gc, "package_owner", side_effect=owners.get), \
                mock.patch.object(gc.os.path, "exists", return_value=True):
            g = GuardianService(Path(td))
            g.ingest_realtime_finding({
                "rule_id": "realtime_password_access", "severity": "high", "component": "Gizlilik ve Parola Koruması",
                "title_tr": "Parola veya anahtar deposunu beklenmeyen bir program açtı", "measurements_tr": exe,
                "evidence": {"category": "password_store", "tag": "kwallet", "target_name": "kdewallet.salt",
                             "accessors": [{"pid": 1019, "name": "x", "exe": exe, "uid": 1000, "package": pkg}],
                             "source": "fanotify", "content_read": False, "realtime": True},
            })
            done = g.reevaluate_active_issues({})
            return done, len(g.list_issues("active"))

    def test_login_manager_wallet_unlock_alarm_is_closed(self):
        done, active = self._run("/usr/lib/plasmalogin-helper", "plasma-login-manager")
        self.assertEqual(active, 0)
        self.assertIn("Yanlış alarm", done[0]["reason_tr"])

    def test_unexpected_reader_alarm_stays_active(self):
        done, active = self._run("/usr/bin/sqlite3", "sqlite")
        self.assertEqual((done, active), ([], 1))


class InstallerTempFileProvenanceTests(unittest.TestCase):
    """Dec 7 real GUI: reinstalling the helper raised 'kalıcılık değişikliği' for the installer's own atomic-write
    temp file (.yaver-muhafiz-erisim.service-XXXXXXXX) in /etc/systemd/system."""

    def _setup(self, d):
        import os
        from pathlib import Path
        unit = Path(d) / gc.UNIT_NAME
        unit.write_text(gc.expected_unit_text(), encoding="utf-8")
        unit.chmod(0o644)
        return unit, mock.patch.object(gc, "UNIT_PATH", unit), mock.patch.object(gc, "_ROOT_UID", os.getuid())

    def test_vanished_temp_beside_a_verified_unit_is_ours(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            unit, p1, p2 = self._setup(d)
            with p1, p2:
                self.assertTrue(gc.is_access_unit_installer_temp(unit.parent / f".{gc.UNIT_NAME}-s0xtqc5w", wait_s=0))

    def test_temp_that_stays_on_disk_or_has_a_foreign_name_is_not_ours(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            unit, p1, p2 = self._setup(d)
            with p1, p2:
                left = unit.parent / f".{gc.UNIT_NAME}-abcd1234"
                left.write_text("[Service]\nExecStart=/tmp/x\n", encoding="utf-8")
                self.assertFalse(gc.is_access_unit_installer_temp(left, wait_s=0))
                self.assertFalse(gc.is_access_unit_installer_temp(unit.parent / ".evil.service-abcd1234", wait_s=0))
                self.assertFalse(gc.is_access_unit_installer_temp(unit.parent / f".{gc.UNIT_NAME}-x", wait_s=0))

    def test_temp_without_a_verified_final_unit_is_not_ours(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            unit, p1, p2 = self._setup(d)
            unit.write_text("tampered", encoding="utf-8")
            with p1, p2:
                self.assertFalse(gc.is_access_unit_installer_temp(unit.parent / f".{gc.UNIT_NAME}-s0xtqc5w", wait_s=0))

    def test_stale_persistence_alarm_for_the_installer_temp_is_closed(self):
        import tempfile
        from pathlib import Path
        from yaver_linux.agent.guardian import GuardianService
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as rt:
            unit, p1, p2 = self._setup(d)
            tmp = unit.parent / f".{gc.UNIT_NAME}-s0xtqc5w"
            with p1, p2:
                g = GuardianService(Path(rt))
                g.ingest_realtime_finding({
                    "rule_id": "realtime_persistence_event", "severity": "high", "component": "Sistem Bütünlüğü",
                    "title_tr": "Gerçek zamanlı kalıcılık değişikliği algılandı", "measurements_tr": tmp.name,
                    "evidence": {"category": "persistence", "target": str(tmp), "realtime": True}})
                done = g.reevaluate_active_issues({})
                self.assertEqual(len(g.list_issues("active")), 0)
        self.assertIn("Yanlış alarm", done[0]["reason_tr"])


class OutdatedHelperTests(unittest.TestCase):
    """Dec 6-7: the card said 'etkin' while the installed helper was an older build that skipped /etc targets."""

    def _zip(self, d, body: bytes):
        import zipfile
        from pathlib import Path
        z = Path(d) / "guardian-access-monitor"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("jarvis_guardian_access/monitor.py", body)
        return z

    def test_outdated_and_current_builds_are_told_apart(self):
        import tempfile
        from pathlib import Path
        src = Path(gm_src()).read_bytes()
        with tempfile.TemporaryDirectory() as d:
            gc._OUTDATED_CACHE.clear()
            with mock.patch.object(gc, "MONITOR_PATH", self._zip(d, src)):
                self.assertFalse(gc.installed_monitor_outdated())
            gc._OUTDATED_CACHE.clear()
            with mock.patch.object(gc, "MONITOR_PATH", self._zip(d, src + b"\n# old")):
                self.assertTrue(gc.installed_monitor_outdated())
            gc._OUTDATED_CACHE.clear()
            with mock.patch.object(gc, "MONITOR_PATH", Path(d) / "missing"):
                self.assertFalse(gc.installed_monitor_outdated())

    def test_status_label_asks_for_reinstall_when_outdated(self):
        with mock.patch.object(gc, "installed_monitor_outdated", return_value=True), \
                mock.patch.object(gc.Path, "is_file", return_value=True), \
                mock.patch.object(gc.Path, "exists", return_value=True):
            st = gc.monitor_status()
        self.assertTrue(st["outdated"])
        self.assertIn("Guardian", st["label_tr"])
        self.assertIn("güncel değil", st["label_tr"])
        self.assertNotIn("yardımcı", st["label_tr"].lower())


def gm_src():
    from yaver_linux.actions import guardian_access_monitor
    return guardian_access_monitor.__file__

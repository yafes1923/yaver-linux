"""Claude audit (Dec 7): installing ClamAV flagged /etc/passwd as a confirmed critical threat.

pacman's systemd-sysusers step added the package-declared `clamav` system account. Guardian must recognise this
exactly (pacman transaction + package sysusers declaration + byte-exact size growth), keep every other change a
threat, and never turn it into a blanket exception.
"""
from __future__ import annotations

import unittest

from yaver_linux.agent.package_account_verify import (
    parse_pacman_transactions,
    verify_account_file_changes,
)

MTIME = 1796653546  # 2026-12-07 17:25:46 +0300, the real clamav install
LOG = """[2026-12-07T17:24:01+0300] [PACMAN] Running 'pacman -S --noconfirm dnscrypt-proxy'
[2026-12-07T17:24:02+0300] [ALPM] transaction started
[2026-12-07T17:24:02+0300] [ALPM] reinstalled dnscrypt-proxy (2.1.21-1.1)
[2026-12-07T17:24:03+0300] [ALPM] transaction completed
[2026-12-07T17:25:39+0300] [PACMAN] Running 'pacman -S --needed clamav'
[2026-12-07T17:25:46+0300] [ALPM] transaction started
[2026-12-07T17:25:46+0300] [ALPM] installed libmspack (1:1.12-1.1)
[2026-12-07T17:25:46+0300] [ALPM] installed libmilter (8.18.2-1.1)
[2026-12-07T17:25:46+0300] [ALPM] installed clamav (1.5.4-2)
[2026-12-07T17:25:47+0300] [ALPM] transaction completed
[2026-12-07T17:25:47+0300] [ALPM] running '20-systemd-sysusers.hook'...
"""
PASSWD = "root:x:0:0::/root:/usr/bin/bash\nclamav:x:64:64:Clam AntiVirus:/:/usr/bin/nologin\n"
GROUP = "root:x:0:root\nclamav:x:64:\n"
SYSUSERS = {"clamav": ["/usr/lib/sysusers.d/clamav.conf"]}
CONF = {"/usr/lib/sysusers.d/clamav.conf": 'u clamav 64 "Clam AntiVirus" -\n'}


def _change(key, a, b, mtime=MTIME, **extra):
    fields = {"size": [a, b], "mtime": [1790969191, mtime]}
    fields.update(extra)
    return {"key": key, "fields": fields}


REAL = [_change("etc_passwd", 1971, 2020), _change("etc_shadow", 956, 978), _change("etc_group", 1054, 1067)]


def _verify(changes, *, log=LOG, passwd=PASSWD, group=GROUP, sysusers=None, conf=None):
    files = {"/etc/passwd": passwd, "/etc/group": group, **(conf or CONF)}
    return verify_account_file_changes(
        changes,
        log_text=log,
        package_files=lambda pkg: (sysusers or SYSUSERS).get(pkg, []),
        read_text=lambda p: files.get(p, ""),
    )


class PackageAccountVerifyTests(unittest.TestCase):
    def test_transactions_are_parsed_with_packages(self):
        tx = parse_pacman_transactions(LOG)
        self.assertEqual(len(tx), 2)
        self.assertIn("clamav", tx[1]["packages"])
        self.assertLessEqual(tx[1]["start"], MTIME)

    def test_real_clamav_install_is_verified(self):
        res = _verify(REAL)
        self.assertTrue(res["verified"], res)
        self.assertEqual(res["accounts"], ["clamav"])
        self.assertEqual(res["packages"], ["clamav"])
        self.assertIn("clamav", res["reason_tr"])

    def test_extra_bytes_beyond_the_declared_account_stay_a_threat(self):
        res = _verify([_change("etc_passwd", 1971, 2021), REAL[1], REAL[2]])
        self.assertFalse(res["verified"])

    def test_change_outside_any_pacman_transaction_stays_a_threat(self):
        res = _verify([_change("etc_passwd", 1971, 2020, mtime=MTIME + 3600)])
        self.assertFalse(res["verified"])

    def test_account_not_declared_by_the_transaction_packages_stays_a_threat(self):
        res = _verify(REAL, sysusers={"clamav": []})
        self.assertFalse(res["verified"])

    def test_uid0_or_login_shell_account_is_never_accepted(self):
        bad = PASSWD.replace("clamav:x:64:64:Clam AntiVirus:/:/usr/bin/nologin", "clamav:x:0:0:Clam AntiVirus:/:/usr/bin/bash")
        delta = len("clamav:x:0:0:Clam AntiVirus:/:/usr/bin/bash\n")
        res = _verify([_change("etc_passwd", 1971, 1971 + delta)], passwd=bad)
        self.assertFalse(res["verified"])

    def test_permission_or_owner_change_is_not_explained_by_sysusers(self):
        res = _verify([_change("etc_passwd", 1971, 2020, mode=["0644", "0666"])])
        self.assertFalse(res["verified"])

    def test_other_sensitive_files_are_out_of_scope(self):
        res = _verify([_change("etc_sudoers", 10, 59)])
        self.assertFalse(res["verified"])


if __name__ == "__main__":
    unittest.main()


class GuardianIntegrationTests(unittest.TestCase):
    """Guardian keeps a verified package account change in history only; anything else stays an alert."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from yaver_linux.agent.guardian import GuardianService
        self.td = tempfile.TemporaryDirectory()
        self.alerts = []
        self.g = GuardianService(Path(self.td.name), on_alert=lambda f, c: self.alerts.append(f["rule_id"]),
                                 dnd_getter=lambda: False)

    def tearDown(self):
        self.td.cleanup()

    def _scan(self, t, meta):
        from unittest.mock import patch
        import tests.test_guardian_lifecycle_dec5c as life
        snap = life.base_snap(t, persistence={"autostart_files": [], "user_systemd_units": [], "sensitive_metadata": meta})
        with patch("yaver_linux.agent.guardian.detect_active_workload", return_value={}):
            return self.g.run_scan(manual=False, snapshot_override=snap, record_baseline=True)

    def _two_scans(self, verdict):
        from unittest.mock import patch
        before = {"etc_passwd": {"exists": True, "mtime": 1790969191, "size": 1971, "mode": "0o644", "uid": 0}}
        after = {"etc_passwd": {"exists": True, "mtime": MTIME, "size": 2020, "mode": "0o644", "uid": 0}}
        self._scan("2026-12-07T14:20:00+00:00", before)
        with patch("yaver_linux.agent.package_account_verify.verify_account_file_changes", return_value=verdict):
            return self._scan("2026-12-07T14:30:00+00:00", after)

    def test_verified_package_account_goes_to_history_without_alert(self):
        self._two_scans({"verified": True, "accounts": ["clamav"], "packages": ["clamav"], "reason_tr": "Doğrulanmış paket işlemi: clamav"})
        self.assertFalse([i for i in self.g.list_issues("active") if i["rule_id"] == "sensitive_file_changed"])
        hist = [i for i in self.g.list_issues("resolved") if i["rule_id"] == "sensitive_file_changed"]
        self.assertTrue(hist and "clamav" in hist[0]["resolution_tr"])
        self.assertNotIn("sensitive_file_changed", self.alerts)

    def test_unverified_account_change_is_a_high_alert(self):
        self._two_scans({"verified": False, "reason_tr": "eşleşmiyor", "accounts": [], "packages": []})
        issue = next(i for i in self.g.list_issues("active") if i["rule_id"] == "sensitive_file_changed")
        self.assertEqual(issue["severity"], "high")

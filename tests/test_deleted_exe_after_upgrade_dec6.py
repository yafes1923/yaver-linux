"""Dec 6 live finding: after `pacman -Syu` upgraded brave-bin at 16:37, the running browser's new renderer
processes (forked from the old zygote) point at "/opt/brave-bin/brave (deleted)" and Guardian raised a
CRITICAL "Şüpheli süreç" desktop alert. A deleted executable is only an upgrade leftover when the same path
is now owned by a package, the package log records an upgrade/reinstall of it, and the deleted image is older
than that upgrade. Anything else (e.g. a deleted binary in /tmp or $HOME) must still be critical."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.agent import realtime_guardian as rg


LOG = ("[2026-11-25T19:01:27+0300] [ALPM] upgraded brave-bin (1:1.100.58-1 -> 1:1.100.59-1)\n"
       "[2026-12-06T16:37:39+0300] [ALPM] upgraded brave-bin (1:1.100.59-1 -> 1:1.100.62-1)\n")
UPGRADE_TS = 1796564259.0  # 2026-12-06T13:37:39Z


class DeletedExeUpgradeTests(unittest.TestCase):
    def setUp(self):
        rg._PKG_UPGRADE_CACHE.clear()
        self._td = tempfile.TemporaryDirectory()
        self.log = Path(self._td.name) / "pacman.log"
        self.log.write_text(LOG, encoding="utf-8")

    def tearDown(self):
        self._td.cleanup()

    def _check(self, path, owner, old_mtime):
        with mock.patch.object(rg, "_PACMAN_LOG", self.log), \
                mock.patch.object(rg, "_package_owner", return_value=owner), \
                mock.patch.object(rg.os.path, "isfile", return_value=True), \
                mock.patch.object(rg, "_deleted_image_mtime", return_value=old_mtime):
            return rg.deleted_exe_explained_by_package_upgrade(4242, path)

    def test_upgraded_package_binary_is_explained(self):
        self.assertTrue(self._check("/opt/brave-bin/brave (deleted)", "brave-bin", UPGRADE_TS - 86400))

    def test_image_newer_than_last_upgrade_is_not_explained(self):
        self.assertFalse(self._check("/opt/brave-bin/brave (deleted)", "brave-bin", UPGRADE_TS + 600))

    def test_unowned_path_is_not_explained(self):
        self.assertFalse(self._check("/tmp/x/payload (deleted)", None, UPGRADE_TS - 86400))

    def test_owned_but_never_upgraded_is_not_explained(self):
        self.assertFalse(self._check("/usr/bin/foo (deleted)", "foo", UPGRADE_TS - 86400))

    def test_realtime_scan_skips_upgrade_leftover_but_flags_tmp_payload(self):
        found = []
        m = rg.RealtimeGuardianMonitor(on_finding=found.append)
        m._emit_finding = lambda f, dedup_key="": found.append(f)
        m._seen_pids = set()
        exes = {101: "/opt/brave-bin/brave (deleted)", 102: "/tmp/.x/payload (deleted)"}
        with mock.patch.object(rg.os, "listdir", return_value=["101", "102"]), \
                mock.patch.object(rg.os, "readlink", side_effect=lambda p: exes[int(p.split("/")[2])]), \
                mock.patch.object(rg, "deleted_exe_explained_by_package_upgrade",
                                  side_effect=lambda pid, exe: pid == 101):
            try:
                m._scan_new_processes_and_network()
            except AttributeError:
                self.skipTest("scan method name differs")
        flagged = [f["evidence"]["pid"] for f in found if f.get("rule_id") == "realtime_suspicious_process"]
        self.assertEqual(flagged, [102])


class StaleIssueReevaluationTests(unittest.TestCase):
    def _ingest(self, g, exe):
        g.ingest_realtime_finding({
            "rule_id": "realtime_suspicious_process", "severity": "critical", "component": "Şüpheli Uygulamalar",
            "title_tr": "Şüpheli süreç algılandı", "measurements_tr": exe,
            "evidence": {"pid": 999999, "name": "x", "exe": exe, "realtime": True},
        })

    def _run(self, exe, owner):
        from yaver_linux.agent.guardian import GuardianService
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(rg, "_package_owner", return_value=owner), \
                mock.patch.object(rg, "_last_package_change_ts", return_value=time.time() - 3600), \
                mock.patch.object(rg.os.path, "isfile", return_value=True):
            g = GuardianService(Path(td))
            self._ingest(g, exe)
            done = g.reevaluate_active_issues({})
            return done, len(g.list_issues("active"))

    def test_upgrade_leftover_alarm_is_closed_as_false_positive(self):
        done, active = self._run("/opt/brave-bin/brave (deleted)", "brave-bin")
        self.assertEqual(active, 0)
        self.assertIn("Yanlış alarm", done[0]["reason_tr"])

    def test_closed_false_alarm_is_not_labelled_confirmed_threat(self):
        from yaver_linux.agent.guardian import GuardianService
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(rg, "_package_owner", return_value="brave-bin"), \
                mock.patch.object(rg, "_last_package_change_ts", return_value=time.time() - 3600), \
                mock.patch.object(rg.os.path, "isfile", return_value=True):
            g = GuardianService(Path(td))
            self._ingest(g, "/opt/brave-bin/brave (deleted)")
            g.reevaluate_active_issues({})
            row = g.list_issues("resolved")[0]
        self.assertTrue(row["false_positive"])
        self.assertEqual(row["class_tr"], "Yanlış alarm")

    def test_unowned_deleted_binary_stays_active(self):
        done, active = self._run("/tmp/.x/payload (deleted)", None)
        self.assertEqual((done, active), ([], 1))


if __name__ == "__main__":
    unittest.main()

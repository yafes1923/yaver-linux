"""Dec 6 audit: quarantine only moved the file, keeping its name/extension (.desktop, .sh) and exec bits.
Isolation now means: stored under a neutral name, not executable/readable by others in a 0700 vault, hash
recorded; restore re-applies the original mode, verifies the hash and never overwrites a newer file."""
from __future__ import annotations

import hashlib
import os
import stat
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.guardian import GuardianService


class QuarantineIsolationTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="jarvis-qiso-")
        self.rt = Path(self._td.name)
        self.g = GuardianService(self.rt)
        self.sample = self.rt / "harmless_test_helper.sh"
        self.sample.write_text("#!/bin/sh\necho zararsiz\n", encoding="utf-8")
        os.chmod(self.sample, 0o755)
        self.sha = hashlib.sha256(self.sample.read_bytes()).hexdigest()
        self.g.ingest_realtime_finding({
            "rule_id": "realtime_persistence_event", "severity": "high", "title_tr": "Yeni otomatik başlatma dosyası",
            "measurements_tr": f"Yeni dosya: {self.sample.name}",
            "evidence": {"target": str(self.sample), "target_name": self.sample.name},
        })
        self.res = self.g.remediate_issue(self.g.list_issues("active")[0]["key"], approved=True)
        self.item = self.g.list_quarantine_items()[0]
        self.qpath = Path(self.item["quarantined_path"])

    def tearDown(self):
        self._td.cleanup()

    def test_stored_file_is_not_executable_and_has_neutral_name(self):
        mode = stat.S_IMODE(self.qpath.stat().st_mode)
        self.assertEqual(mode & 0o777, 0o400)
        self.assertFalse(self.qpath.name.endswith((".sh", ".desktop")))
        self.assertEqual(stat.S_IMODE(self.qpath.parent.stat().st_mode), 0o700)
        self.assertEqual(hashlib.sha256(self.qpath.read_bytes()).hexdigest(), self.sha)

    def test_restore_reapplies_mode_and_verifies_hash(self):
        r = self.g.restore_quarantine_item(self.item["id"])
        self.assertTrue(r["ok"], r)
        self.assertEqual(stat.S_IMODE(self.sample.stat().st_mode), 0o755)
        self.assertEqual(hashlib.sha256(self.sample.read_bytes()).hexdigest(), self.sha)

    def test_restore_never_overwrites_a_newer_file(self):
        self.sample.write_text("user recreated\n", encoding="utf-8")
        r = self.g.restore_quarantine_item(self.item["id"])
        self.assertFalse(r["ok"])
        self.assertEqual(self.sample.read_text(encoding="utf-8"), "user recreated\n")
        self.assertTrue(self.qpath.is_file())


class SiblingAlarmTests(unittest.TestCase):
    def test_sibling_alarm_closes_only_when_file_is_in_vault(self):
        from unittest import mock
        with tempfile.TemporaryDirectory(prefix="jarvis-qsib-") as td:
            home = Path(td) / "home"; auto = home / ".config" / "autostart"; auto.mkdir(parents=True)
            f = auto / "zararsiz.desktop"; f.write_text("[Desktop Entry]\nHidden=true\n", encoding="utf-8")
            with mock.patch("pathlib.Path.home", return_value=home), mock.patch(
                "yaver_linux.agent.guardian.sample_jarvis_tree_breakdown",
                return_value=(832.0, 1, {"core_mib": 832.0}),
            ), mock.patch(
                # Ana makinede o sırada ffmpeg/Blender çalışıyorsa "rendering" kuralı susturur; test yalıtılmalı.
                "yaver_linux.agent.guardian.detect_active_workload",
                return_value={"rendering": False, "heavy_legitimate": False},
            ):
                g = GuardianService(Path(td) / "rt")
                g.ingest_realtime_finding({"rule_id": "realtime_persistence_event", "severity": "high",
                                           "title_tr": "t", "measurements_tr": "m",
                                           "evidence": {"target": str(f), "target_name": f.name}})
                g.ingest_realtime_finding({"rule_id": "persistence_changed", "severity": "medium",
                                           "title_tr": "t2", "measurements_tr": "m2",
                                           "evidence": {"new_autostart": [f.name]}})
                keys = {i["rule_id"]: i["key"] for i in g.list_issues("active")}
                g.remediate_issue(keys["realtime_persistence_event"], approved=True)
                g.reevaluate_active_issues({})
                active = g.list_issues("active")
                self.assertTrue({issue["key"] for issue in active}.isdisjoint(keys.values()))
                self.assertIn("jarvis_self_pss", {issue["rule_id"] for issue in active})


if __name__ == "__main__":
    unittest.main()

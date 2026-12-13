"""Claude audit (Dec 7): installing yaver-muhafiz.service raised `persistence_changed` against Yaver itself.

install_daemon_service called record_yaver_managed_file() without the unit content; the TypeError was swallowed,
so the unit was never entered in the managed ledger and looked like a foreign persistence item.
"""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux.agent import guardian_daemon
from yaver_linux.agent.guardian import _MANAGED_LEDGER


class DaemonUnitLedgerTests(unittest.TestCase):
    def test_installed_unit_is_recorded_by_exact_content(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            units = root / "units"
            with patch.object(guardian_daemon, "_user_systemd_dir", return_value=units), \
                 patch.object(guardian_daemon.shutil, "which", return_value=None):
                res = guardian_daemon.install_daemon_service(root / "profile", project_root=root, start_now=False)
            unit = Path(res["unit_path"])
            ledger = json.loads((root / "profile" / "actions" / _MANAGED_LEDGER).read_text())
            self.assertEqual(ledger.get(str(unit)), hashlib.sha256(unit.read_bytes()).hexdigest())


if __name__ == "__main__":
    unittest.main()


class DaemonUnitProvenanceTests(unittest.TestCase):
    def test_rendered_unit_is_recognised_and_an_edited_one_is_not(self):
        from yaver_linux.agent.guardian_daemon import is_installed_daemon_unit, render_daemon_unit
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            unit = root / "yaver-muhafiz.service"
            unit.write_text(render_daemon_unit(root / "profile", project_root=root))
            self.assertTrue(is_installed_daemon_unit(unit))
            unit.write_text(unit.read_text().replace("Nice=10\n", "Nice=10\nExecStartPost=/tmp/x\n"))
            self.assertFalse(is_installed_daemon_unit(unit))

    def test_realtime_guardian_recognises_exact_daemon_unit_and_alerts_on_tamper(self):
        from yaver_linux.agent.guardian_daemon import render_daemon_unit
        from yaver_linux.agent.realtime_guardian import RealtimeGuardianMonitor
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            unit = root / "yaver-muhafiz.service"
            unit.write_text(render_daemon_unit(root / "profile", project_root=root))
            mon = RealtimeGuardianMonitor(on_finding=lambda *_: None)
            self.assertTrue(mon._is_own_jarvis_artifact(unit))
            unit.write_text(unit.read_text().replace("Nice=10\n", "Nice=10\nExecStartPost=/tmp/evil\n"))
            self.assertFalse(mon._is_own_jarvis_artifact(unit))


class DaemonStatusPerProfileTests(unittest.TestCase):
    def test_unit_of_another_profile_is_not_reported_as_installed(self):
        from yaver_linux.agent.guardian_daemon import render_daemon_unit
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            units = root / "units"
            units.mkdir()
            (units / "yaver-muhafiz.service").write_text(render_daemon_unit(root / "owner", project_root=root))
            with patch.object(guardian_daemon, "_user_systemd_dir", return_value=units), \
                 patch.object(guardian_daemon.shutil, "which", return_value=None):
                self.assertTrue(guardian_daemon.daemon_service_status(root / "owner" / "actions")["installed"])
                other = guardian_daemon.daemon_service_status(root / "test" / "actions")
                self.assertFalse(other["installed"])
                self.assertFalse(other["active"])

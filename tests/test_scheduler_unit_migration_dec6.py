"""Dec 6 owner report: the installed jarvis-scheduler unit kept an old template after Yaver updates,
so the owner had to switch the background scheduler off and on by hand. Installed units are now
migrated to the current template on start, keeping their mode and enabled state, and only for the
profile they belong to."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.agent.automation import AutomationService


def _svc(runtime: Path, unit_dir: Path) -> AutomationService:
    s = AutomationService.__new__(AutomationService)
    s.runtime_dir = runtime
    s._systemd_user_dir = lambda: unit_dir
    s.systemd_timer_status = lambda: {"active": True}
    return s


OLD_SVC = ('[Unit]\nDescription=Yaver Linux Background Task Tick (Non-Root)\nAfter=graphical-session.target\n\n'
           '[Service]\nType=oneshot\nNice=10\nExecStart="/x/jarvis" {mode} --profile "{profile}"\nNoNewPrivileges=yes\n')


class UnitMigrationTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        root = Path(self._td.name)
        self.runtime = root / "rt"; self.runtime.mkdir()
        self.units = root / "units"; self.units.mkdir()
        self.svc = self.units / "yaver-zamanlayici.service"
        self.timer = self.units / "yaver-zamanlayici.timer"

    def tearDown(self):
        self._td.cleanup()

    def _install(self, mode, profile):
        self.svc.write_text(OLD_SVC.format(mode=mode, profile=profile), encoding="utf-8")
        self.timer.write_text("[Timer]\nOnCalendar=daily\n", encoding="utf-8")

    @mock.patch("yaver_linux.agent.automation.subprocess.run")
    def test_old_unit_is_rewritten_keeping_mode_and_restarted(self, run):
        self._install("--discover-component-updates", self.runtime)
        out = _svc(self.runtime, self.units).migrate_systemd_units()
        self.assertTrue(out["migrated"])
        text = self.svc.read_text(encoding="utf-8")
        self.assertIn("PassEnvironment=", text)
        self.assertIn("--discover-component-updates", text)
        cmds = [c.args[0] for c in run.call_args_list]
        self.assertIn(["systemctl", "--user", "daemon-reload"], cmds)
        self.assertIn(["systemctl", "--user", "restart", "yaver-zamanlayici.timer"], cmds)

    @mock.patch("yaver_linux.agent.automation.subprocess.run")
    def test_due_job_mode_is_kept(self, run):
        self._install("--run-due-jobs", self.runtime)
        _svc(self.runtime, self.units).migrate_systemd_units()
        self.assertIn("--run-due-jobs", self.svc.read_text(encoding="utf-8"))
        self.assertIn("OnUnitActiveSec=", self.timer.read_text(encoding="utf-8"))

    @mock.patch("yaver_linux.agent.automation.subprocess.run")
    def test_another_profiles_unit_is_never_touched(self, run):
        self._install("--run-due-jobs", "/home/owner/.runtime")
        before = self.svc.read_text(encoding="utf-8")
        out = _svc(self.runtime, self.units).migrate_systemd_units()
        self.assertFalse(out["migrated"])
        self.assertEqual(before, self.svc.read_text(encoding="utf-8"))
        run.assert_not_called()

    @mock.patch("yaver_linux.agent.automation.subprocess.run")
    def test_another_profiles_unit_cannot_be_enabled_or_disabled(self, run):
        self._install("--run-due-jobs", "/home/owner/.runtime")
        before = self.svc.read_bytes(), self.timer.read_bytes()
        service = AutomationService(self.runtime)
        service._systemd_user_dir = lambda: self.units
        self.assertTrue(service.systemd_timer_status()["other_profile"])
        for enabled in (True, False):
            self.assertTrue(service.set_systemd_timer_enabled(enabled)["other_profile"])
        self.assertEqual(before, (self.svc.read_bytes(), self.timer.read_bytes()))
        run.assert_not_called()

    @mock.patch("yaver_linux.agent.automation.subprocess.run")
    def test_current_unit_is_left_alone(self, run):
        s = _svc(self.runtime, self.units)
        svc, timer = s._render_systemd_units(discovery_only=False, svc_name="yaver-zamanlayici.service")
        self.svc.write_text(svc, encoding="utf-8"); self.timer.write_text(timer, encoding="utf-8")
        self.assertFalse(s.migrate_systemd_units()["migrated"])
        run.assert_not_called()


class OtherProfileUnitProvenanceTests(unittest.TestCase):
    """A test profile must not report the owner profile's freshly rewritten scheduler units as foreign start-up
    items, while a modified copy (extra command) still counts as foreign."""
    def test_byte_identical_render_is_jarvis_owned_and_tampering_is_not(self):
        from yaver_linux.agent.guardian import _is_jarvis_rendered_unit
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); owner = root / "owner-rt"; owner.mkdir(); units = root / "u"; units.mkdir()
            s = _svc(owner, units)
            svc, timer = s._render_systemd_units(discovery_only=False, svc_name="yaver-zamanlayici.service")
            (units / "yaver-zamanlayici.service").write_text(svc, encoding="utf-8")
            (units / "yaver-zamanlayici.timer").write_text(timer, encoding="utf-8")
            self.assertTrue(_is_jarvis_rendered_unit(units / "yaver-zamanlayici.service"))
            self.assertTrue(_is_jarvis_rendered_unit(units / "yaver-zamanlayici.timer"))
            (units / "yaver-zamanlayici.service").write_text(svc + "ExecStartPost=/tmp/x\n", encoding="utf-8")
            self.assertFalse(_is_jarvis_rendered_unit(units / "yaver-zamanlayici.service"))


if __name__ == "__main__":
    unittest.main()

"""2026-12-14 Claude kalite denetimi: Jarvis -> Yaver geçişinde etkin otomasyon aktarıldı, ancak
eski `jarvis-scheduler.timer` durduruldu ve `yaver-zamanlayici.timer` hiç kurulmadı; sahibin günlük
görevi sessizce çalışmayı bıraktı. Devralma, eski birimi silmeden yeni zamanlayıcıyı kurmalıdır."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.agent.automation import AutomationService, adopt_legacy_scheduler


def _args(title, query, hhmm="22:00"):
    return {"title": title, "description": title, "task_type": "recurring",
            "schedule": {"kind": "daily", "time_hhmm": hhmm},
            "steps": [{"id": "r", "capability": "agent.research_summary", "arguments": {"query": query, "goal": query}}]}


class LegacySchedulerAdoptionTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.cfg = self.root / "config"
        self.units = self.cfg / "systemd" / "user"
        self.units.mkdir(parents=True)
        self.runtime = self.root / "profile" / "actions"
        self.runtime.mkdir(parents=True)
        env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.cfg)})
        env.start(); self.addCleanup(env.stop)
        which = mock.patch("yaver_linux.agent.automation.shutil.which", return_value=None)
        which.start(); self.addCleanup(which.stop)

    def _legacy(self):
        (self.units / "jarvis-scheduler.service").write_text(
            '[Service]\nExecStart="/x/jarvis" --run-due-jobs --profile "/x/.runtime/actions"\n', encoding="utf-8")
        (self.units / "jarvis-scheduler.timer").write_text("[Timer]\nOnUnitActiveSec=60\n", encoding="utf-8")

    def _task(self):
        svc = AutomationService(self.runtime, agent_service=None, mode_getter=lambda: "Root")
        self.assertTrue(svc._cap_create_task(_args("Steam ücretsiz oyun takibi", "Steam ücretsiz"), {}, None)["ok"])

    def test_active_task_with_legacy_unit_installs_yaver_timer_and_keeps_legacy_files(self):
        self._legacy(); self._task()
        result = adopt_legacy_scheduler(self.runtime)
        self.assertTrue(result["adopted"])
        svc = (self.units / "yaver-zamanlayici.service").read_text(encoding="utf-8")
        self.assertIn("--run-due-jobs", svc)
        self.assertIn(str(self.runtime.resolve()), svc)
        self.assertTrue((self.units / "yaver-zamanlayici.timer").is_file())
        self.assertTrue((self.units / "jarvis-scheduler.service").is_file(), "geri dönüş için korunmalı")

    def test_no_legacy_unit_is_noop(self):
        self._task()
        self.assertFalse(adopt_legacy_scheduler(self.runtime)["adopted"])
        self.assertFalse((self.units / "yaver-zamanlayici.timer").exists())

    def test_no_active_task_is_noop(self):
        self._legacy()
        AutomationService(self.runtime, agent_service=None)
        self.assertFalse(adopt_legacy_scheduler(self.runtime)["adopted"])
        self.assertFalse((self.units / "yaver-zamanlayici.timer").exists())

    def test_existing_yaver_timer_is_not_rewritten(self):
        self._legacy(); self._task()
        (self.units / "yaver-zamanlayici.service").write_text("custom", encoding="utf-8")
        (self.units / "yaver-zamanlayici.timer").write_text("custom", encoding="utf-8")
        self.assertFalse(adopt_legacy_scheduler(self.runtime)["adopted"])
        self.assertEqual((self.units / "yaver-zamanlayici.service").read_text(encoding="utf-8"), "custom")

    def test_component_discovery_marker_moves_to_yaver_profile_root(self):
        (self.units / "jarvis-component-discovery.enabled").write_text("/x/.runtime\n", encoding="utf-8")
        result = adopt_legacy_scheduler(self.runtime)
        self.assertTrue(result["discovery_adopted"])
        self.assertEqual((self.units / "yaver-component-discovery.enabled").read_text(encoding="utf-8").strip(),
                         str(self.runtime.resolve().parent))
        self.assertTrue((self.units / "jarvis-component-discovery.enabled").is_file())
        # Muhafız, Yaver'in kendi yazdığı işareti "kaynağı doğrulanamadı" diye bildirmemeli.
        import hashlib, json
        ledger = json.loads((self.runtime / "jarvis-managed-files.json").read_text(encoding="utf-8"))
        marker = self.units / "yaver-component-discovery.enabled"
        self.assertEqual(ledger.get(str(marker)), hashlib.sha256(marker.read_bytes()).hexdigest())

    def test_discovery_only_toggle_records_marker_provenance(self):
        import hashlib, json
        svc = AutomationService(self.runtime, agent_service=None)
        svc.set_systemd_timer_enabled(True, discovery_only=True, preserve_automation=False)
        ledger = json.loads((self.runtime / "jarvis-managed-files.json").read_text(encoding="utf-8"))
        marker = self.units / "yaver-component-discovery.enabled"
        self.assertEqual(ledger.get(str(marker)), hashlib.sha256(marker.read_bytes()).hexdigest())


if __name__ == "__main__":
    unittest.main()

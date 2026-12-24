"""An area that was never checked must not be summarised as clean (found in the live interface on a fresh profile)."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.agent.guardian import DEFAULT_GUARDIAN_THRESHOLDS, GuardianService, system_journal_readable


class UncheckedIsNotCleanTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.guardian = GuardianService(Path(folder.name))
        self.addCleanup(self.guardian.close)

    def summary(self, **snap):
        return self.guardian.build_dashboard_summary(snap=snap or None, active_issues=[], pending_rows=[])

    def test_fresh_profile_says_not_checked_yet(self) -> None:
        dash = self.summary()
        for block_id in ("malware_status", "verified_vulnerabilities"):
            block = dash["by_id"][block_id]
            self.assertEqual(block["tier"], "unverified", block)
            self.assertEqual(block["badge_tr"], "Doğrulanamadı")
        text = " ".join(b["headline_tr"] + " " + b["detail_tr"] for b in dash["blocks"][:2])
        for false_comfort in ("doğrulanmış açık yok", "koruma izlemede", "bulgusu yok"):
            self.assertNotIn(false_comfort, text)
        self.assertEqual(dash["overall_tier"], "unverified")
        self.assertEqual(dash["overall_label_tr"], "Denetim henüz tamamlanmadı")

    def test_checked_packages_without_match_are_clean(self) -> None:
        dash = self.summary(vulnerabilities={"available": True, "advisory_fresh": True, "matched": []})
        self.assertEqual(dash["by_id"]["verified_vulnerabilities"]["tier"], "clean")

    def test_finished_file_scan_is_reported_as_clean(self) -> None:
        self.guardian._last_malware_scan = {"scanned_at_tr": "24.12.2026 01:00", "scanned_files": 12}
        block = self.summary()["by_id"]["malware_status"]
        self.assertEqual(block["tier"], "clean")
        self.assertIn("12 dosya", block["detail_tr"])

    def test_running_antivirus_counts_as_watching(self) -> None:
        with mock.patch.object(self.guardian, "realtime_status", return_value={"antivirus_worker_alive": True}):
            block = self.summary()["by_id"]["malware_status"]
        self.assertEqual(block["tier"], "clean")
        self.assertIn("henüz tam dosya taraması yapılmadı", block["detail_tr"])

    def test_a_dead_antivirus_worker_is_not_protection(self) -> None:
        state = {"antivirus_realtime_enabled": True, "antivirus_worker_alive": False}
        with mock.patch.object(self.guardian, "realtime_status", return_value=state):
            self.assertEqual(self.summary()["by_id"]["malware_status"]["tier"], "unverified")

    def journal_cards(self, **journal):
        health, _security = self.guardian.build_ui_cards({"journal": journal}, [], dict(DEFAULT_GUARDIAN_THRESHOLDS))
        cards = {c["id"]: c for c in health}
        return cards["hardware_errors"], cards["stability"]

    def test_silence_without_journal_permission_is_not_measured(self) -> None:
        for card in self.journal_cards(available=True, system_visible=False):
            self.assertEqual((card["headline"], card["status"], card["measured"]), ("Ölçülemedi", "partial", False))
            self.assertIn("okuma izni yok", card["subtitle"])

    def test_events_that_are_visible_are_still_shown(self) -> None:
        driver, stability = self.journal_cards(
            available=True, system_visible=False, kwin_errors=["kwin: crash"], crashes=["app: dumped core"])
        self.assertEqual((driver["headline"], driver["status"]), ("1 sürücü hatası", "attention"))
        self.assertEqual((stability["headline"], stability["status"]), ("1 olay", "attention"))

    def test_readable_journal_without_errors_stays_clean(self) -> None:
        driver, stability = self.journal_cards(available=True, system_visible=True)
        self.assertEqual((driver["headline"], stability["headline"]), ("Hata yok", "Kararlı"))

    def test_journal_permission_is_read_from_the_files(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "machine").mkdir()
            self.assertFalse(system_journal_readable((root, root / "missing")))
            (root / "machine/user-1000.journal").touch()
            self.assertFalse(system_journal_readable((root,)))
            (root / "machine/system.journal").touch()
            self.assertTrue(system_journal_readable((root,)))


if __name__ == "__main__":
    unittest.main()

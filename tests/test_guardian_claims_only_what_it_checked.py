"""2026-12-24: findings of an independent review. A stopped scan, an old advisory list, an unanswered package manager or an unreadable
journal is not a clean result."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux.agent import guardian as g

SCAN = {"scanned_at_tr": "24.12.2026 10:00", "scanned_files": 900, "cached_skipped": 0, "cancelled": False, "custom_paths": []}


class OnlyWhatWasCheckedTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.guardian = g.GuardianService(Path(folder.name), on_alert=lambda *_: None, dnd_getter=lambda: False)

    def blocks(self, vulnerabilities=None, **more):
        return self.guardian.build_dashboard_summary(snap={"vulnerabilities": vulnerabilities or {"available": False}}, active_issues=[], **more)["by_id"]

    def test_a_stopped_or_single_file_scan_is_not_a_clean_computer(self):
        for change, tier in (({}, "clean"), ({"scanned_files": 0, "cached_skipped": 40}, "clean"), ({"cancelled": True}, "unverified"),
                             ({"custom_paths": ["/tmp/a"]}, "unverified"), ({"scanned_files": 0}, "unverified")):
            self.guardian._last_malware_scan = {**SCAN, **change}
            self.assertEqual(self.blocks()["malware_status"]["tier"], tier, change)

    def test_packages_are_clean_only_against_a_current_advisory_list(self):
        for vulnerabilities, tier, words in (({"available": True, "advisory_fresh": True}, "clean", "doğrulanmış açık yok"),
                                             ({"available": True, "advisory_fresh": False, "advisory_age_hours": 400}, "unverified", "güncel değil"),
                                             ({"available": True}, "unverified", "henüz denetlenmedi"), ({}, "unverified", "henüz denetlenmedi")):
            block = self.blocks(vulnerabilities)["verified_vulnerabilities"]
            self.assertEqual(block["tier"], tier, vulnerabilities)
            self.assertIn(words, block["headline_tr"])

    def test_no_answer_about_updates_is_not_no_updates(self):
        with patch.object(g, "_PENDING_UPDATES_CACHE", (0.0, [])), patch.object(g, "_PENDING_UPDATES_ANSWERED", False), \
                patch.object(g.shutil, "which", return_value=None):
            self.assertEqual(self.blocks()["pending_security_updates"]["tier"], "unverified")
        self.assertEqual(self.blocks(pending_rows=[])["pending_security_updates"]["tier"], "clean")
        answer = g.subprocess.CompletedProcess([], 1, "", "")  # pacman -Qu: nothing to update
        with patch.object(g, "_PENDING_UPDATES_CACHE", (0.0, [])), patch.object(g, "_PENDING_UPDATES_ANSWERED", False), \
                patch.object(g.shutil, "which", return_value="/usr/bin/pacman"), patch.object(g.subprocess, "run", return_value=answer):
            g._read_local_pending_updates()
            self.assertTrue(g._pending_updates_known())

    def cards(self, journal=None):
        health, security = self.guardian.build_ui_cards({"journal": journal or {}}, [], dict(g.DEFAULT_GUARDIAN_THRESHOLDS))
        return {c["id"]: c for c in (*health, *security)}

    def test_the_activity_card_names_what_was_not_checked(self):
        self.assertEqual(self.cards()["suspicious_apps"]["headline"], "Henüz denetlenmedi")
        self.guardian.set_state("last_malware_scan", {**SCAN, "summary_tr": "Tam tarama tamamlandı"})  # kept over a restart
        card = self.cards()["suspicious_apps"]
        self.assertEqual((card["headline"], card["measured"]), ("Tehdit saptanmadı", True))
        self.assertIn("Tam tarama tamamlandı", str(card["details"]))

    def test_failed_logins_are_not_zero_when_the_journal_cannot_be_read(self):
        def logins(journal): return next(r["value"] for r in self.cards(journal)["integrity"]["view"]["rows"] if r["label"] == "Kimlik doğrulama hatası")
        self.assertEqual(logins({"available": True, "system_visible": False}), "Ölçülemedi")
        self.assertEqual(logins({"available": True, "system_visible": True}), "0 kayıt")


if __name__ == "__main__":
    unittest.main()

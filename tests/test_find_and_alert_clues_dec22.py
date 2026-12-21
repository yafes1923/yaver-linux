"""File search that says when it stopped early, and the clue for an access whose program could not be named (2026-12-22)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from yaver_linux import app_context
from yaver_linux.agent import files


class FindFilesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        service = type("S", (files.FileOperationService,), {"root": self.root})
        self.service = service.__new__(service)

    def put(self, rel):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")

    def test_a_big_early_folder_does_not_hide_a_later_file(self):
        big = self.root / "aaa" / "node_modules"
        big.mkdir(parents=True)
        for i in range(6500):
            (big / f"p{i}").touch()
        self.put("zzz/eski/gunes-rozeti.svg")
        res = self.service.find_files("gunes-rozeti")
        self.assertEqual([m["name"] for m in res["matches"]], ["gunes-rozeti.svg"])

    def test_turkish_letters_and_separators_do_not_matter_and_exact_names_come_first(self):
        self.put("a/rozet_gunes.txt")
        self.put("b/c/Güneş Rozeti.svg")
        res = self.service.find_files("Güneş Rozeti")
        self.assertEqual(res["matches"][0]["name"], "Güneş Rozeti.svg")
        self.assertEqual(self.service.find_files("gunes-rozeti")["matches"][0]["name"], "Güneş Rozeti.svg")

    def test_a_cut_search_does_not_claim_the_file_is_missing(self):
        for i in range(30):
            self.put(f"k{i}/dosya.txt")
        with patch.object(files, "MAX_FIND_ENTRIES", 10):
            res = self.service.find_files("yok-boyle-bir-sey")
        self.assertFalse(res["complete"])
        self.assertIn("tüm klasörler taranmadı", res["summary"])
        self.assertTrue(self.service.find_files("yok-boyle-bir-sey")["complete"])

    def test_hidden_files_and_links_stay_out(self):
        self.put(".gizli/rozet.txt")
        self.put("acik/baska.txt")
        (self.root / "rozet-link").symlink_to(self.root / "acik")
        self.assertEqual(self.service.find_files("rozet")["matches"], [])


class SameMomentServiceTests(unittest.TestCase):
    def setUp(self):
        app_context._services_at.clear()
        self.addCleanup(app_context._services_at.clear)

    def issue(self, **accessor):
        return {"evidence": {"event_time_epoch": 1797886803.14, "accessors": [{"pid": 6255, "exe": "", **accessor}]}}

    def run_with(self, issue, rows):
        out = SimpleNamespace(stdout="\n".join(json.dumps(r) for r in rows))
        with patch.object(app_context.subprocess, "run", return_value=out) as run:
            return app_context._same_moment_services(issue), run

    def test_nightly_password_file_check_is_named_as_a_possible_source(self):
        res, _ = self.run_with(self.issue(), [
            {"UNIT": "shadow.service", "MESSAGE": "Started Verify integrity of password and group files."},
            {"UNIT": "shadow.timer", "MESSAGE": "Started timer"}])
        self.assertEqual(len(res["services_started_same_second"]), 1)
        self.assertIn("shadow.service", res["services_started_same_second"][0])
        self.assertIn("kesinleşmedi", res["note"])

    def test_a_named_program_or_no_service_adds_nothing(self):
        res, run = self.run_with(self.issue(exe="/tmp/x"), [{"UNIT": "shadow.service", "MESSAGE": "Started"}])
        self.assertEqual(res, {})
        run.assert_not_called()
        self.assertEqual(self.run_with(self.issue(), [])[0], {})


if __name__ == "__main__":
    unittest.main()

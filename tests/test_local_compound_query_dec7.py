"""Dec 7 live GUI: "Bilgisayarımın şu anki işlemci sıcaklığı ve bellek kullanımı nasıl?" was answered with the CPU
temperature only: classify_local_query returned the first matching aspect and silently dropped the second metric."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from yaver_linux.local_system import classify_local_query, execute_local_query  # noqa: E402
from yaver_linux.actions.catalog import PolicyError  # noqa: E402


class CompoundLocalQueryTests(unittest.TestCase):
    def test_two_metrics_are_both_answered(self):
        self.assertEqual(classify_local_query("Bilgisayarımın şu anki işlemci sıcaklığı ve bellek kullanımı nasıl? Kısa özetle."),
                         ("system.local", {"aspect": "cpu_temp+ram"}))

    def test_comma_separated_metrics(self):
        self.assertEqual(classify_local_query("ekran kartı sıcaklığı, işlemci kullanımı ne kadar"),
                         ("system.local", {"aspect": "gpu_temp+cpu_usage"}))

    def test_partly_local_compound_goes_to_the_model_instead_of_half_answer(self):
        self.assertIsNone(classify_local_query("işlemci sıcaklığım kaç ve bu oyun için yeterli mi"))

    def test_single_metric_unchanged(self):
        self.assertEqual(classify_local_query("işlemci sıcaklığı kaç"), ("system.local", {"aspect": "cpu_temp"}))
        self.assertEqual(classify_local_query("ram kullanımım ne kadar"), ("system.local", {"aspect": "ram"}))

    def test_health_summary_still_wins(self):
        self.assertEqual(classify_local_query("sistem durumu ve sıcaklıklar nasıl"), ("system.local", {"aspect": "summary"}))

    def test_execute_joins_each_part(self):
        import yaver_linux.local_system as ls
        real = ls.execute_local_query

        def fake(aspect):
            return {"cpu_temp": "İşlemci sıcaklığı: 40 °C.", "ram": "RAM kullanımı: %30."}[aspect] if "+" not in aspect else real(aspect)
        with patch.object(ls, "execute_local_query", side_effect=fake):
            out = real("cpu_temp+ram")
        self.assertIn("İşlemci sıcaklığı", out)
        self.assertIn("RAM kullanımı", out)

    def test_policy_accepts_only_valid_compounds(self):
        from yaver_linux.actions.catalog import parameters as validate
        validate("system.local", {"aspect": "cpu_temp+ram"})
        for bad in ("cpu_temp+rm -rf", "cpu_temp+cpu_temp", "cpu_temp+ram+disk+fans", "+ram"):
            with self.assertRaises(PolicyError):
                validate("system.local", {"aspect": bad})


if __name__ == "__main__":
    unittest.main()

"""P3: a dangerous CPU temperature under real load (>=30 %) is never suppressed or deferred.

Before: 85..93 °C produced no finding at all while a compiler ran, and during a game the medium
warning was deferred as 'non-critical'."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.guardian import GuardianService


class HotCpuUnderLoadTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.g = GuardianService(Path(self.td.name), on_alert=lambda f, c: None, dnd_getter=lambda: False)

    def tearDown(self):
        self.td.cleanup()

    def _eval(self, cpu_c, load, workload):
        snap = {"temps": {"cpu_c": cpu_c}, "cpu_percent": load, "workload": workload}
        return {f["rule_id"]: f for f in self.g.evaluate_snapshot(snap)}

    def test_hot_cpu_while_compiling_is_reported_and_urgent(self):
        wl = {"compiling": True, "heavy_legitimate": True, "processes": ["cc1plus"]}
        out = self._eval(89.0, 95.0, wl)
        self.assertIn("cpu_temp_warn", out)
        self.assertTrue(out["cpu_temp_warn"]["immediate_action_needed"])
        self.assertEqual(out["cpu_temp_warn"]["severity"], "high")

    def test_hot_cpu_while_gaming_is_not_deferred(self):
        out = self._eval(88.0, 45.0, {"gaming": True, "heavy_legitimate": True, "processes": ["game"]})
        self.assertTrue(out["cpu_temp_warn"]["immediate_action_needed"])

    def test_hot_cpu_at_low_load_stays_a_medium_warning(self):
        out = self._eval(86.0, 10.0, {})
        self.assertEqual(out["cpu_temp_warn"]["severity"], "medium")


if __name__ == "__main__":
    unittest.main()

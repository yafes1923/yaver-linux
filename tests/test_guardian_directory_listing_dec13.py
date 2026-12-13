"""Listing a browser profile directory is not reading its cookie store (2026-12-13).

Real alert: "Tarayıcı çerez veya giriş veritabanına şüpheli erişim · süreç: find (PID 52054)". `find` only
opened the profile directory to enumerate names; no cookie or login database was opened. Opening the
store file itself must still raise the alert.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from yaver_linux.agent.guardian import GuardianService
from yaver_linux.agent.realtime_guardian import IN_MODIFY, IN_OPEN


class DirectoryListingTests(unittest.TestCase):
    def _run(self, code_for):
        with tempfile.TemporaryDirectory() as td:
            rt_dir = Path(td) / "rt"
            vault = Path(td) / "Default"
            vault.mkdir()
            (vault / "Cookies").write_text("harmless-synthetic-marker-only", encoding="utf-8")
            alerts: list = []
            got = threading.Event()

            def on_alert(f, crit):
                alerts.append(f)
                got.set()
            grd = GuardianService(rt_dir, on_alert=on_alert)
            self.assertTrue(grd.start_realtime(extra_watches=[{
                "path": vault, "category": "browser_cookies", "tag": "synthetic_test",
                "label_tr": "Sentetik çerez deposu", "mask": IN_OPEN | IN_MODIFY}]))
            try:
                proc = subprocess.Popen([sys.executable, "-c", code_for(vault)])
                try:
                    got.wait(timeout=3.0)
                finally:
                    proc.wait(timeout=5.0)
            finally:
                grd.stop_realtime()
            return [a for a in alerts if a.get("rule_id") == "realtime_cookie_access"]

    def test_listing_the_directory_raises_nothing(self):
        alerts = self._run(lambda v: f"import os,time; fd=os.open({str(v)!r}, os.O_RDONLY|os.O_DIRECTORY); "
                                     f"os.listdir({str(v)!r}); os.stat({str(v / 'Cookies')!r}); time.sleep(0.8); os.close(fd)")
        self.assertEqual(alerts, [])

    def test_opening_the_cookie_store_still_alerts(self):
        alerts = self._run(lambda v: f"import time; f=open({str(v / 'Cookies')!r},'rb'); time.sleep(0.8); f.close()")
        self.assertEqual(len(alerts), 1)
        self.assertIn("Cookies", alerts[0]["measurements_tr"] + str(alerts[0].get("evidence")))


if __name__ == "__main__":
    unittest.main()

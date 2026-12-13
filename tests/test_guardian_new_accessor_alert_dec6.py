"""Dec 6 real GUI: every unexpected secret-store access merged into one `realtime_password_access` issue, so while
the first alert stayed active a DIFFERENT program opening another store raised no notification. A new accessor
(store + program) must alert again; the same accessor repeating only bumps the counter."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.agent.guardian import GuardianService


def _finding(tag: str, exe: str, name: str = "x.txt") -> dict:
    return {"id": "rt-1", "rule_id": "realtime_password_access", "domain": "security", "severity": "high",
            "title_tr": "Parola veya anahtar deposunu beklenmeyen bir program açtı",
            "measurements_tr": f"Hedef: {name}", "evidence": {"tag": tag, "target_name": name,
                                                             "accessors": [{"pid": 1, "exe": exe}]},
            "created_at": "2026-12-06T19:30:00+00:00"}


class NewAccessorTests(unittest.TestCase):
    def test_new_program_or_store_alerts_again_same_one_does_not(self):
        alerts = []
        with tempfile.TemporaryDirectory() as td, \
                mock.patch("yaver_linux.agent.guardian.detect_active_workload", return_value={}):
            g = GuardianService(Path(td), on_alert=lambda f, c: alerts.append(f.get("alert_kind")))
            g.ingest_realtime_finding(_finding("keyrings", "/usr/bin/touch"))
            g.ingest_realtime_finding(_finding("keyrings", "/usr/bin/touch", "y.txt"))
            self.assertEqual(alerts, ["new"])
            g.ingest_realtime_finding(_finding("keyrings", "/home/u/.cache/evil"))
            g.ingest_realtime_finding(_finding("kwallet", "/usr/bin/touch"))
            # Dec 7: another store is its own issue (opened directly from its toast), so it alerts as "new".
            self.assertEqual(alerts, ["new", "new_actor", "new"])
            g.ingest_realtime_finding(_finding("kwallet", "/usr/bin/touch"))
            self.assertEqual(len(alerts), 3)


if __name__ == "__main__":
    unittest.main()

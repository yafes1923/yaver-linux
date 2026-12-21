"""Muhafız özeti: açık sayıları, önem derecesi, kapsam ve 'temiz' dili birbiriyle çelişmemeli."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.test_muhafiz_cve_and_report_dec20 import InspectReportSixBlocksAndInvestigationTests as _Seed
from yaver_linux.agent.guardian_alerts import build_vulnerability_plain_card

QML = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui" / "HealthSecurityPage.qml"


class UnknownSeverityTest(unittest.TestCase):
    def test_unknown_severity_is_not_invented_as_high(self) -> None:
        card = build_vulnerability_plain_card({
            "name": "orjson", "version": "3.13.0", "origin": "system-site-packages", "managed_by": "pacman",
            "pacman_package": "python-orjson", "issues": ["PYSEC-1"], "severity": "", "fix_available": False,
        })
        self.assertNotEqual(card["severity_tier"], "critical")
        self.assertIn("belirtilmemiş", card["severity_label_tr"].casefold())
        self.assertTrue(card["system_risk_tr"])
        self.assertIn("henüz", card["update_status_tr"].casefold())

    def test_known_critical_and_kev_stay_critical(self) -> None:
        crit = build_vulnerability_plain_card({"package": "x", "installed": "1", "severity": "critical", "status": "affected"})
        kev = build_vulnerability_plain_card({"package": "y", "installed": "1", "severity": "", "actively_exploited": True})
        self.assertEqual(crit["severity_tier"], "critical")
        self.assertEqual(kev["severity_tier"], "critical")


class DashboardConsistencyTest(unittest.TestCase):
    def test_summary_and_cards_agree(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            g = _Seed._seed_guardian(self, td)
            dash = g.build_dashboard_summary(pending_rows=[])
            blob = json.dumps(dash, ensure_ascii=False)
            self.assertNotIn("temiz", blob.casefold())
            b2 = dash["by_id"]["verified_vulnerabilities"]
            self.assertGreaterEqual(b2["count"], 1)
            facts = " ".join(b2.get("facts_tr") or [])
            for word in ("Önem derecesi", "Sistem riski", "Güncelleme"):
                self.assertIn(word, facts)
            self.assertNotIn("Kritik", dash["overall_label_tr"])  # önem bilinmiyorsa kritik denmez
            b4 = dash["by_id"]["unverified_packages"]
            self.assertIn(str(b4["count"]), b4["detail_tr"])
            for b in dash["blocks"]:
                self.assertTrue(b.get("badge_tr"), b["id"])
            self.assertNotEqual(dash["by_id"]["malware_status"]["badge_tr"], "Bilinen açık yok")

            snap = {"vulnerabilities": g._current_vulnerabilities_view(None)}
            from yaver_linux.agent.guardian import DEFAULT_GUARDIAN_THRESHOLDS
            _h, sec = g.build_ui_cards(snap, g.list_issues("active"), dict(DEFAULT_GUARDIAN_THRESHOLDS))
            cards = {c["id"]: c for c in sec}
            vc = cards["vulnerabilities"]
            self.assertNotEqual(vc["headline"], "Açık saptanmadı")
            self.assertIn("1", vc["headline"])
            self.assertNotEqual(vc.get("status_tr"), "Temiz")

    def test_qml_hides_agent_hint_and_uses_badges(self) -> None:
        src = QML.read_text(encoding="utf-8")
        self.assertNotIn("reportManifest.hint_tr", src)
        self.assertIn("badge_tr", src)
        self.assertIn("facts_tr", src)
        self.assertNotIn("'i temiz", src)


if __name__ == "__main__":
    unittest.main()

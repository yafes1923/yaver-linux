"""Güvenlik yanıtı eski veriyi ve uyarı kanıtını doğru aktarır (2026-12-22): tek eski dosya yüzünden "Muhafız verileri
31 saat eski" deniyordu; uyarıların kanıtı modele gitmediği için yalnız başlık tekrarlanıyordu."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from yaver_linux.app_context import AppContextHub


def iso(age_s):
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - age_s))


class GuardianContextTests(unittest.TestCase):
    def build(self, ages):
        td = tempfile.TemporaryDirectory(prefix="yaver-muh-")
        self.addCleanup(td.cleanup)
        for name, age in ages.items():
            Path(td.name, name).write_text(json.dumps({"updated_at": iso(age)}))
        issue = {"key": "k", "severity": "high", "title_tr": "Şüpheli süreç algılandı: arac", "last_seen": iso(60),
                 "measurements_tr": "Süreç: arac · Neden: geçici dizinden başlatıldı", "possible_cause_tr": "Tanınmayan program."}
        guardian = SimpleNamespace(
            runtime_dir=td.name, build_dashboard_summary=lambda: {"updated_at": iso(5)}, build_report_manifest=lambda: {},
            list_issues=lambda *_a: [issue], _current_vulnerabilities_view=lambda: {}, _read_raw_extended_coverage=lambda: {})
        hub = AppContextHub(profile_root=Path(td.name), guardian_service=guardian, cache_max_age_s=3600.0,
                            live_kernel_getter=lambda: "", live_package_versions_getter=lambda _p: {})
        return hub.build_turn_context("Muhafız güvenlik durumu nedir?")

    def test_only_the_old_part_is_called_old(self):
        warn = self.build({"package-coverage.json": 600, "extended-coverage.json": 31 * 3600})["cache_mismatch_warning_tr"]
        self.assertIn("Eski olan Muhafız verisi: Python/AUR/yerel bileşen taraması 31 saat önce", warn)
        self.assertIn("Güncel: paket kapsam taraması 10 dk önce", warn)

    def test_fresh_data_has_no_warning(self):
        self.assertEqual(self.build({"package-coverage.json": 60})["cache_mismatch_warning_tr"], "")

    def test_alert_carries_its_evidence(self):
        text = self.build({"package-coverage.json": 60})["developer_context"]
        self.assertIn("geçici dizinden başlatıldı", text)
        self.assertIn("Tanınmayan program", text)


if __name__ == "__main__":
    unittest.main()

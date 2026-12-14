"""2026-12-14: Güvenlik sekmesinde "Tümünü kaldır". Yalnız seçili alanın etkin uyarılarını izin vermeden
kapatır; dosya silmez, güvenli ilan etmez. Kapatılan olay yeniden başlatmada geri gelmez; aynı
hedefte yeni gerçek olay yine görünür."""
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.guardian import GuardianService


def _finding(i: int, target: str) -> dict:
    return {"id": f"rt-p{i}", "rule_id": "realtime_persistence_event", "domain": "security", "severity": "medium",
            "component": "Sistem Bütünlüğü", "title_tr": "Başlangıç öğesi eklendi veya değişti; kaynağı doğrulanamadı",
            "measurements_tr": f"Kullanıcı systemd birimleri: {Path(target).name}",
            "evidence": {"category": "persistence", "target": target, "event_mask": 256, "accessors": [], "realtime": True}}


class DismissAllTests(unittest.TestCase):
    def test_dismiss_all_closes_only_domain_and_persists_without_hiding_new_events(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            svc = GuardianService(root / "actions")
            for i in range(3):
                svc.ingest_realtime_finding(_finding(i, str(root / f"unit{i}.service")))
            self.assertEqual(len([x for x in svc.list_issues("active") if x["domain"] == "security"]), 3)
            res = svc.dismiss_all_issues("security")
            self.assertTrue(res["ok"])
            self.assertEqual(res["count"], 3)
            self.assertEqual([x for x in svc.list_issues("active") if x["domain"] == "security"], [])
            for i in range(3):
                self.assertTrue((root / "actions").exists())
            # restart: same dismissed events do not return
            svc2 = GuardianService(root / "actions")
            self.assertEqual([x for x in svc2.list_issues("active") if x["domain"] == "security"], [])
            # a genuinely new event is still shown
            svc2.ingest_realtime_finding(_finding(9, str(root / "new-evil.service")))
            self.assertEqual(len([x for x in svc2.list_issues("active") if x["domain"] == "security"]), 1)

    def test_dismiss_all_with_nothing_active(self):
        with tempfile.TemporaryDirectory() as td:
            svc = GuardianService(Path(td) / "actions")
            res = svc.dismiss_all_issues("security")
            self.assertFalse(res["ok"])
            self.assertEqual(res["count"], 0)


class AlertCardFileTests(unittest.TestCase):
    def test_persistence_card_names_the_file_with_home_shortened(self):
        from yaver_linux.agent.guardian_alerts import enrich_issue_for_ui
        target = str(Path.home() / ".config" / "systemd" / "user" / "x.service")
        issue = {"key": "k", "rule_id": "realtime_persistence_event", "domain": "security", "status": "active",
                 "severity": "medium", "evidence": {"category": "persistence", "target": target}}
        out = enrich_issue_for_ui(issue)
        self.assertEqual(out["target_path_tr"], "~/.config/systemd/user/x.service")


class PeriodicDuplicateTests(unittest.TestCase):
    """Canlı: geri yüklenen test birimi için gerçek zamanlı uyarının yanında periyodik tarama aynı dosya için
    ikinci bir kart açtı. Aynı tam yol için gerçek zamanlı olay zaten kayıtlıysa periyodik karşılaştırma onu
    yinelemez; başka yeni öğeler yine bildirilir."""

    def _run(self, svc, unit_dir, names):
        added = []
        prev = {"user_systemd_units": [], "user_unit_hashes": {}}
        cur = {"user_systemd_units": names, "user_unit_hashes": {n: "h" + n for n in names},
               "user_unit_paths": {n: str(unit_dir / n) for n in names}}
        svc._evaluate_persistence(prev, cur, lambda *a, **k: added.append(a))
        return added

    def test_realtime_reported_unit_is_not_reported_twice(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            svc = GuardianService(root / "actions")
            svc.ingest_realtime_finding(_finding(1, str(root / "a.service")))
            added = self._run(svc, root, ["a.service", "b.service"])
            self.assertEqual(len(added), 1)
            self.assertEqual(added[0][0], "persistence_changed")
            self.assertIn("b.service", added[0][4])
            self.assertNotIn("a.service", added[0][4])

    def test_only_realtime_reported_units_add_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            svc = GuardianService(root / "actions")
            svc.ingest_realtime_finding(_finding(1, str(root / "a.service")))
            self.assertEqual(self._run(svc, root, ["a.service"]), [])


if __name__ == "__main__":
    unittest.main()

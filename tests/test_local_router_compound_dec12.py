"""Local zero-LLM router (2026-12-12): multi-part requests go to the model.

Seen in the real GUI: "Son 24 saatteki sistem günlüğündeki hata kayıtlarını, başarısız servisleri, ev dizinimdeki
en büyük 5 klasörü ve bekleyen paket güncellemelerini sırayla incele, sonra ayrıntılı bir rapor yaz." was answered
by the single `pkg_diagnose_update_errors` skill; three of the four parts were silently dropped.
"""
import tempfile
import unittest
from pathlib import Path

from yaver_linux.learning.local_skill_router import classify_local_skill_route
from yaver_linux.learning.skills import SkillCompiler
from yaver_linux.learning.store import LearningStore


class CompoundRequestTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.store = LearningStore(Path(self._td.name) / "learning.sqlite3")
        self.skills = SkillCompiler(self.store)

    def tearDown(self):
        self.store.close()
        self._td.cleanup()

    def route(self, text):
        return classify_local_skill_route(text, self.skills, provider_connected=True, mode_is_root=True)

    def test_multi_part_requests_are_not_routed_locally(self):
        for text in (
            "Son 24 saatteki sistem günlüğündeki hata kayıtlarını, başarısız servisleri, ev dizinimdeki en büyük 5 "
            "klasörü ve bekleyen paket güncellemelerini sırayla incele, sonra ayrıntılı bir rapor yaz.",
            "Bekleyen güncellemelere bak, sonra disk durumunu kontrol et",
            "Güncelleme var mı kontrol et ve bana rapor yaz",
            "Bluetooth, ses ve USB aygıtlarını tek tek kontrol et",
            "Önce güncellemelere bak sonra servisleri listele",
        ):
            self.assertIsNone(self.route(text), text)

    def test_journal_error_entries_are_not_update_errors(self):
        self.assertIsNone(self.route("Sistem günlüğündeki hata kayıtlarına ve güncellemelere bak"))

    def test_simple_single_part_requests_still_route_locally(self):
        for text, slug in (
            ("Sistemde bekleyen güncelleme var mı?", "linux_system_update_preview"),
            ("Güncelleme hatası alıyorum, pacman kilidini kontrol et", "pkg_diagnose_update_errors"),
            ("Wi-Fi arayüz durumum ve IP adresim nedir?", "net_wifi_interface_inspect"),
        ):
            rt = self.route(text)
            self.assertIsNotNone(rt, text)
            self.assertEqual(rt.slug, slug)


if __name__ == "__main__":
    unittest.main()

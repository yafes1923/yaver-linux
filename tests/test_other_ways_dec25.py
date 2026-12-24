"""A failed tool is answered with tools that reach the same end; a refusal is answered with none."""
from __future__ import annotations

import unittest

from yaver_linux.agent.strategy_monitor import _WAYS, TurnStrategyMonitor, _normalize_error_kind, suggest_alternative_method

try:
    from tests.authorization_harness import Harness
except ImportError:
    from authorization_harness import Harness


class ErrorKinds(unittest.TestCase):
    def check(self, kind: str, *texts: str) -> None:
        for text in texts:
            with self.subTest(text=text):
                self.assertEqual(_normalize_error_kind("", text), kind)

    def test_a_missing_folder_is_no_missing_permission(self) -> None:
        self.check("not_found", "Böyle bir dosya ya da dizin yok: /x/a", "Hedef dizin bulunamadı.", "Onaylanan sürüm bulunamadı",
                   "Yetkili satıcı bulunamadı", "Bağlantı simgesi bulunamadı", "[Errno 2] No such file or directory: 'a'")
        self.check("tool_failure", "Dizine yazılamadı: dosya var", "Geçersiz sekme dizini.", "Tema arşivi izinli boyut sınırını aşıyor.")

    def test_refusals_stay_refusals(self) -> None:
        self.check("permission", "Permission denied", "[Errno 1] Operation not permitted", "Onay gerekiyor", "İzin verilmedi", "KDE portal izni yok",
                   "Bu dosyayı okuma izniniz yok", "Yetkisiz işlem", "Kullanıcı reddetti", "Bunu yapmamamı söyledin; işlem yapılmadı ve onay istenmeyecek",
                   "Üst dizin geçişi ('..') yasaktır.", "Yönlendirilen kaynak izinli değil: x", "Uygulama/konum açmak için ayrı Onayla düğmesini kullan.",
                   "İşlem planı değişti. Devam etmek için yeni listeyi inceleyip yeniden onaylayın.", "Kimlik bilgisi ve anahtar dizinlerine erişim kapalıdır.",
                   "Gizli dosya/dizin erişimi kapalı.", "Ayar dosyası sembolik bağlantı olamaz.", "Karantina dizini sınırı dışına çıkılamaz.",
                   "Sistem kök dizinleri Kişisel Bilgi Merkezine eklenemez.", "Etkin kullanıcı onaylı KDE ekran paylaşımı oturumu yok; bölge incelenemedi.")

    def test_quota_time_and_connection(self) -> None:
        self.check("quota_exhausted", "Kota doldu", "Kotanız tükendi", "Rate limit exceeded", "HTTP 429")
        self.check("timeout", "Bağlantı zaman aşımına uğradı", "Request timed out")
        self.check("connection_lost", "Sunucuya bağlantı kurulamadı", "Connection refused")


class Ways(unittest.TestCase):
    def test_every_named_tool_exists_and_none_answers_for_two_rows(self) -> None:
        world = Harness()
        self.addCleanup(world.close)
        names = {c["name"] if isinstance(c, dict) else getattr(c, "name", c) for c in world.agent.registry.list_capabilities()}
        seen: list[str] = []
        for tools, others, _ in _WAYS:
            seen += tools.split()
            self.assertEqual(set(others.split()) - names, set())
        self.assertEqual(set(seen) - names, set())
        self.assertEqual(sorted(seen), sorted(set(seen)))

    def test_a_tool_is_answered_by_its_own_kind(self) -> None:
        def ways(cap: str) -> list[str]:
            return suggest_alternative_method(cap, error_text="Dosya bozuk")["alternatives"]
        self.assertNotIn("desktop.press_key", ways("desktop.launch_app"))
        self.assertIn("desktop.discover_apps", ways("desktop.launch_app"))
        self.assertIn("system.service_status", ways("admin.manage_service"))
        self.assertIn("documents.read_document", ways("files.read_text"))
        self.assertNotIn("system.journal_query", ways("files.trash"))

    def test_nothing_that_changes_the_computer_is_offered_after_a_failed_deletion_or_admin_step(self) -> None:
        world = Harness()
        self.addCleanup(world.close)
        for cap in ("files.trash", "files.trash_batch", "admin.manage_service", "admin.power_profile", "admin.set_sysctl", "admin.set_permissions",
                    "packages.prepare_uninstall", "packages.execute_cleanup", "packages.prepare_system_update"):
            for other in suggest_alternative_method(cap, error_text="Dosya bozuk")["alternatives"]:
                with self.subTest(cap=cap, other=other):
                    self.assertTrue(world.agent.registry.get(other).read_only)

    def test_a_refusal_names_no_other_tool_but_the_rest_goes_on(self) -> None:
        answer = suggest_alternative_method("admin.manage_service", error_text="Onay gerekiyor")
        self.assertEqual(answer["alternatives"], [])
        self.assertIn("ona bağlı olmayan adımları bitir", answer["suggestion_tr"])
        self.assertIn("geri dönüş", answer["suggestion_tr"])

    def test_a_missing_folder_does_not_end_the_step(self) -> None:
        monitor = TurnStrategyMonitor()
        first = monitor.record_method_failure("files.copy", error_text="Böyle bir dosya ya da dizin yok: /x/a", arguments_digest="1")
        self.assertFalse(first["stop_retrying"])
        self.assertTrue(first["alternatives"])


if __name__ == "__main__":
    unittest.main()

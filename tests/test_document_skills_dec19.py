"""Nine document/file/code skills adapted from OpenUltron: they match real requests and grant nothing."""
import inspect
import unittest

from yaver_linux.agent import policy, registry
from yaver_linux.learning.bundled_skills import BundledSkillLibrary

REQUESTS = {
    "doc_compare_two": ("iki sözleşmenin farklarını çıkarır mısın", "bu iki belgeyi karşılaştır"),
    "doc_meeting_notes": ("toplantı notlarından yapılacaklar listesi çıkar",),
    "doc_translate_preserve": ("bu belgeyi İngilizceye çevir ama biçimi bozulmasın",),
    "data_table_analyze": ("csv verisini incele ve özet istatistik ver",),
    "files_duplicate_report": ("Resimler klasöründe yinelenen dosyaları bul",),
    "files_organize_folder": ("indirilenler klasörünü toparla",),
    "code_review_file": ("şu python dosyasını gözden geçir, hata var mı",),
    "code_write_tests": ("bu fonksiyonlar için birim testi yaz",),
    "dev_dependency_audit": ("projemin bağımlılıklarında bilinen güvenlik açığı var mı",),
}


class DocumentSkillTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = BundledSkillLibrary()

    def test_natural_requests_select_the_right_skill_first(self):
        for slug, queries in REQUESTS.items():
            for q in queries:
                hits = self.lib.match_for_query(q)
                self.assertTrue(hits, q)
                self.assertEqual(hits[0]["slug"], slug, q)

    def test_unrelated_requests_do_not_select_them(self):
        for q in ("KCalc'ı aç", "hava nasıl", "bana bir şiir yaz", "testi geçtim çok mutluyum", "bu şarkıyı durdur",
                  "bugünkü haberler", "virüs taraması yap"):
            self.assertFalse({h["slug"] for h in self.lib.match_for_query(q)} & set(REQUESTS), q)

    def test_no_skill_asks_for_a_shell_or_permanent_deletion(self):
        for slug in REQUESTS:
            sk = self.lib.get_raw(slug)
            self.assertEqual(sk["min_mode"], "advice")
            self.assertFalse([c for c in sk["allowed_capabilities"] if "command" in c or "shell" in c or "delete" in c])
            self.assertIn("Apache-2.0", sk["inspired_by"])

    def test_listed_capabilities_are_information_not_permission(self):
        for module in (policy, registry):
            self.assertNotIn("bundled_skill", inspect.getsource(module))


if __name__ == "__main__":
    unittest.main()

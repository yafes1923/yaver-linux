"""2026-12-13: every real turn received ~4 lessons, mostly unrelated (a Python traceback lesson for a browser
logout, arXiv summaries for a theme question). Per-turn injection needs real topical overlap; the Learning
Center's own search stays broad."""
import tempfile
import unittest
from pathlib import Path

from yaver_linux.learning.store import LearningStore

LESSONS = [
    ("tool_error", "system.verify_python_script:missing_dependency", "Python doğrulama bağımlılık hatası",
     "Yalıtılmış Python doğrulaması · Çıkış kodu 1. Traceback: importlib modülü bulunamadı; incele."),
    ("alternative_strategy", "desktop.list_inspection.hover", "Liste incelemede imleçle önizleme",
     "Çok öğeli liste incelemelerinde desktop.hover önizlemeleri gereksiz sayfa açma ve OCR yükünü azaltır; aç ve incele."),
    ("app_limitation", "desktop.hover:infrastructure_defect", "Hover altyapı hatası",
     "Fiziksel girdi için doğrulanabilir bir hedef uygulama belirt; güvenli uygula."),
    ("research_finding", "research:scientific_continual_agent_memory", "Ajanlarda sürekli öğrenme ve hafıza",
     "Bilimsel çalışma: ajan hafıza ayıklama ve güvenlik; açık kaynak alternatifler."),
    ("working_method", "app:steam.friend_level", "Steam grup üyelerinin seviyesini okuma",
     "Steam grup üye listesinde seviye rozeti üzerine gelince açılan profil kartından okunur; hover ile oku."),
]


class LessonRelevanceTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="jarvis-lesson-")
        self.store = LearningStore(Path(self.td.name) / "learning.sqlite3")
        for kind, scope, title, text in LESSONS:
            res = self.store.upsert_lesson(kind=kind, scope_key=scope, title_tr=title, lesson_tr=text,
                                           alpha_delta=5.0)
            self.assertTrue(res.get("ok"), res)

    def tearDown(self):
        self.td.cleanup()

    def turn(self, q):
        return [l["scope_key"] for l in self.store.search_lessons(q, limit=4, require_relevance=True)]

    def test_real_unrelated_turns_get_no_lessons(self):
        for q in ("oturum açıktı neden bütün hesaplarımdan çıkış yapıldı incele", "güzel sade bir tema var mı",
                  "Brave'i aç", "sen gir konuyu önizle paylaşma",
                  "Guardian güvenlik uyarısını incele ve bana sade Türkçeyle yorumla"):
            self.assertEqual(self.turn(q), [], q)

    def test_topical_turns_still_get_their_lesson(self):
        self.assertIn("app:steam.friend_level",
                      self.turn("steam turkey grubunda 50 seviye üstü üyeleri bul"))
        self.assertIn("desktop.list_inspection.hover",
                      self.turn("bu listedeki öğeleri imleçle önizleyerek incele, hover kullan"))

    def test_learning_center_search_stays_broad(self):
        self.assertTrue(self.store.search_lessons("incele", limit=4))


if __name__ == "__main__":
    unittest.main()

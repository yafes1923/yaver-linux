"""22 Aralık: "konunun adını yaz" bir rehber yazma isteği değildir; arama ve okuma işine içerik kuralları eklenmez."""
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.preference_contract import _preference_applies_to_query, looks_up_only
from yaver_linux.learning.shared_runtime import SharedLearningRuntimeBridge
from yaver_linux.learning.store import LearningStore

PREF = "Forum rehberlerinde şema veya yazılı görsel kullanılırken Türkçe olanlar tercih edilsin"


class LookupTests(unittest.TestCase):
    def test_finding_and_reading_out(self):
        for q in ("Forumda Projeler kısmına girip Linux diye arat, en üstteki üç konunun adını yaz. Paylaşım yapma.",
                  "Forumdaki son konunun başlığını söyle, hiçbir şey yayınlama", "Belgelerimde bütçe raporunu bul ve aç",
                  "Bu forumda kaç konu var?", "Rapor.pdf dosyasını aç"):
            self.assertTrue(looks_up_only(q), q)
            self.assertFalse(_preference_applies_to_query(PREF, q), q)

    def test_writing_keeps_the_preferences(self):
        for q in ("Forum için btrfs rehberi hazırla", "Foruma Linux konusu aç", "Forumda btrfs hakkında bir konu yaz, yayınlama",
                  "Rehberdeki görselleri bul ve değiştir", "Kaynakları ara, sonra forum için rapor yaz", "Taslağa bir görsel ekle",
                  "Linux rehberi istiyorum", "Forum rehberine devam et", "Rehber tercihlerim neler?", "Forum için detaylı Linux rehberi",
                  "Araştır ve bulduklarını PDF yap"):
            self.assertFalse(looks_up_only(q), q)

    def test_a_method_is_sent_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = LearningStore(Path(tmp) / "l.sqlite3")
            try:
                store.upsert_lesson(kind="working_method", scope_key="place:forum.ornek.org/bolum/projeler.3", title_tr="Çalışılan sayfa",
                                    lesson_tr="Doğrudan aç: https://forum.ornek.org/bolum/projeler.3", alpha_delta=2.0)
                bridge = SharedLearningRuntimeBridge(store)
                bridge.memory_notes_getter = lambda: [{"id": "n1", "text": PREF, "category": "tercih"}]
                block = bridge.build_per_turn_advisory_context(
                    provider="codex", user_query="Ornek forumunda Projeler bölümüne rehber hazırla")["turn_context_block"]
            finally:
                store.close()
        self.assertEqual(block.count("https://forum.ornek.org/bolum/projeler.3"), 1, block)


if __name__ == "__main__":
    unittest.main()

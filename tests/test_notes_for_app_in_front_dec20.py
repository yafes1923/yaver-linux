"""A note that names the app in front is used even when the request does not repeat the app's name."""
from pathlib import Path
import tempfile
import unittest

from yaver_linux.agent.local_fast_path import app_in_front
from yaver_linux.memory_store import MemoryStore


class NotesForAppInFront(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = MemoryStore(Path(tmp.name))
        self.addCleanup(self.store.close)
        for note in ("Kate'te girinti için 2 boşluk kullan", "Kategori adlarını büyük harfle yaz", "Kahveyi şekersiz içiyorum"):
            self.store.remember(note)

    def notes(self, query, app=""):
        return [x["text"] for x in self.store.context(query, "c", app=app) if x["type"] == "explicit_memory"]

    def test_only_the_note_naming_the_app_in_front_is_added(self):
        query = "şu dosyayı düzenle"
        self.assertEqual(self.notes(query), [])
        self.assertEqual(self.notes(query, "org.kde.kate"), ["Kate'te girinti için 2 boşluk kullan"])
        self.assertEqual(self.notes(query, "org.kde.dolphin"), [])
        self.assertEqual(self.notes(query, "org.kde"), [])

    def test_a_note_is_listed_once_and_a_deleted_one_never(self):
        self.assertEqual(len(self.notes("girinti ne olsun", "org.kde.kate")), 1)
        self.store.forget("Kate'te girinti için 2 boşluk kullan")
        self.assertEqual(self.notes("şu dosyayı düzenle", "org.kde.kate"), [])

    def test_yavers_own_window_is_not_the_app_in_front(self):
        class Backend:
            def list_windows(self, **_):
                return {"windows": [{"app_id": "yaver-linux", "focused": True, "stacking": 9, "window_id": 1},
                                    {"app_id": "org.kde.kate", "stacking": 5, "window_id": 2},
                                    {"app_id": "org.kde.dolphin", "stacking": 7, "minimized": True, "window_id": 3}]}
        self.assertEqual(app_in_front(Backend())["app_id"], "org.kde.kate")


if __name__ == "__main__":
    unittest.main()

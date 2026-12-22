"""22 Aralık: "kodu düzelt … Test dosyasını değiştirme" isteğinde yasak bütün dosyalara yayıldı ve istenen düzeltme kart açtı."""
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.boundaries import FOLLOW_UP_MARK, _edit_forbidden, _file_boundary

FIX = "Kod klasöründeki testler geçmiyor. Kodu düzelt, testleri çalıştır. Test dosyasını değiştirme."


class BanOnOneFile(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name) / "kod"
        self.dir.mkdir()
        for name in ("indirim.py", "test_indirim.py", "config.yaml", "liste.csv", "ozet.md"):
            (self.dir / name).write_text("x")

    def forbidden(self, query, name):
        return _edit_forbidden(query, [self.dir / name])

    def test_the_requested_file_is_free_and_the_named_one_is_not(self):
        self.assertFalse(self.forbidden(FIX, "indirim.py"))
        self.assertTrue(self.forbidden(FIX, "test_indirim.py"))
        listed = "ozet.md dosyasını düzelt, liste.csv'yi değiştirme"
        self.assertFalse(self.forbidden(listed, "ozet.md"))
        self.assertTrue(self.forbidden(listed, "liste.csv"))

    def test_the_owner_is_asked_only_for_the_protected_file(self):
        for name, asks in (("indirim.py", False), ("test_indirim.py", True)):
            found = _file_boundary("files.patch_text", {"path": str(self.dir / name)}, FIX, FIX, None, str(self.dir))
            self.assertEqual(found is not None, asks, name)

    def test_a_ban_that_cannot_be_tied_to_a_file_stays_general(self):
        for query in ("Kodu düzelt, ayar dosyasını değiştirme.", "Kodu düzelt ama hiçbir dosyayı değiştirme.",
                      "Kodu düzelt, mevcut dosyaları değiştirme.", "Test dosyasını değiştirme, yalnız incele."):
            self.assertTrue(self.forbidden(query, "indirim.py"), query)

    def test_a_ban_on_several_things_or_on_a_number_is_not_narrowed(self):
        for query in ("ozet.md'yi düzenle. liste.csv ve config.yaml dosyalarını değiştirme.",
                      "ozet.md'yi düzenle. config.yaml, liste.csv dosyalarını değiştirme.",
                      "ozet.md'yi düzenle, sürüm 2.0'ı değiştirme.", "ozet.md'yi düzenle. ayar ve test dosyalarını değiştirme."):
            for name in ("config.yaml", "liste.csv"):
                self.assertTrue(self.forbidden(query, name), (query, name))

    def test_working_on_the_whole_folder_touches_the_protected_file_too(self):
        said = "kod klasörünü düzenle, liste.csv'ye dokunma"
        self.assertTrue(_edit_forbidden(said, [self.dir]))
        self.assertIsNotNone(_file_boundary("files.organize", {"directory": str(self.dir)}, said, said, None, str(self.dir.parent)))

    def test_one_protected_file_among_several_is_enough(self):
        self.assertTrue(_edit_forbidden(FIX, [self.dir / "indirim.py", self.dir / "test_indirim.py"]))

    def test_the_ban_lasts_until_the_owner_asks_for_that_file(self):
        later = FIX + FOLLOW_UP_MARK + "bir açıklama satırı da ekle"
        self.assertTrue(self.forbidden(later, "test_indirim.py"))
        self.assertFalse(self.forbidden(later, "indirim.py"))
        self.assertFalse(self.forbidden(later + FOLLOW_UP_MARK + "test dosyasını da düzelt", "test_indirim.py"))


if __name__ == "__main__":
    unittest.main()

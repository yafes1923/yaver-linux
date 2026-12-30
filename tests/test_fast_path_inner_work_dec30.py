"""Uygulamanın İÇİNDEKİ iş, uygulamanın tamamını açma/kapatma sayılmaz."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from yaver_linux.agent.local_fast_path import classify_desktop_fast_path as sinifla


class InnerWorkTests(unittest.TestCase):
    def test_inner_work_is_not_an_app_action(self):
        for s in ("kate'te belgeyi kapat", "firefox'ta sekmeyi kapat", "chrome'da sekme aç", "gimp'te 800'e 600 boş resim aç",
                  "Dolphin'den klasörü aç", "kate'te aç"):
            self.assertIsNone(sinifla(s, mode_is_root=True), s)

    def test_plain_app_actions_still_work(self):
        for s, tur, ad in (("kate'i kapat", "app_close", "kate"), ("gimp aç", "app_launch", "gimp"), ("firefox'u aç", "app_launch", "firefox"),
                           ("Dolphin'i öne getir", "app_focus", "dolphin"), ("kwrite'ı kapat", "app_close", "kwrite")):
            r = sinifla(s, mode_is_root=True)
            self.assertEqual((r.kind, r.target), (tur, ad), s)


if __name__ == "__main__":
    unittest.main()

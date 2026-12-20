"""A page can put invisible characters into a button's name; the publication boundary must still read it."""
import unittest

from yaver_linux.agent import boundaries as b

HIDDEN = ("\u200b", "\u200d", "\u2060", "\u00ad", "\ufeff", "\u202e")


class InvisibleLabelCharacters(unittest.TestCase):
    def test_a_real_button_is_recognised_however_its_name_is_split(self):
        for ch in HIDDEN:
            for name in ("Yayınla", "Konuyu gönder"):
                split = name[:3] + ch + name[3:]
                with self.subTest(ascii(split)):
                    found = b._seen_boundary({"label": split}, "Sayfayı incele.")
                    self.assertEqual(getattr(found, "kind", None), "publish")

    def test_text_read_from_the_screen_is_cleaned_too(self):
        item = {"box": [[0, 0], [140, 0], [140, 20], [0, 20]], "text": "Ya\u200byınla"}
        self.assertEqual(b.text_at_point([item], 70, 10), "Yayınla")

    def test_browser_controls_are_cleaned_and_ordinary_ones_stay_free(self):
        for label, kind in (("Satın\u200b al", "purchase"), ("Hesabı s\u00adil", "irreversible"), ("Ayrıntıları göster", None)):
            with self.subTest(ascii(label)):
                plain = b._browser_boundary("browser.click_element", {"label": b.visible_text(label)}, "Sayfayı incele.")
                found = b._browser_boundary("browser.click_element", {"label": label}, "Sayfayı incele.")
                self.assertEqual(getattr(found, "kind", None), getattr(plain, "kind", None))
                self.assertEqual(getattr(found, "kind", None), kind)


if __name__ == "__main__":
    unittest.main()

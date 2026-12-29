"""30 Aralık: yerel istekler "bugün", "en son", "canlı", "ne kadar" yüzünden internet aramasına gönderilmez; gerçek arama istekleri değişmez."""
import unittest

from yaver_linux.intents import network_intent


class LocalWishTests(unittest.TestCase):
    def test_own_files_notes_and_programs_are_not_searched_online(self) -> None:
        for text in ("en son açtığım belgeyi bul", "bugün yaptıklarımı nota yaz", "canlı yayın programını aç",
                     "bilgisayarda en yeni resimleri göster", "ne kadar yer kaldı diskte", "notlarımı bugün temizlesene"):
            self.assertIsNone(network_intent(text), text)

    def test_real_web_questions_still_search(self) -> None:
        for text in ("bugün neler olmuş dünyada", "en ucuz bilgisayar fiyatı ne kadar", "son dakika haberleri göster",
                     "firefox programının son sürümünü göster", "internetten en iyi not programını bul", "ssd disk ne kadar"):
            result = network_intent(text)
            self.assertTrue(result and result[0] == "search", (text, result))


if __name__ == "__main__":
    unittest.main()

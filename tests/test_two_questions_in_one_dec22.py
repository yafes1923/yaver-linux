"""22 Aralık: "diskte ne kadar yer kaldı ve belleği en çok kullanan üç uygulama hangisi" yalnız disk yanıtı aldı."""
import unittest

from yaver_linux.actions.catalog import recognize
from yaver_linux.local_router import classify_local_capability
from yaver_linux.local_system import has_second_request


class TwoQuestions(unittest.TestCase):
    def route(self, text):
        found = classify_local_capability(text, provider_connected=True, mode_is_root=True)
        return found and found.capability

    def test_no_shortcut_takes_half_of_a_message(self):
        for text in ("Diskte ne kadar yer kaldı ve şu an belleği en çok kullanan üç uygulama hangisi?",
                     "Diskte ne kadar yer kaldı, en büyük klasörü de bul", "CPU sıcaklığı kaç, bir de Kate'i aç",
                     "İşlemci sıcaklığım kaç ve RAM kullanımım ne kadar, sonra Kate'i aç",
                     "Belleği en çok kullanan uygulama hangisi ve kernel sürümüm kaç?"):
            self.assertIsNone(self.route(text), text)
            self.assertIsNone(recognize(text), text)

    def test_one_question_stays_local(self):
        for text, capability in (("Diskte ne kadar yer var?", "disk.usage"), ("Diskte ne kadar yer kaldı, kısaca söyle", "disk.usage"),
                                 ("Belleği en çok kullanan üç uygulama hangisi?", "system.processes_inspect"),
                                 ("İşlemci sıcaklığım kaç ve RAM kullanımım ne kadar?", "system.local")):
            self.assertEqual(self.route(text), capability, text)

    def test_reporting_words_are_not_a_second_request(self):
        self.assertFalse(has_second_request("Diskteki boş alanı kontrol et ve bana kısaca söyle"))
        self.assertTrue(has_second_request("Diskteki boş alanı kontrol et ve Kate'i aç"))


if __name__ == "__main__":
    unittest.main()

"""Yerel sistem yanıtı başka bir işi kapmaz (2026-12-22): "Masaüstü Ortamları bölümünde taslağım var, yayınla" isteğine
dağıtım ve çekirdek bilgisi dönüyordu."""
import unittest

from yaver_linux.local_system import classify_local_query


class LocalRouterTests(unittest.TestCase):
    def test_work_that_mentions_a_system_word_goes_to_the_model(self):
        for text in ("Forum sekmesinde Masaüstü Ortamları bölümünde konu taslağım var. O taslağı yayınla.",
                     "Linux Dağıtımları bölümünde bir konum var, onu düzenle",
                     "Ekran kartım var, onunla ilgili gönderiyi paylaş",
                     "RAM kullanımı ne kadar? Sonucu gruba yaz.",
                     "Hangi dağıtım başlıklı yazıya tıkla"):
            with self.subTest(text=text):
                self.assertIsNone(classify_local_query(text))

    def test_real_system_questions_stay_local(self):
        for text in ("Hangi masaüstü ortamını kullanıyorum?", "İşletim sistemi nedir?", "diskte ne kadar yer var",
                     "Wayland var mı bende?", "sistem durumunu göster", "RAM kullanımımı bana yaz", "işlemci sıcaklığı kaç"):
            with self.subTest(text=text):
                self.assertIsNotNone(classify_local_query(text))


if __name__ == "__main__":
    unittest.main()

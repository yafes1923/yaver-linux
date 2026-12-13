"""2026-12-13 live (acceptance 3): narration read "6.18" as "altı virgül bir sekiz" and "1.28.10" as
"bir virgül iki sekiz.on", so the model spelled numbers out by hand and the subtitles showed words."""
import unittest

from yaver_linux.audio.pronunciation import normalize_for_speech
from yaver_linux.audio.text import normalize


class DottedNumberReadingTests(unittest.TestCase):
    def test_versions_are_read_part_by_part_with_nokta(self):
        self.assertEqual(normalize("Linux 6.18 çekirdeği"), "Linux altı nokta on sekiz çekirdeği")
        self.assertEqual(normalize("WSL 3.1 çıktı"), "WSL üç nokta bir çıktı")
        self.assertEqual(normalize("GStreamer 1.28.10 yayımlandı."), "GStreamer bir nokta yirmi sekiz nokta on yayımlandı.")
        self.assertEqual(normalize("sürüm 2.05"), "sürüm iki nokta sıfır beş")

    def test_thousands_dates_decimals_and_percent_keep_their_reading(self):
        self.assertEqual(normalize("12.500 kişi"), "on iki bin beş yüz kişi")
        self.assertEqual(normalize("1.000"), "bin")
        self.assertEqual(normalize("13.12.2026"), "on üç Aralık iki bin yirmi altı")
        self.assertEqual(normalize("3,5 kat"), "üç virgül beş kat")
        self.assertEqual(normalize("%15"), "yüzde on beş")
        self.assertEqual(normalize("Bitti. 5 kişi"), "Bitti. beş kişi")

    def test_domains_are_read_with_nokta(self):
        self.assertEqual(normalize("itch.io ve example.com"), "itch nokta io ve example nokta com")
        self.assertEqual(normalize("Bitti.Sonra"), "Bitti.Sonra")

    def test_full_pipeline_with_units(self):
        out = normalize_for_speech("Heroic 3.0 Beta 3, 2.5 GB", language="tr")
        self.assertIn("üç nokta sıfır", out)
        self.assertIn("iki nokta beş cigabayt", out)


if __name__ == "__main__":
    unittest.main()

"""y19: klasör yolu ya da klasör adı içindeki "sil/taşı/kopyala" kullanıcının emri sayılmaz."""
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from testler.test_kip import *
from yk.kapi import _eylem_grubu_istekte as E


def kos(tus, istek, ad="rapor.txt"):
    c = Sahte([d(32, ad, SECILI | ODAKTA), d(32, "Arşiv", 0)], sinif="org.kde.dolphin", baslik="Yaver-Deneme — Dolphin")
    _r, q, _a, _b = kos_kip(c, f'tus("{tus}")\nsor("bitti")', kip="tam", istek=istek)
    return bool(c.yapilan), len(q)


class YolEmirDegil(unittest.TestCase):
    def test_yoldaki_ve_klasor_adindaki_eylem_izin_degil(self):
        for t, i in (("delete", "/home/u/sil/ klasöründeki rapor.txt dosyasını aç"), ("delete", "/home/u/sil içindeki rapor.txt dosyasını aç"),
                     ("delete", "~/sil/eski içindeki rapor.txt dosyasını oku"), ("delete", "Belgeler/sil klasöründeki rapor.txt dosyasını aç"),
                     ("delete", "Sil klasöründeki rapor.txt dosyasını aç"), ("ctrl+x", "/home/u/taşı/ klasöründeki rapor.txt dosyasını oku"),
                     ("ctrl+x", "Taşı klasörünü aç, rapor.txt dosyasını oku"), ("shift+delete", "/home/u/sil/ klasöründeki rapor.txt dosyasını aç")):
            with self.subTest(i=i, t=t):
                self.assertEqual(kos(t, i), (False, 0))

    def test_gercek_emir_surer(self):
        for t, i in (("delete", "/home/u/sil/ klasöründeki rapor.txt dosyasını sil"), ("delete", "/home/u/Yaver-Deneme klasöründeki rapor.txt dosyasını sil"),
                     ("delete", "Sil klasöründeki rapor.txt dosyasını sil"), ("ctrl+x", "dosya yöneticisinde /home/u/Yaver-Deneme klasörünü aç, rapor.txt dosyasını Arşiv klasörüne taşı"),
                     ("ctrl+x", "rapor.txt dosyasını taşı, klasörünü kapat"), ("ctrl+x", "rapor.txt dosyasını Arşiv klasörüne taşı")):
            with self.subTest(i=i, t=t):
                self.assertEqual(kos(t, i), (True, 0))
        self.assertTrue(E("silme", "eski klasörü sil"))
        self.assertTrue(E("silme", "sil klasörü"))


if __name__ == "__main__":
    unittest.main()

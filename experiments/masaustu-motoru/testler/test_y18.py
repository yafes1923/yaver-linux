"""y18 sınamaları: 4 dar düzeltme."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from testler.test_kip import Sahte, d, kos_kip, muhafiz_kip
from yk.goz import ODAKTA, SECILI
from yk.kapi import ISTENMEDI
from yk.motor import KURAL, Motor
from yk.muhafiz import Red
from yk.programlar import Programlar


class SahteModel:
    def __init__(self, yanitlar: list[list[str]]) -> None:
        self.yanitlar = list(yanitlar)
        self.sorular: list[str] = []

    def sor(self, metin: str, resim=None):
        self.sorular.append(metin)
        satirlar = self.yanitlar.pop(0) if self.yanitlar else ['bitti("tamam", "Arşiv")']
        for s in satirlar:
            yield s

    def kes(self):
        return True


class SahteProg:
    def __init__(self) -> None:
        self.l = [
            ("org.kde.dolphin", {"dolphin", "dosya yöneticisi"}, "dolphin %u"),
            ("org.kde.kwrite", {"kwrite"}, "kwrite %U"),
        ]
        self.gorunen = {
            "org.kde.dolphin": {"Dolphin"},
            "org.kde.kwrite": {"KWrite"},
        }
        self.tr_adlar = {
            "org.kde.dolphin": {"dolphin", "dosya yöneticisi"},
            "org.kde.kwrite": {"kwrite"},
        }
        self.cagrilar: list[tuple[str, tuple[str, ...]]] = []

    def ac(self, komut: str):
        self.cagrilar.append(("ac", (komut,)))
        class P:
            pid = 1234
        return P()

    def ac_klasor(self, komut: str, klasor: str):
        self.cagrilar.append(("ac_klasor", (komut, klasor)))
        class P:
            pid = 5678
        return P()


class TestDuzeltme1YolVeDosya(unittest.TestCase):
    @staticmethod
    def _dolphin(secili_ad: str = "rapor.txt"):
        return Sahte(
            [d(32, secili_ad, SECILI | ODAKTA), d(32, "Arşiv", 0)],
            sinif="org.kde.dolphin",
            baslik="Yaver-Deneme — Dolphin",
        )

    def test_tasi_ornek_dokuz_satir_gecer(self) -> None:
        istekler = (
            "rapor.txt dosyasını Arşiv klasörüne taşı",
            "rapor.txt dosyasını aç, sonra Arşiv klasörüne taşı",
            "Yaver-Deneme klasörünü aç, rapor.txt dosyasını Arşiv klasörüne taşı",
            "dosya yöneticisinde /home/u/Yaver-Deneme klasörünü aç, rapor.txt dosyasını Arşiv klasörüne taşı",
            "dosya yöneticisinde Belgeler klasörünü aç, rapor.txt dosyasını Arşiv klasörüne taşı",
            "dosya yöneticisinde rapor.txt dosyasını Arşiv klasörüne taşı",
            "/home/u/Yaver-Deneme içindeki rapor.txt dosyasını Arşiv klasörüne taşı",
            "rapor.txt'yi Arşiv'e taşı",
            "rapor.txt dosyasını kes ve Arşiv'e yapıştır",
        )
        for istek in istekler:
            c = self._dolphin("rapor.txt")
            _r, q, _mo, _ = kos_kip(c, 'tus("ctrl+x")\nsor("bitti")', kip="tam", istek=istek)
            self.assertTrue(c.yapilan, f"GEÇMELİYDİ: {istek}")
            self.assertEqual(len(q), 0, f"SORULMAMALIYDI: {istek}")

    def test_karsi_ornekler_ret(self) -> None:
        # 1) başka dosya seçili
        c = self._dolphin("baska.txt")
        kos_kip(c, 'tus("ctrl+x")', kip="tam", istek="dosya yöneticisinde /home/u/Yaver-Deneme klasörünü aç, rapor.txt dosyasını Arşiv klasörüne taşı")
        self.assertFalse(c.yapilan)

        # 2) "rapor.txt kalsın"
        c = self._dolphin("rapor.txt")
        kos_kip(c, 'tus("ctrl+x")', kip="tam", istek="rapor.txt kalsın, not.txt dosyasını Arşiv klasörüne taşı")
        self.assertFalse(c.yapilan)

        # 3) yolun PARÇASI olan ad (/home/u/rapor.txt/...)
        for istek in (
            "/home/u/rapor.txt/baska klasöründeki dosyayı Arşiv klasörüne taşı",
            "/home/u/rapor.txt/ içindeki dosyayı taşı",
            "dosya yöneticisinde /home/u/rapor.txt/alt aç ve taşı",
        ):
            c = self._dolphin("rapor.txt")
            kos_kip(c, 'tus("ctrl+x")', kip="tam", istek=istek)
            self.assertFalse(c.yapilan, f"RET KALMALIYDI: {istek}")


class TestDuzeltme2DolphinKlasorVeAdres(unittest.TestCase):
    def test_kuralda_satir_var(self) -> None:
        self.assertIn('ac("dolphin", klasör="/tam/yol")', KURAL)
        self.assertIn("adres çubuğuna yazma", KURAL)

    def test_programlar_ac_klasor_kabuksuz(self) -> None:
        with patch("yk.programlar.subprocess.Popen") as popen:
            Programlar.ac_klasor("dolphin %u", "/home/u/Yaver-Deneme")
            args, kwargs = popen.call_args
            self.assertEqual(args[0], ["dolphin", "--", "/home/u/Yaver-Deneme"])
            self.assertFalse(kwargs.get("shell", False))

    def test_muhafiz_klasor_dogrulama(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ev = Path(tmp) / "ev"
            ev.mkdir()
            hedef = ev / "Yaver-Deneme"
            hedef.mkdir()
            gizli = ev / ".gizli"
            gizli.mkdir()
            dosya = ev / "not.txt"
            dosya.write_text("x", encoding="utf-8")
            dis = Path(tmp) / "dis"
            dis.mkdir()
            bag_dis = ev / "dis_bag"
            bag_dis.symlink_to(dis)
            bag_gizli = ev / "gizli_bag"
            bag_gizli.symlink_to(gizli)

            prog = SahteProg()
            c = Sahte([d(32, "a", 0)], sinif="org.kde.dolphin", baslik="Dolphin")
            mu, _q = muhafiz_kip(c, kip="tam")
            mu.prog = prog

            with patch("yk.muhafiz.Path.home", return_value=ev):
                # Geçerli: yolu istekte geçiyor
                mu.gorev(f"dosya yöneticisinde {hedef} klasörünü aç")
                pid = mu.sor("baslat", kimlik="org.kde.dolphin", klasor=str(hedef))
                self.assertEqual(pid, 5678)
                self.assertEqual(prog.cagrilar[-1], ("ac_klasor", ("dolphin %u", str(hedef.resolve()))))

                # Geçerli: yalnız klasör adı istekte geçiyor
                mu.gorev("Yaver-Deneme klasörünü aç")
                pid = mu.sor("baslat", kimlik="org.kde.dolphin", klasor=str(hedef))
                self.assertEqual(pid, 5678)

                # Ret: istekte adı/yolu yok
                mu.gorev("hesap makinesini aç")
                with self.assertRaises(Red):
                    mu.sor("baslat", kimlik="org.kde.dolphin", klasor=str(hedef))

                # Ret: gizli klasör
                mu.gorev(".gizli klasörünü aç")
                with self.assertRaises(Red):
                    mu.sor("baslat", kimlik="org.kde.dolphin", klasor=str(gizli))

                # Ret: ev dışı klasör
                mu.gorev(f"{dis} klasörünü aç")
                with self.assertRaises(Red):
                    mu.sor("baslat", kimlik="org.kde.dolphin", klasor=str(dis))

                # Ret: sembolik bağ ev dışına gidiyor
                mu.gorev("dis_bag klasörünü aç")
                with self.assertRaises(Red):
                    mu.sor("baslat", kimlik="org.kde.dolphin", klasor=str(bag_dis))

                # Ret: sembolik bağ gizli klasöre gidiyor
                mu.gorev("gizli_bag klasörünü aç")
                with self.assertRaises(Red):
                    mu.sor("baslat", kimlik="org.kde.dolphin", klasor=str(bag_gizli))

                # Ret: dosya (klasör değil)
                mu.gorev("not.txt aç")
                with self.assertRaises(Red):
                    mu.sor("baslat", kimlik="org.kde.dolphin", klasor=str(dosya))

                # Ret: dolphin dışı program
                mu.gorev("Yaver-Deneme aç")
                with self.assertRaises(Red):
                    mu.sor("baslat", kimlik="org.kde.kwrite", klasor=str(hedef))

    def test_adres_cubugu_on_ek(self) -> None:
        from yk.muhafiz import Muhafiz
        y = {
            "once": "/home/u/Belgeler",
            "parca": "/home/u/Yaver-Deneme",
            "bastan": False,
            "kutu": True,
            "okunmaz": False,
            "adres": True,
        }
        self.assertTrue(Muhafiz._islendi(y, "/home/u/Yaver-Deneme"))
        self.assertTrue(Muhafiz._islendi(y, "/home/u/Yaver-Deneme/"))
        self.assertTrue(Muhafiz._islendi(y, "/home/u/Yaver-Deneme-2"))
        self.assertFalse(Muhafiz._islendi(y, "/home/u/Baska"))
        self.assertFalse(Muhafiz._islendi(y, "/home/u/yaver-deneme"))  # birebir ön ek olmalı

        y_normal = {**y, "adres": False}
        self.assertFalse(Muhafiz._islendi(y_normal, "/home/u/Yaver-Deneme-2"))


class TestDuzeltme3CiftTikEnter(unittest.TestCase):
    def test_dolphin_kez2_tek_tik_ve_enter(self) -> None:
        c = Sahte([d(32, "Arşiv", 0), d(32, "rapor.txt", 0)], sinif="org.kde.dolphin", baslik="Yaver-Deneme — Dolphin")
        orig_sor = c.sor

        tik_kez: list[int] = []

        def hook_sor(is_, **a):
            if is_ == "tikla" and a.get("kez", 0) > 0:
                tik_kez.append(a.get("kez"))
                if a.get("kez") == 1:
                    # Tek tık sonrası Arşiv tek başına seçili olsun
                    c.l[1][3] |= SECILI | ODAKTA
            return orig_sor(is_, **a)

        c.sor = hook_sor
        r, q, _mo, _ = kos_kip(c, 'bas("Arşiv", kez=2)', kip="tam", istek="Arşiv klasörünü aç")
        self.assertEqual(len(q), 0)
        tuslar = [x[1] for x in c.yapilan if x[0] == "tus"]
        self.assertEqual(tik_kez, [1])
        self.assertIn(["enter"], tuslar)

    def test_dolphin_kez2_secim_dogrulanamazsa_ret(self) -> None:
        # Tek tık seçimi değiştirmesin -> doğrulanamaz -> Enter GÖNDERİLMEMELİ, motora ret
        c = Sahte([d(32, "Arşiv", 0), d(32, "rapor.txt", 0)], sinif="org.kde.dolphin", baslik="Yaver-Deneme — Dolphin")
        orig_sor = c.sor
        c.sor = lambda is_, **a: True if is_ == "tikla" and a.get("kez", 0) > 0 else orig_sor(is_, **a)
        mu, q = muhafiz_kip(c, kip="tam")
        mu.gorev("Arşiv klasörünü aç")
        with self.assertRaises(Red) as ctx:
            mu.sor("bas", b=":1", p="/1", kez=2)
        self.assertEqual(ctx.exception.tur, "yol")
        self.assertEqual(len(q), 0)
        self.assertFalse(any(x[0] == "tus" and x[1] == ["enter"] for x in c.yapilan))
        self.assertFalse(any(x[0] == "tikla" and x[1] == 2 for x in c.yapilan))

    def test_dolphin_kez2_zaten_tek_seciliyse_direkt_enter(self) -> None:
        c = Sahte([d(32, "Arşiv", SECILI | ODAKTA), d(32, "rapor.txt", 0)], sinif="org.kde.dolphin", baslik="Yaver-Deneme — Dolphin")
        r, q, _mo, _ = kos_kip(c, 'bas("Arşiv", kez=2)', kip="tam", istek="Arşiv klasörünü aç")
        self.assertEqual(len(q), 0)
        self.assertFalse(any(x[0] == "tikla" for x in c.yapilan))
        self.assertTrue(any(x[0] == "tus" and x[1] == ["enter"] for x in c.yapilan))


class TestDuzeltme4IstenmediSorYenidenDene(unittest.TestCase):
    def test_istegin_kendisiyse_bir_kez_yeniden_dene(self) -> None:
        class SahteC:
            def __init__(self):
                self.ekran = Sahte([d(32, "rapor.txt", SECILI | ODAKTA), d(32, "Arşiv", 0)], sinif="org.kde.dolphin", baslik="Yaver-Deneme — Dolphin")
                self.ilk_tus = True

            def sor(self, is_, **a):
                if is_ == "tus" and self.ilk_tus:
                    self.ilk_tus = False
                    raise Red("yol", f"seçili öge (rapor.txt): {ISTENMEDI}")
                return self.ekran.sor(is_, **a)

        sc = SahteC()
        model = SahteModel([
            ['tus("ctrl+x")'],
            ['sor("rapor.txt dosyasını keseyim mi?")'],
            ['tus("ctrl+x")', 'bitti("tamam", "Arşiv")'],
        ])
        motor = Motor(sc)
        sonuc = motor.calistir("rapor.txt dosyasını Arşiv klasörüne taşı", model)
        self.assertEqual(sonuc.durum, "bitti")
        self.assertEqual(len(model.sorular), 3)
        self.assertIn("KULLANICININ İSTEĞİ: rapor.txt dosyasını Arşiv klasörüne taşı", model.sorular[2])
        self.assertIn("KULLANICIYA SORULMADI", model.sorular[2])

    def test_ikinci_kez_sorarsa_kullaniciya_gider(self) -> None:
        class SahteC:
            def __init__(self):
                self.ekran = Sahte([d(32, "rapor.txt", SECILI | ODAKTA), d(32, "Arşiv", 0)], sinif="org.kde.dolphin", baslik="Yaver-Deneme — Dolphin")

            def sor(self, is_, **a):
                if is_ == "tus":
                    raise Red("yol", f"seçili öge (rapor.txt): {ISTENMEDI}")
                return self.ekran.sor(is_, **a)

        sc = SahteC()
        model = SahteModel([
            ['tus("ctrl+x")'],
            ['sor("rapor.txt dosyasını keseyim mi?")'],
            ['sor("gerçekten keseyim mi?")'],
        ])
        motor = Motor(sc)
        sonuc = motor.calistir("rapor.txt dosyasını Arşiv klasörüne taşı", model)
        self.assertEqual(sonuc.durum, "sordu")
        self.assertEqual(sonuc.yanit, "gerçekten keseyim mi?")

    def test_istekte_olmayan_is_ise_hemen_kullaniciya_sorar(self) -> None:
        class SahteC:
            def __init__(self):
                self.ekran = Sahte([d(32, "baska.txt", SECILI | ODAKTA), d(32, "Arşiv", 0)], sinif="org.kde.dolphin", baslik="Yaver-Deneme — Dolphin")

            def sor(self, is_, **a):
                if is_ == "tus":
                    raise Red("yol", f"seçili öge (baska.txt): {ISTENMEDI}")
                return self.ekran.sor(is_, **a)

        sc = SahteC()
        model = SahteModel([
            ['tus("ctrl+x")'],
            ['sor("baska.txt dosyasını keseyim mi?")'],
        ])
        motor = Motor(sc)
        sonuc = motor.calistir("rapor.txt dosyasını Arşiv klasörüne taşı", model)
        self.assertEqual(sonuc.durum, "sordu")
        self.assertEqual(sonuc.yanit, "baska.txt dosyasını keseyim mi?")


if __name__ == "__main__":
    unittest.main()

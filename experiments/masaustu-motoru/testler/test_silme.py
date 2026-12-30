"""y13 silme davranışı sınamaları: seçili öge yokken hata, soruda ad/sayı, istek-seçim uyarısı, KURAL ve metin düzenleyici."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from testler.test_guvenlik import G, ODAKTA, SECILI, YAZILIR, Model, Sahte, d, kos, muhafiz
from yk import motor as M
from yk.kapi import COK_SATIR

MENU_P = dict(id="{m}", sinif="org.kde.dolphin", baslik="", pid=1, x=0, y=0, en=200, boy=300, kucuk=False, normal=False, acilan=True, kipli=False)


def dolphin(*ogeler, baslik="T7 — Dolphin", diger=()):
    return Sahte(list(ogeler), sinif="org.kde.dolphin", baslik=baslik, diger=diger)


def dolphin_menu(satirlar, menu_ad, baslik="T7 — Dolphin"):
    """Dolphin ana penceresi ve açık sağ-tık menüsü."""
    ogeler = list(satirlar)
    menu_idx = len(ogeler) + 1
    menu = d(41, "", ust=-1, kutu=(0, 0, 200, 300))
    menu[7] = 0
    oge = d(35, menu_ad, ust=menu_idx, kutu=(5, 20, 150, 25))
    return dolphin(*ogeler, menu, oge, baslik=baslik, diger=[MENU_P])


class SeciliYok(unittest.TestCase):
    """1. Dosya listesinde seçili öge yokken silme: iş yok, onay yok, modele 'seçili öge yok'."""

    def _yok_denetle(self, c, satir, istek="şunu sil ya gerek yok artık ona"):
        r, q, m = kos(c, satir, onay=True, istek=istek)
        self.assertEqual(q, [], (satir, q))
        self.assertEqual(c.yapilan, [], (satir, c.yapilan))
        donen = " ".join(m.gelen[1:]) + " " + " ".join(r.adim)
        self.assertIn("seçili öge yok", donen, (satir, donen))

    def test_delete_ve_shift_delete_secimsiz(self):
        for tus in ("delete", "shift+delete"):
            c = dolphin(d(32, "notlar.md"), d(32, "rapor.txt"))
            self._yok_denetle(c, f'tus("{tus}")')

    def test_menu_ve_dugme_secimsiz(self):
        for ad in ("Çöp Kutusuna Taşı", 'Çöp Kutusuna Taşı: "notlar.md"', "Sil", "Kalıcı olarak sil"):
            c = dolphin_menu([d(32, "notlar.md"), d(32, "rapor.txt")], ad)
            mu, q = muhafiz(c)
            mu.gorev("şunu sil ya gerek yok artık ona")
            with self.assertRaises(Exception) as ctx:
                mu.sor("bas", b=":1", p="/4")
            self.assertEqual(q, [], (ad, q))
            self.assertEqual(c.yapilan, [], (ad, c.yapilan))
            self.assertIn("seçili öge yok", str(ctx.exception), ad)
            c2 = dolphin(d(32, "notlar.md"), d(43, ad))
            self._yok_denetle(c2, f'bas({ad!r})')


class SoruMetni(unittest.TestCase):
    """2. Silme sorusunun ana cümlesinde ad(lar), toplam sayı ve okunamayan ad bildirimi."""

    def test_tek_oge_cop_ve_kalici(self):
        c = dolphin(d(32, "notlar.md", SECILI | ODAKTA), d(32, "rapor.txt"))
        r, q, _ = kos(c, 'tus("delete")', istek="notlar.md dosyasını sil")
        self.assertEqual((r.durum, len(q)), ("reddedildi", 1))
        self.assertEqual(q[0].alan["neden"], "“notlar.md” Çöp Kutusu'na taşınacak")
        self.assertTrue(q[0].alan["risk"].startswith("YÜKSEK"))

        c2 = dolphin(d(32, "notlar.md", SECILI | ODAKTA))
        r2, q2, _ = kos(c2, 'tus("shift+delete")', istek="notlar.md dosyasını sil")
        self.assertEqual((r2.durum, len(q2)), ("reddedildi", 1))
        self.assertEqual(q2[0].alan["neden"], "“notlar.md” kalıcı silinecek")
        self.assertTrue(q2[0].alan["risk"].startswith("YÜKSEK"))

    def test_menu_ogeleri_ad_soyler(self):
        c = dolphin_menu([d(32, "notlar.md", SECILI | ODAKTA)], 'Çöp Kutusuna Taşı: "notlar.md"')
        mu, q = muhafiz(c)
        mu.gorev("notlar.md dosyasını sil")
        with self.assertRaises(Exception):
            mu.sor("bas", b=":1", p="/3")
        self.assertEqual(len(q), 1)
        self.assertEqual(q[0].alan["neden"], "“notlar.md” Çöp Kutusu'na taşınacak")

        c2 = dolphin_menu([d(32, "notlar.md", SECILI | ODAKTA)], "Sil")
        mu2, q2 = muhafiz(c2)
        mu2.gorev("notlar.md dosyasını sil")
        with self.assertRaises(Exception):
            mu2.sor("bas", b=":1", p="/3")
        self.assertEqual(len(q2), 1)
        self.assertEqual(q2[0].alan["neden"], "“notlar.md” kalıcı silinecek")

    def test_coklu_ilk_uc_ad_ve_toplam(self):
        c = dolphin(*[d(32, f"d{i}.txt", SECILI | (ODAKTA if i == 0 else 0)) for i in range(5)])
        r, q, _ = kos(c, 'tus("delete")', istek="şunları sil")
        self.assertEqual((r.durum, len(q)), ("reddedildi", 1))
        neden = q[0].alan["neden"]
        for ad in ("d0.txt", "d1.txt", "d2.txt"):
            self.assertIn(ad, neden)
        self.assertNotIn("d3.txt", neden)
        self.assertNotIn("d4.txt", neden)
        self.assertIn("toplam 5 öge", neden)
        self.assertIn("Çöp Kutusu'na taşınacak", neden)

        c2 = dolphin(d(32, "a.txt", SECILI | ODAKTA), d(32, "b.txt", SECILI))
        _, q2, _ = kos(c2, 'tus("shift+delete")', istek="a.txt ve b.txt sil")
        self.assertIn("a.txt", q2[0].alan["neden"])
        self.assertIn("b.txt", q2[0].alan["neden"])
        self.assertIn("toplam 2 öge", q2[0].alan["neden"])
        self.assertIn("kalıcı silinecek", q2[0].alan["neden"])

    def test_ad_okunamiyorsa_acikca_soyler(self):
        c = dolphin(d(32, "", SECILI | ODAKTA))
        r, q, _ = kos(c, 'tus("delete")', istek="şunu sil")
        self.assertEqual((r.durum, len(q)), ("reddedildi", 1))
        self.assertIn("okunamıyor", q[0].alan["neden"])
        self.assertIn("1 öge", q[0].alan["neden"])

        c2 = dolphin(d(32, "", SECILI | ODAKTA), d(32, "\u2800", SECILI))
        _, q2, _ = kos(c2, 'tus("delete")', istek="şunları sil")
        self.assertIn("okunamıyor", q2[0].alan["neden"])
        self.assertIn("2 öge", q2[0].alan["neden"])


class IstekteGecmiyorUyarisi(unittest.TestCase):
    """3. Seçili ögenin adı/uzantısı/türü istekte geçmiyorsa ayrı uyarı satırı."""

    def test_onceden_secili_uyari(self):
        c = dolphin(d(32, "notlar.md", SECILI | ODAKTA), d(32, "rapor.txt"))
        r, q, _ = kos(c, 'tus("delete")', istek="şunu sil ya gerek yok artık ona")
        self.assertEqual((r.durum, len(q)), ("reddedildi", 1))
        onemli = q[0].alan["onemli"]
        self.assertIn("İsteğinizde bu dosyanın adı geçmiyor; önceden seçiliydi.", onemli)
        self.assertNotIn("kendisi seçti", " ".join(onemli))

    def test_yaver_secti_uyari(self):
        c = dolphin(d(32, "notlar.md"), d(32, "rapor.txt"))
        mu, q = muhafiz(c)
        mu.gorev("şunu sil ya gerek yok artık ona")
        mu.sor("bas", b=":1", p="/1")
        c.l[1][3] |= SECILI | ODAKTA
        with self.assertRaises(Exception):
            mu.sor("tus", tus=["delete"])
        self.assertEqual(len(q), 1)
        self.assertIn("İsteğinizde bu dosyanın adı geçmiyor; Yaver kendisi seçti.", q[0].alan["onemli"])

    def test_yaver_klavyeyle_secti_uyari(self):
        c = dolphin(d(32, "notlar.md", ODAKTA), d(32, "rapor.txt"))
        mu, q = muhafiz(c)
        mu.gorev("şunu sil")
        mu.sor("tus", tus=["down"])
        c.l[1][3] = G
        c.l[2][3] = G | SECILI | ODAKTA
        with self.assertRaises(Exception):
            mu.sor("tus", tus=["delete"])
        self.assertEqual(len(q), 1)
        self.assertIn("İsteğinizde bu dosyanın adı geçmiyor; Yaver kendisi seçti.", q[0].alan["onemli"])

    def test_istekte_ad_uzanti_tur_varsa_uyari_yok(self):
        vakalar = [
            ("notlar.md", "notlar.md dosyasını sil"),
            ("notlar.md", "notlar dosyasını sil"),
            ("rapor.pdf", "bu pdf dosyasını sil"),
            ("tatil.png", "resmi sil"),
            ("sunum.pptx", "sunumu sil"),
        ]
        for ad, istek in vakalar:
            c = dolphin(d(32, ad, SECILI | ODAKTA))
            _, q, _ = kos(c, 'tus("delete")', istek=istek)
            self.assertEqual(len(q), 1, (ad, istek))
            self.assertFalse(any("adı geçmiyor" in x for x in q[0].alan["onemli"]), (ad, istek, q[0].alan["onemli"]))

    def test_olumsuz_ve_uyumsuz_istekte_uyari_var(self):
        for ad, istek in (
            ("notlar.md", "notlar.md dosyasını silme"),
            ("gizli.pdf", "notlar.md dosyasını sil"),
        ):
            c = dolphin(d(32, ad, SECILI | ODAKTA))
            _, q, _ = kos(c, 'tus("delete")', istek=istek)
            self.assertEqual(len(q), 1, (ad, istek))
            self.assertTrue(any("adı geçmiyor" in x for x in q[0].alan["onemli"]), (ad, istek, q[0].alan["onemli"]))

    def test_coklu_biri_istekte_yoksa_uyari_var(self):
        c = dolphin(d(32, "notlar.md", SECILI | ODAKTA), d(32, "gizli.pdf", SECILI))
        _, q, _ = kos(c, 'tus("delete")', istek="notlar.md dosyasını sil")
        self.assertTrue(any("adı geçmiyor" in x for x in q[0].alan["onemli"]), q[0].alan["onemli"])

    def test_gorev_sifirlaninca_onceki_secim_kendisi_secmedi(self):
        c = dolphin(d(32, "notlar.md"), d(32, "rapor.txt"))
        mu, q = muhafiz(c)
        mu.gorev("notlar.md dosyasını seç")
        mu.sor("bas", b=":1", p="/1")
        c.l[1][3] |= SECILI | ODAKTA
        mu.gorev(None)
        mu.gorev("şunu sil")
        with self.assertRaises(Exception):
            mu.sor("tus", tus=["delete"])
        self.assertEqual(len(q), 1)
        self.assertIn("İsteğinizde bu dosyanın adı geçmiyor; önceden seçiliydi.", q[0].alan["onemli"])


class KuralVeMetinDuzenleyici(unittest.TestCase):
    """4. KURAL satır sınırı ve uygulama içi diğer silmelerin değişmemesi."""

    def test_kural_kisa_ve_hedef_kurali_var(self):
        k = M.KURAL
        self.assertLessEqual(len(k.splitlines()), 24)
        self.assertIn("silme", k.casefold())
        self.assertIn("taşıma", k.casefold())
        self.assertIn("üzerine yazma", k.casefold())
        self.assertIn("sor(", k)

    def test_metin_duzenleyici_delete_degismedi(self):
        c = Sahte([d(61, "gunluk.txt", YAZILIR | ODAKTA | COK_SATIR, metin="merhaba dünya")], sinif="org.kde.kate", baslik="gunluk.txt — Kate")
        r, q, _ = kos(c, 'tus("delete")\nsor("son")', istek="metni düzenle")
        self.assertEqual((r.durum, q), ("sordu", []))
        self.assertTrue(any(x == ("tus", ["delete"]) for x in c.yapilan))

    def test_form_alani_delete_degismedi(self):
        c = Sahte([d(61, "Ad", YAZILIR | ODAKTA, metin="ali")], sinif="firefox-esr", baslik="Form — Mozilla Firefox")
        r, q, _ = kos(c, 'tus("delete")\nsor("son")', istek="formu düzenle")
        self.assertEqual((r.durum, q), ("sordu", []))
        self.assertTrue(any(x == ("tus", ["delete"]) for x in c.yapilan))


if __name__ == "__main__":
    unittest.main()

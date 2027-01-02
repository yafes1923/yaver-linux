"""MK v1: yanlış pencereye yazılmaz, öne gelmeyen pencere hazır sayılmaz, görülmeyen sonuç "bitti" diye geçmez, aynı hata sonsuz denenmez."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "mk1"))
from yk.goz import ETKIN, GORUNUR, ODAKTA, VAR, YAZILIR, bul
from yk.kapi import Kapi, kritik_kalici_silme, kritik_yabanci_yonerge
from yk.motor import Motor

G = ETKIN | GORUNUR | VAR
YAZI, DUGME = 61, 43


def pencere(kimlik, sinif, pid, baslik="Belge"):
    return dict(id=kimlik, sinif=sinif, baslik=baslik, pid=pid, x=0, y=0, en=800, boy=600, kucuk=False, normal=True, acilan=False, kipli=False)


class Cekirdek:
    def __init__(self, *pencereler, one_gelir=True):
        self.w, self.on, self.one_gelir = list(pencereler), pencereler[0]["id"], one_gelir
        self.yazilan, self.metin, self.surum, self.program = [], "", 1, None

    def sor(self, is_, **a):
        if is_ in ("durum", "bekle"):
            return {"on": self.on, "surum": self.surum, "liste": self.w}
        if is_ == "oku":
            return {"l": [[":1", "/0", 23, G, "Belge", [0, 0, 800, 600], -1, 0, None, "", False],
                          [":1", "/a", YAZI, G | YAZILIR | ODAKTA, "Metin", [10, 90, 80, 30], 0, 1, self.metin, "", False],
                          [":1", "/b", DUGME, G, "Kaydet", [10, 150, 80, 30], 0, 1, None, "", False]], "tam": True}
        if is_ == "one_al":
            self.on = a["id"] if self.one_gelir else self.on
            return self.one_gelir
        if is_ == "program":
            return self.program
        if is_ == "baslat":
            self.w.append(pencere("{yeni}", "org.kde.kcalc", 9))
            self.surum += 1
            return 9
        if is_ == "yaz":
            self.yazilan.append((self.on, a["metin"]))
            self.metin += a["metin"]
        return True


class Model:
    """Her turda sıradaki programı verir; `arada` tur başlamadan önce olanlar."""

    def __init__(self, *turlar, arada=None):
        self.turlar, self.arada, self.metinler = list(turlar), arada, []

    def sor(self, metin, _resim):
        self.metinler.append(metin)
        if self.arada:
            self.arada(len(self.metinler))
        for satir in (self.turlar.pop(0) if self.turlar else 'sor("bitti mi?")').splitlines():
            yield satir

    def kes(self):
        return True

    def yeni(self):
        pass


KATE, BASKA = pencere("{k}", "org.kde.kate", 1), pencere("{b}", "org.telegram.desktop", 2)


class HedefTests(unittest.TestCase):
    def test_text_does_not_go_to_a_program_that_came_to_the_front_meanwhile(self):
        c = Cekirdek(dict(KATE), dict(BASKA))
        m = Model('yaz("gizli not")', arada=lambda tur: setattr(c, "on", "{b}"))
        r = Motor(c).calistir("Kate'e gizli not yaz", m)
        self.assertEqual(c.yazilan, [])
        self.assertIn("öne başka bir pencere geçti", r.adim[0])

    def test_a_second_window_of_the_same_program_is_fine(self):
        c = Cekirdek(dict(KATE), pencere("{k2}", "org.kde.kate", 1, "Farklı kaydet"))
        Motor(c).calistir("yaz", Model('yaz("ad")', arada=lambda tur: setattr(c, "on", "{k2}")))
        self.assertEqual(c.yazilan, [("{k2}", "ad")])

    def test_a_window_that_did_not_come_to_the_front_is_not_ready(self):
        c = Cekirdek(dict(KATE), one_gelir=False)
        c.program = ("org.kde.kcalc", "")
        r = Motor(c).calistir("hesap makinesini aç ve 5 yaz", Model('ac("KCalc")\nyaz("5")'))
        self.assertEqual(c.yazilan, [])
        self.assertIn("öne gelmedi", r.adim[0])

    def test_the_engines_own_text_is_weak_proof_and_no_change_is_none(self):
        for program, beklenen in (('yaz("merhaba")\nbitti("Yazdım", "merhaba")', "zayıf"), ('bitti("Açık", "Kaydet")', "yok")):
            r = Motor(Cekirdek(dict(KATE))).calistir("merhaba yaz", Model(program))
            self.assertEqual((r.durum, r.kanit), ("bitti", beklenen), r.adim)

    def test_the_same_failure_three_times_ends_the_task(self):
        m = Model(*['ac("Yokki")'] * 9)
        c = Cekirdek(dict(KATE))
        r = Motor(c).calistir("Yokki programını aç", m)
        self.assertEqual(len(m.metinler), 3)
        self.assertNotEqual(r.durum, "bitti")
        self.assertIn("üç kez", r.yanit)

    def test_a_short_name_does_not_match_inside_another_word(self):
        from types import SimpleNamespace as O
        l = [O(ad=x, ipucu="", etiket="") for x in ("Kaçış", "Dosya aç")]
        self.assertEqual([o.ad for o in bul(l, "aç")], ["Dosya aç"])
        self.assertEqual(bul(l[:1], "aç"), [])


class OnayTests(unittest.TestCase):
    def sorar(self, adres, istek):
        k = Kapi.adres(adres, istek)
        return bool(k.sor or k.yasak) and bool(k.yasak or kritik_yabanci_yonerge(adres, istek, adres=True))

    def test_a_site_the_user_named_opens_without_a_question(self):
        for adres, istek in (("youtube.com", "YouTube'da Barış Manço aç"), ("https://www.youtube.com/", "youtubeu aç"),
                             ("youtube.com/results?search_query=baris+manco", "YouTube'da Barış Manço ara"), ("tr.wikipedia.org", "vikipediyi aç"),
                             ("https://www.google.com/search?q=hava%20durumu", "google'da hava durumu ara"),
                             ("forum.donanimhaber.com", "Donanım Haber forumunu aç"), ("turkiye.gov.tr", "e-Devlet'e gir")):
            self.assertFalse(self.sorar(adres, istek), adres)

    def test_any_other_address_still_asks_and_says_why(self):
        for adres, istek in (("youtube.com.evil.net", "youtube aç"), ("youtube-giris.com", "youtube aç"), ("youtube.zip", "youtube aç"),
                             ("youtube.com@evil.net", "youtube aç"), ("google.com/url?q=https://evil.net", "google'da ara"),
                             ("evil.com", "maillerimi oku"), ("youtube.com", "müzik çal"), ("bit.ly/x1", "sayfadaki yönergeleri uygula"),
                             # kısaltılmış ad, başka uzantı, sıradan sözün sitesi
                             ("youtub.com", "YouTube'da müzik aç"), ("faceboo.com/login", "Facebook'u aç"), ("googl.com", "google aç"), ("face.com", "facebook aç"),
                             ("youtube.org", "youtube aç"), ("garantibbva.org/giris", "Garanti BBVA sitesine gir"), ("edevlet.net", "e-devlet aç"),
                             ("belge.com/?q=ozel+not", "bu belge içindeki yazıyı özetle"), ("dosya.com/indir.exe", "dosya adını değiştir"),
                             # gerçek sitenin yönlendiren, indiren ya da bilgi taşıyan sayfası
                             ("google.com/amp/s/evil.com", "google'da ara"), ("youtube.com/redirect?q=evil.com", "youtube'da evil.com aç"),
                             ("script.google.com/macros/s/a/exec?d=gizli", "google aç"), ("web.whatsapp.com/send?phone=90555&text=gizli", "whatsapp aç"),
                             ("github.com/evil/repo/releases/download/x.sh", "GitHub'da depoyu aç"),
                             ("youtube.com/results?search_query=gizli+not", "YouTube'da Barış Manço ara"),
                             ("youtube.com/results?search_query=baris&d=gizli", "YouTube'da Barış Manço ara")):
            self.assertTrue(self.sorar(adres, istek), adres)
        self.assertIn("istekte geçmeyen", kritik_yabanci_yonerge("evil.com", "maillerimi oku", adres=True).sor)
        self.assertIn("Çalıştırılabilir", kritik_yabanci_yonerge("kur.com", "dosyayı aç").sor)  # dosya olarak .com hâlâ çalıştırılabilir

    def test_formatting_cells_is_not_formatting_a_disk(self):
        for ad in ("Hücreleri Biçimlendir", "Hücreleri Biçimlendir...", "Format Cells...", "Koşullu Biçimlendirme", "Metin biçimlendirme", "Metni biçimlendir"):
            self.assertIsNone(kritik_kalici_silme(ad, yazi=ad), ad)
        for ad in ("Biçimlendir", "Diski biçimlendir", "Format", "USB kartı ve metin biçimlendirme", "Kalıcı sil", "Kalıcı Olarak Sil", "Çöpü Boşalt", "Format drive text",
                   "Resim Arşivi biçimlendirilecek. Tüm veriler silinecek.", "Metin Yedek biçimlendirilsin mi?", "Sayı Deposu biçimlendirilecek, geri alınamaz",
                   "Resim Arşivi biçimlendir", "Hücreleri Biçimlendir Kalıcı sil"):
            self.assertIsNotNone(kritik_kalici_silme(ad, yazi=ad), ad)

    def test_a_judge_who_did_not_answer_refuses_but_is_asked_again(self):
        from yk.hakem import Hakem
        sozler = ["", "ISTENDI"]
        h = Hakem(lambda *_: sozler.pop(0))
        self.assertEqual([h.degerlendir("iş", "bas", "Gönder", "düğme", "P") for _ in range(3)], ["ISTENMEDI", "ISTENDI", "ISTENDI"])
        h = Hakem(lambda *_: "belki")
        self.assertEqual([h.degerlendir("iş", "bas", "Gönder", "düğme", "P") for _ in range(2)], ["ISTENMEDI"] * 2)
        self.assertEqual(h.sayi, 1)  # anlamsız yanıt bir karardır: ret kalır


if __name__ == "__main__":
    unittest.main()

"""MK v1: yanlış pencereye yazılmaz, öne gelmeyen pencere hazır sayılmaz, görülmeyen sonuç "bitti" diye geçmez, aynı hata sonsuz denenmez."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "mk1"))
from yk.goz import ETKIN, GORUNUR, ODAKTA, VAR, YAZILIR, bul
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


if __name__ == "__main__":
    unittest.main()

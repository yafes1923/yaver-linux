"""MK v1: doldur() tuşlarından hemen önce odak çekirdekte denetlenir; odak kaçtıysa seçme, silme ve yazma başka alana gitmez."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "mk1"))
from yk.cekirdek import Hata
from yk.defter import Defter
from yk.goz import ETKIN, GORUNUR, ODAKTA, VAR, YAZILIR
from yk.muhafiz import Muhafiz

G = ETKIN | GORUNUR | VAR


class Cekirdek:
    """Gerçek çekirdeğin odak kuralı: `odakta` verilmişse ve odak orada değilse tuş gitmez."""

    def __init__(self, metin="eski", kacir=None):
        self.w = dict(id="{w}", sinif="org.kde.kate", baslik="Deneme", pid=1, x=0, y=0, en=800, boy=600, kucuk=False, normal=True, acilan=False, kipli=False)
        self.l = [[":1", "/0", 23, G, "Deneme", [0, 0, 800, 600], -1, 0, None, "", False],
                  [":1", "/ad", 61, G | YAZILIR | ODAKTA, "Ad", [10, 90, 80, 30], 0, 1, metin, "", False],
                  [":1", "/not", 61, G | YAZILIR, "Not", [10, 150, 80, 30], 0, 1, "önemli", "", False]]
        self.kacir, self.giden, self.istenen = kacir, [], []

    def odak(self):
        return next(x for x in self.l if x[3] & ODAKTA)

    def sor(self, is_, **a):
        if is_ in ("durum", "bekle"):
            return {"on": "{w}", "surum": 1, "liste": [self.w]}
        if is_ == "oku":
            return {"l": [list(x) for x in self.l], "tam": True}
        if is_ == "tek":
            return [list(x) for x in self.l if x[1] == a["p"]]
        if is_ == "metin":
            return next(x for x in self.l if x[1] == a["p"])[8]
        if is_ in ("tus", "yaz"):
            self.istenen.append((is_, a.get("tus") or a["metin"], a.get("odakta")))
            if self.kacir and a.get("tus") == self.kacir:  # denetimle tuş arasında odak öbür alana geçti
                self.l[1][3] &= ~ODAKTA
                self.l[2][3] |= ODAKTA
            if (o := a.get("odakta")) and o[1] != self.odak()[1]:
                raise Hata("değişti: klavye odağı başka bir ögeye geçti, tuşa basılmadı")
            self.giden.append((self.odak()[1], a.get("tus") or a["metin"]))
            if is_ == "yaz":
                self.odak()[8] = a["metin"]
        return True


class OdakTests(unittest.TestCase):
    def doldur(self, c, metin):
        with tempfile.TemporaryDirectory() as d:
            m = Muhafiz(c, lambda _s: False, Defter(Path(d) / "kayit"), kip="tam")
            m.gorev(f"Ad alanına {metin} yaz")
            return m.sor("doldur", b=":1", p="/ad", metin=metin)

    def test_normal_fill_unchanged(self):
        c = Cekirdek()
        self.assertTrue(self.doldur(c, "Ayşe"))
        self.assertEqual(c.giden, [("/ad", ["ctrl", "a"]), ("/ad", "Ayşe")])
        self.assertEqual(c.istenen[0][2], [":1", "/ad"])
        self.assertEqual((c.l[1][8], c.l[2][8]), ("Ayşe", "önemli"))

    def test_focus_lost_before_select_all(self):
        c = Cekirdek(kacir=["ctrl", "a"])
        with self.assertRaisesRegex(Hata, "klavye odağı"):
            self.doldur(c, "Ayşe")
        self.assertEqual(c.giden, [])
        self.assertEqual(c.l[2][8], "önemli")

    def test_same_text_only_clears_selection_in_that_field(self):
        c = Cekirdek(metin="Ayşe")
        self.assertTrue(self.doldur(c, "Ayşe"))
        self.assertEqual(c.giden, [("/ad", ["ctrl", "a"]), ("/ad", ["end"])])
        c = Cekirdek(metin="Ayşe", kacir=["end"])
        with self.assertRaisesRegex(Hata, "klavye odağı"):
            self.doldur(c, "Ayşe")
        self.assertNotIn("/not", [y for y, _ in c.giden])


if __name__ == "__main__":
    unittest.main()

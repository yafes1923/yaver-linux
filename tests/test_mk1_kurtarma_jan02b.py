"""MK v1: olmayan adım başka yoldan denenir, aynı satır sonsuz yinelenmez, yapılmayan iş kanıtsız "bitti" sayılmaz."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_mk1_hedef_jan02 import G, KATE, Cekirdek, Model
from yk.cekirdek import Hata
from yk.motor import Motor


class Menulu(Cekirdek):
    """Kaydet düğmesi yok; menüler yalnız menu=True okunur."""

    def __init__(self, *menuler, **k):
        super().__init__(dict(KATE), **k)
        self.menuler, self.basilan, self.saat = menuler, [], ""

    def sor(self, is_, **a):
        if is_ == "oku":
            l = [x for x in super().sor("oku")["l"] if x[4] != "Kaydet"]
            l.append([":1", "/s", 29, G, self.saat or "—", [10, 300, 80, 30], 0, 1, None, "", False])
            if a.get("menu"):
                l += [[":1", f"/m{i}", 35, d, ad, [0, 0, 0, 0], 0, 1, None, "", False] for i, (ad, d) in enumerate(self.menuler)]
            return {"l": l, "tam": True}
        if is_ == "bas":
            self.basilan.append((a["p"], a["menu"]))
        return super().sor(is_, **a)


class KurtarmaTests(unittest.TestCase):
    def test_a_missing_button_is_used_from_the_menu(self):
        c = Menulu(("Kaydet (Ctrl+S)", G), ("Farklı Kaydet...", G))
        r = Motor(c).calistir("kaydet", Model('bas("Kaydet")\nsor("son")'))
        self.assertEqual((c.basilan, r.durum), ([("/m0", True)], "sordu"), r.adim)

    def test_only_an_exact_single_usable_menu_item_counts(self):
        for menu in ((("Farklı Kaydet...", G),), (("Kaydet", G), ("Kaydet", G)), (("Kaydet", G & ~(1 << 8)),)):
            c = Menulu(*menu)
            r = Motor(c).calistir("kaydet", Model('bas("Kaydet")'))
            self.assertEqual(c.basilan, [], menu)
            self.assertIn("“Kaydet” yok", r.adim[0])

    def test_the_second_failure_of_a_line_asks_for_another_route(self):
        m = Model(*['ac("Yokki")'] * 2)
        Motor(Cekirdek(dict(KATE))).calistir("Yokki programını aç", m)
        self.assertNotIn("başka yol dene", m.metinler[1])
        self.assertIn("Bu satır 2. kez olmadı; aynısını yazma, başka yol dene: programın başka adı", m.metinler[2])

    def test_one_line_failing_for_changing_reasons_also_ends(self):
        class Degisken(Cekirdek):
            n = 0

            def sor(self, is_, **a):
                if is_ == "yaz":
                    self.n += 1
                    raise Hata(f"olmadı {self.n}")
                return super().sor(is_, **a)
        m = Model(*['yaz("a")'] * 9)
        r = Motor(Degisken(dict(KATE))).calistir("a yaz", m)
        self.assertEqual((len(m.metinler), r.durum), (4, "yarım"))

    def test_a_failed_step_is_not_proved_by_an_unrelated_change(self):
        for tur, beklenen in ((['tus("olmayantuş")', 'bitti("Kaydettim", "Belge")'], "zayıf"), (['tus("ctrl+s")\nbekle(0.01)', 'bitti("Kaydettim", "Belge")'], "etki")):
            c = Menulu()
            r = Motor(c).calistir("belgeyi kaydet", Model(*tur, arada=lambda n: setattr(c, "saat", f"12:0{n}")))  # saat kendiliğinden ilerler
            self.assertEqual((r.durum, r.kanit), ("bitti", beklenen), r.adim)

    def test_done_without_any_step_says_so(self):
        r = Motor(Cekirdek(dict(KATE))).calistir("belgeyi kaydet", Model('bitti("Kaydettim.", "Kaydet")'))
        self.assertIn("değişiklik yapmadım", r.yanit)
        r = Motor(Cekirdek(dict(KATE))).calistir("ekranda ne yazıyor?", Model('bitti("Bir belge açık.", "Kaydet")'))
        self.assertEqual(r.yanit, "Bir belge açık.")

    def test_bringing_a_window_to_the_front_is_tried_twice(self):
        c, sayi = Cekirdek(dict(KATE)), []
        asil = c.sor
        c.sor = lambda is_, **a: (len(sayi) > 1 if sayi.append(1) is None else None) if is_ == "one_al" else asil(is_, **a)
        r = Motor(c).calistir("Kate'i öne al", Model('pencere("kate")\nsor("son")'))
        self.assertEqual((r.durum, len(sayi)), ("sordu", 2), r.adim)


if __name__ == "__main__":
    unittest.main()

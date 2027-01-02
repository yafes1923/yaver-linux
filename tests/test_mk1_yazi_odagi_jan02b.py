"""MK v1: yazı yazılırken odak aynı pencerede başka alana geçerse yazı durur, ne kadarının gittiği söylenir; olağan ilerleme yazıyı durdurmaz."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "mk1"))
from yk.cekirdek import Hata
from yk.defter import Defter
from yk.goz import ETKIN, GORUNUR, ODAKTA, VAR, YAZILIR
from yk.motor import Motor
from yk.muhafiz import Muhafiz

G = ETKIN | GORUNUR | VAR
UZUN = "Yarın saat onda toplantı var, lütfen raporu getirmeyi unutma ve herkese haber ver."


class Cekirdek:
    """Harfler odaktaki alana tek tek girer; `kac` harften sonra odak öbür alana geçer."""

    def __init__(self, kac=None, rol=61, metin="", sinif="org.kde.kate"):
        self.w = dict(id="{w}", sinif=sinif, baslik="Form", pid=1, x=0, y=0, en=800, boy=600, kucuk=False, normal=True, acilan=False, kipli=False)
        self.l = [[":1", "/0", 23, G, "Form", [0, 0, 800, 600], -1, 0, None, "", False],
                  [":1", "/a", rol, G | YAZILIR | ODAKTA, "Açıklama", [10, 90, 400, 30], 0, 1, metin, "", False],
                  [":1", "/b", rol, G | YAZILIR, "Arama", [10, 150, 400, 30], 0, 1, "", "", False]]
        self.kac, self.harf, self.parca = kac, 0, []

    def alan(self, p):
        return next((x for x in self.l if x[1] == p), None)

    def odak(self):
        return next(x for x in self.l if x[3] & ODAKTA)

    def gec(self, p):
        self.odak()[3] &= ~ODAKTA
        self.alan(p)[3] |= ODAKTA

    def harf_girdi(self, c):
        if self.harf == self.kac:
            self.gec("/b")

    def sor(self, is_, **a):
        if is_ in ("durum", "bekle"):
            return {"on": "{w}", "surum": 1, "liste": [self.w]}
        if is_ == "oku":
            return {"l": [list(x) for x in self.l], "tam": True}
        if is_ == "tek":
            return [list(x)] if (x := self.alan(a["p"])) else None
        if is_ == "metin":
            return x[8] if (x := self.alan(a["p"])) else None
        if is_ == "yaz":
            self.parca.append(a["metin"])
            for i, c in enumerate(a["metin"]):
                if c == "\n" and (o := a.get("odakta")) and o[1] != self.odak()[1]:
                    raise Hata(f"yazı yarıda kaldı ({i} harf yazıldı): değişti: klavye odağı başka bir ögeye geçti, tuşa basılmadı")
                self.odak()[8] = (self.odak()[8] or "") + c
                self.harf += 1
                self.harf_girdi(c)
        return True


class Program:
    """Verilen programı bir kez yazan model."""

    def __init__(self, *turlar):
        self.turlar, self.gelen = list(turlar), []

    def sor(self, metin, _resim):
        self.gelen.append(metin)
        yield from (self.turlar.pop(0) if self.turlar else 'sor("son")').splitlines()

    def kes(self):
        return True

    def yeni(self):
        pass


class YaziOdagiTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.gunluk = Path(d.name) / "kayit"
        self.gunluk.mkdir()

    def muhafiz(self, c, istek="metni yaz"):
        self.sayi = getattr(self, "sayi", 0) + 1
        defter = Defter(self.gunluk / str(self.sayi))
        for f in (defter.f, defter.h):
            self.addCleanup(f.close)
        m = Muhafiz(c, lambda _s: False, defter, prog=object(), kip="tam")
        m.gorev(istek)
        return m

    def yaz(self, c, metin):
        return self.muhafiz(c).sor("yaz", metin=metin)

    def test_long_text_stops_when_the_focus_moves(self):
        c = Cekirdek(kac=30)
        with self.assertRaisesRegex(Hata, r"yarıda kaldı.*“Açıklama”.*“Arama”.*48/82 harf.*görünen 30"):
            self.yaz(c, UZUN)
        self.assertEqual(c.alan("/a")[8], UZUN[:30])
        self.assertEqual(c.alan("/b")[8], UZUN[30:48])  # en çok bir parça

    def test_fill_stops_too(self):
        c = Cekirdek(kac=30, metin="")
        with self.assertRaisesRegex(Hata, "yarıda kaldı"):
            self.muhafiz(c).sor("doldur", b=":1", p="/a", metin=UZUN)
        self.assertLess(len(c.alan("/b")[8]), 24)

    def test_short_text_in_the_wrong_field_is_not_reported_as_typed(self):
        with self.assertRaisesRegex(Hata, "Gönderilen 7/7 harf; alanda görünen 3"):
            self.yaz(Cekirdek(kac=3), "merhaba")

    def test_enter_is_not_pressed_in_the_other_field(self):
        c = Cekirdek(kac=3)
        with self.assertRaisesRegex(Hata, "yarıda kaldı.*Gönderilen 7/8"):
            self.yaz(c, "merhaba\n")
        self.assertNotIn("\n", c.alan("/b")[8])

    def test_the_text_itself_is_not_written_to_the_log(self):
        with self.assertRaises(Hata) as h:
            self.yaz(Cekirdek(kac=3), "gizlisöz")
        self.assertNotIn("gizlisöz", str(h.exception) + "".join(f.read_text(errors="replace") for f in self.gunluk.rglob("*") if f.is_file()))

    def test_undisturbed_text_arrives_whole(self):
        for metin in ("a", UZUN, UZUN * 8, "bir\niki\n\nüç", "satır\n"):
            c = Cekirdek()
            self.assertTrue(self.yaz(c, metin))
            self.assertEqual((c.alan("/a")[8], "".join(c.parca)), (metin, metin))

    def test_moving_on_after_the_last_letter_is_fine(self):
        c = Cekirdek(kac=6)  # dolunca sıradaki kutuya geçen alan
        self.assertTrue(self.yaz(c, "123456"))
        self.assertEqual(c.alan("/a")[8], "123456")

    def test_a_writer_document_continues_in_the_next_paragraph(self):
        class Belge(Cekirdek):
            def harf_girdi(self, c):
                if c == "\n":
                    self.l.append([":1", f"/p{len(self.l)}", 73, G | YAZILIR, "", [10, 200 + 30 * len(self.l), 400, 30], 0, 1, "", "", False])
                    self.gec(self.l[-1][1])
        c = Belge(rol=73, sinif="libreoffice-writer")
        self.assertTrue(self.yaz(c, "birinci satır\nikinci satır\nüçüncü"))
        self.assertEqual([x[8] for x in c.l[3:]], ["ikinci satır\n", "üçüncü"])
        c = Cekirdek(rol=73, sinif="libreoffice-writer", kac=5)  # satır sonu olmadan geçiş ilerleme değildir
        with self.assertRaisesRegex(Hata, "yarıda kaldı"):
            self.yaz(c, "birinci satır\nikinci")

    def test_a_field_redrawn_while_typing_is_the_same_field(self):
        class Yenilenen(Cekirdek):
            def harf_girdi(self, c):
                if self.harf == 10:
                    self.alan("/a")[1] = "/a2"
        c = Yenilenen()
        self.assertTrue(self.yaz(c, UZUN))
        self.assertEqual(c.alan("/a2")[8], UZUN)

    def test_the_model_is_told_and_the_half_text_is_no_proof(self):
        c = Cekirdek(kac=3)
        model = Program('yaz("merhaba")\nbitti("Yazdım", "merhaba")', 'bitti("Yazdım", "mer")')
        m = Motor(self.muhafiz(c))
        r = m.calistir("merhaba yaz", model)
        self.assertIn("alanda görünen 3", model.gelen[1])
        self.assertIn("İki yeri de denetle", model.gelen[1])
        self.assertEqual((r.durum, r.kanit), ("bitti", "zayıf"))


if __name__ == "__main__":
    unittest.main()

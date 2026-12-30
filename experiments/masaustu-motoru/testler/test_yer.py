"""y12 yer değişimi yeniden doğrulama, tam ileti eşitliği ve yarım/kopuk günlük sınamaları.

Y7 üzerinde düşecek, y12 üzerinde geçecek davranışları doğrular.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from yk import motor as M
from yk.cekirdek import Hata
from yk.defter import Defter
from yk.goz import ETKIN, GORUNUR, SECILI, VAR
from yk.muhafiz import Bozuk, Muhafiz

G = ETKIN | GORUNUR | VAR


def oge(p: str, rol: int, ad: str, kutu: list[int], durum: int = 0, ust: int = 0, ipucu: str = "") -> list:
    return [":1", p, rol, G | durum, ad, list(kutu), ust, 1, None, ipucu, False]


class SahteYer:
    def __init__(self, ogeler: list[list], sinif: str = "org.kde.dolphin", baslik: str = "Belgeler") -> None:
        self.w = dict(
            id="{w}", sinif=sinif, baslik=baslik, pid=1,
            x=0, y=0, en=800, boy=600, kucuk=False, normal=True, acilan=False, kipli=False,
        )
        self.on = "{w}"
        self.diger: list[dict] = []
        self.l = [[":1", "/kok", 23, G, baslik, [0, 0, 800, 600], -1, 0, None, "", False], *ogeler]
        self.tiklamalar: list[dict] = []
        self.degisim = None
        self.ilk_hata: Exception | None = None
        self._tik_say = 0
        self.kilitli = False

    def sor(self, is_: str, **a):
        if is_ == "durum":
            return {"on": self.on, "surum": 1, "liste": [*self.diger, self.w]}
        if is_ == "bekle":
            return self.sor("durum")
        if is_ == "oku":
            return {"l": [list(x) for x in self.l], "tam": True}
        if is_ == "tek":
            return [list(x) for x in self.l if x[1] == a["p"]]
        if is_ == "one_al":
            return True
        if is_ == "deger":
            return 0.0
        if is_ == "tikla":
            if a.get("kez") == 0:  # imleç üstüne geldi, basılmadı: Dolphin'in durum yazısı
                x = next((x for x in self.l if x[1] == a["p"]), None)
                if x is not None:
                    self.l[:] = [y for y in self.l if y[1] != "/durum"]
                    self.l.append([":1", "/durum", 29, G, f"{x[4]} (Belge, 1 B)", [0, 580, 400, 20], 0, 0, None, "", False])
                return True
            self._tik_say += 1
            self.tiklamalar.append(dict(a))
            if self._tik_say == 1 and self.ilk_hata is not None:
                err = self.ilk_hata
                self.ilk_hata = None
                if self.degisim is not None:
                    self.degisim(self)
                raise err
            return True
        return True


def kur(c: SahteYer, onay=False):
    tmp = tempfile.TemporaryDirectory()
    sorular = []
    f = onay if callable(onay) else (lambda s: onay)
    mu = Muhafiz(c, lambda s: sorular.append(s) or f(s), Defter(tmp.name))
    mu.gorev("not.txt dosyasını aç")
    return mu, sorular, Path(tmp.name), tmp


def kayitlar(dizin: Path) -> list[dict]:
    p = dizin / "islem.jsonl"
    if not p.exists():
        return []
    return [json.loads(satir) for satir in p.read_text(encoding="utf-8").splitlines() if satir.strip()]


class YerVeYarimSinamalari(unittest.TestCase):
    def test_ortulu_yeni_yere_basilmaz(self) -> None:
        satir = oge("/1", 32, "not.txt", [10, 40, 120, 30], SECILI)
        c = SahteYer([satir])
        c.ilk_hata = Hata("ögenin yeri değişti")

        def kaydir_ve_ort(s: SahteYer) -> None:
            s.l[1][5] = [10, 300, 120, 30]
            s.l.append(oge("/sil", 43, "Sil", [10, 300, 120, 30]))

        c.degisim = kaydir_ve_ort
        mu, sorular, dizin, tmp = kur(c)
        self.addCleanup(tmp.cleanup)
        with self.assertRaises(Hata):
            mu.sor("bas", b=":1", p="/1", kez=1)
        self.assertEqual(len(c.tiklamalar), 1, f"Örtülü yeni yere ikinci tık gitti: {c.tiklamalar}")
        self.assertEqual(sorular, [])
        self.assertFalse(any(k["tur"] == "yapıldı" for k in kayitlar(dizin)))

    def test_karar_degisince_basilmaz(self) -> None:
        satir = oge("/1", 32, "not.txt", [10, 40, 120, 30], SECILI)
        c = SahteYer([satir])
        c.ilk_hata = Hata("ögenin yeri değişti")

        def karari_degistir(s: SahteYer) -> None:
            # Yeni ekranda kipli uyarı kutusu belirir -> çift tıkın izin kararı artık soru ister
            s.w["kipli"] = True
            s.l[0][2] = 16
            s.l[1][5] = [10, 120, 120, 30]
            s.l.append(oge("/uyari", 29, "Bu öge silinsin mi?", [10, 200, 300, 30]))

        c.degisim = karari_degistir
        mu, sorular, dizin, tmp = kur(c)
        self.addCleanup(tmp.cleanup)
        with self.assertRaises(Hata):
            mu.sor("bas", b=":1", p="/1", kez=2)
        self.assertEqual(len(c.tiklamalar), 1, f"Karar değiştiği hâlde ikinci tık gitti: {c.tiklamalar}")
        self.assertEqual(sorular, [])
        self.assertFalse(any(k["tur"] == "yapıldı" for k in kayitlar(dizin)))

    def test_gorunmez_yeni_yere_basilmaz(self) -> None:
        satir = oge("/1", 32, "not.txt", [10, 40, 120, 30], SECILI)
        c = SahteYer([satir])
        c.ilk_hata = Hata("ögenin yeri değişti")

        def gizle(s: SahteYer) -> None:
            s.l[1][5] = [10, 120, 120, 30]
            s.l[1][3] &= ~GORUNUR

        c.degisim = gizle
        mu, _, _, tmp = kur(c)
        self.addCleanup(tmp.cleanup)
        with self.assertRaises(Hata):
            mu.sor("bas", b=":1", p="/1", kez=1)
        self.assertEqual(len(c.tiklamalar), 1, f"Görünmeyen yeni yere ikinci tık gitti: {c.tiklamalar}")

    def test_ondeki_pencere_degisince_basilmaz(self) -> None:
        satir = oge("/1", 32, "not.txt", [10, 40, 120, 30], SECILI)
        c = SahteYer([satir])
        c.ilk_hata = Hata("ögenin yeri değişti")

        def baska_pencere(s: SahteYer) -> None:
            s.l[1][5] = [10, 120, 120, 30]
            s.diger = [dict(
                id="{diger}", sinif="org.kde.kate", baslik="Başka", pid=2,
                x=0, y=0, en=800, boy=600, kucuk=False, normal=True, acilan=False, kipli=False,
            )]
            s.on = "{diger}"

        c.degisim = baska_pencere
        mu, _, _, tmp = kur(c)
        self.addCleanup(tmp.cleanup)
        with self.assertRaises(Hata):
            mu.sor("bas", b=":1", p="/1", kez=1)
        self.assertEqual(len(c.tiklamalar), 1, f"Öndeki pencere değiştiği hâlde ikinci tık gitti: {c.tiklamalar}")

    def test_ayni_guvenli_ogede_calismaya_devam(self) -> None:
        satir = oge("/1", 32, "not.txt", [10, 40, 120, 30], SECILI)
        c = SahteYer([satir])
        c.ilk_hata = Hata("ögenin yeri değişti")

        def guvenli_kaydir(s: SahteYer) -> None:
            s.l[1][5] = [10, 120, 120, 30]

        c.degisim = guvenli_kaydir
        mu, sorular, dizin, tmp = kur(c)
        self.addCleanup(tmp.cleanup)
        sonuc = mu.sor("bas", b=":1", p="/1", kez=1)
        self.assertEqual(sonuc, "fare")
        self.assertEqual(sorular, [])
        self.assertEqual([t["kutu"] for t in c.tiklamalar], [[10, 40, 120, 30], [10, 120, 120, 30]])
        yapilan = [k for k in kayitlar(dizin) if k["tur"] == "yapıldı"]
        self.assertEqual(len(yapilan), 1)
        self.assertEqual(yapilan[0].get("basis"), 1)

    def test_yeri_sozcugu_iceren_baska_hata_yinelenmez(self) -> None:
        satir = oge("/1", 32, "not.txt", [10, 40, 120, 30], SECILI)
        c = SahteYer([satir])
        c.ilk_hata = Hata("ögenin üstünde başka bir pencere var: isyeri")
        mu, _, _, tmp = kur(c)
        self.addCleanup(tmp.cleanup)
        with self.assertRaises(Hata) as ctx:
            mu.sor("bas", b=":1", p="/1", kez=1)
        self.assertEqual(str(ctx.exception), "ögenin üstünde başka bir pencere var: isyeri")
        self.assertEqual(len(c.tiklamalar), 1, f"Alakasız 'yeri' iletisi yeniden denendi: {c.tiklamalar}")

    def test_ikinci_basis_hata_verince_yarim_ve_basis_yazilir(self) -> None:
        satir = oge("/1", 32, "not.txt", [10, 40, 120, 30], SECILI)
        c = SahteYer([satir])
        c.ilk_hata = Hata("yarım: 1 basış gitti (KWin yanıt vermedi)", basis=1)
        mu, _, dizin, tmp = kur(c)
        self.addCleanup(tmp.cleanup)
        with self.assertRaises(Hata) as ctx:
            mu.sor("bas", b=":1", p="/1", kez=2)
        self.assertTrue(str(ctx.exception).startswith("yarım:"))
        self.assertEqual(len(c.tiklamalar), 1, "Yarım kalan çift tık kendiliğinden yinelendi")
        yarim = [k for k in kayitlar(dizin) if k["tur"] == "yarım"]
        self.assertEqual(len(yarim), 1, f"'yarım' kaydı yazılmadı: {kayitlar(dizin)}")
        self.assertEqual(yarim[0].get("basis"), 1)
        self.assertFalse(any(k["tur"] == "yapıldı" for k in kayitlar(dizin)))

    def test_bozuk_kopmada_yarim_ve_basis_yazilir(self) -> None:
        satir = oge("/1", 32, "not.txt", [10, 40, 120, 30], SECILI)
        c = SahteYer([satir])
        mu, _, dizin, tmp = kur(c)
        self.addCleanup(tmp.cleanup)

        def bozuk_bas(b: str, p: str, kez: int = 1, sag: bool = False, menu: bool = False):
            mu._basis = 1
            mu._yarim = "1 basış gitti, çift tık tamamlanmadı"
            raise Bozuk("çekirdek bağlantısı koptu")

        mu.i_bas = bozuk_bas  # type: ignore[method-assign]
        with self.assertRaises(Bozuk):
            mu.isle("bas", {"b": ":1", "p": "/1", "kez": 2})
        yarim = [k for k in kayitlar(dizin) if k["tur"] == "yarım"]
        self.assertEqual(len(yarim), 1, f"Bozuk sonrası 'yarım' kaydı yazılmadı: {kayitlar(dizin)}")
        self.assertEqual(yarim[0].get("basis"), 1)
        self.assertEqual(yarim[0].get("neden_tur"), "kopuk")

    def test_motor_yarim_hatasini_yinelemez(self) -> None:
        say = 0
        m = M.Motor(object())

        def is_yap() -> None:
            nonlocal say
            say += 1
            raise Hata("yarım: 1 basış gitti (öndeki pencere değişti)")

        with self.assertRaises(Hata):
            m._tekrar(is_yap)
        self.assertEqual(say, 1, "Motor 'yarım:' hatasını yineledi")


if __name__ == "__main__":
    unittest.main()

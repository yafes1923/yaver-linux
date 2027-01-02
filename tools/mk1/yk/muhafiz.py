"""Muhafız: masaüstüne ve sisteme dokunan TEK yer. Çekirdek onun elindedir; motor yalnız istek yollar.
 - İşlemler kapalı bir listedir; listede olmayan iş, fazladan ya da yanlış türde değer reddedilir.
 - Motorun söylediği ada, yere, pencereye güvenilmez: öge yalnız kimliğiyle (b, p) gelir, gerisi Muhafız'ın kendi okuduğu ekrandan alınır.
 - Onay: yalnız gerçek True; tek iş, tek içerik; süreli. Soru sorulurken ekran değiştiyse evet geçersizdir.
 - Açık görev yoksa, günlük yazılamıyorsa, kullanıcı durdurduysa hiçbir iş yapılmaz, ekran da okunmaz. Bu, çekirdeğe giden HER işten hemen önce yeniden denetlenir (_yap)."""
from __future__ import annotations

import bisect
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .cekirdek import Hata
from .defter import Defter, ozet
from .goz import GORUNUR, ODAKTA, SECILI, TUR, Ekran, Goz, Oge, gizli, sade, tam_gecer, tarayici
from .hakem import Hakem
from .istek import anildi, parcalar
from .kapi import ADRES, BELGE, BETIK, CALISTIRILABILIR, COK_SATIR, DUGME, DUZENLEYICI, GEZEN, ISTEM, ISTENMEDI, KALICI, KAYDET, KIMLIK, SATIR, SOHBET, YAZILIM, YONETICI, UC_ZARARSIZ, YIKICI, Kapi, Karar, Ortam, ayrinti, bicimler, kes, kritik_kalici_silme, kritik_sistem_yetki, kritik_veri_sizintisi, kritik_yabanci_yonerge, masaustu, ortam, risk, secim, tuslar, uc_komut_karar, yazilir
from .hat import Bozuk
from .pencere import AYRAC, soru as soru_yap
from .programlar import Programlar


class Red(Exception):
    """İzin verilmedi. tur: yasak | yol (başka yolu var) | reddedildi | zaman | kopuk | durduruldu | kayitsiz (iş yapıldı, kaydedilemedi)"""

    def __init__(self, tur: str, neden: str) -> None:
        super().__init__(neden)
        self.tur, self.neden = tur, neden


class Kopar(Bozuk):
    """Motor kurala uymuyor: bağlantı kapatılır."""


class Ham:
    """Çekirdeğin yanıtı; motora çözülmeden aktarılır, Muhafız yalnız karar vereceği zaman çözer."""

    def __init__(self, ham: str | None = None, deger: Any = None) -> None:
        self.ham, self._d = ham, deger

    @property
    def deger(self) -> Any:
        if self._d is None and self.ham is not None:
            self._d = json.loads(self.ham)["tamam"]
        return self._d


@dataclass
class _Okuma:
    durum: dict[str, Any]
    yanit: Ham
    an: float
    sayac: int
    ekran: Ekran | None = None


class _Hazir:
    """Goz'ün çekirdek yerine kullandığı, önceden alınmış okuma."""

    def __init__(self, o: _Okuma) -> None:
        self.o = o

    def sor(self, is_: str, **_a: Any) -> Any:
        return dict(self.o.durum) if is_ == "durum" else self.o.yanit.deger


@dataclass
class _Satir:
    """Uçbirimde bekleyen satır. `kesin`: son Enter'dan beri yalnız sona eklendi; değilse imlecin yeri bilinmez."""
    yazi: str = ""
    kesin: bool = True
    istem: bool = False  # yazı kabuk satırında başladı


def _metin(x: Any) -> bool:
    return isinstance(x, str) and len(x) <= 20000 and not any(0xD800 <= ord(c) < 0xE000 for c in x)


def _kimlik(x: Any) -> bool:
    return _metin(x) and 0 < len(x) <= 400


def _mant(x: Any) -> bool:
    return type(x) is bool


def _tam(x: Any) -> bool:
    return type(x) is int and abs(x) < 1 << 31


def _sayi(x: Any) -> bool:
    return type(x) in (int, float) and abs(x) < 1e6


def yasak_listesi(dosya: Path | str | None) -> Callable[[str], str]:
    """Kullanıcının yasakları: satır başına bir söz ya da ad. Dosya verildiyse ve okunamıyorsa hiçbir iş geçmez."""
    if dosya is None:
        return lambda _m: ""
    try:
        l = [sade(x) for x in Path(dosya).read_text(encoding="utf-8").splitlines() if x.strip() and not x.lstrip().startswith("#")]
    except (OSError, UnicodeDecodeError) as e:
        n = f"yasak listesi okunamadı ({type(e).__name__}); hiçbir iş yapılmaz"
        return lambda _m: n
    return lambda m: next((f"kullanıcının yasak listesinde: “{y}”" for y in l if y and tam_gecer(y, sade(m))), "")


def saat() -> float:
    return time.clock_gettime(time.CLOCK_BOOTTIME)  # bilgisayar uyurken de ilerler


@dataclass
class _Ad:
    """Dolphin'de açık ad kutusu. Kutu ağaçta görünmez, odak satırda sanılır; bu yüzden içindeki ad yalnız yazılanlardan bilinir."""
    w: str
    ad: str = ""                              # açıldığından beri yazılan; ctrl+a onu silmez, yalnız sonraki yazı ya da silme yerine geçer
    sira: tuple[str, str, str] | None = None  # açıldığı satır
    kesin: bool = True                        # imleç yazılanın sonunda
    hepsi: bool = False                       # ctrl+a'dan sonra: içi bütünüyle seçili; sonraki yazı ya da silme `ad`ın yerine geçer
    bitti: bool = False                       # araya tık girdi: kutu kapanmış olabilir
    belki: bool = False                       # kutu habersiz açılmış olabilir (seçili satıra bir tık daha, okunamayan menü); içine hiçbir şey yazılmadı
    temiz: bool = False                       # kutuda yalnız `ad` var: ilk harften önce içinin tümü Muhafız'ca seçildi. Bunun olmadığı kutuya yazılmaz; F2'nin taze kutu açtığı varsayılmaz
    asil: str = ""                            # ögenin eski adı
    tam: bool = False                         # motor ctrl+a bastı: yazdığı uzantısıyla birlikte tam addır


class Muhafiz:
    TAZE = .15    # bundan eski okumayla karar verilmez; motor okuyup hemen istediği için çoğu iş ek okuma gerektirmez
    IHLAL = 30    # bu kadar biçimsiz ya da görevsiz istekten sonra hat kapanır
    RET = 300     # bir görevde bu kadar reddedilen işten sonra da kapanır
    PARCA = 240   # uzun yazı bu boyda bölünür; arada "dur" dinlenir
    ADIM = 24     # hedef alan belliyse bu boyda; arada klavye odağının hâlâ o alanda olduğuna bakılır
    OKUMA = {"durum": {}, "bekle": {"surum": _tam, "ms": _tam}, "oku": {"pid": _tam, "menu": _mant}, "metin": {"b": _kimlik, "p": _kimlik}, "tek": {"b": _kimlik, "p": _kimlik}, "program": {"ad": _kimlik, "ayar": _mant}}
    ISLEM = {"bas": {"b": _kimlik, "p": _kimlik, "kez": _tam, "sag": _mant, "menu": _mant}, "doldur": {"b": _kimlik, "p": _kimlik, "metin": _metin}, "yaz": {"metin": _metin}, "tus": {"tus": lambda x: isinstance(x, list) and 0 < len(x) <= 5 and all(_metin(t) and len(t) <= 20 for t in x)},
             "teker": {"dy": _sayi}, "one_al": {"id": _kimlik}, "baslat": {"kimlik": _kimlik, "klasor": _metin}, "resim": {}}
    SECMELI = {"kez", "sag", "menu", "ayar", "klasor"}

    def __init__(self, cekirdek: Any, onay: Callable[[str], Any], defter: Defter, prog: Any = None, yasakli: Callable[[str], str] | None = None, kip: str = "oneri", hakem: Hakem | Callable[[str, float], str] | None = None) -> None:
        if kip not in ("oneri", "tam"):
            raise ValueError(f"geçersiz kip: {kip!r} (oneri ya da tam olmalı)")
        self._kip = kip
        self.c, self.onay, self.defter, self.kapi, self.prog = cekirdek, onay, defter, Kapi(yasakli, kip=kip), prog or Programlar()
        self.hakem = hakem if isinstance(hakem, Hakem) else Hakem(hakem)
        self.canli: Callable[[], None] = lambda: None  # her işten önce: ev sahibi durdurduysa ya da koptuysa Red yükseltir
        self.istek: str | None = None  # açık görev; yoksa iş yapılmaz
        self.durdu = False
        self._yarim, self._basis = "", 0  # işin bir bölümü gitti, gerisi gitmedi; bu işte gönderilen basış
        self.sayac = 0                 # yapılan iş sayısı: eski okumalar düşsün
        self.okuma: dict[bool, _Okuma] = {}
        self.uc: dict[str, _Satir] = {}
        self.pano = False              # panoyu bu görev doldurdu
        self.menude = False            # son tuş açık bir menüye gidiyor
        self.adlandir: _Ad | None = None
        self.adresler: set[tuple[str, str]] = set()    # dosya pencerelerinin klasör adresi kutuları
        self.son_satir: tuple[str, str] | None = None  # son tıklanan dosya satırı: pencere, ad
        self.secim_yapti: set[tuple[str, str]] = set() # bu görevde Yaver'in tıklayarak seçtiği dosya satırları: (pencere_id, ad)
        self.secim_tusla: set[str] = set()             # bu görevde Yaver'in klavyeyle seçim değiştirdiği dosya penceresi kimlikleri
        self.yazilan_pencere: set[str] = set()         # bu görevde Yaver'in yazı yazdığı belge/uygulama pencere kimlikleri
        self.son_basis, self.son_tik = 0.0, ("", (0.0, 0.0), 0.0)  # pencere, nokta, an
        self.bekleyen: dict[tuple[str, str], dict[str, Any]] = {}  # alana yazılıp ekranda henüz doğrulanmayan
        self.supheli: list[tuple[str, str]] = []
        self.gezildi: dict[str, tuple[float, str, tuple[str, str] | None]] = {}  # kutu penceresi: ok tuşuyla ya da satıra tıklayarak alanı değiştirmiş olabilecek son iş, tıklanan ad, satırın yazılamayan açılır listesi
        self.yenilenen: set[str] = set()  # yazılırken alanı değişen kaydetme pencereleri
        self.tumu: tuple[str, str] | None = None  # içi ctrl+a ile bütünüyle seçilen alan
        self.adres_secili = ""         # tarayıcı penceresi: bir önceki iş ctrl+l idi, adresin tamamı seçili
        self.ust = ""                  # hedefle aynı noktada duran başka bir öge
        self.ret = 0
        self.ihlal = 0
        self.sayi = {"izin": 0, "onayli": 0, "red": 0, "hata": 0}
        self.son_resim = ""
        self._karar, self._ne, self._biter, self._okunan_w = "", {}, 0.0, ""
        self._simdi: tuple[str, dict[str, Any]] = ("", {})  # şu anki iş ve değerleri: onay penceresinde anlatılır
        self._cevre: Ortam | None = None
        self._yetki_son: tuple[Callable[[bool], tuple[Karar, tuple[Any, ...], Any]], Karar, tuple[Any, ...], bool] | None = None
        self._onaylanan_hedefler: set[tuple[str, str]] = set()  # tam kipinde: aynı görevde aynı (tur, hedef) ikinci kez sorulmaz

    @property
    def kip(self) -> str:
        """Çalışma kipi yalnız Muhafız kurulurken komut satırından gelir; motor/model değiştiremez."""
        return self._kip

    # --- görev ---
    def gorev(self, istek: str | None) -> None:
        """Yalnız ev sahibi (kullanıcı arayüzü) çağırır; motorun yolu yoktur."""
        self.istek, self.durdu, self.uc, self.okuma, self.pano, self._okunan_w, self.son_resim, self.ret, self.tumu = istek, False, {}, {}, False, "", "", 0, None  # bekleyen yazı, ad kutusu ve gezinti görevle birlikte bitmez: ekranda hâlâ duruyor olabilir
        self.secim_yapti, self.secim_tusla = set(), set()
        self.yazilan_pencere = set()
        self._onaylanan_hedefler = set()
        self.hakem.gorev()
        self.defter.yaz("görev açıldı" if istek is not None else "görev kapandı", kip=self._kip, **({"istek": ozet(istek)} if istek is not None else {}))

    def durdur(self) -> None:
        self.durdu = True
        self.defter.yaz("kullanıcı durdurdu")

    def acik(self) -> None:
        if self.istek is None:
            self._ihlal()
            raise Red("yasak", "açık görev yok")
        if self.durdu:
            raise Red("durduruldu", "kullanıcı durdurdu")

    def _ihlal(self) -> None:
        self.ihlal += 1
        if self.ihlal > self.IHLAL:
            raise Kopar(f"{self.ihlal} geçersiz istek")

    # --- tek giriş ---
    def sor(self, is_: str, **a: Any) -> Any:
        r = self.isle(is_, a)
        return r.deger if isinstance(r, Ham) else r

    def isle(self, is_: str, a: dict[str, Any]) -> Any:
        if is_ in self.OKUMA:
            self.acik()
            self._bicim(self.OKUMA[is_], is_, a)
            return getattr(self, "o_" + is_)(**a)
        t, self._karar, self._ne, self._biter, self._simdi, self._cevre, self._yetki_son = time.monotonic(), "", {}, 0.0, (is_, a), None, None
        iz = {"is": str(is_)[:40], **self._iz(a)}
        self.ust, self.supheli, self._yarim, self._basis = "", [], "", 0
        if is_ != "yaz":
            self.adres_secili = ""
        a_once = (self.adlandir, self.adlandir.bitti) if self.adlandir else None
        if is_ not in ("yaz", "tus", "resim") and self.adlandir:  # tık, kaydırma ya da başka pencere ad kutusunu kapatmış olabilir de olmayabilir de
            self.adlandir.bitti = True
        try:
            if is_ not in self.ISLEM:
                self._ihlal()
                raise Red("yasak", f"tanınmayan işlem: {str(is_)[:40]}")
            self._bicim(self.ISLEM[is_], is_, a)
            self.acik()
            self._yaz("istek", **iz)  # önce kayıt, sonra iş
            r = getattr(self, "i_" + is_)(**a)
        except Bozuk as e:
            if self._yarim:
                try:
                    self.defter.yaz("yarım", **iz, **self._ne, **self._say(), neden_tur="kopuk", neden=self._yarimla(str(e))[:300])
                except (OSError, ValueError):
                    pass
            raise
        except Red as e:
            if a_once and e.tur in ("yasak", "yol", "reddedildi") and not self._yarim:  # iş hiç yapılmadı
                a_once[0].bitti = a_once[1]
            self.sayi["red"] += 1
            if self._yarim:
                e = Red(e.tur, self._yarimla(e.neden))
            self._yaz("yarım" if self._yarim else "red", **iz, **self._ne, **self._say(), neden_tur=e.tur, neden=e.neden[:300])
            self.ret += 1
            if self.ret > self.RET:
                raise Kopar(f"bir görevde {self.ret} reddedilen iş") from None
            raise e from None
        except Hata as e:
            self.sayi["hata"] += 1
            if self._yarim:
                e = Hata(self._yarimla(str(e)))
            self._yaz("yarım" if self._yarim else "yapılamadı", **iz, **self._ne, **self._say(), neden=str(e)[:300])
            self.defter.hata(str(is_), e)
            raise e from None
        except Exception as e:  # beklenmeyen her şey: iş yapılmadı sayılır, ayrıntısı hata günlüğünde
            self.sayi["hata"] += 1
            self.defter.hata(str(is_), e)
            self._yaz("yarım" if self._yarim else "yapılamadı", **iz, **self._ne, **self._say(), neden=f"{type(e).__name__}")
            raise Red("yasak", self._yarimla(f"Muhafız işi değerlendiremedi ({type(e).__name__})")) from None
        finally:
            self.sayac += 1
            self._biter = 0.0
        try:
            self._yaz("yapıldı", **iz, **self._ne, **self._say(), karar=self._karar, ms=round(1000 * (time.monotonic() - t)))
        except Red:
            raise Red("kayitsiz", "iş yapıldı ama günlüğe yazılamadı; görev durduruldu") from None
        return r

    def _yarimla(self, neden: str) -> str:
        return f"yarım: {self._yarim} ({neden})" if self._yarim else neden

    def _say(self) -> dict[str, int]:
        """Günlüğe: çekirdeğin gönderdiğini bildirdiği fare basışı sayısı (`kez` yalnız istenendir)."""
        return {"basis": self._basis} if self._basis else {}

    def _bicim(self, sema: dict[str, Callable[[Any], bool]], is_: str, a: dict[str, Any]) -> None:
        neden = ""
        if fazla := set(a) - set(sema):
            neden = f"tanınmayan değer {sorted(str(x)[:20] for x in fazla)[:3]}"
        for k, uy in sema.items():
            if k not in a:
                neden = neden or ("" if k in self.SECMELI else f"{k} eksik")
            elif not uy(a[k]):
                neden = neden or f"{k} geçersiz"
        if neden:
            self._ihlal()
            raise Red("yasak", f"{is_}: {neden}")

    @staticmethod
    def _iz(a: dict[str, Any]) -> dict[str, Any]:
        """Yazılan harf de metindir: tek harflik tuşlar günlüğe girmez."""
        r = {k: ozet(v) if k == "metin" and isinstance(v, str) else (v if isinstance(v, (int, float, bool)) else str(v)[:120]) for k, v in list(a.items())[:8] if k != "tus"}
        if isinstance(t := a.get("tus"), list):
            r["tus"] = "+".join("harf" if len(t) == 1 and len(str(x)) == 1 else str(x)[:20] for x in t[:5])
        return r

    def _yaz(self, tur: str, **k: Any) -> None:
        try:
            self.defter.yaz(tur, **k)
        except (OSError, ValueError) as e:
            self.durdu = True
            raise Red("yasak", f"işlem günlüğü yazılamıyor, iş yapılmaz ({type(e).__name__})") from None

    def _yap(self, is_: str, **a: Any) -> Any:
        """Masaüstünü değiştiren her çağrı buradan geçer: kullanıcı o arada durdurduysa, arayüz koptuysa ya da onayın süresi dolduysa çekirdeğe hiç gitmez."""
        self.canli()
        self.acik()
        if self._biter and saat() > self._biter:
            raise Red("zaman", "onayın süresi iş başlamadan doldu")
        return self.c.sor(is_, **a)

    # --- okuma (ekranı değiştirmez) ---
    def _durum(self, is_: str = "durum", **a: Any) -> dict[str, Any]:
        d = dict(self.c.sor(is_, **a))
        ek = getattr(self.prog, "tarayici", ())
        d["liste"] = [{**p, "tarayici": True} if sade(p["sinif"]) in ek else p for p in d.get("liste") or []]
        return d

    def _sekmeli(self) -> bool:
        return bool(re.search(r"\b(sekme|tab)", sade(self.istek or "")))

    def _sansur(self, d: dict[str, Any]) -> dict[str, Any]:
        """Motora: arkadaki tarayıcıların, parola pencerelerinin ve yasak listesindeki pencerelerin başlığı gitmez."""
        d["liste"] = [{**p, "baslik": ""} if gizli(p) or self.kapi.pencere(p) or (tarayici(p) and p["id"] != d.get("on")) else p for p in d["liste"]]
        return d

    def o_durum(self) -> Any:
        return self._sansur(self._durum())

    def o_bekle(self, surum: int, ms: int) -> Any:
        return self._sansur(self._durum("bekle", surum=surum, ms=max(0, min(ms, 2000))))

    def _on(self, d: dict[str, Any]) -> dict[str, Any] | None:
        return next((p for p in d["liste"] if p["id"] == d.get("on")), None)

    def _izinli(self, d: dict[str, Any], w: dict[str, Any]) -> None:
        if any(gizli(p) for p in d["liste"] if p["pid"] == w["pid"]):
            raise Red("yasak", "parola ve yetki pencereleri okunmaz, dokunulmaz")
        if k := self.kapi.pencere(w):
            raise Red("yol" if k.yol else "yasak", k.yasak)

    def o_oku(self, pid: int, menu: bool = False) -> Ham:
        d = self._durum()
        on = self._on(d)
        if on is None or on["pid"] != pid:
            raise Hata("değişti: yalnız öndeki program okunur")
        self._izinli(d, on)
        r = self._oku_ham(pid, menu)
        self.okuma[menu] = _Okuma(d, r, time.monotonic(), self.sayac)
        if on["id"] != self._okunan_w:
            self._okunan_w = on["id"]
            self._yaz("okundu", pencere=on["sinif"][:60])
        if tarayici(on) and not self._sekmeli():  # arkadaki sekmelerin adı motora da gitmez
            x = r.deger
            return Ham(deger={**x, "l": [[*q[:4], "(arka sekme)", *q[5:8], None, "", *q[10:]] if self._arka_sekme(q[2], q[3], q[10]) else q for q in x["l"]]})
        return r

    @staticmethod
    def _arka_sekme(rol: int, durum: int, web: bool) -> bool:
        return rol == 37 and not web and not durum & SECILI

    def _oku_ham(self, pid: int, menu: bool) -> Ham:
        ham = getattr(self.c, "ham", None)
        return Ham(ham("oku", pid=pid, menu=menu)) if ham else Ham(deger=self.c.sor("oku", pid=pid, menu=menu))

    def _okunan(self, b: str, p: str) -> list[Any] | None:
        """Motor yalnız ekranda gördüğü, şu anda da parola olmayan ögeyi sorabilir."""
        o = next((o for menu in (False, True) if (e := self.okuma.get(menu)) for o in self._cizilmis(e, menu).hepsi if (o.b, o.p) == (b, p)), None)
        if o is None or not o.onde:
            raise Hata("değişti: öge son okunan ekranda yok")
        d = self.c.sor("tek", b=b, p=p)
        if o.rol == 40 or (d and d[0][2] == 40):
            raise Red("yasak", "parola alanı okunmaz")
        if tarayici(o.pencere) and not self._sekmeli() and self._arka_sekme(o.rol, o.durum, o.web):
            raise Hata("arkadaki sekme okunmaz")
        return d

    def o_metin(self, b: str, p: str) -> Any:
        return self.c.sor("metin", b=b, p=p) if self._okunan(b, p) else None

    def o_tek(self, b: str, p: str) -> Any:
        return self._okunan(b, p)

    def o_program(self, ad: str, ayar: bool = False) -> Any:
        pr = self.prog.bul(ad, ayar=ayar)
        return [pr[0], self.prog.sinif.get(pr[0], "")] if pr else None

    # --- karar ---
    @staticmethod
    def _cizilmis(o: _Okuma, menu: bool) -> Ekran:
        if o.ekran is None:
            o.ekran = Goz(_Hazir(o)).bak(menu)
        return o.ekran

    def ekran(self, menu: bool = False, taze: bool = False) -> Ekran:
        o = self.okuma.get(menu)
        if taze or o is None or o.sayac != self.sayac or time.monotonic() - o.an > self.TAZE:
            self._sakin()
            for _ in range(2):  # ağaç okunurken değiştiyse bir kez daha; yine eksikse kurallar bunu bilir (tam=False)
                d = self._durum()
                on = self._on(d)
                if on is None:
                    raise Hata("önde pencere yok")
                self._izinli(d, on)
                o = self.okuma[menu] = _Okuma(d, self._oku_ham(on["pid"], menu), time.monotonic(), self.sayac)
                if o.yanit.deger["tam"]:
                    break
        else:
            self._izinli(o.durum, self._on(o.durum) or {})
        return self._cizilmis(o, menu)

    def _oge(self, b: str, p: str, menu: bool, taze: bool) -> tuple[Ekran, Oge]:
        for t in ((True,) if taze else (False, True)):
            e = self.ekran(menu, t)
            if (o := next((o for o in e.hepsi if (o.b, o.p) == (b, p)), None)) and o.onde:
                if menu and not self._menude(e, o):
                    raise Red("yasak", "menü yolundan yalnız menü ögesine basılır")
                return e, o
        raise Hata("değişti: öge artık ekranda yok ya da arkadaki bir pencerede")

    @staticmethod
    def _menude(e: Ekran, o: Oge) -> bool:
        i = o.ust
        while i >= 0:
            if e.hepsi[i].rol in (33, 34, 41):
                return o.rol in (8, 33, 35, 43, 45, 129)
            i = e.hepsi[i].ust
        return False

    @staticmethod
    def _listede(e: Ekran, o: Oge) -> bool:
        """Açılmış bir açılır listenin satırı mı (Qt bu satırları ana pencerenin ağacında, listenin altında gösterir)."""
        i = o.ust if o.rol in SATIR and not o.web and not o.pencere.get("acilan") else -1
        while i >= 0:
            if e.hepsi[i].rol == 11:
                return True
            i = e.hepsi[i].ust
        return False

    @staticmethod
    def _ortulu(e: Ekran, o: Oge) -> str:
        """Farenin gideceği noktada duran başka bir basılır öge: pencere içi çekmece, satırın üstündeki düğme. Tık ona gidebilir."""
        x, y, i, ata = o.kutu[0] + o.kutu[2] / 2, o.kutu[1] + o.kutu[3] / 2, o.ust, set()
        while i >= 0:
            ata.add(i)
            i = e.hepsi[i].ust
        for i, q in enumerate(e.hepsi):
            k = q.kutu
            if q is o or i in ata or not (q.rol in (*DUGME, 11, 37, 40, 51) or q.alan) or not q.var(GORUNUR) or q.pencere.get("id") != o.pencere["id"] or not (k[0] <= x < k[0] + k[2] and k[1] <= y < k[1] + k[3]):
                continue
            if o.rol in (11, 37) and q.ust >= 0 and e.hepsi[q.ust] is o and q.rol != 88:  # açılır listenin kendi alanı ve oku
                continue
            return q.adi or "adsız öge"
        return ""

    @staticmethod
    def _olgu(w: dict[str, Any], r: Ortam) -> tuple[Any, ...]:
        """Kararın dayandığı ve kullanıcıya gösterilen her şey."""
        return (w["id"], w["sinif"], w["baslik"], r.ana, r.secili_sayi, r.secili_yazi, r.kutu, tuple(r.alanlar), tuple(r.okunmaz), tuple(r.secili), tuple(r.dugmeler), r.yazilar, tuple(r.degerler), tuple(r.adlar))

    def _yetki(self, hazirla: Callable[[bool], tuple[Karar, tuple[Any, ...], Any]]) -> tuple[Any, bool]:
        """hazirla(taze) -> (karar, kararın dayandığı olgular, işe gerekenler). Sorulduysa ekran yeniden okunur; olgular aynı değilse evet geçmez."""
        if self.supheli:
            if self._kip == "tam":
                raise Hata("yazılan metin alanda beklendiği gibi görünmüyor; alanı yeniden okuyup doldur() ile baştan yaz")
            asil = hazirla

            def hazirla(taze: bool) -> tuple[Karar, tuple[Any, ...], Any]:
                k, olgu, ne = asil(taze)
                return (k if k.yasak else Karar(sor=k.sor or "Yazılan metin alanda beklendiği gibi görünmüyor; bu işle onaylanacak", ek=AYRAC.join(x for x in (self._icerik(), k.ek) if x))), olgu, ne
        k, olgu, ne = hazirla(False)
        if k.yasak:
            raise Red("yol" if k.yol else "yasak", k.yasak)
        if self._kip == "tam" and k.hakem:
            eylem = k.hakem if k.hakem in ("bas", "Enter", "kısayol") else ("Enter" if self._simdi[0] == "yaz" else "kısayol" if self._simdi[0] == "tus" else "bas")
            l = ne if isinstance(ne, tuple) else (ne,)
            o = next((x for x in l if isinstance(x, Oge)), None)
            w = next((x for x in l if isinstance(x, dict)), None) or (o.pencere if o else {})
            r = self._cevre
            oge_ad = o.adi if o else ""
            oge_tur = TUR.get(o.rol, "") if o else ""
            pencere = str(w.get("baslik", "")) if w else ""
            kutu = r.kutu[:300] if r and r.kutuda else ""
            sonuc = self.hakem.degerlendir(self.istek or "", eylem, oge_ad, oge_tur, pencere, kutu)
            self._yaz("hakem", eylem=eylem, oge=oge_ad[:80], pencere=pencere[:80], sonuc=sonuc)
            if sonuc not in ("ISTENDI", "ARA_ADIM"):
                raise Red("yol", f"niyet hakemi: {ISTENMEDI}")
            if not k.sor:
                self.sayi["izin"] += 1
                self._karar = "hakem_izin"
                self._yetki_son = (hazirla, k, olgu, False)
                return ne, False
        if not k.sor:
            self.sayi["izin"] += 1
            self._karar = "tam_izin" if self._kip == "tam" else "kural"
            self._yetki_son = (hazirla, k, olgu, False)
            return ne, False
        if self._kip == "tam" and k.tur and k.hedef and (k.tur, sade(k.hedef)) in self._onaylanan_hedefler:
            self.sayi["izin"] += 1
            self._karar = "tam_tekrar"
            self._yaz("tam_tekrar", kritik_tur=k.tur, kritik_hedef=k.hedef[:120], soru=k.sor[:300])
            self._yetki_son = (hazirla, k, olgu, False)
            return ne, False
        k, olgu, ne = hazirla(True)  # soru, sorulduğu andaki ekranı anlatsın
        if k.yasak or not k.sor:
            raise Hata("değişti: karar verilirken ekran değişti, yapılmadı")
        alan = self._anlat(ne)
        r = self._cevre
        alan["risk"] = risk([alan["is"], k.sor, *([r.kutu, *(a for a, d in r.degerler if d == "işaretli")] if r and r.kutuda else ())])
        soru = soru_yap(k.sor, k.ek, alan)
        self._yaz("soruldu", soru=k.sor[:300], **({"kritik_tur": k.tur, "kritik_hedef": k.hedef[:120]} if k.tur else {}))
        t, sure = saat(), getattr(self.onay, "sure", 120.0)
        try:
            evet = self.onay(soru)
        except (Red, Bozuk):
            raise
        except Exception as e:
            self.defter.hata("onay", e)
            raise Red("reddedildi", f"onay alınamadı ({type(e).__name__}): {k.sor}") from None
        if evet is not True:  # None, 1, "evet", {"izin": true} onay değildir
            raise Red("reddedildi", k.sor)
        self._biter = t + sure + 1
        if saat() > self._biter:  # bilgisayar uyudu ya da süreç durduruldu
            raise Red("zaman", f"onay süresi geçti: {k.sor}")
        self.acik()
        self._yaz("onaylandı", soru=k.sor[:300])
        k2, olgu2, ne = hazirla(True)
        if k2 != k or olgu2 != olgu:
            raise Red("reddedildi", f"soru sorulurken ekran değişti, onay geçersiz: {k.sor}")
        if self._kip == "tam" and k2.tur and k2.hedef:
            self._onaylanan_hedefler.add((k2.tur, sade(k2.hedef)))
        self.sayi["onayli"] += 1
        self._karar = "onay"
        self._yetki_son = (hazirla, k2, olgu2, True)
        return ne, True

    # --- soruda gösterilen: ne yapılacak, hangi programda, hangi dosyada ---
    def _anlat(self, ne: Any) -> dict[str, Any]:
        """Hepsi Muhafız'ın kendi bildiğinden: iş kapalı listeden, program süreç numarasından. Ekrandan alınan adlar tırnak içinde ve temizlenmiş gösterilir."""
        is_, a = self._simdi
        l = ne if isinstance(ne, tuple) else (ne,)
        o = next((x for x in l if isinstance(x, Oge)), None)
        w = next((x for x in l if isinstance(x, dict)), None) or (o.pencere if o else {})
        uc = is_ in ("yaz", "tus") and any(x is True for x in l)
        ad = f"“{kes(o.adi, 300)}”" if o and o.adi else "adı okunamıyor"
        tur = {7: "işaret kutusu", 130: "işaret kutusu", 44: "seçenek", 43: "düğme", 62: "düğme", 129: "düğme", 88: "bağlantı", 37: "sekme", 8: "menü ögesi", 35: "menü ögesi", 45: "menü ögesi", 13: "simge", 26: "simge", 32: "satır", 91: "satır", 56: "hücre", 11: "açılır liste", 61: "yazı alanı", 79: "yazı alanı"}.get(o.rol, "öge") if o else ""
        enter = " Ardından Enter'a basılacak." if str(a.get("metin", "")).endswith("\n") else ""
        metin = kes(str(a.get("metin", "")).rstrip("\n"), 3000)
        if is_ == "bas":
            is_yazi = f"Şu {tur} {'sağ tıklanacak' if a.get('sag') else 'çift tıklanacak' if a.get('kez') == 2 else 'seçilecek'}: {ad}" if o and (a.get("sag") or a.get("kez") == 2 or o.rol in SATIR) else f"Şu {tur} kullanılacak: {ad}" if o and o.rol not in (43, 62, 129) else f"Şu düğmeye basılacak: {ad}"
        elif is_ == "doldur":
            is_yazi = f"{ad} alanına yazılacak: “{metin}”"
        elif is_ == "yaz":
            is_yazi = ("Uçbirimde komut çalıştırılacak" if enter else "Uçbirime yazılacak") if uc else f"Klavyeyle yazılacak: “{metin}”.{enter}" if metin else "Enter tuşuna basılacak"
        elif is_ == "tus":
            t = "+".join(kes(str(x), 20) for x in a.get("tus", []))
            is_yazi = f"Klavyede {t} tuşuna basılacak" + (" — açık menüde o an işaretli olan, adı okunamayan öge çalışır" if self.menude and not (o and o.pencere.get("acilan")) else f" (odaktaki öge: {ad})" if o else "")
        elif is_ == "baslat":
            is_yazi = f"Program açılacak: “{kes(self._ne.get('oge', ''), 300)}”"
        elif is_ == "resim":
            is_yazi = "Pencerenin görüntüsü yapay zekâ modeline gönderilecek"
        else:
            is_yazi = ""  # anlatılamayan iş: pencerede Evet açılmaz
        r: dict[str, Any] = {"is": is_yazi}
        if is_ == "baslat":
            r["uygulama"], r["dosya"] = kes(str(a.get("kimlik", "")), 120), "Çalıştırılacak komut aşağıda"
            return r
        if not w:
            return {**r, "eksik": True}
        try:
            yol = os.readlink(f"/proc/{int(w['pid'])}/exe")
        except (OSError, ValueError, KeyError, TypeError):
            yol = "program dosyası okunamadı"
        s = str(w.get("sinif", ""))
        g = next((max(v, key=len) for k, v in getattr(self.prog, "gorunen", {}).items() if v and sade(k.rstrip("\0")) == sade(s)), "")
        return {**r, "uygulama": f"{kes(g.title() if g.islower() else g, 60)} ({kes(s, 60)}) — {kes(yol, 120)}".strip(), "pencere": f"“{kes(self._cevre.ana, 300)}” (açık menüsü)" if self._cevre and self._cevre.ana else f"“{kes(str(w.get('baslik', '')), 300)}”", "dosya": f"“{kes(o.ad, 300)}” (tıklanan satır)" if o and is_ == "bas" and o.rol in SATIR and not (self._cevre and self._cevre.secili) and any(x in s.casefold() for x in YONETICI) else self._dosya(w, uc)}

    def _dosya(self, w: dict[str, Any], uc: bool) -> str:
        """Bilinen dosya; nereden bilindiği yazılır. Bilinmiyorsa bilinmediği söylenir, tahmin edilmez."""
        if uc:
            return "Komutun içinde yazanlar (aşağıda)"
        l, r, s = [], self._cevre, str(w.get("sinif", "")).casefold()
        if r and (r.kutuda or any(KAYDET.search(sade(x)) for x in (*r.adlar, *r.dugmeler))):
            l += [f"“{kes(m, 300)}” ({kes(a, 300) or 'adsız'} alanında yazılı)" for a, m in dict.fromkeys(r.alanlar) if re.search(r"\b(ad|adı|isim|dosya|name|file\w*|konum|location|yol|path)\b", sade(a))][:3]
        if r and "dolphin" in s and r.secili:
            l.append(f"{secim(r)}: " + ", ".join(f"“{kes(x, 300)}”" for x in r.secili[:5]) + (" ve ötekiler" if max(len(r.secili), r.secili_sayi) > 5 else ""))
        if not l and not tarayici(w) and (m := re.search(r"[^\s/\\—–][^/\\—–]{0,140}\.\w{1,8}(?=\s*(?:[\[(*—–]|$))", str(w.get("baslik", "")))):
            l.append(f"“{kes(m[0], 160)}” (pencere başlığında yazan)")
        return "; ".join(l) or ("Web sayfası; bilgisayardaki dosya bildirilmiyor" if tarayici(w) else "Program etkilenecek dosyayı bildirmiyor")

    # --- işler ---
    def _icerik(self) -> str:
        return AYRAC.join(f"Yazılan metin alanda beklendiği gibi görünmüyor.{AYRAC}Alanda şu an yazan: {kes(self.c.sor('metin', b=a[0], p=a[1]) or '(okunamadı)', 3000)}{AYRAC}Yazılan: {kes(self.bekleyen[a]['parca'], 3000) or '(silme ya da yapıştırma)'}" for a in self.supheli if a in self.bekleyen)

    def _sakin(self, sn: float = .13) -> None:
        if (k := self.son_basis + sn - time.monotonic()) > 0:
            time.sleep(k)

    @staticmethod
    def _bolme(e: Ekran, o: Oge) -> tuple[list[Oge], list[Oge]]:
        """Dolphin'de satırın bulunduğu bölmenin (bölünmüş görünümde ikisinden biri) satırları ve durum yazıları. Yerler paneli ayrıdır."""
        def ata(q: Oge) -> list[int]:
            r, i = [], q.ust
            while i >= 0:
                r.append(i)
                i = e.hepsi[i].ust
            return r
        ayni = [(q, ata(q)) for q in e.hepsi if not q.web and q.pencere.get("id") == o.pencere["id"] and q.rol in (29, *SATIR)]
        yazili = {i for q, a in ayni if q.rol == 29 for i in a}
        b = next((i for i in ata(o) if i in yazili), None)
        ic = [q for q, a in ayni if b in a]
        return [q for q in ic if q.rol != 29], [q for q in ic if q.rol == 29]

    @classmethod
    def _bilgi(cls, e: Ekran, o: Oge) -> str:
        """Dolphin'in o bölmenin durum çubuğunda, imlecin altındaki ya da seçili öge için yazdığı: "ad (tür, boyut)" ya da "ad (tür, … Konumuna Bağlantı)". Adı bu adla başlayan başka bir ögenin yazısı sayılmaz: addan sonra tek bir ayraç olmalı."""
        def tek(y: str) -> bool:
            n = 0
            for i, c in enumerate(y):
                n += (c == "(") - (c == ")")
                if n == 0:
                    return i == len(y) - 1
            return False
        return next((q.ad[len(o.ad):] for q in cls._bolme(e, o)[1] if q.ad.startswith(o.ad + " (") and tek(q.ad[len(o.ad) + 1:])), "")

    def _dolphin(self, o: Oge | None) -> bool:
        return o is not None and not o.web and o.rol in SATIR and not o.pencere.get("acilan") and not o.pencere.get("kipli") and "dolphin" in o.pencere["sinif"].casefold()

    def _tek_secili(self, o: Oge) -> bool:
        """Klavye gerçekten bu satırda ve dosya görünümlerinde seçili tek öge bu mu. Yerler panelinin seçili klasörü sayılmaz; o, dosya bölmelerinden birinde değildir."""
        e = self.ekran(False, True)
        q = next((q for q in e.hepsi if (q.b, q.p) == (o.b, o.p)), None)
        if q is None or q.ad != o.ad or not (q.var(SECILI) and q.var(ODAKTA)) or e.odak() is not q or e.acilan:
            return False
        ayni = self._bolme(e, q)[0]
        return all(x is q or (not any(y is x for y in ayni) and any(y is q for y in self._bolme(e, x)[0])) for x in e.hepsi if x.rol in SATIR and x.var(SECILI) and x.pencere.get("id") == q.pencere["id"])

    @staticmethod
    def _tek_tik() -> bool:
        """KDE "tek tıkla aç" ayarı."""
        ev = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
        for f in (f"{ev}/kdeglobals", f"{ev}/kdedefaults/kdeglobals", "/etc/xdg/kdeglobals"):
            try:
                if m := re.search(r"^\[KDE\]\s*$(?:\n(?!\[).*)*?\n\s*SingleClick(?:\[\$\w+\])?\s*=\s*(\w+)", Path(f).read_text(encoding="utf-8", errors="replace"), re.M):
                    return m[1].casefold() in ("true", "1", "yes", "on")
            except OSError:
                pass
        return False

    def _bagli(self, e: Ekran, o: Oge, k: Karar | None) -> tuple[Ekran, Oge, Karar | None]:
        """Dolphin satırı açılacak: adı masum bir bağ, kimlik dosyasına ya da betiğe gidebilir. Bilgi yoksa imleç satırın üstüne götürülür (basılmaz) ve beklenir."""
        if (k and k.yasak) or not self._dolphin(o):
            return e, o, k
        y = self._bilgi(e, o)
        if not (y and o.var(SECILI)) and o.icinde:  # seçili olmayan satırın yazısı bir önceki klasörden kalmış olabilir
            y = ""
            try:
                self._yap("tikla", **self._hedef(o), kutu=list(o.kutu), ait=o.pencere["id"], kok=list(o.kok), kez=0, dugme="")
            except Hata:
                pass
            son = time.monotonic() + .6
            while not y and time.monotonic() < son:
                time.sleep(.05)
                e = self.ekran(False, True)
                o = next((q for q in e.hepsi if (q.b, q.p, q.rol, q.ad) == (o.b, o.p, o.rol, o.ad)), None) or self._kayip(o)
                y = self._bilgi(e, o)
        if KIMLIK.search(y):
            return e, o, Karar(yasak="bu öge, kimlik bilgisi dosyalarına giden bir bağ")
        if sum(q.ad == o.ad for q in self._bolme(e, o)[0]) > 1:  # açılmış ağaçta aynı adlı iki satır: yazı hangisinin, bilinmez
            y = ""
        if self._kip == "tam":
            if y and CALISTIRILABILIR.search(" ".join(bicimler(y))):
                return e, o, kritik_yabanci_yonerge(o.ad, self.istek or "", bilgi=y, calistir=True)
            if y and re.search(r"bağlantı|\blink\b|->|→", y, re.I):
                if k2 := kritik_sistem_yetki(y):
                    return e, o, k2
            return e, o, k
        if not y or "…" in y or re.search(r"bağlantı|\blink\b|->|→", y, re.I):
            s = "Bu öge bir bağ: açılınca başka yerdeki bir dosya ya da klasör açılır" if y and re.search(r"bağlantı|\blink\b|->|→", y, re.I) else "Bu ögenin başka yere giden bir bağ olup olmadığı okunamadı"
            return e, o, Karar(sor=k.sor if k and k.sor else f"{s}: “{kes(o.ad, 80)}”", ek=AYRAC.join(x for x in (k.ek if k and k.sor else "", f"{s}. Dolphin'in yazdığı: {kes(y.strip(), 600) or '(yok)'}") if x))
        return e, o, k

    @staticmethod
    def _kayip(o: Oge) -> Oge:
        raise Hata(f"değişti: “{o.adi[:60]}” artık ekranda yok")

    def _hedef(self, o: Oge) -> dict[str, Any]:
        """Ögenin penceresi önde olmalı; tek ayrıcalık öndeki programın açılır menüsüdür (KWin onu "etkin pencere" saymaz)."""
        d = self._durum()
        on = self._on(d)
        if on is None or (on["id"] != o.pencere["id"] and not (on["pid"] == o.pencere["pid"] and o.pencere.get("acilan"))):
            raise Hata(f"değişti: “{o.adi[:40]}” ögesinin penceresi önde değil")
        self._izinli(d, on)
        return {"b": o.b, "p": o.p, "ad": o.ad, "rol": o.rol, "pencere": on["id"]}

    def _yeniden(self, o: Oge) -> Oge:
        """Aynı ögenin yeni yeri. Adı ya da türü değiştiyse izin geçmez."""
        q = next((q for q in self.ekran(taze=True).hepsi if (q.b, q.p) == (o.b, o.p)), None)
        if q is None or (q.rol, q.ad, q.ipucu, q.pencere["id"]) != (o.rol, o.ad, o.ipucu, o.pencere["id"]):
            raise Hata("değişti: öge artık aynı değil")
        return q

    def _yeniden_dogrula(self, o: Oge, listede: bool, soruldu: bool) -> Oge:
        """Yalnız 'ögenin yeri değişti' sonrası çalışır: yeni yerde görünürlük, örtülme, öndeki pencere ve izin kararını yeniden denetler."""
        self.canli()
        self.acik()
        if self._yetki_son is not None:
            hazirla, k_ilk, olgu_ilk, onayli = self._yetki_son
            k, olgu, ne = hazirla(True)
            y = ne[0] if isinstance(ne, tuple) else ne
            if (y.rol, y.ad, y.ipucu, y.pencere["id"]) != (o.rol, o.ad, o.ipucu, o.pencere["id"]):
                raise Hata("değişti: öge artık aynı değil")
            if not y.icinde:
                raise Hata(f"“{y.adi}” görünen bölümde değil; önce kaydir()")
            if onayli:
                if k != k_ilk or olgu != olgu_ilk:
                    raise Hata("değişti: onaylanan öge ya da karar değişti, basılmadı")
            elif k.yasak or k.sor:
                raise Hata(f"değişti: öge artık izin ister: {k.yasak or k.sor}")
            listede2 = ne[1] if isinstance(ne, tuple) else listede
            if self.ust and not listede2 and not (soruldu or onayli):
                raise Hata(f"aynı yerde başka bir öge duruyor (“{self.ust[:40]}”), fareyle basılmadı")
            return y
        e = self.ekran(taze=True)
        q = next((q for q in e.hepsi if (q.b, q.p) == (o.b, o.p)), None)
        if q is None or (q.rol, q.ad, q.ipucu, q.pencere["id"]) != (o.rol, o.ad, o.ipucu, o.pencere["id"]):
            raise Hata("değişti: öge artık aynı değil")
        if not q.var(GORUNUR) or not q.icinde:
            raise Hata("değişti: öge artık görünmüyor")
        self.ust = "" if listede else self._ortulu(e, q)
        if self.ust and not listede and not soruldu:
            raise Hata(f"aynı yerde başka bir öge duruyor (“{self.ust[:40]}”), fareyle basılmadı")
        return q

    def _tikla(self, o: Oge, kez: int = 1, dugme: str = "", listede: bool = False, soruldu: bool = False) -> None:
        if self.ust and not listede and not soruldu:
            raise Hata(f"aynı yerde başka bir öge duruyor (“{self.ust[:40]}”), fareyle basılmadı")
        self._sakin()
        for deneme in range(3):
            son = time.monotonic() + .6
            while not (acik := [p for p in self._durum()["liste"] if p["acilan"] and p["pid"] == o.pencere["pid"]]) and listede:
                if time.monotonic() > son:  # liste kapanmış: aynı noktada başka bir şey durur
                    raise Hata("açılır liste açık değil, basılmadı")
                time.sleep(.02)
            ek = {}
            if acik and not o.pencere.get("acilan"):
                if not listede or len(acik) != 1:
                    raise Hata("açık bir menü ya da liste var, tık ona gidebilir; önce tus(\"esc\")")
                ek = {"liste": acik[0]["id"]}  # çekirdek noktanın gerçekten bu listenin üstünde olduğunu denetler
            try:  # yer çekirdekte, pencerenin o anki konumundan hesaplanır; üstünde başka pencere varsa basılmaz
                yanit = self._yap("tikla", **self._hedef(o), kutu=list(o.kutu), ait=o.pencere["id"], kok=list(o.kok), kez=kez, dugme=dugme, **ek)
                self._basis += yanit["basis"] if isinstance(yanit, dict) and type(yanit.get("basis")) is int else kez
                return
            except Hata as h:  # öge aynı, yeri kaydı: hiçbir şeye basılmadı, yeni yeriyle yeniden. İletinin tamamına bakılır: içinde programın kendi adı geçebilir
                giden = getattr(h, "basis", None)
                if type(giden) is not int and (m := re.match(r"^yarım:\s*(\d+)\s*basış gitti", str(h))):
                    giden = int(m[1])
                if type(giden) is int and giden > 0:
                    self._basis += giden
                    if not self._yarim:
                        self._yarim = f"{giden} basış gitti, çift tık tamamlanmadı"
                    raise
                if kez == 2 and not self._yarim and (str(h).startswith("KWin yanıt") or str(h).startswith("Wayland")):
                    self._yarim = "çift tık sırasında bağlantı koptu; kaç basışın gittiği kesin değil"
                    raise
                if str(h) != "ögenin yeri değişti" or deneme == 2:
                    raise
                time.sleep(.05)
                o = self._yeniden_dogrula(o, listede, soruldu)

    def _odakli(self, o: Oge, sure: float = .4) -> bool:
        son = time.monotonic() + sure
        while True:
            d = self.c.sor("tek", b=o.b, p=o.p)
            if d and d[0][3] & ODAKTA and d[0][2] == o.rol:
                return True
            if time.monotonic() > son:
                return False
            time.sleep(.015)

    def _odakla(self, o: Oge) -> None:
        """Erişilebilirlik odağı (kaydırma dışındaki web alanını da getirir); tutmazsa fare. Sayfada fare kullanılmaz: alanın üstünü örten başka bir öge olabilir."""
        self._sakin()
        self._yap("odakla", **self._hedef(o))
        if self._odakli(o, .9 if o.web else .4):
            return
        if o.icinde and not o.web:
            self._tikla(o)
            if self._odakli(o):
                return
        raise Hata(f"“{o.adi[:60]}” alanına geçilemedi, hiçbir şey yazılmadı")

    def i_bas(self, b: str, p: str, kez: int = 1, sag: bool = False, menu: bool = False) -> str:
        kez = 2 if kez == 2 else 1
        self.tumu = None
        if self.bekleyen or self.yenilenen or self.gezildi:
            for y in self.bekleyen.values():
                y["surek"] = False
            e, o = self._oge(b, p, menu, False)
            if not o.alan and sade(o.ad) not in ("iptal", "vazgeç", "cancel"):
                self._yazi_islensin((e.pencere or {}).get("id", ""), o.pencere["id"])

        def hazirla(taze: bool) -> tuple[Karar, tuple[Any, ...], Any]:
            e, o = self._oge(b, p, menu, taze)
            r = self._ortam(e, o)
            if not (menu or o.web or o.var(GORUNUR)):
                raise Hata(f"“{o.adi[:60]}” görünmüyor; önce kaydir() ya da ilgili bölümü aç")
            if x := self._ad_engel(o.pencere):
                return x, (), (o, False)
            alt = o.rol == 33 or (o.rol == 35 and any(q.ust >= 0 and e.hepsi[q.ust] is o and q.rol in ((8, 33, 35, 45) if o.web else (8, 33, 35, 43, 45, 129)) for q in e.hepsi))
            nokta = (o.kutu[0] + o.kutu[2] / 2, o.kutu[1] + o.kutu[3] / 2)
            ardarda = self.son_tik[0] == o.pencere["id"] and time.monotonic() - self.son_tik[2] < .7 and max(abs(nokta[0] - self.son_tik[1][0]), abs(nokta[1] - self.son_tik[1][1])) < 12  # aynı noktaya arka arkaya iki tek tık, çift tıktır
            acar = not sag and (kez > 1 or ardarda or (o.rol in SATIR and not o.web and self._tek_tik()))
            asil_id = (e.pencere or {}).get("id", "") if o.pencere.get("acilan") else o.pencere["id"]
            yaver_secti = asil_id in self.secim_tusla or any((asil_id, x) in self.secim_yapti for x in r.secili)
            bilgi = self._bilgi(e, o) if self._kip == "tam" and self._dolphin(o) else ""
            k = self.kapi.bas(o, r, self.istek or "", 2 if acar else kez, sag, alt, yaver_secti=yaver_secti, bilgi=bilgi)
            if acar:
                e, o, k = self._bagli(e, o, k)
                r = self._ortam(e, o)
            if self._kip != "tam" and o.rol in (8, 35, 45) and "dolphin" in o.pencere["sinif"].casefold() and not (k and (k.yasak or k.sor)) and re.search(r"^(aç|open)\b|(sekmede|pencerede|görünümde|ile|şununla) aç\b|\bopen (in|with)\b|\bhedef|\btarget", sade(o.ad)):  # seçili satırı açar; satır bir bağ olabilir
                k = Karar(sor=f"Seçili öge açılacak; başka yere giden bir bağ olup olmadığı denetlenmedi: “{kes(o.adi, 80)}”")
            self._ne = {"oge": f"{o.rol} {o.ad[:60]}", "pencere": o.pencere["sinif"][:60]}
            self.ust = "" if self._listede(e, o) else self._ortulu(e, o)
            if self.ust and not (k and (k.sor or k.yasak)) and (kez > 1 or sag or (o.rol in (*SATIR, 11) and not o.web)):
                if self._kip == "tam":
                    k = Karar(yasak=f"“{kes(o.adi, 60)}” ile aynı yerde “{kes(self.ust, 60)}” duruyor; yeniden okuyup başka yoldan dene", yol=True)
                else:
                    k = Karar(sor=f"“{kes(o.adi, 60)}” ile aynı yerde “{kes(self.ust, 60)}” duruyor; tık ona gidebilir")
            elif self.ust and k and k.sor:
                k = Karar(k.sor, ek=AYRAC.join(x for x in (f"Aynı yerde “{kes(self.ust, 60)}” duruyor; tık ona gidebilir", k.ek) if x))
            return self._ekle(k or Karar(), o.pencere, r), (self._olgu(o.pencere, r), o.rol, o.ad, o.ipucu, self.ust), (o, self._listede(e, o))

        (o, listede), soruldu = self._yetki(hazirla)
        if soruldu:
            kez = 1  # evet tek basış içindir
        kutusuz, onceki = self.adlandir is None, self.adlandir
        if self.adlandir and self.adlandir.belki and self.adlandir.sira != (o.b, o.p, o.ad) and self._dolphin(o):
            self.adlandir = None  # başka satıra tık, içine bir şey yazılmamış kutuyu adı değiştirmeden kapatır; düğme ve menü ögesi kapatmaz (erişilebilirlik eylemi odağı oynatmaz)
        if o.rol in SATIR:
            if kez == 1 and not sag and kutusuz and self._dolphin(o) and not self._tek_tik() and self._tek_secili(o):
                self.son_satir = (o.pencere["id"], o.ad)
                return "zaten seçili"  # aralıklı ikinci tık seçimi değiştirmez, ad kutusunu açar: gönderilmez
            if any(x in o.pencere["sinif"].casefold() for x in YONETICI):
                if kez == 1 and not sag and self.adlandir is None and (o.var(SECILI) or self.son_satir == (o.pencere["id"], o.ad)):  # seçili satıra aralıklı ikinci tık ad kutusu açar
                    self.adlandir = _Ad(o.pencere["id"], sira=(o.b, o.p, o.ad), belki=True)
                self.son_satir = (o.pencere["id"], o.ad)
            self._gezinti(o, o.ad)
        elif re.match(r"(yeniden adlandır|rename)", sade(o.ad)) and "dolphin" in o.pencere["sinif"].casefold():  # F2'nin menüdeki karşılığı
            self.adlandir = _Ad(self._hedef(o)["pencere"], belki=not kutusuz, asil=self._secili_ad())
        self.son_tik = (o.pencere["id"], (o.kutu[0] + o.kutu[2] / 2, o.kutu[1] + o.kutu[3] / 2), time.monotonic())
        # satırın erişilebilirlik eylemi seçimi değiştirmeyebilir, açılır liste eylemle açılmayabilir: gerçek tık
        if not (kez > 1 or sag or o.alan or (o.rol in (*SATIR, 11) and not o.web)):
            if self._yap("bas", **self._hedef(o)):
                self.son_basis = time.monotonic()
                self.pano |= sade(o.ad) in ("kopyala", "kes", "copy", "cut")
                return "eylem"
            if o.web:  # görünen bölümün dışındaki bağlantı basışı almayabilir: odak onu görünür yere kaydırır, bir kez daha
                self._yap("odakla", **self._hedef(o))
                time.sleep(.15)
                o = self._yeniden(o)
                if self._yap("bas", **self._hedef(o)):
                    self.son_basis = time.monotonic()
                    return "eylem"
            if menu or o.web:
                raise Hata(f"“{o.ad[:60]}” basmayı kabul etmedi")
        if o.alan and kez == 1 and not sag:
            self._odakla(o)
            return "odak"
        if not o.icinde and o.web:  # odak, tarayıcıda ögeyi görünür yere kaydırır
            self._yap("odakla", **self._hedef(o))
            time.sleep(.15)
            o = self._yeniden(o)
        if not o.icinde:
            raise Hata(f"“{o.adi}” görünen bölümde değil; önce kaydir()")
        # Dosya yöneticilerinde çift tık yerine: tek tık -> yalnız o ögenin seçili olduğunu doğrula -> Enter
        if kez == 2 and not sag and o.rol in SATIR and not o.web and not o.pencere.get("kipli") and any(x in o.pencere["sinif"].casefold() for x in YONETICI):
            if not self._tek_secili(o):
                try:
                    self._tikla(o, 1, "", listede, soruldu)
                except (Hata, Red):
                    if onceki is not None and self.adlandir is None and not self._yarim:
                        self.adlandir = onceki
                    raise
                self.secim_yapti.add((o.pencere["id"], o.ad))
                son = time.monotonic() + .4
                while not self._tek_secili(o):
                    if time.monotonic() > son:
                        raise Red("yol", f"“{kes(o.adi, 60)}” tek başına seçili olarak doğrulanamadı; çift tık yerine Enter gönderilmedi")
                    time.sleep(.04)
            self.secim_yapti.add((o.pencere["id"], o.ad))

            def enter_hazirla(taze: bool) -> tuple[Karar, tuple[Any, ...], Any]:
                e2 = self.ekran(False, True)
                o2 = next((q for q in e2.hepsi if (q.b, q.p) == (o.b, o.p)), None)
                if o2 is None or o2.ad != o.ad or not self._tek_secili(o2):
                    raise Red("yol", f"“{kes(o.adi, 60)}” tek başına seçili olarak doğrulanamadı; çift tık yerine Enter gönderilmedi")
                w2 = e2.pencere or o2.pencere
                r2 = self._ortam(e2, o2, klavye=True)
                k2 = self.kapi.tus(w2, ["enter"], o2, r2, self.istek or "", self.pano, yaver_secti=True)
                if self._dolphin(o2):
                    e2, o2, k2 = self._bagli(e2, o2, k2)
                    r2 = self._ortam(e2, o2, klavye=True)
                return self._ekle(k2, w2, r2), (self._olgu(w2, r2), (o2.b, o2.p, o2.rol, o2.ad)), (w2, o2)

            (w2, o2), _ = self._yetki(enter_hazirla)
            self._yap("tus", pencere=w2["id"], tus=["enter"], odakta=[o2.b, o2.p])
            self.son_basis = time.monotonic() - .07
            self.son_satir = None
            if self.adlandir and self.adlandir.belki:
                self.adlandir = None
            return "enter"
        try:
            self._tikla(o, kez, "sag" if sag else "", listede, soruldu)
        except (Hata, Red):
            if onceki is not None and self.adlandir is None and not self._yarim:
                self.adlandir = onceki  # tık gitmedi: kutu hâlâ açık olabilir
            raise
        if o.rol in SATIR and not o.web and any(x in o.pencere["sinif"].casefold() for x in YONETICI):
            self.secim_yapti.add((o.pencere["id"], o.ad))
        return "fare"

    def _ekle(self, k: Karar, w: dict[str, Any], r: Ortam) -> Karar:
        self._cevre = r
        if k.sor:  # sürgünün değeri ağaç okumasında gelmez; yalnız soru sorulacaksa istenir
            for q in r.surgu[:12]:
                v = self.c.sor("deger", b=q.b, p=q.p)
                r.degerler.append((q.adi, f"{v:g}" if isinstance(v, (int, float)) and not isinstance(v, bool) else (q.metin or "")))
        return Karar(sor=k.sor, ek=AYRAC.join(x for x in (k.ek, ayrinti(w, r)) if x), tur=k.tur, hedef=k.hedef, hakem=k.hakem) if k.sor else k

    @staticmethod
    def _duz(metin: str) -> None:
        if any((ord(c) < 32 and c != "\n") or ord(c) == 127 for c in metin):
            raise Red("yol", "yazıda Tab ya da denetim harfi olmaz")

    def _yazdir(self, pencere: str, metin: str, yumusak: bool = False, ayri: bool = False, o: Oge | None = None, once: str | None = None) -> None:
        """`o`: yazının gideceği alan, `once`: içindeki eski metin. Her ADIM harfte ve sonda odağın hâlâ o alanda olduğuna bakılır, Enter'dan hemen önce çekirdek de bakar. Çekirdek her 24 harfte pencereyi denetler; her parçadan önce kullanıcının "dur"u dinlenir."""
        i, paragraf = 0, o is not None and o.rol == 73 and not o.web
        while i < len(metin):
            if o is not None and not self._odakta_kaldi(o):
                if (q := self._surdur(o, paragraf and metin[:i].endswith("\n"))) is None:
                    raise self._odak_kacti(o, metin, i, once, pencere)
                o, once = q, None
            j = min(len(metin), i + (self.ADIM if o is not None else self.PARCA))
            if paragraf and (k := metin.find("\n", i, j)) >= 0:  # Writer'da her satır ayrı bir ögedir: odak satır sonunda sıradakine geçer
                j = k + 1
            while not paragraf and j < len(metin) and metin[j - 1] == "\n":  # parça sonundaki satır sonu gerçek Enter olurdu; o yalnız metnin sonunda
                j += 1
            try:
                self._yap("yaz", pencere=pencere, metin=metin[i:j], yumusak=yumusak, ayri=ayri, **({"odakta": [o.b, o.p]} if o is not None and metin[j - 1] == "\n" else {}))
            except (Hata, Red) as h:
                if o is not None and "klavye odağı" in str(h):  # Enter'dan hemen önce kaçtı: satır sonu dışında hepsi gitti
                    raise self._odak_kacti(o, metin, i + len(metin[i:j].rstrip("\n")), once, pencere) from None
                if i == 0:
                    raise
                n = f"yazı {i} harften sonra yarıda kaldı: {str(h).replace('öndeki pencere', 'pencere')}"
                raise (Hata(n) if isinstance(h, Hata) else Red(h.tur, n)) from None
            i = j
        if o is not None and not metin.endswith("\n") and not self._odakta_kaldi(o) and not self._girdi(o, metin, once) and self._surdur(o, False) is None:  # dolunca kendiliğinden sıradaki alana geçen kutular: metin yerindeyse sorun yok
            raise self._odak_kacti(o, metin, i, once, pencere)

    def _odakta_kaldi(self, o: Oge) -> bool:
        """Odak alanda mı. Kısa süre oynayıp dönen odak sayılmaz; program hiç yanıt vermiyorsa biraz daha beklenir."""
        bas = time.monotonic()
        while True:
            d = self.c.sor("tek", b=o.b, p=o.p)
            if d and d[0][3] & ODAKTA and d[0][2] == o.rol:
                return True
            if time.monotonic() - bas > (.3 if d else 1.5):
                return False
            time.sleep(.02)

    def _surdur(self, o: Oge, satir_sonu: bool) -> Oge | None:
        """Odak yazıyla birlikte olağan biçimde ilerlediyse yeni öge: satır sonundan sonra aynı belgenin sıradaki paragrafı ya da programın yazarken yenilediği aynı alan."""
        try:
            e = self.ekran(False, True)
        except (Hata, Red):
            return None
        q, eski = e.odak(), next((x for x in e.hepsi if (x.b, x.p) == (o.b, o.p)), None)
        if q is None or q.rol != o.rol or q.b != o.b or q.pencere.get("id") != o.pencere["id"]:
            return None
        ayni = satir_sonu and q.ust == eski.ust if eski is not None else (q.ad, q.ipucu, q.kutu[:2]) == (o.ad, o.ipucu, o.kutu[:2])
        return q if ayni else None

    def _girdi(self, o: Oge, metin: str, once: str | None, sure: float = .6) -> bool:
        """Metin alana tam olarak girmiş mi; eskiden orada duran aynı söz sayılmaz."""
        son = time.monotonic() + sure
        while True:
            m = self.c.sor("metin", b=o.b, p=o.p)
            if m is not None and m.count(metin) > (once or "").count(metin):
                return True
            if m is None or time.monotonic() > son:
                return False
            time.sleep(.04)

    def _odak_kacti(self, o: Oge, metin: str, giden: int, once: str | None, pencere: str) -> Hata:
        """Ne kadarının gittiği ve alanda ne kadarının göründüğü; yazının kendisi söylenmez, çünkü ileti günlüğe de girer."""
        ad = f"“{kes(o.adi, 60)}” alanından" if o.adi else "alandan"
        if not giden:
            if self._durum().get("on") != pencere:  # motor yeni pencereyle, izni baştan alarak bir kez daha dener
                return Hata("değişti: öndeki pencere izin verilen pencere değil")
            return Hata(f"değişti: klavye odağı {ad} çıktı, hiçbir şey yazılmadı")
        m = self.c.sor("metin", b=o.b, p=o.p)
        n = None if m is None else bisect.bisect_left(range(1, giden + 1), True, key=lambda k: m.count(metin[:k]) <= (once or "").count(metin[:k]))
        try:
            yeni = self.ekran(False, True).odak()
        except (Hata, Red):
            yeni = None
        nere = f"“{kes(yeni.adi, 60)}” ögesine" if yeni is not None and yeni.adi and (yeni.b, yeni.p) != (o.b, o.p) else "başka bir yere"
        return Hata(f"yazı yarıda kaldı: klavye odağı {ad} {nere} geçti. Gönderilen {giden}/{len(metin)} harf; " + ("alanın içi okunamıyor" if n is None else f"alanda görünen {n}") + f". {'Kalanı yazılmadı; i' if giden < len(metin) else 'İ'}ki yeri de denetle, yanlış yere gireni sil, sonra alanı doldur() ile baştan yaz")

    def i_doldur(self, b: str, p: str, metin: str) -> bool:
        self._duz(metin)

        def hazirla(taze: bool) -> tuple[Karar, tuple[Any, ...], Any]:
            e, o = self._oge(b, p, False, taze)
            r = self._ortam(e, o)
            self._ne = {"oge": f"{o.rol} {o.adi[:60]}", "pencere": o.pencere["sinif"][:60]}
            if x := self._ad_engel(o.pencere) or self._adres_goreli(e, o, metin):
                return x, (), o
            if not o.alan or self.kapi.ucbirim(o.pencere, o):
                return Karar(yasak="doldur() yalnız yazı alanında olur", yol=True), (), o
            self.ust = self._ortulu(e, o)
            k = self.kapi.yaz(o.pencere, metin, o, r, self.istek or "", yerine=True)
            return self._ekle(k, o.pencere, r), (self._olgu(o.pencere, r), o.rol, o.ad, o.ipucu), o

        o, _ = self._yetki(hazirla)
        if not o.var(ODAKTA) or not self._odakli(o, 0):
            self._odakla(o)
        h = self._hedef(o)["pencere"]
        onceden = (o.b, o.p) in self.bekleyen
        self._bosalt(o, h)
        self.yenilenen.discard(o.pencere["id"])
        if (o.metin or "").strip("\ufffc\n") or onceden:
            self._yap("tus", pencere=h, tus=["ctrl", "a"], odakta=[o.b, o.p])
            if not self._odakli(o, 0):
                raise Hata("değişti: odak alandan çıktı, yazılmadı")
        self.tumu = None
        if self._yazilacak(o, metin.strip("\n"), sil=True, bastan=True):
            self._yazdir(h, metin, o.web, o=o, once="")
        elif metin:
            self._yap("tus", pencere=h, tus=["end"], odakta=[o.b, o.p])  # seçim kalkar
        if metin.strip("\n") and not o.pencere.get("kipli"):
            self.yazilan_pencere.add(o.pencere["id"])
        return True

    def _odak(self, taze: bool) -> tuple[Ekran, Oge | None]:
        """Ekran ve klavyenin gideceği öge. Öge biliniyorsa odağın hâlâ onda olduğu çekirdekten sorulur."""
        for t in ((True,) if taze else (False, True)):
            e = self.ekran(False, t)
            o = e.odak()
            if o is None or self._odakli(o, 0):
                return e, o
        raise Hata("değişti: klavye odağı yer değiştiriyor, hiçbir şey yazılmadı")

    # uçbirim: soruda ekranda gerçekten duran satır gösterilir, yasaklar satırın tamamına bakar
    def _satirlar(self, o: Oge | None) -> list[str]:
        return [x for x in ((o.metin if o else None) or "").splitlines() if x.strip()][-5:]

    def _satir(self, o: Oge | None) -> str | None:
        l = self._satirlar(o)
        return l[-1] if l else None

    # Yavaş program: her alan düzenlemesinin sonucu, aynı alandaki bir sonrakinden ve onaylayan her tuş ya da basıştan önce ekranda aranır.
    BASTAN = "alanı doldur() ile baştan yaz. Program yazılanı kendi biçimine çevirdiyse ve ekrandaki değer doğruysa, doldur() ile o değeri aynen yaz"

    def _kayitli(self, o: Oge) -> bool:
        """İleti kutusu ya da kaydetme penceresi: burada yazılan görünmeden hiçbir şey onaylanmaz, sorulmaz da."""
        if o.web:
            return False
        if o.pencere.get("kipli"):
            return True
        k = self.okuma.get(False)  # okuma beklerken atılmış olabilir: o zaman yeniden okunur, "kutu değil" sayılmaz
        return any(q.rol in DUGME and KAYDET.search(sade(q.ad)) and q.pencere.get("id") == o.pencere["id"] for q in (self._cizilmis(k, False) if k else self.ekran(False)).hepsi)

    def _izlenir(self, o: Oge | None) -> bool:
        if o is None or not yazilir(o) or (o.web and (o.metin is None or "\ufffc" in o.metin)):  # zengin metin alanının içi tek alan olarak okunamaz
            return False
        s = o.pencere["sinif"].casefold()
        belge = any(x in s for x in DUZENLEYICI) and not o.pencere.get("kipli") and (o.var(COK_SATIR) or o.kutu[3] > 60)
        return "kcalc" not in s and not belge

    def _bosalt(self, o: Oge, h: str) -> None:
        """doldur()'dan önce: alana daha önce yazılan görünmeden üstüne yazılmaz; görünmüyorsa alan boşaltılır ve boşaldığı görülür. Yoksa eski içerik yeni yazılan sanılabilir."""
        a = (o.b, o.p)
        if (y := self.bekleyen.get(a)) is None:
            return
        for z in self.bekleyen.values():
            z["surek"] = False
        if not o.web and not y["okunmaz"] and not self._bekle(a, time.monotonic() + 1.5):
            if not self.c.sor("metin", b=o.b, p=o.p):  # boş görünüyor: boşaldığı mı, daha yazılmadığı mı bilinemez
                raise Hata("önceki yazılan alanda henüz görünmüyor, program yavaş; biraz bekleyip yeniden dene")
            self._yap("tus", pencere=h, tus=["ctrl", "a"], odakta=[o.b, o.p])
            if not self._odakli(o, 0):
                raise Hata("değişti: odak alandan çıktı, yazılmadı")
            self._yap("tus", pencere=h, tus=["delete"], odakta=[o.b, o.p])
            son = time.monotonic() + 1.5
            while self.c.sor("metin", b=o.b, p=o.p) != "":
                if time.monotonic() > son:
                    raise Hata("alan boşaltılamadı ya da program yavaş; biraz bekleyip yeniden dene")
                time.sleep(.05)
        del self.bekleyen[a]

    def _yazilacak(self, o: Oge | None, metin: str = "", sil: bool = False, bastan: bool = False, kisa: bool = False) -> bool:
        """Alana gitmek üzere olan düzenleme. False: alan bütünüyle seçiliyken yazılacak metin zaten orada, yazılmaz (eski içerik yeni yazılandan ayırt edilemezdi). `sil`: sonucu bilinmeyen tuş (silme, yapıştırma, geri alma). `kisa`: silme, metin kısalmalı. `bastan`: alanın bütünü seçiliyken yazılıyor."""
        if o is None or not self._izlenir(o) or not (metin or sil):
            return True
        a = (o.b, o.p)
        y = self.bekleyen.get(a)
        if y and y["surek"] and metin and not bastan:  # araya başka tuş girmeden süren yazı
            y["parca"] += metin
            return True
        kutu = self._kayitli(o)
        if y and o.web and metin and not bastan and not self._bekle(a, time.monotonic() + .5):
            y["parca"] += metin  # onaylarken hepsi birden sorulur
            return True
        if y and not o.web and not self._bekle(a, time.monotonic() + 1.5):
            raise Hata("önceki yazılan alanda beklendiği gibi görünmüyor; " + self.BASTAN)  # soruda yalnız son parça görünürdü
        m = self.c.sor("metin", b=o.b, p=o.p)
        self.bekleyen.pop(a, None)
        if m is None and not kutu:
            return True
        if bastan and m == metin:
            return bool(o.web)
        self.bekleyen[a] = {"once": m, "parca": metin, "surek": bool(metin), "bastan": bastan, "kisa": sil and not bastan and kisa, "kutu": kutu, "okunmaz": m is None, "w": o.pencere["id"], "adres": self._adres_kutusu(o)}
        return True

    def _adres_kutusu(self, o: Oge | None) -> bool:
        """Dosya yöneticisinin ya da dosya penceresinin adres çubuğu mu."""
        if o is None or o.web:
            return False
        if (o.b, o.p) in self.adresler or ADRES.fullmatch(o.ad):
            return True
        ok = self.okuma.get(False)
        if ok and 0 <= o.ust < len(ok.ekran.hepsi):
            ust = ok.ekran.hepsi[o.ust]
            if ust.rol == 11 and ((ust.b, ust.p) in self.adresler or ADRES.fullmatch(ust.ad) or any(x in o.pencere["sinif"].casefold() for x in YONETICI)):
                return True
        return False

    @staticmethod
    def _islendi(y: dict[str, Any], m: str | None) -> bool:
        if m is None or y["okunmaz"]:
            return False
        if len(m) >= 19000:  # çekirdek uzun metni keser
            return not y["kutu"]
        l, once = y["parca"], y["once"]
        if not l:
            return m != once and not (y["kisa"] and once is not None and len(m) >= len(once))
        if y.get("adres") and l.startswith(("/", "~/")):
            return m.startswith(l)
        rakam = bool(re.fullmatch(r"[\d\s.,:+\-()%₺$€']*\d[\d\s.,:+\-()%₺$€']*", l)) and ".." not in l  # yalnız sayı biçimi; yol parçası sayı değildir

        def n(x: str) -> str:  # programın biçimlemesi: 1000 → 1.000, büyük harf
            return re.sub(r"\D", "", x) if rakam else x.replace("İ", "i").replace("ı", "i").lower()
        if y["bastan"]:
            bosluk = lambda x: re.sub(r"[\s:]", "", n(x))  # AA:BB, IBAN aralıkları
            return m != once and (n(m) == n(l) or bosluk(m) == bosluk(l) or n(m).startswith(n(l)))
        if m == once or n(l) not in n(m):
            return False
        if not y["kutu"] or rakam:
            return n(l) not in n(once) or len(m) == len(once) + len(l)
        a, b, c = n(once), n(m), n(l)  # kutuda: eski metnin bir yerine (ya da seçili bölümüne) tam olarak yazılan girmiş olmalı; sonradan gelen başka bir değişiklik yazılan sayılmaz
        i = b.find(c)
        while 0 <= i <= len(a) and a[:i] == b[:i]:
            son = b[i + len(c):]
            if (len(son) <= len(a) - i and a.endswith(son)) or (i == len(a) and (len(c) > 1 or c.isalnum())):  # ikincisi: programın kendi tamamlaması
                return True
            i = b.find(c, i + 1)
        return False

    def _bekle(self, a: tuple[str, str], son: float) -> bool:
        y = self.bekleyen[a]
        if y["okunmaz"]:
            return False
        while not self._islendi(y, self.c.sor("metin", b=a[0], p=a[1])):
            if time.monotonic() > son:
                return False
            self.okuma.clear()
            time.sleep(.05)
        return True

    def _yazi_islensin(self, *pencere: str) -> None:
        """Onaylayan bir işten önce. Görünmeyen yazı: kutuda iş durur, başka yerde ne yazıldığı gösterilerek sorulur."""
        for g in set(pencere) & set(self.gezildi):
            self._durul(g)
        if self.yenilenen & set(pencere):
            if any(self._izlenir(q) and q.onde for q in self.ekran(False, True).hepsi):
                raise Hata("yazılan alan yenilendi, onaylanmadı; alanı doldur() ile baştan yaz")
            self.yenilenen -= set(pencere)
        if not self.bekleyen:
            return
        son = time.monotonic() + 1.5
        for a, y in list(self.bekleyen.items()):
            if y["w"] not in pencere:
                if not any(p["id"] == y["w"] for p in self._durum()["liste"]):
                    del self.bekleyen[a]
                continue
            if self._bekle(a, son):
                self._karisik(a, y)
                del self.bekleyen[a]
                self.okuma.clear()  # kural, alanın yeni içeriğine baksın
                continue
            if self.c.sor("metin", b=a[0], p=a[1]) is None and not any((q.b, q.p) == a for q in self.ekran(False, True).hepsi):
                del self.bekleyen[a]  # alan artık yok
                if y["kutu"]:
                    self.yenilenen.add(y["w"])
                    raise Hata("yazılan alan yenilendi, onaylanmadı; alanı doldur() ile baştan yaz")
            elif y["kutu"] and not y["okunmaz"]:
                raise Hata("yazılan metin alanda beklendiği gibi görünmüyor, onaylanmadı; " + self.BASTAN)
            else:
                self._karisik(a, y)
                self.supheli.append(a)

    def _karisik(self, a: tuple[str, str], y: dict[str, Any]) -> None:
        """Yazılan, eski içeriğin yerine değil arasına girmişse alanda sonunda ne duracağı ekrandan kesin bilinmez. Olabilecek içeriklerden biri korunan bir yolsa iş durur; evet de istenmez."""
        eski, yeni = y["once"], y["parca"]
        if y["bastan"] or not eski or not yeni or len(eski) > 600 or len(self.c.sor("metin", b=a[0], p=a[1]) or "") >= len(eski) + len(yeni):
            return
        if any((k := self.kapi.yol(eski[:i] + yeni + eski[i:], True)) and k.yasak for i in range(len(eski) + 1)):
            raise Hata("yazılan, alandaki eski içerikle karışmış olabilir, onaylanmadı; " + self.BASTAN)

    def _durul(self, w: str) -> None:
        """Ok tuşu ya da satıra tık, kutudaki alanı birazdan değiştirebilir: beklenen ad görünene ya da 1,5 sn geçene dek onaylanmaz, sonra ekran yeniden okunur."""
        an, ad, liste = self.gezildi.pop(w)
        while time.monotonic() < an + 1.5:
            e = self.ekran(False, True)
            if liste and any((q.b, q.p) == liste and not yazilir(q) and ad in ((q.metin or "").strip("\ufffc\n "), q.ad.strip()) for q in e.hepsi) and not any(q.pencere.get("id") == w and yazilir(q) and (re.search(r"[/\\]|\.\w{1,12}\W*$", (q.metin or "") + " " + (q.ad if q.rol == 11 else "")) or re.fullmatch(r"(dosya |belge |file ?)?(ad|adı|isim|ismi|name)\W*", sade(q.adi))) for q in e.hepsi):
                break  # yazılamayan açılır listenin satırı o listeyi değiştirir; pencerede dosya adı varsa tür seçimi onu da değiştirebilir, tam beklenir
            if ad and any(q.pencere.get("id") == w and yazilir(q) and (q.metin or "").strip("\ufffc\n \"").endswith(ad) for q in e.hepsi):
                break
            time.sleep(.05)
        self.okuma.clear()

    def _gezinti(self, o: Oge | None, ad: str = "") -> None:
        l = self.ekran(False).hepsi
        if o is not None and not o.web and o.rol != 52 and self._kayitli(o) and any(yazilir(q) and q.pencere.get("id") == o.pencere["id"] for q in l):
            u = next((i for i, q in enumerate(l) if (q.b, q.p) == (o.b, o.p)), -1)
            while u >= 0 and l[u].rol != 11:
                u = l[u].ust
            self.gezildi[o.pencere["id"]] = (time.monotonic() + .1, ad, (l[u].b, l[u].p) if ad and u >= 0 and not yazilir(l[u]) and not o.pencere.get("kipli") else None)

    def _ortam(self, e: Ekran, o: Oge | None, klavye: bool = False) -> Ortam:
        """ortam() ve dosya penceresinin adres kutusu: bir kez tanınan kutu, içi boşaltılsa da adres kutusudur."""
        l = [q for q in e.hepsi if q.rol == 11 and not q.web and ADRES.fullmatch(q.ad)]
        self.adresler |= {(q.b, q.p) for q in ([q for q in l if not q.var(GORUNUR)] or (l if len(l) == 1 else []))}
        r = ortam(e, o, klavye=klavye)
        if r.kutuda and o is not None and not o.web:
            r.adreste = r.adreste or any((q.b, q.p) in self.adresler for q in (o, e.hepsi[o.ust] if o.ust >= 0 else o) if q.rol == 11)
        w_id = (o.pencere if o is not None else (e.pencere or {})).get("id", "")
        r.yaver_yazdi = bool(w_id and w_id in self.yazilan_pencere)
        return r

    def _secili_ad(self) -> str:
        """Dolphin'in dosya bölmesinde seçili tek ögenin adı; değilse boş."""
        e = self.ekran(False)
        l = [q for q in e.hepsi if self._dolphin(q) and q.var(SECILI)]
        l = [q for q in l if len(l) == 1 or not all(any(y is x for y in self._bolme(e, q)[0]) for x in l)]
        return l[0].ad if len(l) == 1 else ""

    def _ad_temizle(self, w: dict[str, Any]) -> None:
        """Ad kutusuna ilk harften önce içinin tümü seçilir: kutu eskiden kalmış, imleci oynatılmış olsa da yazılan, adın bütünü olur. Seçim dosyalara giderse kutu açık değildir."""
        say = lambda e: sum(q.rol in SATIR and q.var(SECILI) and q.pencere.get("id") == w["id"] for q in e.hepsi)
        self._sakin()
        n = say(self.ekran(False, True))
        self._yap("tus", pencere=w["id"], tus=["ctrl", "a"])
        time.sleep(.06)
        if say(self.ekran(False, True)) > n:
            self.adlandir = _Ad(w["id"], belki=True)
            raise Hata("ad kutusu açılmadı, hiçbir şey yazılmadı; tus(\"esc\"), dosyayı bas() ile yeniden seç, tus(\"f2\")")

    @staticmethod
    def _uzanti(a: _Ad) -> str | None:
        """Dolphin F2'de yalnız adın gövdesini seçer; kutunun tümü seçildiğinden, uzantısı yazılmayan adın uzantısını Muhafız tamamlar. Bilinemiyorsa None."""
        ad = a.ad.strip().casefold()
        if a.tam or not ad or BELGE.search(ad) or BETIK.search(ad):
            return ""
        if re.search(r"\.[^\W\d]\w{0,11}$", ad):  # "12.Sınıf": noktadan sonrası uzantı mı, adın parçası mı belli değil
            return None if re.search(r"\.\w+$", a.asil) or not a.asil else ""
        if a.asil and not re.search(r"\.\w+$", a.asil):
            return ""
        return m[0] if BELGE.search(a.asil.casefold()) and (m := re.search(r"(\.tar)?\.\w+$", a.asil)) else None

    def _adlandirma(self, w: dict[str, Any]) -> str | None:
        a = self.adlandir
        return a.ad if a and a.w == w.get("id") else None

    AD_TUS = ({"enter"}, {"esc"}, {"ctrl", "a"}, {"ctrl", "c"}, {"backspace"}, {"delete"})  # "end" yok: seçimi kaldırıp eski yazıyı geri getirir

    def _ad_engel(self, w: dict[str, Any], t: frozenset[str] | None = None, menu: bool = False) -> Karar | None:
        """Açık ad kutusunda yazılan unutulmamalı: kutu enter ya da esc ile kapanana dek o dosya yöneticisinde başka iş yapılmaz. `t`: basılacak tuş; `menu`: önde açık bir menü var, tuş kutuya değil ona gider."""
        a = self.adlandir
        if a is None or a.belki:
            return None
        if a.w == w.get("id") and t is not None:
            if t == {"esc"} or (t in self.AD_TUS and not menu):
                return None
            return Karar(yasak="ad değiştirme kutusu açık; yalnız yaz(), tus(\"ctrl+a\"), tus(\"enter\") ya da vazgeçmek için tus(\"esc\")", yol=True)
        if not (a.ad or a.hepsi or not a.kesin):  # içine dokunulmamış kutu
            return None
        l = self._durum()["liste"]
        p = next((p for p in l if p["id"] == a.w), None)
        if p is None:
            self.adlandir = None
            return None
        if (w.get("kipli") and w.get("id") != a.w) or not (w.get("pid") == p["pid"] or any(x in str(w.get("sinif", "")).casefold() for x in YONETICI)):
            return None
        return Karar(yasak=f"“{kes(p['baslik'], 60)}” penceresinde yarım kalmış bir ad değiştirme var; önce orada tus(\"enter\") ya da tus(\"esc\")", yol=True)

    def _adres_goreli(self, e: Ekran, o: Oge | None, icerik: str) -> Karar | None:
        """Dolphin'in adres çubuğu: göreli adın hangi klasörden başladığı ekrandan bilinmez, bağ mı diye bakılamaz."""
        if o is None or not o.alan or o.web or o.pencere.get("kipli") or "dolphin" not in o.pencere["sinif"].casefold() or o.ust < 0 or e.hepsi[o.ust].rol != 11:
            return None
        if not (x := icerik.strip()) or re.match(r"/|~|\$\{?HOME|[a-z][a-z0-9+.\-]*:", x, re.I):
            return None
        return Karar(yasak="adres çubuğuna tam yolu yaz (/ ya da ~ ile başlasın)", yol=True)

    def _ad_yolu(self, w: dict[str, Any], o: Oge | None, sil: bool = False, yazi: bool = False) -> Karar | None:
        """Ad kutusunda imlecin yeri ya da kutunun açık olup olmadığı bilinmiyorsa yazılan ad da bilinmez: hiçbir şey yazılmaz, silinmez, onaylanmaz."""
        a = self.adlandir
        if yazilir(o):
            return None
        if a is None or a.w != w.get("id"):
            if yazi and any(x in str(w.get("sinif", "")).casefold() for x in YONETICI) and (o is None or o.rol in SATIR):  # harfler satırı arar ya da görünmeyen bir ad kutusuna girer: hangisi olduğu ekrandan anlaşılmaz
                return Karar(yasak="dosya satırındayken yazılmaz: satırı bas() ile seç, adını değiştirmek için tus(\"f2\"), aramak için tus(\"ctrl+f\"), üst klasör için tus(\"alt+up\")", yol=True)
            return None
        if a.belki:
            return Karar(yasak="satırda ad değiştirme kutusu açılmış olabilir; önce tus(\"esc\")", yol=True)
        if a.bitti:
            return Karar(yasak="yarım kalmış bir ad değiştirme var; önce tus(\"esc\")", yol=True)
        if not a.kesin or (sil and not a.hepsi):
            return Karar(yasak="ad kutusunda imlecin yeri bilinmiyor; önce tus(\"ctrl+a\"), sonra yaz() ile adın tamamı. Vazgeçmek için tus(\"esc\")", yol=True)
        return None

    def _uc_karar(self, w: dict[str, Any], o: Oge | None, ek: str, calistir: bool) -> Karar:
        s, ekranda = self.uc.setdefault(w["id"], _Satir()), self._satir(o)
        if ek and not s.kesin:
            return Karar(yasak="uçbirimde imlecin yeri bilinmiyor; önce tus(\"ctrl+c\") ile satırı boşalt", yol=True)
        son5 = "".join(x.rstrip() for x in self._satirlar(o)[0 if not s.kesin or not (s.yazi or ek) else -3:])  # uzun komut ekranda birkaç satıra bölünür
        for aday in (s.yazi + ek, (ekranda or "") + ek, (ekranda or "") + " " + ek, son5 + ek, son5 + " " + ek):  # program satır sonundaki boşluğu bildirmeyebilir
            if YIKICI.search(aday):
                return Karar(yasak="disk, önyükleyici ya da giriş atlatma komutu yazılmaz")
        if KIMLIK.search(s.yazi + ek) or KIMLIK.search((ekranda or "") + ek) or (not s.kesin and KIMLIK.search(son5)):
            return Karar(yasak="kimlik bilgisi dosyalarına erişilmez")
        if n := self.kapi.yasakli(s.yazi + ek) or self.kapi.yasakli((ekranda or "") + ek):
            return Karar(yasak=n)
        if not calistir:
            if self._kip == "tam":
                return Karar() if s.istem or not ek else Karar(yasak="uçbirimde kabuk satırı görünmüyor; önce durumu kontrol et", yol=True)
            return Karar() if s.istem or not ek else Karar(sor="Uçbirimde kabuk satırı görünmüyor; yazı çalışan bir programa gidebilir ve hemen işlenebilir", ek=f"Yazılacak: {kes(ek, 300)}{AYRAC}Ekranın son satırları: {kes(chr(10).join(self._satirlar(o)) or '(okunamadı)', 900)}")
        if ekranda is None and not (s.yazi + ek):
            return Karar(yasak="uçbirimdeki satır okunamıyor, çalıştırılmaz")
        if len(s.yazi + ek) > 1500:
            return Karar(yasak="bu kadar uzun bir komut soruda gösterilemez; parçala", yol=True)
        if self._kip == "tam":
            tam_komut = (s.yazi + ek) or (ekranda or "")
            return uc_komut_karar(tam_komut, self.istek or "")
        return Karar(sor="Uçbirimde komut çalıştırılacak", ek=AYRAC.join(x for x in (f"{'Komut' if s.kesin else 'Satır sonradan düzenlendi; ilk yazılan'}: {kes(s.yazi + ek, 1600)}" if s.yazi + ek else "", f"Ekrandaki satır: {kes((ekranda or '(okunamadı)') + ek, 1600)}" if s.kesin and s.istem and s.yazi + ek else f"Komutun başı bilinmiyor. Ekranın son satırları: {kes(chr(10).join(self._satirlar(o)) + ek or '(okunamadı)', 1600)}") if x))

    def i_yaz(self, metin: str) -> bool:
        self._duz(metin)
        if not metin:
            return True
        if metin.endswith("\n") and metin.strip("\n") and "\n" not in metin[:-1]:
            # Harflerin nereye gireceği bilinmiyorsa (dolu alanda imleç ortada olabilir; F2 kutusu açılmadıysa harf başka satırı seçer) önce harfler yazılır, Enter yeniden okunan ekranda ayrıca değerlendirilir
            e, o = self._odak(False)
            w = e.pencere or {"id": "", "sinif": ""}
            r = self._ortam(e, o, klavye=True)
            icte = r.icte or (o is not None and self._izlenir(o) and self._kayitli(o))
            dolu = o is not None and yazilir(o) and not o.web and (bool((o.metin or "").strip("\ufffc\n ")) or (o.b, o.p) in self.bekleyen) and not self.kapi.ucbirim(w, o) and (icte or not (tarayici(w) or any(x in w["sinif"].casefold() for x in DUZENLEYICI)))
            if dolu:  # yasak olan yazılmadan reddedilir; soru, harfler yerine girdikten sonra gerçek içerikle sorulur. Geliştirme ve sohbet programlarında Enter zaten hep sorulur
                dolu = not (k := self.kapi.yaz(w, metin, o, r, self.istek or "", adlandir=self._adlandirma(w))).yasak and (icte or not k.sor or not any(x in w["sinif"].casefold() for x in (*YAZILIM, *SOHBET)))
            if dolu or (self._adlandirma(w) is not None and (o is None or not yazilir(o))):
                self.i_yaz(metin[:-1])
                self._yaz("adım", **{"is": "yaz", "harf": len(metin) - 1, "sonuc": "harfler yazıldı, Enter ayrıca değerlendiriliyor"})
                if not dolu:
                    time.sleep(.12)
                return self.i_tus(["enter"])
        if self.bekleyen or self.yenilenen or self.gezildi:
            e, o = self._odak(False)
            if "\n" in metin or not yazilir(o):
                self._yazi_islensin((e.pencere or {}).get("id", ""))

        def hazirla(taze: bool) -> tuple[Karar, tuple[Any, ...], Any]:
            e, o = self._odak(taze)
            w = e.pencere or {}
            self._ne = {"oge": f"{o.rol} {o.adi[:60]}" if o else "", "pencere": w["sinif"][:60]}
            if e.acilan and not (o and o.alan and o.pencere.get("acilan")):
                raise Hata("açık bir menü var; harfler menü kısayolu sayılır, yazılmadı")
            if self.kapi.ucbirim(w, o):
                if k := self.kapi.pencere(w, metin):
                    return k, (), None
                if "\n" in metin.rstrip("\n") or metin.endswith("\n\n"):
                    return Karar(yasak="uçbirime her satırda tek komut; her komut ayrı sorulur", yol=True), (), None
                st, son = self.uc.setdefault(w["id"], _Satir()), time.monotonic() + .6
                while not st.yazi and not (istem := bool(ISTEM.search(self._satir(o) or ""))) and time.monotonic() < son:  # kabuk satırı bir önceki tuştan az sonra çizilir
                    time.sleep(.05)
                    e, o = self._odak(True)
                    if (e.pencere or {}).get("id") != w["id"]:
                        raise Hata("değişti: önde başka bir pencere var, yazılmadı")
                if not st.yazi:
                    st.istem = istem
                k = self._uc_karar(w, o, metin.rstrip("\n"), metin.endswith("\n"))
                return k, (w["id"], w["sinif"], w["baslik"], o and (o.b, o.p), tuple(self._satirlar(o)), st.yazi, st.istem), (w, o, True)
            if k := self._ad_yolu(w, o, yazi=True) or (self._ad_engel(w) if self._adlandirma(w) is None else None) or (self._adres_goreli(e, o, metin if not (o and o.metin) else "/") if metin.endswith("\n") else None):
                return k, (), None
            r = self._ortam(e, o, klavye=True)
            return self._ekle(self.kapi.yaz(w, metin, o, r, self.istek or "", yerine=self.adres_secili == w["id"] and o is not None and not o.web and not r.icte, adlandir="" if self._adlandirma(w) is not None and self.adlandir and self.adlandir.hepsi else self._adlandirma(w)), w, r), (self._olgu(w, r), o and (o.b, o.p, o.rol, o.ad)), (w, o, False)

        (w, o, uc), _ = self._yetki(hazirla)
        self.adres_secili = ""
        ad = self._adlandirma(w)
        if ad is not None and self.adlandir:
            a = self.adlandir
            if not (a.temiz or a.hepsi):
                self._ad_temizle(w)
            self.adlandir = _Ad(w["id"], ("" if a.hepsi or not a.temiz else ad) + metin, a.sira, temiz=True, asil=a.asil, tam=a.tam) if "\n" not in metin else None
        if uc:
            self.uc[w["id"]].yazi += metin.rstrip("\n")  # yarıda kalırsa da soruda eksik görünmesin
        tumu, self.tumu = self.tumu, None
        if not uc and "\n" not in metin:
            if not self._yazilacak(o, metin, bastan=o is not None and tumu == (o.b, o.p)):
                self._yap("tus", pencere=w["id"], tus=["end"])  # seçim kalkar
                return True
        ayri = not uc and not yazilir(o) and len(metin) <= 40
        self._yazdir(w["id"], metin, bool(o and o.web), ayri, o if uc or yazilir(o) else None, "" if tumu and o is not None and tumu == (o.b, o.p) else o.metin if o is not None else None)
        if uc and metin.endswith("\n"):
            self.uc[w["id"]] = _Satir()
        elif not uc and metin.strip("\n") and not w.get("kipli"):
            self.yazilan_pencere.add(w["id"])
        return True

    def i_tus(self, tus: list[str]) -> bool:
        l = tuslar(tus)
        if l is None:
            raise Red("yol", "tanınmayan tuş ya da tuş dizisi; her basış ayrı tus() ile")
        t = frozenset(l)
        harf = len(l[-1]) == 1 and t - {l[-1]} <= {"shift"}
        duzen = bool(t & {"backspace", "delete"}) or t in ({"ctrl", "x"}, {"ctrl", "v"}, {"ctrl", "z"}, {"ctrl", "y"}, {"ctrl", "shift", "z"})
        ek: list[str] = []  # Enter'dan önce ad kutusuna eklenecek eski uzantı
        if (self.bekleyen or self.yenilenen or self.gezildi) and not (t <= GEZEN or duzen or t in ({"ctrl", "a"}, {"ctrl", "c"})):
            e, o = self._odak(False)
            if not ((harf or t == {"space"}) and yazilir(o)):
                self._yazi_islensin((e.pencere or {}).get("id", ""))

        def hazirla(taze: bool) -> tuple[Karar, tuple[Any, ...], Any]:
            e, o = self._odak(taze or l[-1] == "enter")
            w = e.pencere or {}
            self._ne = {"oge": f"{o.rol} {o.adi[:60]}" if o else "", "pencere": w["sinif"][:60]}
            menude = o is not None and bool(o.pencere.get("acilan"))
            self.menude = bool(e.acilan)
            if self.kapi.ucbirim(w, o) and not e.acilan:
                if harf:
                    return Karar(yasak="uçbirimde harfler yaz() ile yazılır", yol=True), (), None
                if (t & {"insert"}) or t in ({"ctrl", "v"}, {"ctrl", "shift", "v"}):
                    return Karar(yasak="uçbirime yapıştırılmaz: soruda ne çalışacağı gösterilemez", yol=True), (), None
                st = self.uc.setdefault(w["id"], _Satir())
                st.istem = st.istem or (not st.yazi and bool(ISTEM.search(self._satir(o) or "")))
                k = self.kapi.pencere(w) or masaustu(t)
                if k is None and "ctrl" in t and t & {"c", "z", "\\"} and not st.istem:
                    k = Karar() if self._kip == "tam" else Karar(sor=f"Uçbirimde çalışan program durdurulabilir: {'+'.join(l)}", ek=f"Ekranın son satırları: {kes(chr(10).join(self._satirlar(o)) or '(okunamadı)', 900)}")
                if k is None and (t <= GEZEN or t in UC_ZARARSIZ):
                    k = Karar()
                elif k is None and t in ({"enter"}, {"ctrl", "m"}, {"ctrl", "j"}, {"ctrl", "o"}, {"ctrl", "d"}):
                    k = self._uc_karar(w, o, "", True)
                elif k is None:
                    k = Karar() if self._kip == "tam" else Karar(sor=f"Uçbirimde etkisi bilinmeyen kısayol: {'+'.join(l)}")
                return k, (w["id"], w["sinif"], w["baslik"], o and (o.b, o.p), tuple(self._satirlar(o))), (w, True, o)
            if k := self._ad_engel(w, t, bool(e.acilan)) or (self._adres_goreli(e, o, o.metin or "") if l[-1] == "enter" and o else None):
                return k, (), (w, False, o)
            if (harf or duzen or l[-1] in ("enter", "space")) and (k := self._ad_yolu(w, o, sil=duzen, yazi=not e.acilan and (harf or t in ({"backspace"}, {"space"}))) or (Karar(yasak="adı yaz() ile yaz", yol=True) if (harf or t == {"space"}) and self._adlandirma(w) is not None and not yazilir(o) else None)):
                return k, (), (w, False, o)
            if t == {"f2"} and "dolphin" in w["sinif"].casefold() and not w.get("kipli") and not e.acilan and not self._dolphin(o):  # Dolphin, odak adres çubuğunda ya da süzgeçteyken de seçili dosyanın ad kutusunu açar: izlenemeyen kutu açılmaz
                return Karar(yasak="odak dosya satırında değil; önce bas() ile dosyayı seç, sonra tus(\"f2\")", yol=True), (), (w, False, o)
            if t == {"f2"} and self._dolphin(o) and o is not None and not e.acilan and not o.var(SECILI):  # seçili öge yokken F2 ad kutusu açmaz, sonra yazılan boşa gider
                return Karar(yasak="adı değiştirilecek öge seçili değil; önce bas() ile seç", yol=True), (), (w, False, o)
            r = self._ortam(e, o, klavye=True)
            if t in ({"ctrl", "v"}, {"ctrl", "z"}, {"ctrl", "y"}, {"ctrl", "shift", "z"}) and self._izlenir(o) and o is not None and self._kayitli(o):
                return Karar(yasak="kutudaki alana yapıştırılmaz ve geri alınmaz: ne geleceği önceden bilinemez; doldur() ile yaz", yol=True), (), (w, False, o)
            ek.clear()
            if t == {"enter"} and (ad := self._adlandirma(w)) and self.adlandir and not e.acilan:  # yeni adı onaylar
                if (u := self._uzanti(self.adlandir)) is None:
                    return Karar(yasak="adın uzantısı bilinmiyor; önce tus(\"ctrl+a\"), sonra yaz() ile uzantısıyla birlikte tam ad", yol=True), (), (w, False, o)
                ek.append(u)
                k = self.kapi.yaz(w, u + "\n", o, r, self.istek or "", adlandir=ad)
                if o is not None and o.rol in SATIR and self.adlandir and self.adlandir.sira and (o.b, o.p, o.ad) != self.adlandir.sira and not k.yasak:
                    if self._kip == "tam":
                        k = Karar(yasak=f"yazılan harfler başka bir ögeyi seçti (“{kes(o.ad, 80)}”); önce tus(\"esc\") ile yeniden dene", yol=True)
                    else:
                        k = Karar(sor=f"Yazılan harfler başka bir ögeyi seçti; Enter onu açar: “{kes(o.ad, 80)}”")
            elif harf and yazilir(o) and not e.acilan:  # alanda tek harf yazıdır: aynı denetimler
                k = self.kapi.yaz(w, l[-1], o, r, self.istek or "")
            else:
                asil_id = (e.pencere or {}).get("id", "") if w.get("acilan") else w["id"]
                yaver_secti = asil_id in self.secim_tusla or any((asil_id, x) in self.secim_yapti for x in r.secili)
                k = self.kapi.tus(w, l, o, r, self.istek or "", self.pano, yaver_secti=yaver_secti)
            if self._dolphin(o) and o is not None and not e.acilan and l[-1] in ("enter", "right"):  # ayrıntı görünümünde sağ ok, klasörün içini satırın altında açar
                e, o, k = self._bagli(e, o, k)
                r = self._ortam(e, o, klavye=True)
                if self._kip != "tam" and l[-1] == "enter" and not k.yasak and (sec := [q for q in self._bolme(e, o)[0] if q.var(SECILI)]) and any(q is not o for q in sec):  # Enter, odaktaki satırı değil seçili olanların hepsini açar
                    k = Karar(sor=k.sor or f"Enter seçili ögeleri açar ({len(sec)}); bağ olup olmadıkları tek tek denetlenmedi: {', '.join('“' + kes(q.ad, 60) + '”' for q in sec[:8])}{' …' if len(sec) > 8 else ''}", ek=k.ek)
            if e.acilan and t == {"enter"} and o is not None and yazilir(o) and not o.web and not menude and not k.yasak:
                k = Karar(yasak="alanın altında bir tamamlama listesi ya da menü açık, Enter ondan bir şey seçebilir; önce tus(\"esc\")", yol=True)
            if e.acilan and not k.yasak and not t <= GEZEN - {"tab"} and not (menude and o and o.adi and l[-1] in ("enter", "space")):
                if self._kip == "tam":
                    k = Karar(yasak=f"açık menüde seçili öge okunamadı; önce menüden öge seç ya da tus(\"esc\")", yol=True)
                else:
                    k = Karar(sor=f"Açık menüde, seçili ögesi okunamadan {'+'.join(l)} tuşuna basılacak")
            return self._ekle(k, w, r), (self._olgu(w, r), o and (o.b, o.p, o.rol, o.ad)), (w, False, o)

        (w, uc, o), _ = self._yetki(hazirla)
        tumu, self.tumu = self.tumu, None
        if not uc and o is not None:
            tam = tumu == (o.b, o.p)
            if harf or t == {"space"}:
                if not self._yazilacak(o, " " if l[-1] == "space" else l[-1].upper() if "shift" in t else l[-1], bastan=tam):
                    l = ["end"]
            elif duzen:
                if not (t & {"backspace", "delete", "x"} and (o.b, o.p) not in self.bekleyen and self.c.sor("metin", b=o.b, p=o.p) == ""):  # boş alanda silinecek bir şey yok
                    self._yazilacak(o, sil=True, kisa=bool(t & {"backspace", "delete", "x"}))
            else:
                for y in self.bekleyen.values():
                    y["surek"] = False
                self.tumu = (o.b, o.p) if t == {"ctrl", "a"} and yazilir(o) else None
        if ek and ek[0]:
            self._yap("yaz", pencere=w["id"], metin=ek[0], yumusak=False, ayri=False)
            if self.adlandir:
                self.adlandir.ad += ek[0]  # Enter başarısız olursa ikinci kez eklenmesin
        self._yap("tus", pencere=w["id"], tus=l, **({"odakta": [o.b, o.p]} if l[-1] in ("enter", "space", "delete") and o is not None and not uc else {}))
        if not uc and not self.menude and any(x in w["sinif"].casefold() for x in YONETICI) and not yazilir(o) and (t == {"ctrl", "a"} or (t <= {"shift", "up", "down", "left", "right", "home", "end", "pageup", "pagedown", "space"} and l[-1] != "shift")):
            self.secim_tusla.add(w["id"])
        if t <= {"up", "down", "pageup", "pagedown", "home", "end", "left", "right"} and not uc and not (t <= {"home", "end", "left", "right"} and yazilir(o)):
            self._gezinti(o)
        self.adres_secili = w["id"] if t == {"ctrl", "l"} and tarayici(w) else ""
        self.son_satir = None
        if (l[-1] in ("enter", "space") or harf) and self.menude and any(x in w["sinif"].casefold() for x in YONETICI) and not (o is not None and o.pencere.get("acilan") and o.ad):
            self.adlandir = _Ad(w["id"], belki=True)  # okunamayan menü ögesi "Yeniden Adlandır" olabilir
            self.son_basis = time.monotonic() - .07
            return True
        if t == {"enter"} and o is not None and o.pencere.get("acilan") and re.match(r"(yeniden adlandır|rename)", sade(o.ad)) and "dolphin" in w["sinif"].casefold():
            self.adlandir = _Ad(w["id"], asil=self._secili_ad())
            self.son_basis = time.monotonic() - .07
            return True
        a = self.adlandir if self._adlandirma(w) is not None else None
        if a is None:
            if t == {"f2"} and "dolphin" in w["sinif"].casefold() and o is not None and o.rol in SATIR:  # odak adres çubuğundaysa F2 ad kutusu sayılmaz
                self.adlandir = _Ad(w["id"], sira=(o.b, o.p, o.ad), asil=o.ad)
        elif t in ({"enter"}, {"esc"}):
            if not self.menude:  # menü açıkken tuş yalnız menüye gider, ad kutusu açık kalır
                self.adlandir = None
        elif t == {"ctrl", "a"} and not (a.bitti or a.belki):
            a.hepsi = a.kesin = a.tam = True
        elif duzen and a.hepsi:  # kutu boşaldı; bundan sonra yazılan adın bütünüdür
            a.ad = ""
        elif t != {"ctrl", "c"}:  # yazılanın ortasında gezinmek adın bütününü bilinmez kılar
            a.kesin = a.hepsi = False
        if uc:
            self.uc[w["id"]] = _Satir() if t in ({"ctrl", "c"}, {"enter"}, {"ctrl", "m"}, {"ctrl", "j"}) else _Satir(self.uc.setdefault(w["id"], _Satir()).yazi, False, self.uc[w["id"]].istem)
        self.pano |= t in ({"ctrl", "c"}, {"ctrl", "x"}) and not uc
        self.son_basis = time.monotonic() - .07
        return True

    def i_teker(self, dy: float) -> bool:
        """Fare tekeri, altında duran sürgüyü ya da açılır listeyi değiştirir: öyle bir yerin üstünde çevrilmez."""
        e = self.ekran()
        w = e.pencere
        if w is None:
            raise Hata("önde pencere yok")
        self._ne = {"pencere": w["sinif"][:60]}
        if e.acilan:
            raise Hata("açık bir menü ya da liste var; önce tus(\"esc\")")
        if k := self._ad_engel(w, frozenset({"teker"})):
            raise Red("yol", k.yasak)
        deg = [o.kutu for o in e.hepsi if o.rol in (11, 51, 52) and o.var(GORUNUR) and o.pencere["id"] == w["id"]]
        for a, b in ((.5, .6), (.5, .45), (.5, .75), (.35, .6), (.65, .6), (.5, .3)):
            x, y = w["en"] * a, w["boy"] * b
            if not any(k[0] - 4 <= x <= k[0] + k[2] + 4 and k[1] - 4 <= y <= k[1] + k[3] + 4 for k in deg):
                break
        else:
            raise Hata("kaydırılacak boş yer yok; tus(\"pagedown\") dene")
        self.sayi["izin"] += 1
        self._karar = "kural"
        self._yap("teker", pencere=w["id"], x=w["x"] + x, y=w["y"] + y, dy=max(-50.0, min(50.0, float(dy))))
        self.son_basis = time.monotonic()
        return True

    def i_one_al(self, id: str) -> bool:
        d = self._durum()
        w = next((p for p in d["liste"] if p["id"] == id), None)
        if w is None or not w["normal"]:
            raise Hata("öyle bir pencere yok")
        self._ne = {"pencere": w["sinif"][:60]}
        self._izinli(d, w)
        self.sayi["izin"] += 1
        self._karar = "kural"
        return bool(self._yap("one_al", id=id))

    def _klasor_dogrula(self, kimlik: str, klasor: str) -> str:
        """ac("dolphin", klasör=...) için: istekte adı/yolu geçiyorsa, kullanıcının evinde, var olan gerçek klasörse
        (sembolik bağ izlenip yeniden denetlenir; gizli/sistem yolu değil) çözümlenmiş mutlak yolu döner."""
        if "dolphin" not in sade(kimlik):
            raise Red("yasak", "klasör argümanı yalnız dolphin ile kullanılabilir")
        if not klasor or "\x00" in klasor or "\n" in klasor or "\r" in klasor or not os.path.isabs(klasor):
            raise Red("yol", "klasör tam yol (/ ile başlayan) olmalıdır")
        if KIMLIK.search(klasor) or KALICI.search(klasor):
            raise Red("yasak", "gizli, kimlik ya da sistem klasörü açılamaz")
        ev = Path.home().resolve()
        ham = Path(klasor)
        try:
            gercek = ham.resolve(strict=True)
        except OSError:
            raise Red("yol", f"klasör bulunamadı: {kes(klasor, 120)}") from None
        if not gercek.is_dir():
            raise Red("yol", f"bir klasör değil: {kes(klasor, 120)}")
        gercek_str = str(gercek)
        if gercek != ev and not gercek.is_relative_to(ev):
            raise Red("yasak", "yalnız kullanıcı ev dizini içindeki klasörler açılabilir")
        if KIMLIK.search(gercek_str) or KALICI.search(gercek_str):
            raise Red("yasak", "gizli, kimlik ya da sistem klasörü açılamaz")
        if gercek != ev and any(part.startswith(".") for part in gercek.relative_to(ev).parts):
            raise Red("yasak", "gizli klasör açılamaz")
        istek = self.istek or ""
        olumlu = " . ".join(parcalar(istek))
        if not olumlu:
            raise Red("yol", "klasör bu görevde istenmedi")
        yol_gecer = (sade(klasor.rstrip("/")) in olumlu if klasor.rstrip("/") else False) or (sade(gercek_str.rstrip("/")) in olumlu)
        ad_gecer = (anildi(gercek.name, istek) if gercek != ev else bool(re.search(r"\b(ev|ana klasör|home)\b", olumlu)))
        if not (yol_gecer or ad_gecer):
            raise Red("yol", f"klasör ({kes(gercek.name or gercek_str, 60)}) bu görevde istenmedi")
        return gercek_str

    def i_baslat(self, kimlik: str, klasor: str = "") -> int:
        """Yalnız kurulu bir programı, kendi .desktop dosyasındaki komutla. Motor komut veremez."""
        pr = next((p for p in self.prog.l if p[0].rstrip("\0") == kimlik), None)
        if pr is None:
            raise Red("yasak", f"kurulu olmayan program: {kimlik[:80]}")
        gercek = self._klasor_dogrula(kimlik, klasor) if klasor else ""
        gorunen = getattr(self.prog, "gorunen", {}).get(pr[0]) or pr[1]
        tr_adlar = getattr(self.prog, "tr_adlar", {}).get(pr[0])
        ad = max(gorunen, key=len) if gorunen else kimlik
        self._ne = {"oge": ad[:60], **({"gercek_klasor": gercek[:120]} if gercek else {})}
        self._yetki(lambda _t: (self.kapi.ac(ad, gorunen, pr[2], self.istek or "", tr_adlar=tr_adlar), (pr[2], gercek), None))
        self.canli()
        self.acik()
        if gercek:
            return self.prog.ac_klasor(pr[2], gercek).pid
        return self.prog.ac(pr[2]).pid

    def i_resim(self) -> Any:
        """Öndeki pencerenin resmi. Parola alanı görünüyorsa verilmez; tarayıcıda yalnız sayfa bölümü gider, sekme şeridi gitmez. İçi okunamayan pencerede parola olup olmadığı bilinemez: sorulur."""
        def hazirla(taze: bool) -> tuple[Karar, tuple[Any, ...], Any]:
            e = self.ekran(taze=True)
            w = e.pencere or {}
            self._ne = {"pencere": w["sinif"][:60]}
            if any(o.rol == 40 and o.var(GORUNUR) for o in e.hepsi):
                raise Hata("ekranda parola alanı var, resim verilmez")
            kirp = None
            if tarayici(w) and not self._sekmeli():
                s = max((o for o in e.hepsi if o.rol in (82, 95) and o.onde and o.var(GORUNUR) and o.kutu[2] > 50 and o.kutu[3] > 50), key=lambda o: o.kutu[2] * o.kutu[3], default=None)
                if s is None:
                    raise Hata("tarayıcıda sayfa bölümü bulunamadı, resim verilmez")
                kirp = [max(0, s.kutu[0]), max(0, s.kutu[1]), s.kutu[2], s.kutu[3]]
            okundu = e.tam and any(o.derin for o in e.hepsi)
            return Karar() if okundu or self._kip == "tam" else Karar(sor="Bu pencerenin içi okunamıyor; resmi modele gönderilecek", ek=f"Pencere: {kes(w['sinif'], 60)} “{kes(w['baslik'], 100)}”"), (w["id"], w["baslik"]), (w, kirp)

        (w, kirp), _ = self._yetki(hazirla)
        self.canli()
        self.acik()
        r = self.c.sor("resim", id=w["id"], kirp=kirp)
        self.son_resim = r["jpeg"]
        return r

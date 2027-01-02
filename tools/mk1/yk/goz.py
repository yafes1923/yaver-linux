"""Ekranın sözle hâli: ağaçtan modele kısa liste, adla öge bulma."""
from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any

TUR = {7: "kutu", 8: "menü öğesi", 11: "açılır liste", 16: "ileti", 32: "satır", 35: "menü öğesi", 33: "menü", 37: "sekme", 40: "parola alanı", 43: "düğme", 44: "seçenek", 45: "menü öğesi", 51: "sürgü", 52: "sayı alanı", 56: "hücre",
       61: "alan", 62: "düğme", 79: "alan", 88: "bağlantı", 91: "satır", 129: "düğme", 130: "kutu", 26: "simge", 13: "simge", 60: "uçbirim"}
YAZI = {29, 73, 81, 83, 116, 54, 101, 2, 64, 105, 85}  # yalnız okunur
ACIK, ISARETLI, YAZILIR, ETKIN, ODAKTA, SECILI, GORUNUR = 1 << 10, 1 << 4, 1 << 7, 1 << 8, 1 << 12, 1 << 23, 1 << 25
VAR = 1 << 30
TARAYICI = ("firefox", "chrom", "brave", "vivaldi", "librewolf", "zen", "edge", "opera", "falkon", "konqueror", "epiphany", "qutebrowser", "floorp", "waterfox", "torbrowser", "mullvad", "palemoon", "seamonkey", "midori", "thorium", "icecat", "yandex", "angelfish", "ladybird", "dooble", "otter", "browser", "min-", "netsurf", "dillo", "luakit", "nyxt", "servo", "cachy-browser", "cromite", "surf", "eolie")


GIZLI = ("polkit", "kdesu", "pinentry", "askpass", "kwallet", "sddm", "kscreenlocker", "keepass", "bitwarden", "1password", "onepassword", "kgpg", "seahorse", "ksecretd", "gcrprompter", "gcr4prompter", "protonpass", "enpass", "secrets", "keysmith", "kleopatra", "authenticator", "lastpass", "dashlane", "nordpass", "keyguard", "authpass", "buttercup", "passwordsafe", "gnomekeyring", "policykit", "keeweb", "passbolt", "padloc", "keeper", "roboform", "psono", "vaultwarden", "gopass", "qtpass")


def gizli(p: dict[str, Any]) -> bool:
    """Parola ve yetki pencereleri: içi okunmaz, resmi çekilmez."""
    s = re.sub(r"[\s_\-]", "", p.get("sinif", "").casefold())
    return any(g in s for g in GIZLI)


def tarayici(p: dict[str, Any]) -> bool:
    """Ad listesi ya da Muhafız'ın kurulu programlardan ("WebBrowser" sınıfı) koyduğu işaret."""
    return p.get("tarayici") is True or any(t in p.get("sinif", "").casefold() for t in TARAYICI)


def sade(s: str) -> str:
    s = unicodedata.normalize("NFC", s.replace("İ", "i").replace("I", "ı")).lower().replace("&", "")
    return re.sub(r"\s+", " ", s).strip(" .:…*\u200b")


@dataclass
class Oge:
    b: str
    p: str
    rol: int
    durum: int
    ad: str
    kutu: tuple[int, int, int, int]
    ust: int
    derin: int
    metin: str | None
    ipucu: str
    web: bool = False
    pencere: dict[str, Any] = field(default_factory=dict)
    etiket: str = ""
    no: int = 0
    kok: tuple[int, ...] = (0, 0)  # içinde durduğu kök pencerenin boyu
    onde: bool = False  # kökü öndeki pencere ya da onun açılır menüsü/kutusu

    @property
    def adi(self) -> str:
        return (self.etiket if self.rol == 11 else "") or self.ad or self.ipucu or self.etiket

    @property
    def icinde(self) -> bool:
        """Pencerenin görünen bölümünde mi"""
        x, y, e, b = self.kutu
        return self.var(GORUNUR) and e > 0 and b > 0 and 0 <= x + e / 2 <= self.pencere["en"] and 0 <= y + b / 2 <= self.pencere["boy"]

    def var(self, bit: int) -> bool:
        return bool(self.durum & bit)

    @property
    def basilir(self) -> bool:
        return self.rol in TUR and self.rol not in (16,)

    @property
    def alan(self) -> bool:
        """Yazı alanı mı. Düğme, satır, bağlantı gibi basılan türler "düzenlenebilir" işareti taşısa da alan sayılmaz."""
        return self.rol in (40, 52, 60, 61, 79) or (self.var(YAZILIR) and self.rol not in TUR)


@dataclass
class Ekran:
    pencere: dict[str, Any] | None
    diger: list[dict[str, Any]]
    ogeler: list[Oge]
    hepsi: list[Oge]
    tam: bool
    an: float
    acilan: bool = False  # KWin'e göre bu programın açık bir menüsü/listesi var

    def odak(self) -> Oge | None:
        """Klavyenin gideceği öge. Arkadaki pencerelerde de odakta işaretli öge kalır; yalnız öndekine bakılır, bulunamazsa bilinmiyor denir."""
        l = [o for o in self.hepsi if o.var(ODAKTA) and o.derin and o.onde and (o.var(GORUNUR) or (o.web and o.var(VAR)))]  # Konsole görünmeyen bir parçasını da odakta gösterir
        on = [o for o in l if self.pencere and o.pencere["id"] != self.pencere["id"]] or l  # açılır menü/liste önce
        if on and on[-1].rol in (13, 26, 32, 56, 91) and not on[-1].web:  # Qt listesi klavyeyi bırakınca da geçerli satırını odakta gösterir; yazı alanı ancak gerçekten odaktaysa
            return next((o for o in reversed(on) if o.alan and not o.web), on[-1])
        return on[-1] if on else None

    def imza(self) -> int:
        return hash((self.pencere and (self.pencere["id"], self.pencere["baslik"]), tuple((o.p, o.ad, o.metin, o.durum & (ISARETLI | SECILI | ACIK | ETKIN)) for o in self.ogeler)))

    def no(self, n: int) -> Oge | None:
        return next((o for o in self.ogeler if o.no == n), None)

    def yazi(self, alanlar: bool = True, baslik: bool = True) -> str:
        return sade(" \n ".join([(self.pencere or {}).get("baslik", "") if baslik else ""] + [x for o in self.ogeler for x in (o.ad, (o.metin or "") if alanlar or not o.alan else "", o.ipucu) if x]))

    def icerir(self, aranan: str, alanlar: bool = True, baslik: bool = True) -> bool:
        """`alanlar=False`: yazı alanlarının içi sayılmaz (motorun kendi yazdığı kanıt değildir)."""
        a, y = sade(aranan), self.yazi(alanlar, baslik)
        if not a:
            return False
        if tam_gecer(a, y):
            return True
        r = re.sub(r"[.\s,]", "", a)  # 219222 ile 219.222 aynı sayıdır
        return r.isdigit() and len(r) > 2 and tam_gecer(r, re.sub(r"(?<=\d)[.\s](?=\d{3})", "", y))


def tam_gecer(a: str, y: str) -> bool:
    """Sözcük ortasından ya da daha uzun bir dosya adının içinden eşleşme sayılmaz: “ozet.txt”, “ozet.txt.txt”nin kanıtı değildir. Türkçe ekler (arsiv'de) sayılır."""
    bas = r"(?<!\w)(?<!\w[.\-])" if a[0].isalnum() else ""
    son = r"(?!\w|[.\-]\w)" if a[-1].isalnum() else ""
    return re.search(bas + re.escape(a) + son, y) is not None


def _sirala(l: list[Oge]) -> list[int]:
    cocuk: dict[int, list[int]] = {}
    for i, o in enumerate(l):
        cocuk.setdefault(o.ust, []).append(i)
    sira, yigin = [], list(reversed(cocuk.get(-1, [])))
    while yigin:
        i = yigin.pop()
        sira.append(i)
        yigin += reversed(cocuk.get(i, []))
    return sira


class Goz:
    def __init__(self, c) -> None:
        self.c = c
        self.disla: set[str] = set()  # kendi pencerelerimiz

    def pencereler(self) -> dict[str, Any]:
        d = self.c.sor("durum")
        d["liste"] = [p for p in d.get("liste") or [] if p["sinif"] not in self.disla]
        return d

    def on(self, d: dict[str, Any] | None = None) -> dict[str, Any] | None:
        d = d or self.pencereler()
        return next((p for p in d["liste"] if p["id"] == d["on"]), None)

    def bak(self, menu: bool = False) -> Ekran:
        d = self.pencereler()
        w = self.on(d)
        diger = [p for p in reversed(d["liste"]) if p["normal"] and p is not w]
        if w is None or gizli(w):
            return Ekran(w, diger, [], [], True, time.monotonic())
        r = self.c.sor("oku", pid=w["pid"], menu=menu)
        l = [Oge(*x[:5], tuple(x[5]), *x[6:]) for x in r["l"]]
        # her kök pencere KWin'in listesinden eşlenir: boyu ve başlığı tutan
        bizim = [p for p in d["liste"] if p["pid"] == w["pid"]]
        # puan: boy 2, başlık 2, öndeki pencere ile "etkin" işareti 1. İki kök aynı pencereye eşit uyuyorsa hiçbiri eşlenmez: yanlış pencereye basmaktansa okunamadı denir
        kokler = [i for i, o in enumerate(l) if not o.derin and o.var(GORUNUR)]
        def puan(o: Oge, p: dict[str, Any]) -> int:
            boy = any(abs(e - o.kutu[2]) <= 2 and abs(b - o.kutu[3]) <= 2 for e, b in ((p["en"], p["boy"]), (p.get("ten", -9), p.get("tboy", -9))))
            ad = o.ad.strip()
            return 2 * boy + 2 * bool(ad and p["baslik"].startswith(ad)) + (p is w and o.var(1 << 1))
        kok: dict[int, dict[str, Any] | None] = {}
        for p in sorted(bizim, key=lambda p: p is not w):
            q = sorted(((puan(l[i], p), i) for i in kokler if i not in kok), reverse=True)
            if q and q[0][0] >= 2 and (len(q) == 1 or q[0][0] > q[1][0]):
                kok[q[0][1]] = p
        if not kok and len(bizim) == 1 and len(kokler) == 1:
            kok[kokler[0]] = w
        one = {i for i, p in kok.items() if p is not None and (p is w or p["acilan"] or p["kipli"])}
        ait: list[int] = []
        for i, o in enumerate(l):
            ait.append(i if o.derin == 0 else (ait[o.ust] if o.ust >= 0 else i))
        cik: list[Oge] = []
        for i in _sirala(l):
            o = l[i]
            o.pencere, o.kok, o.onde = kok.get(ait[i]) or w, l[ait[i]].kutu[2:], ait[i] in one
            if ait[i] not in one or not (o.var(GORUNUR) or (o.web and o.var(VAR))) or o.derin == 0:
                continue
            x, y, e, b = o.kutu
            if o.web and e > 0 and b > 0:
                pass
            elif e <= 0 or b <= 0 or x + e / 2 < 0 or x + e / 2 > o.pencere["en"] + 2 or y + b / 2 < 0 or y + b / 2 > o.pencere["boy"] + 2:
                continue
            if o.web and not o.ad and o.metin and not o.alan:  # web'de düz yazı ögenin metnindedir
                o.metin = re.sub(r"\s+", " ", o.metin.replace("\ufffc", " ")).strip()
            if o.rol in TUR and (o.ad or not o.web or o.rol not in (32, 56)) or (o.rol in YAZI and o.ad) or o.alan or (o.web and o.metin):
                cik.append(o)
        self._etiketle(cik)
        for n, o in enumerate(cik, 1):
            o.no = n
        return Ekran(w, diger, cik, l, r["tam"], time.monotonic(), any(p["acilan"] for p in bizim))

    @staticmethod
    def _etiketle(l: list[Oge]) -> None:
        """Adsız alanın adı, solundaki ya da üstündeki en yakın yazıdır (yalnız yazı alanı ve listeler; düğmeye ad uydurulmaz)."""
        yazi = [o for o in l if o.rol in YAZI and o.ad]
        for o in l:
            if o.rol != 11 and (o.ad or o.ipucu or not (o.alan or o.rol == 51)):
                continue  # açılır listenin adı çoğu programda o anki değeridir; yanındaki yazı da aranır
            x, y, e, b = o.kutu
            en = min(((min(abs(x - (q.kutu[0] + q.kutu[2])), 999) if abs(q.kutu[1] + q.kutu[3] / 2 - y - min(b, 40) / 2) < 14 and q.kutu[0] < x else 40 + y - q.kutu[1] - q.kutu[3], q.ad) for q in yazi
                      if (abs(q.kutu[1] + q.kutu[3] / 2 - y - min(b, 40) / 2) < 14 and q.kutu[0] < x) or (0 <= y - q.kutu[1] - q.kutu[3] < 30 and abs(q.kutu[0] - x) < 60)), default=(999, ""))
            if en[0] < 200:
                o.etiket = en[1]


def anlat(e: Ekran, en_cok: int = 7000, sekmeler: bool = False) -> str:
    """Modele giden metin."""
    s = []
    if e.pencere is None:
        s.append("ÖNDE: pencere yok")
    else:
        s.append(f"ÖNDE: {kisa(e.pencere, not gizli(e.pencere))}")
    if e.diger:
        s.append("ARKADA: " + "; ".join(kisa(p) + (" (küçültülmüş)" if p["kucuk"] else "") for p in e.diger[:12]))
    if e.pencere is not None and not any(o.basilir for o in e.ogeler):
        s.append("(bu pencerenin içi okunamıyor; gerekirse gor() ile resmini iste)" if not gizli(e.pencere) else "(parola ya da yetki penceresi: içi okunmaz, dokunulmaz; kullanıcı kendisi yapmalı, sor())")
    if e.acilan and not any(o.rol in (35, 8, 45, 32) and o.pencere.get("acilan") for o in e.ogeler):
        s.append("(açık bir menü ya da liste var, içi okunamıyor; tus(\"esc\") kapatır, gor() gösterir)")
    onceki, yazi, arka = None, "", 0
    for o in e.ogeler:
        if (o.rol in YAZI or o.rol not in TUR or (o.web and not o.ad and o.rol in (32, 56))) and not o.alan:
            m = o.ad or (o.metin or "" if o.web else "")
            if m and m != onceki:
                yazi += (" | " if yazi else "") + m[:600]
            onceki = m
            continue
        if yazi:
            s.append("  " + yazi)
            yazi = ""
        if o.rol == 37 and not o.web and not o.var(SECILI) and not sekmeler and tarayici(e.pencere):
            arka += 1  # arkadaki sekmelerin başlığı modele gitmez; istek sekmeden söz ediyorsa gider
            continue
        ek = []
        if o.rol == 40:
            ek.append("(gizli)")
        elif o.alan or o.rol == 11:
            m = (o.metin or (o.ad if o.rol == 11 and o.etiket else "") or "").strip("\ufffc")
            if m and (m != o.ad or o.rol == 11):
                ek.append("= " + repr(m if len(m) < 400 else m[:250] + " … " + m[-120:]))
            elif o.alan:
                ek.append("= boş")
        if o.rol in (7, 8, 44, 45, 62, 130):
            ek.append("[x]" if o.var(ISARETLI) else "[ ]")
        if o.var(SECILI):
            ek.append("seçili")
        if o.var(ODAKTA):
            ek.append("odakta")
        if not o.var(ETKIN):
            ek.append("soluk")
        ad = o.adi
        s.append(f"{o.no}. {TUR.get(o.rol, 'alan')} " + (f'"{ad[:120]}"' if ad else "(ADSIZ)") + (" " + " ".join(ek) if ek else ""))
    if yazi:
        s.append("  " + yazi)
    if arka:
        s.append(f"(arkada {arka} sekme daha var, başlıkları gizli)")
    m = "\n".join(s)
    if len(m) > en_cok:
        m = m[:en_cok] + "\n… (liste uzun, kesildi)"
    return m + ("" if e.tam else "\n(ekran tam okunamadı)")


def kisa(p: dict[str, Any], acik: bool = False) -> str:
    ad = p["sinif"].removeprefix("org.kde.")
    return f'{ad} "{p["baslik"][:90]}"' if acik or not (tarayici(p) or gizli(p)) else ad


def bul(l: list[Oge], ad: str, uygun=lambda o: True) -> list[Oge]:
    """En iyi eşleşen ögeler: tam ad > baştan > içinde geçen. Aynı kalitede birden çoksa hepsi döner."""
    a = sade(ad)
    if not a:
        return []
    puan: dict[int, list[Oge]] = {}
    for o in l:
        if not uygun(o):
            continue
        for k, x in ((0, o.ad), (1, o.ipucu), (1, o.etiket)):
            y = sade(re.sub(r"\((?:Ctrl|Alt|Shift|F\d+)[^)]*\)$", "", x)) if x else ""
            if not y:
                continue
            q = 0 if y == a else 2 if y.startswith(a) else 4 if re.search(rf"\b{re.escape(a)}", y) else 6 if len(a) > 3 and a in y else None  # "aç", "kaçış"ta da geçer
            if q is not None:
                puan.setdefault(q + k, []).append(o)
                break
    return puan[min(puan)] if puan else []

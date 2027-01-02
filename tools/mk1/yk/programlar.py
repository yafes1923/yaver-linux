"""Kurulu programlar: .desktop dosyalarından ad -> komut."""
from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path

from .goz import sade


def _giris(yazi: str) -> dict[str, str]:
    """[Desktop Entry] bölümünün anahtarları. configparser bütün dillerin satırlarını çözdüğünden açılışı ~1 sn geciktiriyordu."""
    d: dict[str, str] = {}
    icte = False
    for s in yazi.splitlines():
        if s.startswith("["):
            icte = s.strip() == "[Desktop Entry]"
        elif icte and "=" in s and s[0] not in "#; \t":
            k, v = s.split("=", 1)
            d[k.rstrip()] = v.strip()
    return d


class Programlar:
    def __init__(self) -> None:
        self.l: list[tuple[str, set[str], str]] = []  # kimlik, adlar, komut
        self.sinif: dict[str, str] = {}  # kimlik -> StartupWMClass
        self.gorunen: dict[str, set[str]] = {}  # kimlik -> ekranda görünen adlar (oneri kipinde izin yalnız bunlara bakar)
        self.tr_adlar: dict[str, set[str]] = {}  # kimlik -> Name/GenericName/Keywords (tr ve temel)
        self.tarayici: set[str] = set()  # web tarayıcılarının pencere sınıfları
        dil = (os.environ.get("LANG") or "tr").split("_")[0]
        gor = set()
        for k in [os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share"), *(os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")]:
            for f in sorted(Path(k, "applications").rglob("*.desktop")) if Path(k, "applications").is_dir() else ():
                if f.stem in gor:
                    continue
                gor.add(f.stem)
                try:
                    d = _giris(f.read_text(errors="replace"))
                except OSError:
                    continue
                if d.get("Type") != "Application" or d.get("Hidden") == "true" or not d.get("Exec") or d.get("Terminal") == "true":
                    continue
                ad = {sade(x) for x in (d.get(f"Name[{dil}]"), d.get("Name"), f.stem.split(".")[-1], Path(d["Exec"].split()[0]).name) if x}
                if d.get("StartupWMClass"):
                    self.sinif[f.stem] = sade(d["StartupWMClass"])
                kimlik = f.stem + ("\0" if d.get("NoDisplay") == "true" else "")
                self.gorunen[kimlik] = {sade(x) for x in (d.get(f"Name[{dil}]"), d.get("Name")) if x}
                tr_set = {sade(x) for x in (d.get(f"Name[{dil}]"), d.get("Name[tr]"), d.get("Name"), d.get(f"GenericName[{dil}]"), d.get("GenericName[tr]"), d.get("GenericName")) if x}
                for kw_alan in (f"Keywords[{dil}]", "Keywords[tr]", "Keywords"):
                    if kw := d.get(kw_alan):
                        tr_set |= {sade(x) for x in kw.split(";") if x.strip()}
                self.tr_adlar[kimlik] = tr_set
                if "WebBrowser" in (d.get("Categories") or ""):
                    self.tarayici |= {sade(x) for x in (f.stem, f.stem.split(".")[-1], d.get("StartupWMClass")) if x}
                self.l.append((kimlik, ad, d["Exec"]))

    def bul(self, ad: str, ayar: bool = False) -> tuple[str, str] | None:
        a = sade(ad)
        for uy in (lambda x: x == a, lambda x: x.startswith(a), lambda x: a in x, lambda x: x in a and len(x) > 3):
            u = [p for p in self.l if any(uy(x) for x in p[1]) and ayar == (p[2].startswith("systemsettings "))]
            if u:
                p = min(u, key=lambda p: ("\0" in p[0], len(p[0])))
                return p[0].rstrip("\0"), p[2]
        return None

    @staticmethod
    def ac(komut: str) -> subprocess.Popen:
        k = [x for x in shlex.split(komut) if not (len(x) == 2 and x[0] == "%")]
        return subprocess.Popen(k, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, cwd=str(Path.home()))

    @staticmethod
    def ac_klasor(komut: str, klasor: str) -> subprocess.Popen:
        exe = shlex.split(komut)[0]
        return subprocess.Popen([exe, "--", klasor], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, cwd=str(Path.home()))

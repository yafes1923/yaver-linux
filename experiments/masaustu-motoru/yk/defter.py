"""İşlem ve hata günlüğü. Her satır bir öncekinin özetini ve sıra numarasını taşır; son satırın yeri ayrıca `islem.uc` dosyasında durur. Aradan, baştan ya da sondan satır silinirse denetle() yakalar.
Sınır: aynı kullanıcıyla çalışan ve iki dosyayı da yeniden yazan bir program yakalanamaz.
Yazılan metin günlüğe girmez, özeti de girmez (kısa metnin özeti denenerek bulunur); yalnız uzunluğu girer. Yazılamayan günlük = yapılmayan iş (muhafiz.py)."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import time
import traceback
from pathlib import Path
from typing import Any

SINIR = 5_000_000
SIFIR = "0" * 64


def ozet(metin: str) -> dict[str, Any]:
    return {"uzunluk": len(metin)}


def _ozut(b: bytes) -> str:
    return hashlib.sha256(b.rstrip(b"\n")).hexdigest()


class Defter:
    def __init__(self, dizin: Path | str) -> None:
        self.dizin = Path(dizin)
        self.dizin.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.f, self.h, self.u = self._ac("islem.jsonl"), self._ac("hata.jsonl"), os.open(self.dizin / "islem.uc", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("bu günlüğü başka bir Muhafız kullanıyor") from None
        self.son, self.sira = SIFIR, 0
        self._sur()

    def _ac(self, ad: str):
        return os.fdopen(os.open(self.dizin / ad, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600), "ab+", buffering=0)

    def _sur(self) -> None:
        """Var olan günlüğün zincirini sürdürür. Bozukluk gizlenmez: günlüğe yazılır."""
        yol = self.dizin / "islem.jsonl"
        boy = yol.stat().st_size
        uc = os.pread(self.u, 200, 0).decode("ascii", "replace").split()
        if not boy:
            if len(uc) == 2 and uc[0].isdigit():
                self.sira, self.son = int(uc[0]), uc[1]
                self.yaz("uyarı", neden="önceki günlük yok ya da boşaltılmış")
            return
        self.f.seek(max(0, boy - 200_000))
        son = self.f.read().splitlines(keepends=True)[-1]
        self.son = _ozut(son)
        try:
            self.sira = int(json.loads(son)["sira"])
            yarim = not son.endswith(b"\n")
        except (ValueError, KeyError, TypeError):
            yarim = True
            self.sira = int(uc[0]) if len(uc) == 2 and uc[0].isdigit() else 0
        if yarim:
            if not son.endswith(b"\n"):
                self.f.write(b"\n")
            self.yaz("uyarı", neden="önceki günlüğün son satırı yarım", yarim=True)
        elif len(uc) == 2 and (int(uc[0]) if uc[0].isdigit() else -1, uc[1]) != (self.sira, self.son):
            self.yaz("uyarı", neden="önceki günlüğün sonu eksik ya da değişmiş")

    def yaz(self, tur: str, **k: Any) -> None:
        if os.fstat(self.f.fileno()).st_size > SINIR:
            os.replace(self.dizin / "islem.jsonl", self.dizin / f"islem-{time.strftime('%Y%m%d-%H%M%S')}-{self.sira}.jsonl")
            eski, self.f = self.f, self._ac("islem.jsonl")
            fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            eski.close()
        n = self.sira + 1
        b = json.dumps({"sira": n, "an": time.strftime("%Y-%m-%dT%H:%M:%S") + f".{int(time.time() * 1000) % 1000:03d}", "tur": tur, **k, "onceki": self.son}, ensure_ascii=False, default=str).encode("utf-8", "replace") + b"\n"
        yer = os.fstat(self.f.fileno()).st_size
        if self.f.write(b) != len(b):  # disk doldu: yarım satır bırakılmaz
            os.ftruncate(self.f.fileno(), yer)
            raise OSError(28, "günlük tam yazılamadı")
        self.sira, self.son = n, _ozut(b)
        os.pwrite(self.u, f"{n:012d} {self.son}\n".encode(), 0)

    def hata(self, nerede: str, e: BaseException | str) -> None:
        """Hata günlüğü en iyi çabayla: yazılamaması işi serbest bırakmaz, yalnız iz kalmaz."""
        try:
            if os.fstat(self.h.fileno()).st_size > SINIR:  # yalnız bir eski kopya tutulur
                os.replace(self.dizin / "hata.jsonl", self.dizin / "hata-eski.jsonl")
                self.h.close()
                self.h = self._ac("hata.jsonl")
            iz = "".join(traceback.format_exception(e))[-3000:] if isinstance(e, BaseException) else ""
            self.h.write(json.dumps({"an": time.strftime("%Y-%m-%dT%H:%M:%S"), "nerede": nerede, "hata": str(e)[:500], "iz": iz}, ensure_ascii=False).encode("utf-8", "replace") + b"\n")
        except (OSError, ValueError):
            pass


def denetle(dosya: Path | str) -> tuple[bool, int, str]:
    """Dosyayı ve ondan önceki bütün günlük dosyalarını denetler."""
    ilk, onceki = _denetle(Path(dosya))
    while ilk[0] and onceki:
        ad = onceki.name
        (tamam, _n, neden), onceki = _denetle(onceki)
        if not tamam:
            return False, ilk[1], f"{ad}: {neden}"
    return ilk


def _denetle(dosya: Path) -> tuple[tuple[bool, int, str], Path | None]:
    r = _bir(dosya, onceki := [])
    return r, onceki[0] if onceki else None


def _bir(dosya: Path, onceki: list[Path]) -> tuple[bool, int, str]:
    """(sağlam mı, satır sayısı, bozukluk ya da not). Kesintide yarım kalmış ve sonradan bildirilmiş satır bozukluk değildir; notta yazar."""
    yol = Path(dosya)
    son, sira, n, yarim, not_ = None, None, 0, "", ""
    for l in yol.read_bytes().splitlines():
        n += 1
        try:
            d = json.loads(l)
            assert isinstance(d, dict)
        except (ValueError, AssertionError):
            if yarim:
                return False, n, "okunamayan satır"
            yarim = _ozut(l)
            continue
        if yarim:
            if d.get("yarim") is not True or d.get("onceki") != yarim:
                return False, n - 1, "okunamayan satır"
            not_, yarim = f"{n - 1}. satır yarım kalmış (kesinti, bildirilmiş)", ""
        elif son is None:
            if d.get("sira") == 1:
                if d.get("onceki") != SIFIR:
                    return False, n, "baş satır eksik ya da bozuk"
            elif type(d.get("sira")) is int:  # sürdürülen günlük: önceki dosya durmalı ve son satırı tutmalı
                l0 = list(yol.parent.glob(f"islem-*-{d['sira'] - 1}.jsonl"))
                if not l0 or _ozut((l0[0].read_bytes().splitlines() or [b""])[-1]) != d.get("onceki"):
                    return False, n, "baş satır eksik ya da önceki günlük dosyası yok"
                onceki.append(l0[0])
        elif d.get("onceki") != son or d.get("sira") != sira + 1:
            return False, n, "zincir kopuk"
        son, sira = _ozut(l), d.get("sira")
        if type(sira) is not int:
            return False, n, "sıra numarası yok"
        if d.get("tur") == "uyarı" and not d.get("yarim"):
            return False, n, str(d.get("neden"))
    if yarim:
        return False, n, "okunamayan satır"
    uc = yol.with_name("islem.uc")
    if yol.name == "islem.jsonl" and uc.exists() and (u := uc.read_text().split()) and (len(u) != 2 or [str(int(u[0])), u[1]] != [str(sira or 0), son or SIFIR]):
        return False, n, "günlüğün sonu eksik"
    return True, n, not_

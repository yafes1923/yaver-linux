"""Motorun modele açılan ucu: Muhafız'daki aracıya (vekil.py) metin verir, yanıtı satır satır alır."""
from __future__ import annotations

import time
from typing import Any, Iterator

from .hat import Bozuk, Hat, paket


class ModelHatasi(Exception):
    pass


class Model:
    def __init__(self, s: Any, sure: float = 90.0) -> None:
        self.s, self.h, self.sure, self.n, self.acik = s, Hat(s), sure, 0, False

    def _yolla(self, **d: Any) -> None:
        try:
            self.s.sendall(paket(d))
        except OSError as e:
            raise ModelHatasi(f"model hattı kapandı ({type(e).__name__})") from None

    def _al(self, sn: float) -> dict[str, Any]:
        try:
            d = self.h.bekle(max(.01, sn))
        except TimeoutError:
            raise
        except (OSError, Bozuk) as e:
            raise ModelHatasi(f"model hattı kapandı ({type(e).__name__})") from None
        if d is None or d.get("kapandi"):
            raise ModelHatasi(f"model hattı kapandı {(d or {}).get('hata', '')}".strip())
        return d

    def _dek(self, ne: str, sn: float) -> Any:
        son = time.monotonic() + sn
        try:
            while ne not in (d := self._al(son - time.monotonic())):
                pass
        except TimeoutError:
            raise ModelHatasi(f"model hattı yanıt vermedi ({ne})") from None
        return d[ne]

    def hazir(self) -> None:
        self._dek("hazir", 180)

    def yeni(self) -> None:
        self._yolla(yeni=1)
        self._dek("yeni", 140)
        self.acik = False

    def sor(self, metin: str, resim: str | None = None) -> Iterator[str]:
        self.n += 1
        son = time.monotonic() + self.sure
        self._yolla(sor=self.n, metin=metin, resim=resim)
        self.acik, tampon = True, ""
        while True:
            try:
                d = self._al(son - time.monotonic())
            except TimeoutError:
                self.kes()
                raise ModelHatasi("model süresi doldu") from None
            if d.get("n") != self.n:
                continue
            if d.get("son"):
                self.acik = False
                if d.get("hata"):
                    raise ModelHatasi(str(d["hata"]))
                break
            tampon += str(d.get("p") or "")
            while "\n" in tampon:
                s, tampon = tampon.split("\n", 1)
                yield s
        if tampon.strip():
            yield tampon

    def kes(self) -> bool:
        """Süren yanıtı bırakır. False: konuşma yenilendi, her şey baştan anlatılmalı."""
        if not self.acik:
            return True
        self.acik = False
        self._yolla(kes=1)
        return self._dek("kesildi", 150) is True

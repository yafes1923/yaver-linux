"""Satır satır JSON taşıyan hat. Satırın ve tamponun boyu sınırlıdır; sınırı aşan ya da çözülemeyen satır Bozuk'tur."""
from __future__ import annotations

import json
import os
import select
import socket
import time
from typing import Any


class Bozuk(Exception):
    """Karşı taraf kurala uymuyor."""


class Hat:
    def __init__(self, fd: int | socket.socket, sinir: int = 256_000, kati: bool = True) -> None:
        self.s = fd if isinstance(fd, socket.socket) else None
        self.fd = fd.fileno() if self.s else fd
        self.sinir, self.kati, self.t, self.kapali = sinir, kati, b"", False

    def oku(self) -> None:
        """Gelmiş olanı alır (select'ten sonra beklemez)."""
        try:
            b = self.s.recv(1 << 16) if self.s else os.read(self.fd, 1 << 16)
        except (BlockingIOError, TimeoutError):
            return
        except OSError:
            b = b""
        self.kapali |= not b
        self.t += b
        if len(self.t) > self.sinir and b"\n" not in self.t:
            raise Bozuk("satır çok uzun")

    def satir(self) -> dict[str, Any] | None:
        while b"\n" in self.t:
            l, self.t = self.t.split(b"\n", 1)
            try:
                d = json.loads(l)
            except (ValueError, RecursionError):
                d = None
            if isinstance(d, dict):
                return d
            if self.kati:
                raise Bozuk("çözülemeyen satır")
        return None

    def bekle(self, sure: float | None = None) -> dict[str, Any] | None:
        """Bir satır gelene dek. Hat kapanırsa None; süre dolarsa TimeoutError."""
        son = None if sure is None else time.monotonic() + sure
        while (d := self.satir()) is None:
            if self.kapali:
                return None
            k = None if son is None else son - time.monotonic()
            if k is not None and k <= 0 or not select.select([self.fd], [], [], k)[0]:
                raise TimeoutError
            self.oku()
        return d


def paket(d: dict[str, Any]) -> bytes:
    return (json.dumps(d, ensure_ascii=True, default=str) + "\n").encode()

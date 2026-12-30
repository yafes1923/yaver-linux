"""Rust çekirdeğiyle konuşan ince katman. Yalnız Muhafız süreci açar."""
from __future__ import annotations

import json
import select
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

IKILI = Path(__file__).parents[1] / "rust/target/release/yk-cekirdek"  # ortam değişkeniyle değiştirilemez


class Hata(Exception):
    """Çekirdeğin geri çevirdiği ya da yapamadığı iş."""

    def __init__(self, ileti: str, basis: int | None = None) -> None:
        super().__init__(ileti)
        self.basis = basis


class Cekirdek:
    def __init__(self, kayit=None) -> None:
        self._no, self._kilit, self.kayit = 0, threading.Lock(), kayit
        self._ac()

    def _ac(self) -> None:
        # Boru değil yuva çifti: borunun ucu /proc/…/fd üzerinden aynı kullanıcının başka bir programınca açılıp içine komut yazılabilirdi, yuva açılamaz
        a, b = socket.socketpair()
        with b:
            self.p = subprocess.Popen([str(IKILI)], stdin=b, stdout=b)
        self.hat, self.oku = a, a.makefile("r", encoding="utf-8", newline="\n")
        self.sor("ac")

    def ham(self, is_: str, **a: Any) -> str:
        """Yanıt satırı, çözülmeden. Hata ise Hata yükseltir."""
        if self.p.poll() is not None and is_ != "ac":  # çöktü ya da KWin yeniden başladı: yeni çekirdek, ama yarım kalan iş yinelenmez
            self._ac()
        with self._kilit:
            self._no += 1
            t = time.monotonic()
            try:
                self.hat.sendall((json.dumps({"no": self._no, "is": is_, **a}, ensure_ascii=False) + "\n").encode())
                if not select.select([self.hat], [], [], 20)[0]:  # her soruya bir satır: tamponda artık satır olmaz
                    self.p.kill()
                    raise Hata("çekirdek 20 sn yanıt vermedi, kapatıldı")
                y = self.oku.readline()
            except (OSError, ValueError) as e:
                raise Hata(f"çekirdek kapandı: {e}") from None
        hata = ""
        basis: int | None = None
        if f'"no":{self._no},' not in y[:80] or '"hata":' in y[:4000] or '"tamam":' not in y or not y.endswith("\n"):  # çözmek yalnız gerekince
            try:
                d = json.loads(y or "{}")
            except ValueError:
                d = {}
            if "tamam" not in d or d.get("no") != self._no:
                hata = str(d.get("hata") or "çekirdek yanıt vermedi")
                if type(d.get("basis")) is int:
                    basis = d["basis"]
        if self.kayit:
            self.kayit(is_, t, time.monotonic(), hata)
        if hata:
            raise Hata(hata, basis=basis)
        return y

    def sor(self, is_: str, **a: Any) -> Any:
        return json.loads(self.ham(is_, **a))["tamam"]

    def kapat(self) -> None:
        try:
            self.hat.shutdown(socket.SHUT_RDWR)
            self.p.wait(3)
        except (OSError, subprocess.TimeoutExpired):
            self.p.kill()

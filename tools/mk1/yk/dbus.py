"""Küçük D-Bus istemcisi: çok sayıda soruyu tek seferde yollar, yanıtları sonra toplar (`cok`). Sinyal ve gelen çağrı kendi ipliğinde işlenir."""
from __future__ import annotations

import os
import re
import socket
import struct
import threading
from array import array
from typing import Any, Callable

BOY = {"y": 1, "b": 4, "n": 2, "q": 2, "i": 4, "u": 4, "x": 8, "t": 8, "d": 8, "h": 4, "s": 4, "o": 4, "g": 1, "v": 1, "a": 4, "(": 8, "{": 8}
SAYI = {"y": "<B", "n": "<h", "q": "<H", "i": "<i", "u": "<I", "x": "<q", "t": "<Q", "d": "<d", "h": "<I", "b": "<I"}
PAKET = {k: struct.Struct(v) for k, v in SAYI.items()}
U = PAKET["u"]


class Hata(Exception):
    """Karşı tarafın hatası, kopan bağlantı ya da süre."""


_bolunmus: dict[str, tuple[str, ...]] = {}


def bol(imza: str) -> tuple[str, ...]:
    """"a(so)u" -> ("a(so)", "u")"""
    if (var := _bolunmus.get(imza)) is not None:
        return var
    out, i = [], 0
    while i < len(imza):
        j = i
        while imza[j] == "a":
            j += 1
        if imza[j] in "({":
            d = 0
            while True:
                d += (imza[j] in "({") - (imza[j] in ")}")
                if not d:
                    break
                j += 1
        out.append(imza[i:j + 1])
        i = j + 1
    _bolunmus[imza] = tuple(out)
    return _bolunmus[imza]


class V:
    """Türü yazılı değer: V("u", 3)"""
    __slots__ = ("imza", "deger")

    def __init__(self, imza: str, deger: Any):
        self.imza, self.deger = imza, deger


def yaz(b: bytearray, t: str, v: Any) -> None:
    k = t[0]
    if n := -len(b) % BOY[k]:
        b.extend(bytes(n))
    if k in "so":
        s = str(v).encode()
        b += U.pack(len(s)) + s + b"\0"
    elif k == "b":
        b += U.pack(bool(v))
    elif k in PAKET:
        b += PAKET[k].pack(v)
    elif k == "g":
        s = v.encode()
        b += bytes((len(s),)) + s + b"\0"
    elif k == "v":
        yaz(b, "g", v.imza)
        yaz(b, v.imza, v.deger)
    elif k == "a":
        yer, ic = len(b), t[1:]
        b += b"\0\0\0\0"
        if n := -len(b) % BOY[ic[0]]:
            b.extend(bytes(n))
        bas = len(b)
        for x in v.items() if ic[0] == "{" else v:
            yaz(b, ic, x)
        U.pack_into(b, yer, len(b) - bas)
    else:
        for u, x in zip(bol(t[1:-1]), v, strict=True):
            yaz(b, u, x)


def oku(b: bytes, i: int, t: str) -> tuple[Any, int]:
    k = t[0]
    i += -i % BOY[k]
    if k in "so":
        n = U.unpack_from(b, i)[0]
        return b[i + 4:i + 4 + n].decode("utf-8", "replace"), i + 5 + n
    if k == "b":
        return bool(U.unpack_from(b, i)[0]), i + 4
    if k in PAKET:
        return PAKET[k].unpack_from(b, i)[0], i + BOY[k]
    if k == "g":
        n = b[i]
        return b[i + 1:i + 1 + n].decode(), i + 2 + n
    if k == "v":
        s, i = oku(b, i, "g")
        return oku(b, i, s)
    if k == "a":
        n, ic = U.unpack_from(b, i)[0], t[1:]
        i += 4
        i += -i % BOY[ic[0]]
        son = i + n
        if ic == "y":
            return bytes(b[i:son]), son
        out: list[Any] = []
        while i < son:
            x, i = oku(b, i, ic)
            out.append(x)
        return (dict(out) if ic[0] == "{" else out), son
    out = []
    for u in bol(t[1:-1]):
        x, i = oku(b, i, u)
        out.append(x)
    return tuple(out), i


class Ileti:
    __slots__ = ("tur", "no", "alan", "ham", "bas", "fd")

    def __init__(self, tur: int, no: int, alan: dict[int, Any], ham: bytes, bas: int):
        self.tur, self.no, self.alan, self.ham, self.bas, self.fd = tur, no, alan, ham, bas, []

    yol = property(lambda s: s.alan.get(1, ""))
    arayuz = property(lambda s: s.alan.get(2, ""))
    uye = property(lambda s: s.alan.get(3, ""))
    gonderen = property(lambda s: s.alan.get(7, ""))

    def govde(self) -> list[Any]:
        i, out = self.bas, []
        for t in bol(self.alan.get(8, "")):
            x, i = oku(self.ham, i, t)
            out.append(x)
        return out


class Soz:
    """Beklenen yanıt."""
    __slots__ = ("olay", "ileti")

    def __init__(self) -> None:
        self.olay, self.ileti = threading.Event(), None


class Yol:
    """Bir D-Bus bağlantısı."""

    def __init__(self, adres: str, selam: bool = True):
        self._bagla(adres)
        self._no, self._kilit, self._bekleyen = 0, threading.Lock(), {}
        self.sinyal: list[Callable[[Ileti], None]] = []
        self.cagri: Callable[[Ileti], None] | None = None  # bize gelen çağrılar
        self.koptu = False
        threading.Thread(target=self._dinle, name="yk-dbus", daemon=True).start()
        self.ad = self.sor("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "Hello")[0] if selam else ""

    def _bagla(self, adres: str) -> None:
        son: Exception | None = None
        for a in adres.split(";"):
            tur, _, geri = a.partition(":")
            p = dict(x.split("=", 1) for x in geri.split(",") if "=" in x)
            if tur != "unix" or not (p.get("path") or p.get("abstract")):
                continue
            yer = re.sub(r"%([0-9a-fA-F]{2})", lambda m: chr(int(m[1], 16)), p.get("path") or "\0" + p["abstract"])
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
            try:
                s.settimeout(3)
                s.connect(yer)
                s.sendall(b"\0AUTH EXTERNAL " + str(os.getuid()).encode().hex().encode() + b"\r\nNEGOTIATE_UNIX_FD\r\nBEGIN\r\n")
                al = b""
                while al.count(b"\r\n") < 2:
                    if not (x := s.recv(1)):
                        raise Hata("D-Bus kapıyı açmadı")
                    al += x
                if not al.startswith(b"OK"):
                    raise Hata("D-Bus kimliği kabul etmedi")
                s.settimeout(None)
                self._s = s
                return
            except (OSError, Hata) as e:
                son = e
                s.close()
        raise Hata(f"D-Bus bağlanamadı: {son}")

    def _ileti(self, tur: int, alan: list[tuple[int, V]], imza: str, deger: tuple, bayrak: int = 0) -> tuple[int, bytes]:
        govde = bytearray()
        for t, v in zip(bol(imza), deger, strict=True):
            yaz(govde, t, v)
        if imza:
            alan = [*alan, (8, V("g", imza))]
        self._no = self._no % 0xFFFFFFF0 + 1
        b = bytearray(struct.pack("<cBBBII", b"l", tur, bayrak, 1, len(govde), self._no))
        yaz(b, "a(yv)", alan)
        b.extend(bytes(-len(b) % 8))
        return self._no, bytes(b + govde)

    def cok(self, sorular: list[tuple], sure: float = 1.5) -> list[Any]:
        """[(ad, yol, arayüz, üye, imza, değerler)] -> her birinin yanıt gövdesi; yanıtsız ya da hatalı olanın yeri None."""
        import time
        if self.koptu:
            return [None] * len(sorular)
        sozler, ham = [], bytearray()
        with self._kilit:
            for ad, yol, ara, uye, *son in sorular:
                no, b = self._ileti(1, [(1, V("o", yol)), (2, V("s", ara)), (3, V("s", uye)), (6, V("s", ad))], son[0] if son else "", son[1] if son else ())
                self._bekleyen[no] = s = Soz()
                sozler.append((no, s))
                ham += b
            try:
                self._s.sendall(ham)
            except OSError:
                self.koptu = True
        son_an, out = time.monotonic() + sure, []
        for no, s in sozler:
            tamam = s.olay.wait(max(0, son_an - time.monotonic())) and s.ileti is not None and s.ileti.tur == 2
            if not tamam:
                self._bekleyen.pop(no, None)
            out.append(s.ileti.govde() if tamam else None)
        return out

    def sor(self, ad: str, yol: str, ara: str, uye: str, imza: str = "", *deger: Any, sure: float = 3.0, fd: list[int] | None = None, tam: bool = False) -> Any:
        """Tek soru. Hata yanıtı `Hata` olur. fd: birlikte yollanan dosya tanıtıcıları."""
        with self._kilit:
            alan = [(1, V("o", yol)), (2, V("s", ara)), (3, V("s", uye)), (6, V("s", ad))]
            if fd:
                alan.append((9, V("u", len(fd))))
            no, b = self._ileti(1, alan, imza, deger)
            self._bekleyen[no] = s = Soz()
            if fd:
                n = self._s.sendmsg([b], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array("i", fd))])
                b = b[n:]
            self._s.sendall(b)
        if not s.olay.wait(sure):
            self._bekleyen.pop(no, None)
            raise Hata(f"{uye}: {sure:g} sn yanıt yok")
        if s.ileti is None:
            raise Hata(f"{uye}: bağlantı koptu")
        if s.ileti.tur == 3:
            raise Hata(f"{uye}: {s.ileti.alan.get(4, '')} {str((s.ileti.govde() or [''])[0])[:200]}")
        return s.ileti if tam else s.ileti.govde()

    def yanitla(self, m: Ileti, imza: str = "", *deger: Any) -> None:
        with self._kilit:
            _no, b = self._ileti(2, [(5, V("u", m.no)), (6, V("s", m.gonderen))], imza, deger, 1)
            self._s.sendall(b)

    def _dinle(self) -> None:
        tampon, fdler = bytearray(), []
        try:
            while True:
                x, ek, _b, _a = self._s.recvmsg(1 << 16, socket.CMSG_SPACE(16 * 4))
                for duzey, tur, veri in ek:
                    if duzey == socket.SOL_SOCKET and tur == socket.SCM_RIGHTS:
                        d = array("i")
                        d.frombytes(veri[:len(veri) - len(veri) % 4])
                        fdler += d
                if not x:
                    break
                tampon += x
                yer = 0
                while len(tampon) - yer >= 16:
                    govde, no, alanlar = struct.unpack_from("<III", tampon, yer + 4)
                    bas = 16 + alanlar + -alanlar % 8
                    if len(tampon) - yer < bas + govde:
                        break
                    ham = bytes(tampon[yer:yer + bas + govde])
                    yer += bas + govde
                    m = Ileti(ham[1], no, dict(oku(ham, 12, "a(yv)")[0]), ham, bas)
                    if n := m.alan.get(9, 0):
                        m.fd, fdler = fdler[:n], fdler[n:]
                    if m.tur in (2, 3):
                        if (s := self._bekleyen.pop(m.alan.get(5), None)) is not None:
                            s.ileti = m
                            s.olay.set()
                    elif m.tur == 4:
                        for f in self.sinyal:
                            f(m)
                    elif m.tur == 1 and self.cagri is not None:
                        self.cagri(m)
                del tampon[:yer]
        except OSError:
            pass
        self.koptu = True
        for s in list(self._bekleyen.values()):
            s.olay.set()


def oturum() -> Yol:
    return Yol(os.environ.get("DBUS_SESSION_BUS_ADDRESS") or f"unix:path={os.environ.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}')}/bus")


def erisilebilirlik(y: Yol) -> Yol:
    return Yol(y.sor("org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress")[0])

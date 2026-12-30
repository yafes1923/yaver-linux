"""Onay penceresi (rust/src/onay.rs) ile konuşan taraf. Yalnız Muhafız süreci kullanır.

Evet ancak şunların hepsi doğruysa evettir: pencereyi Muhafız'ın kendisi açtı, yanıt o sürecin hattından geldi, sorunun numarasını ve özetini taşıyor, pencere KWin'in listesinde
o süreç numarasıyla ve üstünde hiçbir pencere olmadan duruyor, süre dolmadı. Eksik, bozuk, geç ya da hiç gelmeyen her yanıt hayırdır."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Callable

from .hat import Bozuk, Hat

IKILI = Path(__file__).parents[1] / "rust/target/release/yk-onay"  # ortam değişkeniyle değiştirilemez
AYRAC = "\x1f"  # sorunun parçaları arasında; ekrandan gelen yazıda bulunamaz (kapi.temiz denetim harflerini atar)
CEVRE = ("Yakındaki düğmeler: ", "Penceredeki yazılar", "Ekranın son satırları: ")  # yalnız bağlam; bunların dışında kalan her satır bütünüyle görünmek zorunda
KESIK = "gösterilmedi)"


class Soru(str):
    """Sorunun düz yazısı (günlük, ev sahibi, sınama) ve pencerede gösterilecek alanları."""
    alan: dict[str, Any] = {}


def ozet(b: bytes) -> str:
    h = 0xCBF29CE484222325
    for x in b:
        h = ((h ^ x) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return f"{h:016x}"


def soru(sor: str, ek: str, alan: dict[str, Any]) -> Soru:
    s = Soru((sor + (f" | {ek}" if ek else "")).replace(AYRAC, " | "))
    l = [x for x in ek.split(AYRAC) if x and not x.startswith("Pencere: ")]
    s.alan = {**alan, "neden": sor, "onemli": [x for x in l if not x.startswith(CEVRE)], "ek": [x for x in l if x.startswith(CEVRE)]}
    if any(KESIK in str(x) for x in (s.alan.get("is"), s.alan.get("dosya"), *s.alan["onemli"])):
        s.alan["eksik"] = True  # kısaltılmış bir işe evet denemez
    return s


class Pencere:
    """Tek sorunun penceresi. `durum`: çekirdekten KWin'in o anki pencere listesi."""

    def __init__(self, s: Soru, no: int, sure: float, durum: Callable[[], dict[str, Any]], komut: list[str] | None = None) -> None:
        satir = json.dumps({"no": no, "sure": sure, **s.alan}, ensure_ascii=False)
        self.no, self.ozet, self.durum, self.gorundu, self.ortuldu = no, ozet(satir.encode()), durum, None, False
        ort = {k: v for k, v in os.environ.items() if k in ("WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "HOME", "LANG")}  # LD_PRELOAD ve benzeri geçmez
        self.p = subprocess.Popen(komut or [str(IKILI)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=ort, cwd="/")
        assert self.p.stdin and self.p.stdout
        self.hat = Hat(self.p.stdout.fileno(), kati=True)
        self.fd = self.hat.fd
        try:
            self.p.stdin.write(satir.encode() + b"\n")
            self.p.stdin.flush()
        except OSError:
            pass  # hemen kapandı: hat boş biter, hayır

    def yeri(self) -> dict[str, Any] | None:
        """Pencere KWin'in listesinde, görünür ve üstü açık mı."""
        l = self.durum().get("liste") or []
        i = next((i for i, p in enumerate(l) if p.get("pid") == self.p.pid), None)
        if i is None or self.gorundu is None:
            return None
        w = l[i]
        if w.get("kucuk") or w.get("burada") is False or abs(w["en"] - self.gorundu["en"]) > 1 or abs(w["boy"] - self.gorundu["boy"]) > 1:
            return None
        for p in l[i + 1:]:  # KWin'in sırası: sonra gelen üsttedir
            if not p.get("kucuk") and p.get("burada") is not False and p["x"] < w["x"] + w["en"] and w["x"] < p["x"] + p["en"] and p["y"] < w["y"] + w["boy"] and w["y"] < p["y"] + p["boy"]:
                return None
        return w

    def oku(self) -> tuple[bool, str] | None:
        try:
            return self._oku()
        except Bozuk as e:
            return False, f"onay penceresinin yanıtı okunamadı ({e})"

    def _oku(self) -> tuple[bool, str] | None:
        """Hatta gelmiş olan. Yanıt yoksa None; (evet mi, neden)."""
        self.hat.oku()
        while (d := self.hat.satir()) is not None:
            if type(d.get("no")) is not int or d["no"] != self.no or d.get("ozet") != self.ozet:
                return False, "onay penceresi başka bir soruyu yanıtladı"
            if d.get("gorundu") is True and self.gorundu is None and all(type(d.get(k)) is int and d[k] > 0 for k in ("en", "boy")):
                self.gorundu = d
            elif "yanit" in d:
                if d["yanit"] is not True:
                    return False, str(d.get("neden") or "hayır")[:200]
                if self.gorundu is None or self.gorundu.get("tam") is not True:
                    return False, "onay penceresi bütünüyle gösterilmeden yanıt geldi"
                if self.yeri() is None:
                    return False, "onay penceresinin üstünde başka bir pencere vardı ya da pencere ekranda değildi"
                return True, "evet"
            else:
                return False, "onay penceresinden tanınmayan ileti"
        return (False, "onay penceresi yanıtsız kapandı") if self.hat.kapali else None

    def kapat(self) -> None:
        assert self.p.stdin and self.p.stdout
        try:
            self.p.stdin.close()  # pencere hattın kapanmasıyla kendini kapatır
        except OSError:
            pass
        try:
            self.p.wait(1)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()
        self.p.stdout.close()

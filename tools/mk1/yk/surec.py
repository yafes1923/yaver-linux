"""Süreçler. Ev sahibi (kullanıcı arayüzü) yalnız Muhafız'ı başlatır; Muhafız çekirdeği ve motoru açar.

  ev sahibi ──stdin/stdout──> MUHAFIZ ──stdin/stdout──> çekirdek (Rust) ──> KDE
                                 │  ├─ vekil ──> model hattı (agy)
                                 │  └─ onay penceresi (her soru için ayrı süreç)
                                 └──iki soket çifti (iş, model metni)──> MOTOR (kafeste)

Ev sahibinden: {"gorev","metin"} {"yeni":1} {"dur":1} {"kapat":1}
Ev sahibine:   {"hazir"} {"onay","no","sure"} {"onay_gorundu"} {"onay_bitti","yanit","neden"} {"is_",…} {"adim"} {"sonuc",…}
Motorla: her ileti görev numarası taşır ve yanıt bekler; motor yanıt almadan ikinci ileti yollarsa hat kapatılır. Bu yüzden kuyrukta bekleyen iş olamaz, "dur"dan sonra yürüyecek bir şey kalmaz.
Motorun hattından onay, görev ya da durdurma iletisi kabul edilmez.
Onay yalnız Muhafız'ın kendi açtığı pencereden gelir (pencere.py). Ev sahibine giden "onay" bilgidir; onun yolladığı "yanit" hiçbir şeyi onaylamaz."""
from __future__ import annotations

import argparse
import ctypes
import ctypes
import os
import resource
import select
import signal
import socket
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Any

from .cekirdek import Cekirdek, Hata
from .hat import Bozuk, Hat, paket
from .muhafiz import Ham, Kopar, Muhafiz, Red, saat
from .pencere import Pencere, Soru

ESKI = 5.0       # bu kadar saniye önce istenmiş iş artık yapılmaz (Muhafız durdurulup sürdürülmüşse)
KAPANIS = 20.0   # "dur"dan sonra motor bu sürede görevi bırakmazsa hat kapatılır
TUR = {"oku": "okuma", "durum": "okuma", "metin": "okuma", "tek": "okuma", "resim": "okuma", "bekle": "bekleme"}
DURUM = ("bitti", "sordu", "reddedildi", "yarım", "hata")


def ana_olurse_ol() -> None:
    ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0)


def motor_siniri() -> None:
    ana_olurse_ol()
    for k, v in ((resource.RLIMIT_AS, 700 << 20), (resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, 1 << 20)):
        resource.setrlimit(k, (v, v))


class _Onay:
    def __init__(self, f, sure: float) -> None:
        self.f, self.sure = f, sure

    def __call__(self, soru: str) -> bool:
        return self.f(soru)


class Surec:
    PENCERE: list[str] | None = None  # yalnız sınama kodu değiştirir (testler/pencereli.py); komut satırından ve ortamdan ayarlanamaz

    def __init__(self, a: argparse.Namespace) -> None:
        self.ev, self.cik = Hat(0, kati=False), os.dup(1)
        os.dup2(2, 1)  # yanlışlıkla yazılan bir şey ev sahibinin hattına karışmasın
        self.sure, self.no, self.bekleyen = a.sure, 0, []
        self.g, self.mesgul, self.bitis = 0, "", 0.0  # görev no; motorun şu an yaptığı ("açılış", "görev", "yeni", ""); dur'dan sonraki son an
        from concurrent.futures import ThreadPoolExecutor
        from .defter import Defter
        from .hakem import Hakem
        from .muhafiz import yasak_listesi
        from .programlar import Programlar
        from .vekil import Vekil
        self.defter = Defter(a.kayit)
        self.m: Muhafiz | None = None  # kurulana dek hiçbir iş ve model sorusu geçmez
        try:  # sıra: motor (iplik açılmadan çatallanır), model hattı, sonra çekirdek ve program listesi; hepsi bir arada hazırlanır
            (biz, onun), (mbiz, monun) = socket.socketpair(), socket.socketpair()
            iz = os.open(Path(a.kayit) / "motor-hata.log", os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)  # motor uçbirime yazamaz; boyu sınırlı
            self.motor = subprocess.Popen([sys.executable, "-m", "yk.surec", "motor", str(onun.fileno()), str(monun.fileno())], stdin=subprocess.DEVNULL, stdout=iz, stderr=iz, pass_fds=(onun.fileno(), monun.fileno()),
                                          env={k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "LC_ALL", "PYTHONPATH")}, cwd=str(Path(__file__).parents[1]), preexec_fn=motor_siniri)
            os.close(iz)
            onun.close()
            monun.close()
            self.v = Vekil(a.model_hatti, a.model, mbiz, lambda: self.m is not None and self.m.istek is not None and not self.m.durdu, lambda: self.m.son_resim if self.m else "", lambda tur, **k: self.defter.hata(tur, str(k)))
            with ThreadPoolExecutor(1) as h:
                prog = h.submit(Programlar)
                self.c = Cekirdek(lambda is_, b, s, hata: self.yolla(is_=is_, tur=TUR.get(is_, "eylem"), b=b, s=s, hata=hata))
            self.m = Muhafiz(self.c, _Onay(self.onay, a.sure), self.defter, prog.result(), yasakli=yasak_listesi(a.yasak), kip=getattr(a, "kip", "oneri"), hakem=Hakem(self.v.hakem_sor))
            self.defter.yaz("kip ayarlandı", kip=self.m.kip)
            self.m.canli = self.canli
        except BaseException as e:
            self.defter.hata("açılış", e)
            for x in ("motor", "v"):  # yarım açılıştan süreç kalmasın
                if (y := getattr(self, x, None)) is not None:
                    (y.kill if x == "motor" else y.kapat)()
            raise
        self.s = biz
        self.s.settimeout(5)  # motor yanıtını okumuyorsa beklenmez
        self.hat = Hat(biz)
        self.mesgul = "açılış"

    # --- ev sahibi ---
    def yolla(self, **k: Any) -> None:
        import json
        b = (json.dumps(k, ensure_ascii=False, default=str) + "\n").encode("utf-8", "replace")
        while b:
            b = b[os.write(self.cik, b):]

    def _evden(self, sn: float = 0) -> None:
        """Ev sahibinden gelmiş her şeyi alır. "dur" ve kopma hemen işler, gerisi sıraya girer."""
        while not self.ev.kapali and select.select([self.ev.fd], [], [], sn)[0]:
            sn = 0
            self.ev.oku()
            while (d := self.ev.satir()) is not None:
                if d.get("dur"):
                    if self.m.istek is not None and not self.m.durdu:
                        self.m.durdur()
                        self.v.durdur()
                        self.bitis = time.monotonic() + KAPANIS
                    self.bekleyen = [x for x in self.bekleyen if "gorev" not in x]  # sırada bekleyen görev de durur
                elif "yanit" in d:  # yanıt yalnız onay penceresinden gelir
                    self.defter.yaz("ev sahibinin yanıtı sayılmadı")
                elif len(self.bekleyen) < 16:
                    self.bekleyen.append(d)

    def canli(self) -> None:
        """Muhafız, çekirdeğe giden her işten hemen önce çağırır."""
        self._evden()
        if self.ev.kapali:
            raise Red("kopuk", "kullanıcı arayüzüyle bağlantı koptu")
        if any(d.get("kapat") for d in self.bekleyen):
            raise Red("kopuk", "program kapanıyor")

    def onay(self, soru: str) -> bool:
        """Soruyu onay penceresinde gösterir. Süre dolarsa, pencere kapanırsa, ev sahibi ya da motor koparsa evet sayılmaz. Motordan bu sırada gelen her ileti kural dışıdır."""
        self.canli()
        self.no += 1
        no, bas = self.no, saat()
        self.yolla(onay=str(soru), no=no, sure=self.sure)
        evet, neden, gor, pn, ilk = False, "", False, None, 0.0
        try:
            try:
                pn = Pencere(soru if isinstance(soru, Soru) else Soru(soru), no, self.sure, lambda: self.c.sor("durum"), self.PENCERE)
            except OSError as e:
                raise Red("reddedildi", f"onay penceresi açılamadı ({type(e).__name__})") from None
            while True:
                kalan = self.sure - (saat() - bas)
                if kalan <= 0:
                    raise Red("zaman", f"onay {self.sure:g} saniyede gelmedi")
                h, _, _ = select.select([self.ev.fd, self.hat.fd, pn.fd], [], [], min(kalan, .02 if pn.gorundu and not gor else .1))
                if self.hat.fd in h:
                    self.hat.oku()
                    if self.hat.t:
                        raise Kopar("soru açıkken motordan ileti geldi")
                    if self.hat.kapali:
                        raise Red("kopuk", "motor koptu")
                self.canli()
                if self.m.durdu:
                    raise Red("durduruldu", "kullanıcı durdurdu")
                y = pn.oku() if pn.fd in h else None
                if pn.gorundu and not gor:  # KWin'in listesine birkaç ms sonra girer
                    ilk = ilk or saat()
                    yer = pn.yeri()
                    if yer or y is not None or saat() - ilk > .5:
                        gor = True
                        self.yolla(onay_gorundu=no, ms=round(1000 * (ilk - bas)), yer=yer, dugme={k: pn.gorundu.get(k) for k in ("evet", "hayir", "kapat")})
                if gor and y is None and pn.yeri() is None:  # kısa süre örtülüp açılan pencerede okunan yazı bizimki olmayabilir
                    raise Red("reddedildi", "onay penceresinin üstüne başka bir pencere geldi, soru geçersiz")
                if pn.fd in h:
                    if y is not None:
                        if y[0] and saat() - bas > self.sure:
                            raise Red("zaman", f"onay {self.sure:g} saniyede gelmedi")
                        evet, neden = y
                        if neden == "süre":
                            raise Red("zaman", f"onay {self.sure:g} saniyede gelmedi")
                        if neden not in ("evet", "hayır", "kapatıldı"):  # bozuk pencere: kullanıcının yanıtı değil, yine de hayır
                            self.defter.hata("onay penceresi", neden)
                        return evet
        except (Red, Kopar) as e:
            neden = neden or str(e)
            raise
        finally:
            if pn is not None:
                pn.kapat()
                son = time.monotonic() + 1  # pencere listeden çıkmadan işe geçilirse "üstünde başka pencere var" denir
                while evet and time.monotonic() < son and any(p.get("pid") == pn.p.pid for p in self.c.sor("durum")["liste"]):
                    time.sleep(.01)
            self.defter.yaz("onay penceresi", no=no, evet=evet, neden=neden[:200], gorundu=gor)
            self.yolla(onay_bitti=no, yanit=evet, neden=neden[:200])

    # --- motor ---
    def motora(self, d: dict[str, Any] | None = None, no: Any = None, ham: str | None = None) -> None:
        self.s.sendall(f'{{"no":{int(no)},"ham":{ham.strip()}}}\n'.encode() if ham is not None else paket(d))

    def motordan(self, d: dict[str, Any]) -> None:
        an, no, t = time.monotonic(), d.get("no"), d.get("t")
        if self.hat.t:
            raise Kopar("motor yanıt beklemeden ikinci ileti yolladı")
        if type(no) is not int or type(d.get("g")) is not int:
            raise Kopar("numarasız ileti")
        if "olay" in d:
            self._olay(d)
            return self.motora({"no": no, "tamam": True})
        try:
            if d["g"] != self.g or self.mesgul != "görev":
                self.m._ihlal()
                raise Red("yasak", "istek açık göreve ait değil")
            if not isinstance(d.get("is"), str) or not isinstance(d.get("a"), dict) or type(t) is not float or set(d) != {"no", "g", "t", "is", "a"}:
                raise Kopar("biçimsiz istek")
            if not 0 <= an - t <= ESKI:
                raise Red("zaman", "istek bekletilmiş, artık yapılmaz")
            r = self.m.isle(d["is"], d["a"])
            if isinstance(r, Ham) and r.ham is not None:
                self.motora(no=no, ham=r.ham)
            else:
                self.motora({"no": no, "tamam": r.deger if isinstance(r, Ham) else r})
        except Red as e:
            self.motora({"no": no, "red": e.neden, "tur": e.tur})
        except Hata as e:
            self.motora({"no": no, "hata": str(e)})
        except (OSError, Bozuk):
            raise
        except Exception as e:
            self.defter.hata("istek", e)
            self.motora({"no": no, "red": f"Muhafız hatası ({type(e).__name__})", "tur": "yasak"})

    def _olay(self, d: dict[str, Any]) -> None:
        """Olay türleri sabittir; motorun yazdığı hiçbir şey onay sorusu ya da başka türden bir ileti gibi geçemez."""
        yazi = lambda x, n: x[:n] if isinstance(x, str) else ""
        sayi = lambda x: x if type(x) in (int, float) else 0
        if d["olay"] == "hazir" and self.mesgul in ("açılış", "yeni"):
            self.mesgul = ""
            self.yolla(hazir=True)
        elif d["olay"] == "adim" and self.mesgul == "görev" and d["g"] == self.g and isinstance(a := d.get("adim"), dict):
            self.yolla(adim={"ad": yazi(a.get("ad"), 20), "satir": yazi(a.get("satir"), 200), "b": sayi(a.get("b")), "s": sayi(a.get("s"))})
        elif d["olay"] == "sonuc" and self.mesgul == "görev" and d["g"] == self.g and isinstance(a := d.get("sonuc"), dict):
            durdu = self.m.durdu
            self.m.gorev(None)  # önce görev kapanır, sonra bildirilir
            self.mesgul, self.bitis = "", 0.0
            self.yolla(sonuc={"durum": a["durum"] if a.get("durum") in DURUM else "hata", "yanit": yazi(a.get("yanit"), 4000), "soru": self.v.sayi, "adim": [yazi(x, 400) for x in (a["adim"] if isinstance(a.get("adim"), list) else [])[:300]],
                              "kanit": a["kanit"] if a.get("kanit") in ("yeni", "etki", "zayıf", "yok") else "", "durduruldu": durdu}, sayi=self.m.sayi, model=self.v.iz, arac_reddi=self.v.arac_reddi)
        else:
            raise Kopar(f"beklenmeyen olay: {str(d['olay'])[:20]}")

    def sirada(self) -> bool:
        """Ev sahibinin istekleri; yeni görev ancak motor boştayken başlar."""
        while self.bekleyen:
            d = self.bekleyen[0]
            if any(x.get("kapat") for x in self.bekleyen):
                return False
            if self.mesgul and ("gorev" in d or d.get("yeni")):
                return True
            self.bekleyen.pop(0)
            if type(d.get("gorev")) in (str, int) and isinstance(d.get("metin"), str) and 0 < len(d["metin"]) <= 20000:
                self.g += 1
                self.v.gorev()
                self.m.gorev(d["metin"])
                self.mesgul = "görev"
                self.motora({"gorev": self.g, "metin": d["metin"]})
            elif d.get("yeni"):
                self.mesgul = "yeni"
                self.motora({"yeni": 1, "g": self.g})
        return True

    def don(self) -> None:
        while not self.hat.kapali and not self.ev.kapali:
            h, _, _ = select.select([self.ev.fd, self.hat.fd], [], [], 1.0 if self.bitis else None)
            self._evden()  # motorun isteğinden önce her zaman kullanıcı dinlenir
            if self.ev.kapali or not self.sirada():
                return
            if self.hat.fd in h:
                self.hat.oku()
                if (d := self.hat.satir()) is not None:
                    self.motordan(d)
                if not self.sirada():
                    return
            if self.bitis and time.monotonic() > self.bitis:
                raise Kopar("motor durdurulan görevi bırakmadı")

    def kapat(self) -> None:
        for f in (lambda: self.m.gorev(None), self.c.kapat, self.v.kapat, self.motor.kill, self.motor.wait):
            try:
                f()
            except (OSError, ValueError) as e:
                self.defter.hata("kapanış", e)


class Istemci:
    """Motorun elindeki iş hattı. Muhafız koparsa her çağrı Red verir."""

    def __init__(self, s: socket.socket) -> None:
        self.s, self.h, self.no, self.g = s, Hat(s, 64_000_000), 0, 0

    def _git(self, **k: Any) -> dict[str, Any]:
        self.no += 1
        try:
            self.s.sendall(paket({"no": self.no, "g": self.g, **k}))
            d = self.h.bekle()
        except (OSError, ValueError, Bozuk) as e:
            raise Red("kopuk", f"Muhafız bağlantısı koptu ({type(e).__name__})") from None
        if d is None or d.get("no") != self.no:
            raise Red("kopuk", "Muhafız bağlantısı koptu")
        return d

    def olay(self, ad: str, **k: Any) -> None:
        self._git(olay=ad, **k)

    def sor(self, is_: str, **a: Any) -> Any:
        d = self._git(t=time.monotonic(), a=a, **{"is": is_})
        if "ham" in d:
            return d["ham"]["tamam"]
        if "tamam" in d:
            return d["tamam"]
        if "hata" in d:
            raise Hata(d["hata"])
        raise Red(str(d.get("tur") or "yasak"), str(d.get("red") or "Muhafız yanıtı anlaşılmadı"))


def motor_ana(fd: int, mfd: int) -> None:
    import encodings.idna  # noqa: F401  kafesten sonra dosya açılamaz: gerekenler şimdiden

    from . import kafes
    from .model import Model
    from .motor import Motor

    s, ms = socket.socket(fileno=fd), socket.socket(fileno=mfd)
    kafes.kilitle()  # dışarıdan tek bayt okunmadan önce
    i, m = Istemci(s), Model(ms)
    m.hazir()
    mo = Motor(i, iz=lambda **k: i.olay("adim", adim=k))
    i.olay("hazir")
    taze = True
    while (q := i.h.bekle()) is not None:
        if q.get("yeni"):
            if not taze:
                m.yeni()
            taze = True
            i.olay("hazir")
        elif "gorev" in q:
            taze, i.g = False, q["gorev"]
            try:
                r = mo.calistir(q["metin"], m)
                d = {"durum": r.durum, "yanit": r.yanit, "adim": r.adim, "kanit": r.kanit}
            except Exception as e:
                traceback.print_exc()
                d = {"durum": "hata", "yanit": f"{type(e).__name__}: {e}"[:300], "adim": [], "kanit": ""}
                m.kes()
            i.olay("sonuc", sonuc=d)


def muhafiz_ana(l: list[str]) -> int:
    p = argparse.ArgumentParser(prog="yk.surec muhafiz")
    p.add_argument("--model-hatti", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--kayit", required=True, help="günlük klasörü")
    p.add_argument("--yasak", help="kullanıcının yasak listesi")
    p.add_argument("--sure", type=float, default=60.0, help="onay süresi (sn)")
    p.add_argument("--kip", choices=("oneri", "tam"), default="oneri", help="çalışma kipi (varsayılan: oneri)")
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    a = p.parse_args(l)
    ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE: aynı kullanıcının sıradan bir programı /proc üzerinden hatlara ve belleğe ulaşamasın
    s = Surec(a)
    try:
        s.don()
    except Bozuk as e:  # motor kurala uymadı: hiçbir iş sürmez
        s.defter.hata("motor kural dışı", e)
        s.defter.yaz("motor kapatıldı", neden=str(e)[:200])
        return 4
    except (BrokenPipeError, TimeoutError) as e:  # ev sahibi ya da motor gitti
        s.defter.hata("hat", e)
    except BaseException as e:
        s.defter.hata("Muhafız", e)
        raise
    finally:
        s.kapat()
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["muhafiz"]:
        sys.exit(muhafiz_ana(sys.argv[2:]))
    if sys.argv[1:2] == ["motor"] and len(sys.argv) == 4:
        motor_ana(int(sys.argv[2]), int(sys.argv[3]))
    else:
        sys.exit("kullanım: python3 -m yk.surec muhafiz --model-hatti SOKET --model AD --kayit KLASÖR")

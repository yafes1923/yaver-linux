"""Model hattının tek sahibi; Muhafız sürecinde yaşar. Motor `agy` ile konuşamaz: yalnız "şu metni sor" der, yalnız yanıt metnini alır.
Modele araç, sunucu, dosya ya da komut yetkisi vermenin yolu yoktur: iletiler burada sabit kurulur, izin istekleri hep geri çevrilir, model kendi aracını kullanmaya kalkarsa yanıt kesilir."""
from __future__ import annotations

import json
import queue
import socket
import struct
import threading
import time
from typing import Any, Callable

from .hat import Bozuk, Hat, paket


class Vekil:
    METIN, RESIM, SATIR = 200_000, 6_000_000, 8_000_000
    GOREVDE = 20  # bir görevde en çok soru
    HAKEM_GOREVDE = 12  # niyet hakemi için ayrı küçük kota

    def __init__(self, yol: str, model: str, motor: socket.socket, acik: Callable[[], bool], resim: Callable[[], str], gunluk: Callable[..., None]) -> None:
        self.model, self.m, self.acik, self.resim, self.gunluk = model, motor, acik, resim, gunluk
        self.s = socket.socket(socket.AF_UNIX)
        self.s.connect(yol)
        self.s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, struct.pack("ll", 10, 0))  # model okumuyorsa hat kapanır, beklenmez
        self.no, self.oturum, self.bek, self.k, self.mk = 0, "", {}, threading.Lock(), threading.Lock()
        self.soru: dict[str, Any] | None = None  # süren soru
        self.hakem_q: dict[str, Any] | None = None  # süren niyet hakemi oturumu
        self.hakem_sayi = 0
        self.bosta = threading.Event()
        self.bosta.set()
        self.iz: list[dict[str, float]] = []
        self.arac_reddi = self.sayi = 0
        self.m.settimeout(10)  # motor okumuyorsa beklenmez, hat kapanır
        threading.Thread(target=self._modelden, name="yk-model", daemon=True).start()
        threading.Thread(target=self._motordan, name="yk-vekil", daemon=True).start()

    # Muhafız çağırır
    def gorev(self) -> None:
        self.iz, self.sayi, self.hakem_sayi, self.arac_reddi = [], 0, 0, 0

    def durdur(self) -> None:
        """Muhafız'ın ana ipliği model hattını beklemez: iptal ayrı iplikte gider. Muhafız görevi önce durdurur; bundan sonra soru gönderilemez (_gonder)."""
        if (hq := self.hakem_q) is not None:
            hq["hata"] = "kullanıcı durdurdu"
            hq["olay"].set()
            if hq.get("oturum"):
                threading.Thread(target=self._iptal_sessiz, args=(hq["oturum"],), name="yk-hdur", daemon=True).start()
        if (q := self.soru) is not None:
            threading.Thread(target=self._durdur, args=(q,), name="yk-dur", daemon=True).start()

    def _iptal_sessiz(self, oturum: str) -> None:
        try:
            self._iptal(oturum)
        except OSError:
            pass

    def _durdur(self, q: dict[str, Any]) -> None:
        try:
            self._son(q, "kullanıcı durdurdu")
            if self.soru is q:
                self._iptal()
        except OSError:
            self.kapat()

    def kapat(self) -> None:
        for s in (self.s, self.m):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    # model tarafı
    def _yaz(self, d: dict[str, Any]) -> None:
        with self.k:
            self.s.sendall((json.dumps({"jsonrpc": "2.0", **d}, ensure_ascii=False) + "\n").encode("utf-8", "replace"))

    def _iste(self, y: str, p: dict[str, Any], son: Callable[[dict[str, Any]], None]) -> None:
        with self.mk:
            self.no += 1
            no = self.no
            self.bek[no] = son
        self._yaz({"id": no, "method": y, "params": p})

    def _sor(self, y: str, p: dict[str, Any], sn: float) -> dict[str, Any]:
        q: queue.Queue[dict[str, Any]] = queue.Queue()
        self._iste(y, p, q.put)
        try:
            d = q.get(timeout=sn)
        except queue.Empty:
            raise RuntimeError(f"{y}: {sn:g} sn yanıt yok") from None
        if d.get("error"):
            raise RuntimeError(f"{y}: {str(d['error'])[:200]}")
        return d.get("result") or {}

    def _yeni(self) -> None:
        self.oturum = str(self._sor("session/new", {"cwd": "/tmp", "mcpServers": []}, 90)["sessionId"])
        self._sor("session/set_model", {"sessionId": self.oturum, "modelId": self.model}, 40)

    def _iptal(self, oturum: str = "") -> None:
        self._yaz({"method": "session/cancel", "params": {"sessionId": oturum or self.oturum}})

    def _modelden(self) -> None:
        h = Hat(self.s, self.SATIR, kati=False)
        try:
            while (d := h.bekle()) is not None:
                if "method" in d and "id" in d:  # yerleşik araç izni istedi: hep hayır
                    self.arac_reddi += 1
                    self.gunluk("model aracı reddedildi", yontem=str(d["method"])[:60])
                    self._yaz({"id": d["id"], "result": {"outcome": {"outcome": "cancelled"}}})
                elif "id" in d:
                    if b := self.bek.pop(d["id"], None) if isinstance(d["id"], int) else None:
                        b(d)
                elif d.get("method") == "session/update":
                    self._akis(d.get("params") if isinstance(d.get("params"), dict) else {})
        except (OSError, Bozuk) as e:
            self.gunluk("model hattı", neden=f"{type(e).__name__}: {e}"[:200])
        for b in list(self.bek.values()):
            b({"error": {"message": "model hattı kapandı"}})
        self._motora({"kapandi": True})

    def _akis(self, p: dict[str, Any]) -> None:
        u, q = p.get("update"), self.soru
        if not isinstance(u, dict):
            return
        t = u.get("sessionUpdate")
        hq = self.hakem_q
        if hq is not None and p.get("sessionId") == hq.get("oturum"):
            if t == "agent_message_chunk" and isinstance(c := u.get("content"), dict) and not hq["bitti"]:
                hq["metin"] += str(c.get("text") or "")
            elif t in ("tool_call", "tool_call_update") and not hq["bitti"]:
                self.arac_reddi += 1
                self.gunluk("hakem aracı kesildi", ad=str(u.get("title") or u.get("kind") or "")[:80])
                hq["hata"] = "model kendi aracını kullanmaya kalktı"
                hq["olay"].set()
                self._iptal_sessiz(hq["oturum"])
            return
        if p.get("sessionId") != self.oturum:  # bırakılmış konuşma: yazısı kimseye gitmez, araç kullanamaz
            if t == "tool_call" and isinstance(e := p.get("sessionId"), str):
                self.arac_reddi += 1
                self.gunluk("model aracı kesildi", ad=str(u.get("title") or u.get("kind") or "")[:80], soru="eski konuşma")
                self._iptal(e)
            return
        if q is None:
            if t == "tool_call":
                self.arac_reddi += 1
                self.gunluk("model aracı kesildi", ad=str(u.get("title") or u.get("kind") or "")[:80], soru="yok")
                self._iptal()
            return
        if t == "agent_message_chunk" and isinstance(c := u.get("content"), dict) and not q["bitti"]:
            q["ilk"] = q["ilk"] or time.monotonic()
            self._motora({"n": q["n"], "p": str(c.get("text") or "")})
        elif t in ("tool_call", "tool_call_update") and not q["bitti"]:  # izin sormadan da kullanabilir
            self.arac_reddi += 1
            self.gunluk("model aracı kesildi", ad=str(u.get("title") or u.get("kind") or "")[:80])
            self._son(q, "model kendi aracını kullanmaya kalktı")
            self._iptal()

    # motor tarafı
    def _motora(self, d: dict[str, Any]) -> None:
        try:
            with self.mk:
                self.m.sendall(paket(d))
        except OSError:
            self.kapat()

    def _son(self, q: dict[str, Any], hata: str = "") -> None:
        with self.mk:
            if q["bitti"]:
                return
            q["bitti"] = True
        self.iz.append({"b": q["b"], "ilk": q["ilk"], "s": time.monotonic()})
        self._motora({"n": q["n"], "son": True, "hata": hata[:200]})

    def _motordan(self) -> None:
        try:
            self._sor("initialize", {"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}, "clientInfo": {"name": "yaver_kontrol", "version": "0.1.0"}}, 40)
            self._yeni()
            self._motora({"hazir": True})
            h = Hat(self.m, self.SATIR)
            while (d := h.bekle()) is not None:
                if set(d) == {"sor", "metin", "resim"}:
                    self._soru(d["sor"], d["metin"], d["resim"])
                elif set(d) == {"kes"}:
                    self._motora({"kesildi": self._kes()})
                elif set(d) == {"yeni"}:
                    self._kes()
                    self._yeni()
                    self._motora({"yeni": True})
                else:
                    raise Bozuk("tanınmayan model isteği")
        except (OSError, Bozuk, RuntimeError, KeyError) as e:
            self.gunluk("model aracısı", neden=f"{type(e).__name__}: {e}"[:200])
            self._motora({"kapandi": True, "hata": str(e)[:200]})
        self.kapat()

    def _soru(self, n: Any, metin: Any, resim: Any) -> None:
        if type(n) is not int or not isinstance(metin, str) or len(metin) > self.METIN or not (resim is None or isinstance(resim, str)) or not self.bosta.is_set():
            raise Bozuk("biçimsiz ya da üst üste model sorusu")
        q = {"n": n, "b": time.monotonic(), "ilk": 0.0, "bitti": False}
        self.soru = q  # önce kayıt, sonra denetim: araya giren "dur" bu soruyu görür
        self.bosta.clear()
        neden = "açık görev yok ya da durduruldu" if not self.acik() else "bu görevdeki soru sınırı doldu" if self.sayi >= self.GOREVDE else "resim Muhafız'ın verdiği resim değil" if resim is not None and (not resim or resim != self.resim()) else ""

        def bitir() -> None:
            if self.soru is q:  # bırakılmış bir sorunun geç yanıtı yeni soruyu kapatmaz
                self.soru = None
                self.bosta.set()

        def son(d: dict[str, Any]) -> None:
            bitir()  # motora haber vermeden önce: motor hemen yeni soru sorabilir
            self._son(q, str((d.get("error") or {}).get("message") if isinstance(d.get("error"), dict) else d.get("error") or "") if d.get("error") else "")

        if not neden:
            self.sayi += 1
            with self.mk:
                self.no += 1
                no = self.no
                self.bek[no] = son
            ileti = (json.dumps({"jsonrpc": "2.0", "id": no, "method": "session/prompt", "params": {"sessionId": self.oturum, "prompt": [{"type": "text", "text": metin}] + ([{"type": "image", "data": resim, "mimeType": "image/jpeg"}] if resim else [])}}, ensure_ascii=False) + "\n").encode("utf-8", "replace")
            with self.k:  # iptal aynı kilidi bekler: ya soru hiç gitmez ya da iptal ondan sonra gider
                if self.acik() and not q["bitti"]:
                    self.s.sendall(ileti)
                    return
            self.bek.pop(no, None)
            neden = "kullanıcı durdurdu"
        bitir()
        self._son(q, neden)

    def _kes(self) -> bool:
        """Süren yanıtı bırakır. Kapanmazsa yeni konuşma açılır (eski yanıtın geç gelen satırı yeni soruya karışmasın) ve False döner."""
        if self.bosta.is_set():
            return True
        if (q := self.soru) is not None:
            self._son(q, "kesildi")
        self._iptal()
        if self.bosta.wait(5):
            return True
        self.soru = None
        self._yeni()
        self.bosta.set()
        return False

    def hakem_sor(self, metin: str, sure: float = 4.0) -> str:
        """Niyet hakemi için kısa, yeni ve araçsız oturum. Var olan Vekil hattını kullanır."""
        if not self.acik() or self.hakem_sayi >= self.HAKEM_GOREVDE:
            return ""
        self.hakem_sayi += 1
        son = time.monotonic() + max(0.1, sure)

        def kalan() -> float:
            k = son - time.monotonic()
            if k <= 0 or not self.acik():
                raise RuntimeError("hakem zaman aşımı ya da durduruldu")
            return k

        hq: dict[str, Any] = {"oturum": "", "metin": "", "hata": "", "bitti": False, "olay": threading.Event()}
        self.hakem_q = hq
        oturum = ""
        try:
            oturum = str(self._sor("session/new", {"cwd": "/tmp", "mcpServers": []}, kalan())["sessionId"])
            hq["oturum"] = oturum
            self._sor("session/set_model", {"sessionId": oturum, "modelId": self.model}, kalan())

            def bitti_cb(d: dict[str, Any]) -> None:
                if d.get("error"):
                    hq["hata"] = str(d["error"])[:200]
                hq["bitti"] = True
                hq["olay"].set()

            with self.mk:
                self.no += 1
                no = self.no
                self.bek[no] = bitti_cb
            ileti = (json.dumps({"jsonrpc": "2.0", "id": no, "method": "session/prompt", "params": {"sessionId": oturum, "prompt": [{"type": "text", "text": metin}]}}, ensure_ascii=False) + "\n").encode("utf-8", "replace")
            with self.k:
                if not self.acik() or hq["hata"]:
                    self.bek.pop(no, None)
                    return ""
                self.s.sendall(ileti)
            if not hq["olay"].wait(timeout=kalan()):
                self.bek.pop(no, None)
                return ""
            if not self.acik() or hq["hata"]:
                return ""
            return str(hq["metin"])
        except Exception:
            return ""
        finally:
            hq["bitti"] = True
            if self.hakem_q is hq:
                self.hakem_q = None
            if oturum and not hq["olay"].is_set():
                self._iptal_sessiz(oturum)

"""MK v1: her görev temiz oturumda başlar, süreç sıcak kalır, bellek azalınca kapanır.

Gerçek köprü, gerçek `Vekil` ve `Model` çalışır; `agy` sahtedir. Masaüstü, ağ ve model kullanılmaz.
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

KOK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KOK / "src"))
from yaver_linux.agent import desktop_engine as D

# Muhafız'ın oturum akışı: aynı komutlar, aynı model hattı; çekirdek ve masaüstü yok.
MOTOR = r"""
import json, socket, sys
sys.path.insert(0, sys.argv[1])
from yk.model import Model
from yk.vekil import Vekil
biz, onun = socket.socketpair()
v = Vekil(sys.argv[2], "m", biz, lambda: True, lambda: "", lambda *a, **k: None)
m = Model(onun)
yolla = lambda **k: print(json.dumps(k), flush=True)
import os, time
time.sleep(float(os.environ.get("MK1_GEC_HAZIR", "0")))
m.hazir()
yolla(hazir=True)
for l in sys.stdin:
    d = json.loads(l)
    if d.get("kapat"):
        break
    if d.get("yeni"):
        m.yeni()
        yolla(hazir=True)
    elif "gorev" in d:
        y = "".join(m.sor(d["metin"]))
        yolla(sonuc={"durum": "hata" if "bozuk" in d["metin"] else "bitti", "yanit": y, "adim": []})
"""
AGY = r"""
import json, os, sys, time
iz, durum = sys.argv[1:3]
n = 0
def yaz(**k):
    with open(iz, "a") as f:
        f.write(json.dumps({"pid": os.getpid(), **k}) + "\n")
yaz(ne="acildi")
for l in sys.stdin:
    d = json.loads(l)
    y, p, r = d.get("method"), d.get("params") or {}, {}
    if "id" not in d:
        continue
    kip = open(durum).read()
    if y == "session/new":
        n += 1
        if n > 1 and kip == "sus":
            continue
        if n > 1 and kip == "ol":
            os._exit(3)
        if n > 1 and kip == "yavas":
            time.sleep(.6)
        if n > 1 and kip == "hata":
            print(json.dumps({"jsonrpc": "2.0", "id": d["id"], "error": {"message": "oturum yok"}}), flush=True)
            continue
        r = {"sessionId": f"{os.getpid()}-{n}"}
    elif y == "session/prompt":
        yaz(ne="soru", oturum=p["sessionId"], metin=p["prompt"][0]["text"])
        print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": p["sessionId"], "update": {"sessionUpdate": "agent_message_chunk", "content": {"text": "tamam"}}}}), flush=True)
    print(json.dumps({"jsonrpc": "2.0", "id": d["id"], "result": r}), flush=True)
"""


def yasiyor(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


class OturumTests(unittest.TestCase):
    def setUp(self):
        g = tempfile.TemporaryDirectory(prefix="mk1o-")
        self.addCleanup(g.cleanup)
        self.d = Path(g.name)
        for ad, metin in (("motor.py", MOTOR), ("agy.py", AGY), ("durum", ""), ("iz", "")):
            (self.d / ad).write_text(metin, encoding="utf-8")
        self.baski, self.olay = False, []

    def motor(self, **k):
        def kopru(**a):
            b = D.ModelLineBridge(build_launch=lambda _b, _c: (sys.executable, ["-B", str(self.d / "agy.py"), str(self.d / "iz"), str(self.d / "durum")]),
                                  env_builder=lambda _b: dict(os.environ), **a)
            b._find_agy = lambda: Path("agy")
            return b
        e = D.DesktopEngine(motor_dir=KOK / "tools/mk1", log_dir=self.d / "l", runtime_dir=self.d, applications_dir=self.d / "a", bridge_factory=kopru,
                            command_builder=lambda s, *_a: [sys.executable, "-B", str(self.d / "motor.py"), str(KOK / "tools/mk1"), s],
                            memory_pressure=lambda: self.baski, audit_log=lambda _t, m: self.olay.append(m), **k)
        e.set_mode("tam")
        self.addCleanup(e.close)
        return e

    def gorev(self, e, metin):
        return e.run_task(metin, require_permission=False, timeout_s=15)

    def iz(self, ne):
        return [x for x in map(json.loads, (self.d / "iz").read_text().splitlines()) if x["ne"] == ne]

    def bekle(self, kosul, sn=8.0):
        son = time.monotonic() + sn
        while not kosul() and time.monotonic() < son:
            time.sleep(.02)
        self.assertTrue(kosul())

    def test_each_task_gets_a_clean_session_in_the_same_process(self):
        e = self.motor()
        for m in ("bir", "iki bozuk", "üç"):  # başarısız görevin konuşması da sonrakine geçmez
            self.assertEqual(self.gorev(e, m).status, "hata" if "bozuk" in m else "bitti")
        s = self.iz("soru")
        self.assertEqual([x["metin"] for x in s], ["bir", "iki bozuk", "üç"])
        self.assertEqual((len({x["oturum"] for x in s}), len(self.iz("acildi"))), (3, 1))

    def test_next_task_waits_for_a_slow_renewal(self):
        e = self.motor()
        (self.d / "durum").write_text("yavas")
        self.assertTrue(self.gorev(e, "bir").ok)
        self.assertTrue(self.gorev(e, "iki").ok)
        self.assertEqual((len({x["oturum"] for x in self.iz("soru")}), len(self.iz("acildi"))), (2, 1))

    def test_failed_renewal_never_reuses_the_old_session(self):
        for kip in ("hata", "sus", "ol"):
            with self.subTest(kip), mock.patch.object(D, "DESKTOP_ENGINE_RENEW_TIMEOUT_S", 1.0):
                (self.d / "iz").write_text("")
                (self.d / "durum").write_text(kip)
                e = self.motor()
                self.assertTrue(self.gorev(e, "bir").ok)  # yenileme hatası biten görevi bozmaz
                r = self.gorev(e, "iki")  # hemen gelen görev kapanışı bekler, "durduruldu" sayılmaz
                self.assertEqual((r.status, r.stopped), ("bitti", False))
                s, a = self.iz("soru"), self.iz("acildi")
                self.assertEqual((len({x["oturum"] for x in s}), len(a)), (2, 2))
                self.assertFalse(yasiyor(a[0]["pid"]))  # iki agy yan yana kalmaz
                e.close()

    def test_memory_pressure_closes_only_an_idle_engine(self):
        with mock.patch.object(D, "DESKTOP_ENGINE_MEMORY_CHECK_S", .1):
            e = self.motor()
            self.assertTrue(self.gorev(e, "bir").ok)
            time.sleep(.4)
            self.assertTrue(e.running)
            with e._lock:
                e._busy = True
            self.baski = True
            e._on_idle_timeout()
            self.assertTrue(e.running)  # süren görev kesilmez
            with e._lock:
                e._busy = False
            e._schedule_idle_close()
            self.bekle(lambda: not e.running)
            self.bekle(lambda: not yasiyor(self.iz("acildi")[0]["pid"]))
            self.bekle(lambda: any("bellek" in m for m in self.olay))  # kapanıştan hemen sonra yazılır
            self.baski = False
            self.assertTrue(self.gorev(e, "iki").ok)
            self.assertEqual(len(self.iz("acildi")), 2)

    def test_stop_during_renewal_is_kept(self):
        e = self.motor()
        (self.d / "durum").write_text("yavas")
        self.assertTrue(self.gorev(e, "bir").ok)
        sonuc = []
        t = threading.Thread(target=lambda: sonuc.append(self.gorev(e, "iki")))
        t.start()
        self.bekle(lambda: e.busy)
        e.stop()
        t.join(15)
        self.assertEqual(sonuc[0].status, "durduruldu")
        self.assertEqual([x["metin"] for x in self.iz("soru")], ["bir"])

    def test_idle_limit_is_ten_minutes(self):
        self.assertEqual(D.DESKTOP_ENGINE_IDLE_TIMEOUT_S, 600.0)

    def test_prewarm_guards_and_reuses_single_process(self):
        e = self.motor()
        e.set_mode("oneri")
        self.assertFalse(e.prewarm())
        self.assertEqual(self.iz("acildi"), [])

        e.set_mode("tam")
        self.assertFalse(e.prewarm())  # izin kapalıyken başlamaz
        self.assertEqual(self.iz("acildi"), [])

        with mock.patch.object(e, "permission_enabled", return_value=True), mock.patch.object(e, "binary_ready", return_value=True):
            self.baski = True
            self.assertFalse(e.prewarm())
            self.assertEqual(self.iz("acildi"), [])
            self.baski = False

            e._can_start_agy = lambda: (False, "meşgul")
            self.assertFalse(e.prewarm())
            self.assertEqual(self.iz("acildi"), [])
            e._can_start_agy = None

            self.assertTrue(e.prewarm())
            self.assertEqual(len(self.iz("acildi")), 1)
            # İkinci prewarm aynı süreci yeniden kullanır; yeni süreç açmaz.
            self.assertTrue(e.prewarm())
            self.assertEqual(len(self.iz("acildi")), 1)
            self.assertTrue(self.gorev(e, "ilk").ok)
            self.assertEqual(len(self.iz("acildi")), 1)

    def _isinirken(self, gec):
        """Ön hazırlığı arkada başlatır; motor `gec` saniye sonra hazır olur."""
        yama = mock.patch.dict(os.environ, {"MK1_GEC_HAZIR": str(gec)})
        yama.start(); self.addCleanup(yama.stop)
        e = self.motor()
        for ad in ("permission_enabled", "binary_ready"):
            p = mock.patch.object(e, ad, return_value=True)
            p.start(); self.addCleanup(p.stop)
        t = threading.Thread(target=e.prewarm); t.start(); self.addCleanup(t.join)
        self.bekle(lambda: e.running)
        return e

    def test_stop_while_the_engine_warms_up_ends_at_once(self):
        e, son = self._isinirken(3), []
        t = threading.Thread(target=lambda: son.append(self.gorev(e, "bekleyen iş"))); t.start()
        self.bekle(lambda: e.busy)
        bas = time.monotonic()
        e.stop(); t.join(10)
        self.assertLess(time.monotonic() - bas, 1.5)
        self.assertEqual(son[0].status, "durduruldu")
        self.assertEqual(self.iz("soru"), [])
        self.assertTrue(self.gorev(e, "sonraki").ok)  # motor ısınmayı sürdürdü, yeni görev çalışır
        self.assertEqual(len(self.iz("acildi")), 1)

    def test_a_task_sent_during_warm_up_waits_and_runs(self):
        e = self._isinirken(1)
        self.assertTrue(self.gorev(e, "erken").ok)
        self.assertEqual([x["metin"] for x in self.iz("soru")], ["erken"])

    def test_a_warm_up_that_takes_too_long_does_not_cancel_the_waiting_task(self):
        with mock.patch.object(D, "DESKTOP_ENGINE_READY_TIMEOUT_S", 0.6):
            e = self._isinirken(2)
            r = self.gorev(e, "iş")
        self.assertFalse(r.stopped)
        self.assertNotIn("durduruldu", r.reply_tr)

    def test_a_dead_model_process_is_replaced_before_the_next_task(self):
        e = self.motor()
        self.assertTrue(self.gorev(e, "ilk").ok)
        self.bekle(lambda: e._session_clean)
        os.kill(self.iz("acildi")[0]["pid"], 9)
        self.bekle(lambda: not e.active_agy)
        self.assertTrue(self.gorev(e, "ikinci").ok)
        self.assertEqual(len(self.iz("acildi")), 2)

    def test_a_stopped_task_leaves_no_question_behind(self):
        e = self.motor()
        e._last_question = {"initial_request": "sil", "question": "Hangisi?", "asked_at": time.monotonic()}
        e.stop()
        self.assertIsNone(e.get_pending_question())

    def test_release_if_idle_protects_busy_engine(self):
        e = self.motor()
        with mock.patch.object(e, "permission_enabled", return_value=True), mock.patch.object(e, "binary_ready", return_value=True):
            self.assertTrue(e.prewarm())
        with e._lock:
            e._busy = True
        self.assertFalse(e.release_if_idle())
        self.assertTrue(e.running)
        with e._lock:
            e._busy = False
        self.assertTrue(e.release_if_idle())
        self.bekle(lambda: not e.running)


if __name__ == "__main__":
    unittest.main()

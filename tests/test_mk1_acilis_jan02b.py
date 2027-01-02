"""MK v1 açılışı: agy motorun bağlanmasını beklemeden açılır, yarım kalan açılıştan süreç kalmaz; program listesi configparser ile aynı sonucu verir."""
from pathlib import Path
import configparser
import socket
import sys
import tempfile
import threading
import time
import unittest

KOK = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(KOK / "tools" / "mk1"), str(KOK / "src")]
from yaver_linux.agent.desktop_engine import DESKTOP_ENGINE_MODEL, DesktopEngine, ModelLineBridge
from yk.programlar import _giris

AGY = "import os, sys\nopen(sys.argv[1], 'w').write(str(os.getpid()))\nfor l in sys.stdin: print(l, end='', flush=True)\n"


def bekle(f, sn=5.0):
    son = time.monotonic() + sn
    while not f() and time.monotonic() < son:
        time.sleep(.02)
    return f()


def yasiyor(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] not in "ZX"
    except OSError:
        return False


class KopruTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = Path(d.name)
        (self.d / "agy.py").write_text(AGY)
        self.pid = self.d / "pid"
        self.iplik, eski = [], threading.excepthook  # iplikte kalan hata da testi düşürür
        threading.excepthook = lambda a: self.iplik.append(a.exc_value)
        self.addCleanup(setattr, threading, "excepthook", eski)
        self.addCleanup(lambda: self.assertEqual(self.iplik, []))

    def kopru(self, izin=lambda: (True, "")):
        k = ModelLineBridge(model=DESKTOP_ENGINE_MODEL, runtime_dir=self.d, find_agy=lambda: self.d / "agy.py", can_start_agy=izin,
                            build_launch=lambda b, _cwd: (sys.executable, ["-B", str(b), str(self.pid)]))
        self.addCleanup(k.close)
        return k

    def acilan(self):
        self.assertTrue(bekle(lambda: self.pid.exists() and self.pid.read_text()))
        return int(self.pid.read_text())

    def test_agy_starts_before_the_engine_connects_and_then_talks_to_it(self):
        yol = self.kopru().start()
        self.acilan()
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(5)
            s.connect(str(yol))
            s.sendall(b'{"id":1}\n')
            self.assertEqual(s.recv(100), b'{"id":1}\n')

    def test_no_agy_is_left_when_the_engine_never_connects(self):
        k = self.kopru()
        k.start()
        pid = self.acilan()
        k.close()
        self.assertTrue(bekle(lambda: not yasiyor(pid)))
        self.assertFalse(k.active_agy)

    def test_closing_right_after_start_leaves_nothing(self):
        for _ in range(5):
            k = self.kopru()
            k.start()
            k.close()
            k._threads[0].join(10)
            self.assertFalse(k._threads[0].is_alive())
            self.assertIsNone(k._workdir)
            if self.pid.exists() and (p := self.pid.read_text()):
                self.assertTrue(bekle(lambda: not yasiyor(int(p))))

    def test_closing_from_two_threads_at_once(self):
        """Biri soket dosyasını silerken öbürü de kapatır; eskiden AttributeError verirdi."""
        k = self.kopru()

        class Yol:
            def exists(self):
                k.close()
                return True

            def unlink(self, missing_ok=False):
                k.close()
        k._sock_path = Yol()
        k.close()
        self.assertIsNone(k._sock_path)

    def test_closing_while_agy_is_being_prepared_is_not_an_error(self):
        hata = []
        k = self.kopru()
        k._on_model_error = hata.append
        kur = k._build_launch
        k._build_launch = lambda b, cwd: (k.close(), kur(b, cwd))[1]
        k.start()
        k._threads[0].join(10)
        self.assertFalse(k._threads[0].is_alive())
        self.assertEqual((hata, k.last_error, k._workdir, k.active_agy), ([], "", None, False))

    def test_a_second_agy_is_still_refused_at_the_last_moment(self):
        yanit = [(True, ""), (False, "sohbet agy'si açık")]
        k = self.kopru(lambda: yanit.pop(0))
        k.start()
        self.assertTrue(bekle(lambda: "sohbet" in k.last_error))
        k._threads[0].join(5)
        self.assertFalse(self.pid.exists())


class AcilisTests(unittest.TestCase):
    def test_the_engine_may_keep_its_compiled_code(self):
        self.assertNotIn("-B", DesktopEngine._default_command(None, "/s", "m", "/g", "tam", 1.0))

    def test_program_entries_are_read_as_before(self):
        ornek = ["[Desktop Entry]\nType=Application\nName=A\nName[tr] = Çay = iyi\n# Name=B\nExec=a %U\n\n[Desktop Action x]\nName=Başka\nExec=b\n", "[Başka]\nName=x\n", ""]
        dosya = [f.read_text(errors="replace") for f in sorted(Path("/usr/share/applications").glob("*.desktop"))[:40]]
        for yazi in ornek + dosya:
            c = configparser.RawConfigParser(strict=False, interpolation=None)
            c.optionxform = str
            try:
                c.read_string(yazi)
            except configparser.Error:
                continue
            eski = dict(c["Desktop Entry"]) if c.has_section("Desktop Entry") else {}
            self.assertEqual(_giris(yazi), eski)


if __name__ == "__main__":
    unittest.main()

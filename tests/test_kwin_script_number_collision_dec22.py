"""KWin betik numarası çakışması: okuma yanlış betiğe gitmez; geçici hata yavaş yolu kalıcı yapmaz."""
import json
import re
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QCoreApplication

from test_input_v3_native import _adapter
from yaver_linux.agent import kwin_native


class _KWin:
    """KWin numaraları o an yüklü betik sayısından verir; dolu numarada run() eski betiğe gider."""
    def __init__(self, resident=()):
        self.scripts = {f"r{n}": n for n in resident}
        self.paths = {n: None for n in resident}
        self.receiver = None

    def call(self, method, *args):
        if method == "loadScript":
            number = len(self.scripts)
            self.scripts[args[1]] = number
            self.paths.setdefault(number, args[0])
            return SimpleNamespace(arguments=lambda: [number])
        number = self.scripts.pop(args[0])
        if self.paths.get(number) and number not in self.scripts.values():
            del self.paths[number]
        return SimpleNamespace(arguments=lambda: [True])

    def run(self, message, *_):
        path = self.paths.get(int(re.search(r"Script(\d+)$", message.path()).group(1)))
        if path:
            req = json.loads(open(path).readline()[len("const req = "):-2])
            self.receiver.receive(json.dumps([req["token"], "tamam"]), SimpleNamespace(service=lambda: ":kwin"))


class CollisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _channel(self, kwin):
        import tempfile
        ch = kwin_native._Channel.__new__(kwin_native._Channel)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ch.name, ch.dir, ch.base, ch.path, ch.pad, ch.pad_at = "t", tmp.name, ":me", "/p", 0, 0.0
        ch.receiver = kwin.receiver = kwin_native._make_receiver_class()()
        ch.scripting = kwin
        ch.lock = SimpleNamespace(call=lambda _m: SimpleNamespace(arguments=lambda: [False]))
        ch.bus = SimpleNamespace(call=kwin.run, interface=lambda: SimpleNamespace(
            serviceOwner=lambda _n: SimpleNamespace(value=lambda: ":kwin")))
        return ch

    def test_read_survives_a_resident_script_on_its_number(self):
        for resident in ((), (0,), (1,), (1, 2)):
            kwin = _KWin(resident)
            ch = self._channel(kwin)
            self.assertEqual(ch.run("", {}), (":kwin", "tamam"), resident)
            started = time.monotonic()
            self.assertEqual(ch.run("", {})[1], "tamam")
            self.assertLess(time.monotonic() - started, 0.04)  # çakışma bir kez öğrenilir
            self.assertEqual(kwin_native.numbering_shifted(), len(resident) in resident, resident)
            self.assertEqual(len(kwin.scripts), len(resident))  # yer tutucu kalmaz

    def test_transient_failure_does_not_disable_the_native_path_forever(self):
        a = _adapter()
        a.input_engine, a._native_kwin = "v3", True
        with mock.patch.object(kwin_native, "snapshot", side_effect=TimeoutError("x")):
            for _ in range(3):
                self.assertIsNone(a._native_snapshot())
        self.assertFalse(a.native_windows)
        with mock.patch("yaver_linux.agent.desktop_backend.time.monotonic", return_value=time.monotonic() + 20):
            self.assertTrue(a.native_windows)
        with mock.patch.object(kwin_native, "snapshot", return_value={"windows": []}):
            a._native_snapshot()
        self.assertTrue(a.native_windows)


if __name__ == "__main__":
    unittest.main()

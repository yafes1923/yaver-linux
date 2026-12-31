"""Hang of 2026-12-27: a D-Bus wait kept Python's global lock while Qt's D-Bus thread needed it."""
import os, re, shutil, subprocess, sys, textwrap, unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
HEAD = """
import sys, threading, time
from PySide6.QtCore import ClassInfo, QCoreApplication, QObject, Slot
from PySide6.QtDBus import QDBusConnection, QDBusMessage
from yaver_linux import dbus_wait as D
BUS = QDBusConnection.BusType.SessionBus
app = QCoreApplication([])
class R(QObject):
    @Slot(str)
    def receive(self, s): pass
def in_thread(f):
    out = []; t = threading.Thread(target=lambda: out.append(f()), daemon=True); t.start()
    while t.is_alive(): app.processEvents(); time.sleep(.002)
    return out[0]
"""


@unittest.skipUnless(shutil.which("dbus-run-session"), "dbus-run-session is needed")
class DBusWait(unittest.TestCase):
    def on_private_bus(self, code, limit=40):
        # a separate process: a program that holds its own global lock cannot report it
        env = {**os.environ, "PYTHONPATH": str(SRC), "QT_QPA_PLATFORM": "offscreen", "PYTHONDONTWRITEBYTECODE": "1"}
        r = subprocess.run(["timeout", "-k", "1", str(limit), "dbus-run-session", "--", sys.executable, "-c", HEAD + textwrap.dedent(code)], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, "hung" if r.returncode in (124, 137) else r.stderr[-1500:])
        return r.stdout

    def test_connection_closed_with_living_receiver_never_hangs_the_next_call(self):
        self.on_private_bus("""
            keep = []
            def work():
                c = QDBusConnection.connectToBus(BUS, "stays")
                for i in range(1500):
                    b = QDBusConnection.connectToBus(BUS, f"t{i}"); r = R(); keep.append(r)
                    assert b.registerObject("/r", r, QDBusConnection.RegisterOption.ExportAllSlots)
                    b.unregisterObject("/r"); D.close_bus(f"t{i}", r)
                    assert D.service_owner(c, "org.freedesktop.DBus") == "org.freedesktop.DBus"
                return True
            assert in_thread(work)""")

    def test_other_threads_run_while_waiting_and_the_time_limit_holds(self):
        self.on_private_bus("""
            @ClassInfo({"D-Bus Interface": "t.Slow"})
            class Slow(QObject):
                @Slot(result=str)
                def never(self): time.sleep(1.2); return "late"
            s = Slow(); b = QDBusConnection.sessionBus(); b.registerObject("/s", s, QDBusConnection.RegisterOption.ExportAllSlots); assert b.registerService("t.slow")
            ticks = []
            def tick():
                while True: ticks.append(time.monotonic()); time.sleep(.005)
            threading.Thread(target=tick, daemon=True).start()
            def ask():
                c = QDBusConnection.connectToBus(BUS, "asks"); t = time.monotonic()
                r = D.Remote(c, "t.slow", "/s", "t.Slow", 400).call("never"); return t, time.monotonic(), r.type()
            a, z, kind = in_thread(ask)
            assert .3 < z - a < 1.0, z - a
            assert kind == QDBusMessage.MessageType.ErrorMessage
            assert len([x for x in ticks if a < x < z]) > 20""")

    def test_dead_connection_answers_at_once(self):
        self.on_private_bus("""
            def ask():
                b = QDBusConnection.connectToBus("unix:path=/nonexistent", "dead"); return D.service_owner(b, "org.freedesktop.DBus")
            assert in_thread(ask) == ''""")

    def test_a_stand_in_for_the_bus_is_called_as_before(self):
        sys.path.insert(0, str(SRC))
        from yaver_linux import dbus_wait

        class Bus:
            def call(self, message, timeout): return message, timeout
        self.assertEqual(dbus_wait.call(Bus(), "m", 5), ("m", 5))

    def test_every_product_connection_uses_the_safe_ways(self):
        waits = re.compile(r"QDBusInterface\(|\.waitForFinished\(|\b_?bus\.call\(|sess\.call\(|CallMode\.Block")
        files = {p: p.read_text() for p in SRC.rglob("*.py") if p.name != "dbus_wait.py" and "QtDBus" in p.read_text()}
        self.assertEqual([f"{p.name}:{n}" for p, t in files.items() for n, line in enumerate(t.splitlines(), 1) if waits.search(line)], [])
        # a file that registers objects may drop its connection only through close_bus
        self.assertEqual([p.name for p, t in files.items() if "registerObject(" in t and "disconnectFromBus(" in t], [])


if __name__ == "__main__":
    unittest.main()

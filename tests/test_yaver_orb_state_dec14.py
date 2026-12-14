"""2026-12-14 Claude kalite denetimi: Yaver Enerji Küresi, ses kapalıyken yazılı sohbette Yaver çalışırken
(`backend.busy`) "düşünüyor" yerine kırmızı "mikrofon kapalı" durumunda kalıyordu. Küre gerçek asistan
durumunu göstermeli; mikrofonun kapalı olması yalnız boşta iken öne çıkmalıdır."""
import os
import subprocess
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QObject, Property, QUrl, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine

UI = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui"


class _Voice(QObject):
    changed = Signal()

    def __init__(self, state="idle", enabled=False):
        super().__init__()
        self._state, self._enabled = state, enabled

    state = Property(str, lambda s: s._state, notify=changed)
    enabled = Property(bool, lambda s: s._enabled, notify=changed)
    microphoneActive = Property(bool, lambda s: s._enabled, notify=changed)
    inputLevel = Property(float, lambda s: 0.0, notify=changed)
    outputLevel = Property(float, lambda s: 0.0, notify=changed)


class _Backend(QObject):
    changed = Signal()

    def __init__(self, voice, busy):
        super().__init__()
        self._voice, self._busy = voice, busy

    voice = Property(QObject, lambda s: s._voice, constant=True)
    busy = Property(bool, lambda s: s._busy, notify=changed)


def _compute_state(voice_state="idle", enabled=False, busy=False):
    engine = QQmlEngine()
    backend = _Backend(_Voice(voice_state, enabled), busy)
    engine.rootContext().setContextProperty("backend", backend)
    comp = QQmlComponent(engine, QUrl.fromLocalFile(str(UI / "YaverPage.qml")))
    obj = comp.create()
    if obj is None:
        raise AssertionError(comp.errorString())
    obj.setProperty("animate", False)
    value = obj.property("assistantState")
    obj.deleteLater(); engine.deleteLater()
    return value


class YaverOrbStateTests(unittest.TestCase):
    # YaverPage holds a QQuickShortcut, which segfaults in QShortcutMap when an earlier test in the same
    # process already created a plain QCoreApplication. Then the page is loaded in a fresh process.
    @classmethod
    def setUpClass(cls):
        inst = QCoreApplication.instance()
        cls.isolated = inst is not None and not isinstance(inst, QGuiApplication)
        if not cls.isolated:
            cls.app = inst or QGuiApplication([])

    def _state(self, *, voice_state="idle", enabled=False, busy=False):
        if not self.isolated:
            return _compute_state(voice_state, enabled, busy)
        here = Path(__file__).resolve().parent
        code = ("import sys; sys.path[:0]=[%r,%r]; from PySide6.QtGui import QGuiApplication; "
                "app=QGuiApplication([]); import test_yaver_orb_state_dec14 as t; "
                "print('STATE=' + t._compute_state(%r, %r, %r))") % (str(here), str(here.parent / "src"), voice_state, enabled, busy)
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        return next(l for l in out.stdout.splitlines() if l.startswith("STATE="))[6:]

    def test_busy_text_turn_with_voice_off_shows_thinking(self):
        self.assertEqual(self._state(enabled=False, busy=True), "thinking")

    def test_voice_off_idle_shows_muted(self):
        self.assertEqual(self._state(enabled=False, busy=False), "muted")

    def test_voice_states_map(self):
        self.assertEqual(self._state(voice_state="listening", enabled=True), "listening")
        self.assertEqual(self._state(voice_state="speaking", enabled=True), "speaking")
        self.assertEqual(self._state(voice_state="transcribing", enabled=True), "thinking")
        self.assertEqual(self._state(voice_state="error", enabled=True), "error")
        self.assertEqual(self._state(voice_state="idle", enabled=True), "idle")


if __name__ == "__main__":
    unittest.main()

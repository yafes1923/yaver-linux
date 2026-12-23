"""A page left alone gives its memory back and returns as it was; one with something typed into it stays."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CODE = r'''
import os, sys, traceback
from pathlib import Path
from PySide6.QtCore import QEventLoop, QMetaObject, QObject, Qt, QTimer, QUrl
from PySide6.QtQml import QQmlApplicationEngine, qmlRegisterType
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
import yaver_linux
from yaver_linux.controller import Controller
from yaver_linux.setup_wizard import SetupWizardBridge
from yaver_linux.ui.holographic_face import HolographicFaceItem
QQuickStyle.setStyle("Basic"); app = QApplication(["x"]); rt = Path(sys.argv[1])
def rest(s):
    loop = QEventLoop(); QTimer.singleShot(int(s * 1000), loop.quit); loop.exec()
def run():
    c = Controller(rt, auto_connect=False, memory_directory=rt / "personal", alternate_profile=rt, startup_greeting_allowed=False)
    qmlRegisterType(HolographicFaceItem, "YaverUi", 1, 0, "HolographicFace")
    e = QQmlApplicationEngine()
    w = SetupWizardBridge(c.preferences, fresh_profile=False, isolated_profile=True, parent=c)
    for k, v in dict(backend=c, learning=c.learning, yaverFaceReference="", yaverFaceDefaultSource="", yaverFaceAnchors=[], setupWizard=w).items():
        e.rootContext().setContextProperty(k, v)
    e.load(QUrl.fromLocalFile(str(Path(yaver_linux.__file__).parent / "ui/Main.qml")))
    win = e.rootObjects()[0]; c.attachWindow(win)
    keys = win.property("pageKeys"); keys = keys.toVariant() if hasattr(keys, "toVariant") else keys
    page = lambda n: win.findChild(QObject, n)
    def go(k): win.setProperty("page", keys.index(k)); rest(.4)
    has = lambda o, n: o.metaObject().indexOfProperty(n) >= 0
    def walk(o):
        yield o
        for k in o.childItems(): yield from walk(k)
    go("settings"); page("settingsPage").setProperty("currentCategory", 2); go("learning"); go("logs")
    field = next(o for o in walk(page("logsPage")) if has(o, "canUndo") and not o.property("readOnly") and o.isVisible())
    field.forceActiveFocus(); QTest.keyClick(win, Qt.Key_A); go("overview")
    release = lambda: (QMetaObject.invokeMethod(win, "_releaseUnusedPages"), rest(.4))
    release(); assert page("settingsPage"), "left a moment ago: it must stay"
    win.setProperty("pageKeepMs", 0); rest(.05); go("learning"); release()
    assert not page("settingsPage"), "settings should be released"
    assert page("logsPage") and field.property("text") == "a", "typed text must stay"
    assert page("learningCenterPage"), "the page being shown must stay"
    go("settings"); assert page("settingsPage").property("currentCategory") == 2, "the category must return"
try:
    run(); print("TAMAM", flush=True); code = 0
except BaseException:
    traceback.print_exc(); code = 1
sys.stdout.flush(); sys.stderr.flush(); os._exit(code)
'''


class PageReleaseTest(unittest.TestCase):
    def test_pages_leave_and_return(self):
        with tempfile.TemporaryDirectory() as folder:
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software", "YAVER_NO_DESKTOP_SIDE_EFFECTS": "1",
                   **{f"XDG_{n}_HOME": f"{folder}/{n}" for n in ("STATE", "DATA", "CONFIG", "CACHE")}}
            done = subprocess.run([sys.executable, "-c", CODE, str(Path(folder, "profil"))], capture_output=True, text=True, timeout=90, env=env)
        self.assertIn("TAMAM", done.stdout, done.stderr[-1500:])


if __name__ == "__main__":
    unittest.main()

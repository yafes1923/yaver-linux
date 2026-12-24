"""The rules of the interface's look: a few text sizes, places that do not look like buttons, and an empty chat that only offers."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

UI = Path(__file__).resolve().parents[1] / "src/yaver_linux/ui"
STAGE = {"YaverPage.qml", "StatusOrbVisual.qml", "StatusOrb.qml", "HolographicFaceView.qml"}  # drawn scenes with their own scale
CODE = r'''
import os, sys, traceback
from pathlib import Path
from PySide6.QtCore import QEventLoop, QObject, QPointF, Qt, QTimer, QUrl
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
    win = e.rootObjects()[0]; c.attachWindow(win); rest(.6)
    def walk(o):
        yield o
        for k in o.childItems(): yield from walk(k)
    find = lambda n: next((o for o in walk(win.contentItem()) if o.objectName() == n and o.isVisible()), None)
    box = find("messageComposer")
    starter = next(o for o in walk(win.contentItem()) if o.objectName().startswith("starter_") and "Bilgisayarımı denetle" in [k.property("text") for k in walk(o)])
    assert find("homeWelcome") and starter, "an empty chat offers something to begin with"
    QTest.mouseClick(win, Qt.LeftButton, Qt.NoModifier, starter.mapToScene(QPointF(starter.width() / 2, starter.height() / 2)).toPoint()); rest(.2)
    assert box.property("text") == "Bilgisayarım neden yavaş? Ölçüp anlat.", box.property("text")
    assert box.hasActiveFocus() and not c.busy and c.chatModel.rowCount() == 0, "it fills the box and sends nothing"
try:
    run(); print("PASSED", flush=True)
except BaseException:
    traceback.print_exc(); sys.stderr.flush(); os._exit(1)
os._exit(0)
'''


class DesignRulesTest(unittest.TestCase):
    def test_text_has_five_sizes(self):
        used = {(f.name, n) for f in UI.glob("*.qml") if f.name not in STAGE for n in re.findall(r"font\.pixelSize: (\d+)\b", f.read_text(encoding="utf-8"))}
        self.assertEqual({(name, n) for name, n in used if n not in ("12", "13", "15", "18", "22")}, set())

    def test_tabs_and_filters_do_not_look_the_same(self):
        self.assertIn("tab: !chip", (UI / "TabAction.qml").read_text(encoding="utf-8"))

    def test_an_offer_fills_the_box_and_sends_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            env = os.environ | {"QT_QPA_PLATFORM": "offscreen", "YAVER_SKIP_SETUP_WIZARD": "1", "XDG_DATA_HOME": folder + "/data"}
            done = subprocess.run([sys.executable, "-c", CODE, folder], env=env, capture_output=True, text=True, timeout=60)
        self.assertIn("PASSED", done.stdout, done.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()

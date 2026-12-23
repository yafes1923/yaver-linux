"""Ctrl+K finds every page and settings section, only navigates, and stays away while a dialog has the keyboard."""
from pathlib import Path
import os
import subprocess
import sys
import unittest

ROOT = Path(__file__).parents[1]
CODE = r'''
import os, sys, tempfile, time
from pathlib import Path
from PySide6.QtCore import QEvent, QObject, Qt, QUrl
from PySide6.QtGui import QKeyEvent
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
import yaver_linux
from yaver_linux.controller import Controller
from yaver_linux.setup_wizard import SetupWizardBridge
QQuickStyle.setStyle("Basic")
app = QApplication([]); home = Path(sys.argv[1])
backend = Controller(home, auto_connect=False, memory_directory=home / "personal", background_launch=False, alternate_profile=home,
                     startup_greeting_allowed=False, automatic_startup=False)
engine = QQmlApplicationEngine(); context = engine.rootContext()
engine.addImageProvider("screen-preview", backend.visionImages); engine.addImageProvider("attachment-preview", backend.attachmentImages)
wizard = SetupWizardBridge(backend.preferences, fresh_profile=False, isolated_profile=True, parent=backend)
for key, value in dict(backend=backend, learning=backend.learning, setupWizard=wizard, yaverFaceReference="", yaverFaceDefaultSource="", yaverFaceAnchors=[]).items():
    context.setContextProperty(key, value)
engine.load(QUrl.fromLocalFile(str(Path(yaver_linux.__file__).parent / "ui/Main.qml")))
window = engine.rootObjects()[0]; backend.attachWindow(window); window.requestActivate()
def spin(seconds=0.3):
    end = time.monotonic() + seconds
    while time.monotonic() < end: app.processEvents(); time.sleep(0.005)
def press(key, modifiers=Qt.NoModifier): QTest.keyClick(window, key, modifiers); spin()
def palette(): return window.findChild(QObject, "commandPalette")
def js(value): return value.toVariant() if hasattr(value, "toVariant") else value
def write(text): palette().findChild(QObject, "commandPaletteField").setProperty("text", text); spin(0.1)
def titles(): return [r["title"] for r in js(palette().property("results"))]
spin(1)
assert palette() is None  # it costs nothing before the first use
started = time.monotonic(); QTest.keyClick(window, Qt.Key_K, Qt.ControlModifier); app.processEvents()
print("ilk açılış %.0f ms" % (1000 * (time.monotonic() - started))); spin()
assert palette().property("opened")
pages, everything = js(window.property("sections")), titles()
assert everything[:len(pages)] == pages and len(everything) == len(pages) + 9, everything
write("bilgisayarım"); assert titles() == ["Sistem Sağlığı"], titles()
write("GÖRÜNÜM"); assert titles()[0] == "Görünüm", titles()
write("gorunum"); assert titles()[0] == "Görünüm", titles()
write("yoktur böyle"); assert titles() == []
press(Qt.Key_Return); assert palette().property("opened")  # nothing to go to
write("mikrofon"); assert "Sesli Asistan" in titles(), titles()
write("sesli"); press(Qt.Key_Return); spin(1.5)
settings = window.findChild(QObject, "settingsPage")
assert not palette().property("opened") and settings.property("currentCategory") == 2
press(Qt.Key_K, Qt.ControlModifier); write("tema"); press(Qt.Key_Return)
assert settings.property("currentCategory") == 3  # with Settings already open
press(Qt.Key_K, Qt.ControlModifier); press(Qt.Key_Down); press(Qt.Key_Return)
assert window.property("page") == 1, window.property("page")
press(Qt.Key_K, Qt.ControlModifier); press(Qt.Key_Escape); assert not palette().property("opened")
press(Qt.Key_K, Qt.ControlModifier); press(Qt.Key_K, Qt.ControlModifier); assert not palette().property("opened")
from PySide6.QtCore import QMetaObject
dialog = window.findChild(QObject, "appUpdateDialog"); QMetaObject.invokeMethod(dialog, "open"); spin()
assert dialog.property("opened")
press(Qt.Key_K, Qt.ControlModifier); assert not palette().property("opened")
print("TAMAM"); sys.stdout.flush(); os._exit(0)
'''


class CommandPaletteTest(unittest.TestCase):
    def test_it_navigates_and_nothing_else(self):
        import tempfile
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                       **{f"XDG_{k}_HOME": f"{folder}/{k}" for k in ("STATE", "DATA", "CONFIG", "CACHE")})
            done = subprocess.run([sys.executable, "-c", CODE, folder], env=env, capture_output=True, text=True, timeout=90)
        self.assertIn("TAMAM", done.stdout, done.stdout + done.stderr[-3000:])
        self.assertNotRegex(done.stderr, r"CommandPalette\.qml|SettingsCategories\.qml|ReferenceError|TypeError")

    def test_choosing_reaches_no_action(self):
        source = (ROOT / "src/yaver_linux/ui/CommandPalette.qml").read_text(encoding="utf-8")
        self.assertNotIn("backend", source)


if __name__ == "__main__":
    unittest.main()

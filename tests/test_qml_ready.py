"""The interface compiled at the end of an install must be what the app itself accepts, not files Qt throws away."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LOAD = """
import sys
from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuickControls2 import QQuickStyle
QQuickStyle.setStyle("Basic")
app = QGuiApplication([]); engine = QQmlEngine()
part = QQmlComponent(engine, QUrl.fromLocalFile(sys.argv[1]))
assert not part.isError(), part.errorString()
"""


class QmlReadyTest(unittest.TestCase):
    def test_every_file_is_compiled_and_accepted_later(self):
        with tempfile.TemporaryDirectory() as folder:
            env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), QT_QPA_PLATFORM="offscreen", QML_DISK_CACHE_PATH=folder)
            done = subprocess.run([sys.executable, "-m", "yaver_linux.qml_ready", folder], env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual((done.returncode, done.stderr), (0, ""), done.stdout)
            made = {f: f.stat().st_mtime_ns for f in Path(folder).rglob("*.qmlc")}
            self.assertGreaterEqual(len(made), len(list((ROOT / "src/yaver_linux/ui").glob("[A-Z]*.qml"))))
            page = ROOT / "src/yaver_linux/ui/SettingsPage.qml"
            subprocess.run([sys.executable, "-c", LOAD, str(page)], env=env, check=True, timeout=60)
            self.assertEqual({f: f.stat().st_mtime_ns for f in Path(folder).rglob("*.qmlc")}, made)

    def test_installer_and_app_use_the_same_folder_and_style(self):
        app = (ROOT / "src/yaver_linux/app.py").read_text(encoding="utf-8")
        self.assertIn('runtime / "qml-cache"', app)
        self.assertIn('QQuickStyle.setStyle("Basic")', app)
        self.assertIn('yaver_linux.qml_ready "$ROOT/.runtime/qml-cache" ||', (ROOT / "kur.sh").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

"""tools/qml_denetle.py finds what the interface asks for and nobody offers; the interface itself is clean."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import qml_denetle
from PySide6.QtCore import Property, QObject, Slot


class Hub(QObject):
    @Slot()
    def search(self): ...

    def refresh(self): ...  # no Slot: QML cannot call it


class Backend(QObject):
    def __init__(self):
        super().__init__()
        self._hub = Hub()

    @Property(QObject, constant=True)
    def hub(self):
        return self._hub


class QmlCheckTest(unittest.TestCase):
    def test_a_method_that_qml_cannot_call_is_found(self):
        page = "Item {\n property var hub: backend.hub\n onA: { backend.hub.search(); backend.hub.refresh(); hub.nothing() } // backend.gone()\n}"
        found = "\n".join(qml_denetle.check_members({"A.qml": qml_denetle.without_comments(page)}, {"backend": Backend()}))
        self.assertIn("backend.hub.refresh", found)
        self.assertIn("hub.nothing", found)
        self.assertNotIn("search", found)
        self.assertNotIn("gone", found)

    def test_a_colour_that_the_theme_lacks_is_found(self):
        sources = {"Theme.qml": "readonly property color accent: 1", "A.qml": "color: theme.accent\ncolor: theme.acent"}
        self.assertEqual(qml_denetle.check_theme(sources), ["tema   A.qml:2  theme.acent"])

    def test_the_interface_is_clean(self):
        done = subprocess.run([sys.executable, ROOT / "tools/qml_denetle.py", "--hizli"], capture_output=True, text=True, timeout=120,
                              env=dict(os.environ, PYTHONPATH=str(ROOT / "src")))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()

"""Small components share one palette, and it follows the chosen theme like an own copy does."""
import os
from pathlib import Path
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Property, QObject, QUrl, Signal
from PySide6.QtGui import QColor
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).parents[1]
UI = ROOT / "src/yaver_linux/ui"


class Backend(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.name = "obsidian"

    @Property(str, notify=changed)
    def themeName(self):
        return self.name

    @Property(bool, notify=changed)
    def reducedMotion(self):
        return False


class SharedThemeTest(unittest.TestCase):
    def test_all_follow_the_theme_and_agree_with_an_own_copy(self):
        self.app = QApplication.instance() or QApplication([])
        backend = self.backend = Backend()
        engine = self.engine = QQmlEngine()
        engine.rootContext().setContextProperty("backend", backend)
        part = QQmlComponent(engine)
        part.setData(b"""import QtQuick
            Item {
                Theme { id: own }
                property color own_accent: own.accent
                property color shared: SharedTheme.accent
                ActionButton { text: "a" }
                UiCheck { }
                UiCombo { model: ["a"] }
            }""", QUrl.fromLocalFile(str(UI / "Deneme.qml")))
        item = part.create()
        self.assertIsNotNone(item, part.errorString())
        own = [o for o in item.findChildren(QObject) if o.metaObject().className().startswith("Theme_")]
        self.assertEqual(len(own), 1)  # only the one written above
        seen = set()
        for name in ("obsidian", "classic_blue", "sandstone"):
            backend.name = name
            backend.changed.emit()
            self.assertEqual(item.property("shared"), item.property("own_accent"))
            seen.add(QColor(item.property("shared")).name())
        self.assertEqual(len(seen), 3)

    def test_the_package_carries_the_file_that_makes_it_shared(self):
        self.assertIn("singleton SharedTheme", (UI / "qmldir").read_text())
        self.assertIn('"ui/qmldir"', (ROOT / "pyproject.toml").read_text())


if __name__ == "__main__":
    unittest.main()

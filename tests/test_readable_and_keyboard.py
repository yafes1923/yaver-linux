"""Small texts stay readable on every surface, and drawn buttons answer the keyboard like a click."""
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

UI = Path(__file__).resolve().parents[1] / "src/yaver_linux/ui"
PRESS = """
import sys
from PySide6.QtCore import Qt, QUrl
from PySide6.QtQml import QQmlComponent
from PySide6.QtQuick import QQuickView
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
QQuickStyle.setStyle("Basic")
app = QApplication([]); view = QQuickView()
part = QQmlComponent(view.engine())
part.setData(b'''import QtQuick
Item { width: 200; height: 80; property int hits: 0; property bool open: true
  Rectangle { objectName: "drawn"; width: 80; height: 30; radius: 8; ClickArea { enabled: parent.parent.open; onClicked: parent.parent.hits += 1 } } }''', QUrl.fromLocalFile(sys.argv[1] + "/Probe.qml"))
item = part.create(); assert item, part.errorString()
view.setContent(QUrl(), part, item); view.show(); view.requestActivate(); QTest.qWait(50)
QTest.keyClick(view, Qt.Key_Tab); drawn = item.childItems()[0]
assert drawn.property("activeFocus"), "Tab does not reach it"
for key in (Qt.Key_Space, Qt.Key_Return, Qt.Key_A): QTest.keyClick(view, key)
QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, drawn.boundingRect().center().toPoint())
assert item.property("hits") == 3, item.property("hits")
item.setProperty("open", False); QTest.keyClick(view, Qt.Key_Space)
assert item.property("hits") == 3
print("tamam")
"""


def light(colour):
    parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    parts = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in parts]
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


class ReadableAndKeyboardTest(unittest.TestCase):
    def test_text_colours_reach_four_and_a_half_to_one(self):
        theme = (UI / "Theme.qml").read_text(encoding="utf-8")
        palette = {name: re.findall(r"#[0-9A-Fa-f]{6}", values) for name, values in re.findall(r"color (\w+): pick\(([^)]*)\)", theme)}
        for ink in ("text", "textSecondary", "muted", "subtle"):
            for ground in ("background", "sidebar", "surface", "surfaceAlt", "raised"):
                for number, name in enumerate(("obsidian", "classic_blue", "sandstone")):
                    low, high = sorted((light(palette[ink][number]), light(palette[ground][number])))
                    self.assertGreaterEqual(round((high + 0.05) / (low + 0.05), 2), 4.5, (name, ink, ground))

    def test_no_text_is_smaller_than_ten_pixels(self):
        small = [f.name for f in UI.glob("*.qml") if re.search(r"font\.pixelSize:\s*[1-9]\b", f.read_text(encoding="utf-8"))]
        self.assertEqual(small, [])

    def test_a_drawn_button_is_reached_and_pressed_by_keyboard(self):
        done = subprocess.run([sys.executable, "-c", PRESS, str(UI)], capture_output=True, text=True, timeout=60, env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        self.assertEqual((done.stdout.strip(), done.stderr.strip()), ("tamam", ""))

    def test_consent_and_destructive_buttons_do_not_use_it(self):
        for file in UI.glob("*.qml"):
            text = file.read_text(encoding="utf-8")
            for match in re.finditer(r"\bClickArea \{", text):
                near = text[match.start():match.start() + 300]
                self.assertNotRegex(near, r"approve|confirm|Root|delete|remove", file.name)


if __name__ == "__main__":
    unittest.main()

"""Every drop-down says what it chooses, not only the chosen value."""
import os
from pathlib import Path
import re
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
UI = Path(__file__).resolve().parents[1] / "src/yaver_linux/ui"


class ComboNames(unittest.TestCase):
    def test_every_combo_has_a_label(self):
        missing = []
        for page in UI.glob("*.qml"):
            lines = page.read_text(encoding="utf-8").splitlines()
            for i, line in enumerate(lines):
                if not re.search(r"\bUiCombo *\{", line):
                    continue
                depth, block = 0, []
                for row in lines[i:]:
                    block.append(row)
                    depth += row.count("{") - row.count("}")
                    if depth <= 0:
                        break
                if not re.search(r"\blabel:|Accessible\.name:", "\n".join(block)):
                    missing.append(f"{page.name}:{i + 1}")
        self.assertEqual(missing, [])

    def test_the_accessible_name_carries_label_and_value(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QAccessible, QGuiApplication
        from PySide6.QtQml import QQmlComponent, QQmlEngine
        app = QGuiApplication.instance() or QGuiApplication([])
        engine = QQmlEngine()
        comp = QQmlComponent(engine)
        comp.setData(b'import QtQuick\nUiCombo { label: "Model"; model: ["Terra", "Sol"] }', QUrl.fromLocalFile(str(UI / "Deneme.qml")))
        combo = comp.create()
        self.assertIsNotNone(combo, comp.errorString())
        app.processEvents()
        self.assertEqual(QAccessible.queryAccessibleInterface(combo).text(QAccessible.Text.Name), "Model: Terra")


if __name__ == "__main__":
    unittest.main()

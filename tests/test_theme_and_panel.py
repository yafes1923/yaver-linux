import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from yaver_linux.controller import Controller
from yaver_linux.preferences import Preferences
from yaver_linux.presentation import message_html


PROJECT = Path(__file__).resolve().parents[1]

QML_CHECK_SCRIPT = r'''
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlExpression, qmlContext
from PySide6.QtTest import QTest
from shiboken6 import isValid

from yaver_linux.controller import Controller


def walk(item):
    if not isValid(item):
        return
    yield item
    for child in item.childItems():
        yield from walk(child)


def visible_by_name(root, name):
    return [n for n in walk(root) if n.objectName() == name and n.isVisible()]


def check_right_aligned(root, expected_names):
    tools = visible_by_name(root, "conversationTools")[0]
    controls = {name: visible_by_name(tools, name)[0] for name in expected_names}
    for group in {node.mapToItem(tools, 0, 0).y() for node in controls.values()}:
        row = [node for node in controls.values() if node.mapToItem(tools, 0, 0).y() == group]
        assert abs(max(node.mapToItem(tools, node.width(), 0).x() for node in row) - tools.width()) < 2
    assert all(node.mapToItem(tools, 0, 0).x() >= 0 for node in controls.values())


app = QGuiApplication(["jarvis-theme-panel-test"])
with tempfile.TemporaryDirectory(prefix="jarvis-ui-panel-") as tmp:
    d = Path(tmp)
    with patch.dict(os.environ, {"XDG_DATA_HOME": str(d / "data")}):
        c = Controller(d, auto_connect=False)
        engine = QQmlApplicationEngine()
        warnings = []
        engine.warnings.connect(lambda w: warnings.extend(str(x.toString()) for x in w))
        engine.rootContext().setContextProperty("backend", c)
        qml = Path(sys.argv[1])
        engine.load(QUrl.fromLocalFile(str(qml)))
        try:
            assert engine.rootObjects(), f"QML failed to load: {warnings}"
            win = engine.rootObjects()[0]
            QTest.qWait(80)

            # 1. Obsidian Black default colors
            assert QColor(win.property("color")).name().lower() == "#080808", win.property("color")
            sidebar = visible_by_name(win.contentItem(), "navigationPanel")[0]
            assert QColor(sidebar.property("color")).name().lower() == "#111111", sidebar.property("color")

            # 2. Instant switch to Classic Blue without restart
            c.setThemeName("classic_blue")
            QTest.qWait(50)
            assert QColor(win.property("color")).name().lower() == "#080f19", win.property("color")
            assert QColor(sidebar.property("color")).name().lower() == "#0b1420", sidebar.property("color")

            # 3. Switch back to Obsidian Black
            c.setThemeName("obsidian")
            QTest.qWait(50)
            assert QColor(win.property("color")).name().lower() == "#080808"

            # 4. Panel closed by default -> fallback modeSelector in top bar, sidebarProviderStatus visible
            assert not c.orbPanelOpen
            assert len(visible_by_name(win.contentItem(), "modeSelector")) == 1
            assert len(visible_by_name(win.contentItem(), "jarvisIdentity")) == 0
            assert len(visible_by_name(win.contentItem(), "sidebarProviderStatus")) == 1
            assert len(visible_by_name(win.contentItem(), "chatActionsMenuButton")) == 1
            assert len(visible_by_name(win.contentItem(), "copyChatMessage")) == 0
            primary_tools = ["modeSelector", "voiceSessionToggle", "startScreenShare", "chatActionsMenuButton", "toggleOrbPanel"]
            check_right_aligned(win.contentItem(), primary_tools + ["researchStatusPanel"])
            assert not visible_by_name(win.contentItem(), "liveTelemetryLabel")
            assert not visible_by_name(win.contentItem(), "screenCloudNotice")

            # 5. Open right Yaver panel -> modeSelector moves inside jarvisIdentity (zero duplication)
            #    and bottom-left sidebarProviderStatus hides on Overview so status is not duplicated
            c.setOrbPanelOpen(True)
            QTest.qWait(100)
            panels = visible_by_name(win.contentItem(), "jarvisIdentity")
            assert len(panels) == 1
            modes = visible_by_name(win.contentItem(), "modeSelector")
            assert len(modes) == 1
            assert len(visible_by_name(win.contentItem(), "sidebarProviderStatus")) == 0
            panel_item = panels[0]
            assert panel_item.width() <= 225, f"right panel too wide: {panel_item.width()}"
            assert len(visible_by_name(panel_item, "modeSelector")) == 0, "duplicate modeSelector inside right panel"

            # 6. Compact status strip directly underneath Yaver identity (not pushed to panel bottom)
            strips = visible_by_name(win.contentItem(), "jarvisPanelStatusStrip")
            assert len(strips) == 1
            strip_pos = strips[0].mapToItem(panel_item, 0, 0)
            assert strip_pos.y() < panel_item.height() * 0.72, f"status strip pushed too far down: {strip_pos.y()} vs {panel_item.height()}"
            assert len(visible_by_name(win.contentItem(), "panelModelStatus")) == 1
            assert len(visible_by_name(win.contentItem(), "panelSearchModeStatus")) == 1
            for name in ("panelModelStatus", "panelSearchModeStatus"):
                node = visible_by_name(panel_item, name)[0]
                alignment, _ = QQmlExpression(qmlContext(node), node, "Number(horizontalAlignment)").evaluate()
                assert alignment == Qt.AlignmentFlag.AlignHCenter.value
                assert abs(node.mapToItem(panel_item, node.width() / 2, 0).x() - panel_item.width() / 2) < 2
            assert QColor(visible_by_name(panel_item, "jarvisPanelTitle")[0].property("color")).name() == "#22d3ee"

            # 7. The three primary controls fill the right edge of the toolbar.
            tools = visible_by_name(win.contentItem(), "conversationTools")[0]
            visible_tool_names = [n.objectName() for n in sorted(walk(tools), key=lambda n: n.mapToItem(tools, 0, 0).x())
                                  if n.isVisible() and n.objectName() in primary_tools + ["researchStatusPanel"]]
            assert visible_tool_names == primary_tools, visible_tool_names
            check_right_aligned(win.contentItem(), primary_tools)
            win.resize(800, 700)
            QTest.qWait(80)
            check_right_aligned(win.contentItem(), primary_tools)

            # 8. Appearance settings page has themeSelector, and sidebarProviderStatus reappears on non-Overview pages
            win.setProperty("page", win.property("settingsIndex"))
            QTest.qWait(40)
            assert len(visible_by_name(win.contentItem(), "sidebarProviderStatus")) == 1
            settings = visible_by_name(win.contentItem(), "settingsPage")[0]
            settings.setProperty("currentCategory", 3)
            QTest.qWait(40)
            theme_boxes = visible_by_name(win.contentItem(), "themeSelector")
            assert len(theme_boxes) == 1
            assert theme_boxes[0].property("currentIndex") == 0

            assert warnings == [], f"QML warnings: {warnings}"
        finally:
            for obj in engine.rootObjects():
                obj.close()
            del engine
            c.close()
print("QML_THEME_PANEL_OK")
'''


class ThemeAndPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication(["jarvis-test"])

    def test_1_theme_default_switch_and_persistence(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-theme-") as tmp:
            d = Path(tmp)
            prefs = Preferences(d)
            self.assertEqual(prefs.values["theme"], "obsidian")
            c = Controller(d, auto_connect=False)
            try:
                self.assertEqual(c.themeName, "obsidian")
                self.assertIn("#101010", message_html("```bash\nls\n```", theme="obsidian"))
                self.assertIn("#0b1523", message_html("```bash\nls\n```", theme="classic_blue"))
                c.setThemeName("classic_blue")
                self.assertEqual(c.themeName, "classic_blue")
                c.setThemeName("invalid_theme")
                self.assertEqual(c.themeName, "classic_blue")
            finally:
                c.close()
            c2 = Controller(d, auto_connect=False)
            try:
                self.assertEqual(c2.themeName, "classic_blue")
            finally:
                c2.close()

    def test_2_qml_theme_and_right_panel_layout(self):
        env = dict(os.environ)
        env["QT_QPA_PLATFORM"] = "offscreen"
        env["PYTHONPATH"] = str(PROJECT / "src")
        qml = PROJECT / "src" / "yaver_linux" / "ui" / "Main.qml"
        res = subprocess.run(
            [sys.executable, "-c", QML_CHECK_SCRIPT, str(qml)],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("QML_THEME_PANEL_OK", res.stdout)


if __name__ == "__main__":
    unittest.main()

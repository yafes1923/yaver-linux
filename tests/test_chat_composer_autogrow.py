"""Focused QML regression tests for the auto-growing chat composer in ChatPanel.qml."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))


class ChatComposerAutoGrowTests(unittest.TestCase):
    def test_chat_panel_qml_declares_40pct_cap_scroll_cursor_and_bottom_aligned_buttons(self) -> None:
        qml = (ROOT / "src" / "yaver_linux" / "ui" / "ChatPanel.qml").read_text(encoding="utf-8")
        self.assertIn("Math.floor(hostWindowHeight * 0.40)", qml)
        self.assertIn("readonly property bool isOverflowing: contentNeededHeight > maxComposerHeight", qml)
        self.assertIn("function ensureCursorVisible()", qml)
        self.assertIn("selectByKeyboard: true", qml)
        self.assertIn("ScrollBar.vertical.policy: composerFrame.isOverflowing ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff", qml)
        self.assertEqual(qml.count("Layout.alignment: Qt.AlignBottom"), 2)

    def test_composer_grows_caps_at_40pct_scrolls_and_resets_on_send(self) -> None:
        import subprocess
        script = r"""
import json, os, sys, tempfile
from pathlib import Path
os.environ.setdefault("YAVER_SKIP_SETUP_WIZARD", "1")
os.environ.setdefault("YAVER_DESKTOP_SIDE_EFFECTS", "0")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QUICK_BACKEND"] = "software"
root = Path(sys.argv[1])
sys.path.insert(0, str(root / "src"))
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtTest import QTest
from shiboken6 import isValid
from yaver_linux.controller import Controller
from yaver_linux.credentials import isolate_profile

def walk(node):
    if not isValid(node):
        return
    yield node
    for c in node.childItems():
        yield from walk(c)

def find(content, name):
    for n in walk(content):
        if isValid(n) and n.objectName() == name and n.isVisible():
            return n
    raise AssertionError(name)

with tempfile.TemporaryDirectory(prefix="yaver-composer-unit-") as tmp:
    tp = Path(tmp)
    os.environ["XDG_DATA_HOME"] = str(tp / "data")
    isolate_profile(tp / "runtime")
    app = QGuiApplication([])
    engine = QQmlApplicationEngine()
    backend = Controller(tp / "runtime", auto_connect=False, memory_directory=tp / "data" / "yaver-linux")
    sent = []
    backend.sendMessage = lambda m: (sent.append(m) or True)
    engine.rootContext().setContextProperty("backend", backend)
    engine.load(str(root / "src" / "yaver_linux" / "ui" / "Main.qml"))
    win = engine.rootObjects()[0]
    win.resize(1120, 760)
    win.show()
    QTest.qWait(250)
    content = win.contentItem()
    frame = find(content, "composerFrame")
    composer = find(content, "messageComposer")
    scroll = find(content, "composerScrollView")
    attach = find(content, "attachFileButton")
    send_btn = find(content, "sendMessageButton")

    h_short = float(frame.height())
    b_short = float(frame.mapToScene(QPointF(0, frame.height())).y())

    composer.setProperty("text", "\n".join(f"Satır {i}: otomatik büyüme testi." for i in range(1, 8)))
    composer.setProperty("cursorPosition", len(composer.property("text")))
    QTest.qWait(150)
    h_med = float(frame.height())
    b_med = float(frame.mapToScene(QPointF(0, frame.height())).y())
    assert h_med > h_short and abs(b_med - b_short) <= 1.0, (h_short, h_med, b_short, b_med)
    assert not bool(frame.property("isOverflowing"))

    long_txt = "\n".join(f"Satır {i:02d}: uzun metin kaydırma ve imleç görünürlüğü." for i in range(1, 45))
    composer.setProperty("text", long_txt)
    composer.setProperty("cursorPosition", len(long_txt))
    QTest.qWait(200)
    h_long_760 = float(frame.height())
    assert h_long_760 == 304.0 and bool(frame.property("isOverflowing")), h_long_760

    win.resize(900, 520)
    QTest.qWait(200)
    h_long_520 = float(frame.height())
    assert h_long_520 == 208.0, h_long_520

    win.resize(1280, 980)
    QTest.qWait(200)
    h_long_980 = float(frame.height())
    assert h_long_980 == 392.0, h_long_980

    fb = float(frame.mapToScene(QPointF(0, frame.height())).y())
    ab = float(attach.mapToScene(QPointF(0, attach.height())).y())
    sb = float(send_btn.mapToScene(QPointF(0, send_btn.height())).y())
    assert abs((fb - ab) - (fb - sb)) <= 1.0, (fb - ab, fb - sb)

    center = send_btn.mapToScene(QPointF(send_btn.width() / 2, send_btn.height() / 2)).toPoint()
    QTest.mouseClick(win, Qt.LeftButton, Qt.NoModifier, center)
    QTest.qWait(200)
    assert len(sent) == 1
    assert float(frame.height()) == 66.0
    assert not bool(frame.property("isOverflowing"))
    flick = scroll.property("contentItem")
    assert float(flick.property("contentY") or 0.0) == 0.0
    print("OK", flush=True)
    os._exit(0)
"""
        r = subprocess.run(
            [sys.executable, "-c", script, str(ROOT)],
            capture_output=True, text=True, timeout=30, check=False,
        )
        self.assertEqual(r.returncode, 0, msg=f"STDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}")
        self.assertIn("OK", r.stdout)


if __name__ == "__main__":
    unittest.main()

"""2026-12-13 live: reopening an 18-message conversation froze Yaver and grew RSS to ~9 GB.

ListView estimates contentHeight from the delegates it has created. Positioned at the end, a different set of
delegates exists, so the estimate flipped between two values (1854 <-> 2420 px). onContentHeightChanged treated
every rise as new content and positioned at the end again: an endless relayout that recreated rich-text
delegates each round. The structure below (line lengths and statuses of that conversation, neutral filler text)
reproduces it in the real Main.qml.
"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

STRUCTURE = [
    ["user", "", [204]],
    ["assistant", "Kısmen tamamlandı", [186, 0, 190, 0, 217]],
    ["user", "", [200]],
    ["assistant", "Kısmen tamamlandı", [312, 0, 190]],
    ["user", "", [213]],
    ["assistant", "", [177, 0, 179, 0, 114, 0, 110, 63]],
    ["user", "", [238]],
    ["assistant", "Kısmen tamamlandı", [124, 0, 222, 0, 90]],
]


class ChatReopenLayoutLoopTests(unittest.TestCase):
    def test_reopened_conversation_settles_without_a_relayout_loop(self):
        repo = Path(__file__).resolve().parents[1]
        script = f"""
import os, sys, tempfile, threading, time
from pathlib import Path
from PySide6.QtCore import QUrl, QObject
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
QQuickStyle.setStyle("Basic")
app = QGuiApplication(["reopen-loop"])
from yaver_linux.controller import Controller

def rss_mb():
    return int(open('/proc/self/statm').read().split()[1]) * 4096 // 2**20

def guard():  # never let a regression eat the host's memory
    while True:
        time.sleep(0.2)
        if rss_mb() > 1200:
            print("RUNAWAY rss", rss_mb(), flush=True)
            os._exit(9)
VIEW = []
threading.Thread(target=guard, daemon=True).start()

filler = "Rapor düzeni denetlendi ve sonuç kullanıcıya bildirildi; dosya korunuyor. " * 40
messages = [{{"role": role, "status": status, "time": "10:00", "source": "typed", "sources": [],
             "text": "\\n".join(filler[:n].rstrip() for n in lines)}} for role, status, lines in {STRUCTURE!r}]
with tempfile.TemporaryDirectory(prefix="jarvis-reopen-") as td:
    rt = Path(td) / "rt"; rt.mkdir()
    ctrl = Controller(rt, auto_connect=False, memory_directory=Path(td) / "pers")
    engine = QQmlApplicationEngine()
    engine.addImageProvider("screen-preview", ctrl.visionImages)
    engine.rootContext().setContextProperty("backend", ctrl)
    engine.load(QUrl.fromLocalFile({str(repo / 'src' / 'yaver_linux' / 'ui' / 'Main.qml')!r}))
    window = engine.rootObjects()[0]
    view = window.findChild(QObject, "messageHistory")
    VIEW.append(view)
    changes = [0]
    view.contentHeightChanged.connect(lambda: changes.__setitem__(0, changes[0] + 1))
    for _ in range(10): app.processEvents()
    ctrl._messages = messages
    ctrl.messagesChanged.emit(); ctrl.conversationOpened.emit()
    started = time.time()
    while time.time() - started < 3 and changes[0] < 300:
        app.processEvents(); time.sleep(0.005)
    settled = changes[0]
    y = float(view.property("contentY")); origin = float(view.property("originY"))
    height = float(view.property("height")); content = float(view.property("contentHeight"))
    print("changes", settled, "contentY", y, "originY", origin, flush=True)
    assert settled < 60, f"relayout loop: {{settled}} contentHeight changes in 3 s"
    assert y + height >= origin + content - 40, "view did not end at the latest message"
    os._exit(0)
"""
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(repo / "src"))
        done = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, f"stdout={done.stdout}\nstderr={done.stderr[-2000:]}")


if __name__ == "__main__":
    unittest.main()

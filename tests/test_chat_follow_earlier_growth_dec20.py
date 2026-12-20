"""2026-12-20 live: pictures of an earlier answer arrived after the next turn began and pushed the newest
messages 280 px below the view, because only growth of the last row was followed."""
import os
import subprocess
import sys
import unittest
from pathlib import Path

SCRIPT = r"""
import os, sys, tempfile, time
from pathlib import Path
from PySide6.QtCore import QObject, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
QQuickStyle.setStyle("Basic")
app = QGuiApplication(["follow-growth"])
from yaver_linux.controller import Controller
td = tempfile.mkdtemp(prefix="yaver-follow-")
ctrl = Controller(Path(td) / "rt", auto_connect=False, memory_directory=Path(td) / "mem")
engine = QQmlApplicationEngine()
engine.addImageProvider("screen-preview", ctrl.visionImages)
engine.rootContext().setContextProperty("backend", ctrl)
engine.load(QUrl.fromLocalFile(sys.argv[1]))
window = engine.rootObjects()[0]  # kept: the wrapper owns what findChild returns
view = window.findChild(QObject, "messageHistory")

def below():  # px of content below the visible part
    return float(view.property("originY")) + float(view.property("contentHeight")) - float(view.property("contentY")) - float(view.property("height"))

def settle(done, limit=6):
    t = time.monotonic(); good = 0
    while time.monotonic() - t < limit and good < 20:
        app.processEvents(); time.sleep(0.005); good = good + 1 if done() else 0
    return good >= 20

def show():
    ctrl.messagesChanged.emit()

row = lambda role, text: {"role": role, "text": text, "status": "", "time": "10:00", "source": "typed", "sources": []}
ctrl._messages = [row("user", "Soru"), row("assistant", "Uzun yanıt satırı.\n\n" * 25), row("user", "Takip"), row("assistant", "Kısa yanıt.")]
show()
print("START", settle(lambda: abs(below()) < 2), flush=True)
before = float(view.property("contentHeight"))
ctrl._messages[1] = row("assistant", "Uzun yanıt satırı.\n\n" * 40); show()
print("GREW", settle(lambda: float(view.property("contentHeight")) > before + 100), flush=True)
print("FOLLOWED", settle(lambda: abs(below()) < 2), round(below()), flush=True)
view.setProperty("followTail", False); view.setProperty("contentY", float(view.property("originY")))
settle(lambda: True); ctrl._messages[1] = row("assistant", "Uzun yanıt satırı.\n\n" * 55); show(); settle(lambda: True)
print("READING_KEPT", below() > 200, flush=True)
os._exit(0)
"""


class FollowEarlierGrowth(unittest.TestCase):
    def test_growth_of_an_earlier_answer_keeps_the_newest_message_visible(self):
        repo = Path(__file__).resolve().parents[1]
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(repo / "src"), YAVER_SKIP_SETUP_WIZARD="1")
        out = subprocess.run([sys.executable, "-c", SCRIPT, str(repo / "src/yaver_linux/ui/Main.qml")], env=env,
                             capture_output=True, text=True, timeout=90)
        for wanted in ("START True", "GREW True", "FOLLOWED True", "READING_KEPT True"):
            self.assertIn(wanted, out.stdout, out.stdout + out.stderr[-1500:])


if __name__ == "__main__":
    unittest.main()

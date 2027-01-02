"""The Yaver page's stage: real steps, a real window and the whole answer as cards (stage.py, YaverStage.qml)."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QObject, Signal

from yaver_linux.message_model import MessageModel
from yaver_linux.stage import Stage, answer_cards, percent_in, window_of

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "src/yaver_linux/ui"


class Fake(QObject):
    messagesChanged = Signal()
    reducedMotion = True
    themeName = "obsidian"

    def __init__(self):
        super().__init__()
        self.messages, self.busy, self._conversation_id = [], False, "a"

    def ask(self, text="soru"):
        self.busy = True
        self.messages = self.messages + [{"role": "user", "text": text}, {"role": "assistant", "text": "", "status": "Yanıt bekleniyor"}]
        self.messagesChanged.emit()

    def reply(self, **fields):
        self.messages[-1] = dict(self.messages[-1], **fields)
        self.messagesChanged.emit()


def tool(capability, ok=True, denied=False, summary="özet", **data):
    return SimpleNamespace(capability=capability, ok=ok, denied=denied, elapsed_ms=120, summary_tr=summary, data=data)


def rows(model: MessageModel):
    return list(model._rows)


class CardTests(unittest.TestCase):
    def test_the_answer_is_cut_into_cards_in_its_own_order(self):
        cards = answer_cards("Durum iyi. Az önce ölçtüm.\n\n## Kritik\n- ❌ **Disk:** %93 dolu\n- **Ağ:** çalışıyor\n\n| a | b |\n|---|---|\n| 1 | 2 |")
        self.assertEqual([c["kind"] for c in cards], ["headline", "prose", "section", "tiles", "block"])
        self.assertEqual(cards[0]["text"], "Durum iyi.")
        self.assertEqual(cards[2]["tone"], "danger")
        disk, net = cards[3]["tiles"]
        self.assertEqual((disk["title"], disk["value"], disk["tone"], disk["ratio"]), ("Disk", "%93 dolu", "danger", 0.93))
        self.assertEqual((net["tone"], net["ratio"]), ("", -1.0))

    def test_no_word_of_the_answer_gets_lost(self):
        text = ("Giriş cümlesi. İkinci cümle burada.\n\nAra paragraf\nikinci satır\n\n### Başlık\n1. Birinci adım\n   iç satır\n2. İkinci adım\n"
                "- alfa\n  - beta\n- gama\n\nKapanış [bağ](https://ornek.org).\n\n```sh\necho selam\n```\n<details><summary>Fazlası</summary>\n\nsaklı satır\n</details>")
        shown = repr(answer_cards(text))
        for word in re.findall(r"\w{4,}", re.sub(r"</?\w+>", " ", text)):
            self.assertIn(word, shown)

    def test_a_long_or_single_entry_stays_text(self):
        self.assertEqual([c["kind"] for c in answer_cards("- " + "uzun " * 80 + "\n- kısa")], ["prose"])
        self.assertEqual([c["kind"] for c in answer_cards("Bak:\n- tek madde")][-1], "prose")

    def test_a_bar_needs_exactly_one_written_percentage(self):
        self.assertEqual(percent_in("%93 dolu"), 0.93)
        self.assertEqual(percent_in("12,5 %"), 0.125)
        for value in ("%10 ile %20", "93 GB", "%140", "sürüm 6.12"):
            self.assertEqual(percent_in(value), -1.0, value)

    def test_windows_come_only_from_what_a_tool_returned(self):
        page = window_of("browser.navigate", {"url": "https://ornek.org", "title": "Örnek"})
        self.assertEqual((page["app"], page["address"], page["image"]), ("browser", "https://ornek.org", ""))
        shell = window_of("system.safe_command", {"command": "uname", "output": "Linux", "exit_code": 0})
        self.assertEqual((shell["app"], shell["text"], shell["exitCode"]), ("terminal", "Linux", 0))
        self.assertIsNone(window_of("files.find", {"image_data_url": "https://dis.example/x.png"}))
        self.assertIsNone(window_of("files.find", {"path": "/tmp/a"}))


class StageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.chat = Fake()
        self.stage = Stage(self.chat)

    def test_a_request_opens_the_stage_and_its_answer_changes_the_scene(self):
        self.assertFalse(self.stage.active)
        self.chat.ask("diski göster")
        self.assertEqual((self.stage.scene, self.stage.question), ("live", "diski göster"))
        self.chat.reply(status="Yanıtlanıyor", progressText="Diske bakıyorum.")
        self.stage.tool_executed(tool("system.disks_inspect"))
        self.assertEqual([(r["title"], r["state"]) for r in rows(self.stage.steps)], [("Diske bakıyorum", "done")])
        self.assertEqual(self.stage.topics, ["system"])
        self.chat.reply(status="Tamamlandı", progressText="", text="Disk iyi.")
        self.assertEqual(self.stage.scene, "answer")
        self.assertEqual(rows(self.stage.cards), [{"kind": "headline", "text": "Disk iyi.", "tone": ""}])

    def test_a_step_is_never_called_done_without_a_result(self):
        self.chat.ask()
        self.chat.reply(progressText="Birinci")
        self.chat.reply(progressText="İkinci")
        self.stage.tool_executed(tool("files.find", ok=False, summary="Bulunamadı"))
        self.chat.reply(progressText="Üçüncü")
        self.chat.reply(status="Tamamlandı", text="Olmadı.")
        self.assertEqual([r["state"] for r in rows(self.stage.steps)], ["unknown", "failed", "unknown"])

    def test_a_desktop_engine_step_is_shown_without_what_was_typed(self):
        self.chat.ask()
        self.stage.engine_step({"ad": "yaz", "satir": 'yaz("gizli cümle")'})
        QCoreApplication.processEvents()
        row = rows(self.stage.steps)[0]
        self.assertEqual(row["state"], "ran")
        self.assertNotIn("gizli", row["title"])
        self.assertEqual(self.stage.topics, ["desktop"])

    def test_opening_another_conversation_does_not_open_the_stage(self):
        self.chat._conversation_id, self.chat.messages = "b", [{"role": "user", "text": "eski"}, {"role": "assistant", "text": "eski yanıt", "status": ""}]
        self.chat.messagesChanged.emit()
        self.assertFalse(self.stage.active)
        self.chat.ask("yeni")
        self.assertTrue(self.stage.active)

    def test_an_instant_local_answer_is_shown_too(self):
        self.chat.messages = [{"role": "user", "text": "saat kaç"}, {"role": "assistant", "text": "14.05", "status": ""}]
        self.chat.messagesChanged.emit()
        self.assertEqual(self.stage.scene, "answer")

    def test_closing_forgets_the_picture_and_the_next_request_opens_again(self):
        self.chat.ask()
        self.stage.tool_executed(tool("browser.screenshot", url="https://ornek.org", image_data_url="data:image/png;base64,AAAA"))
        self.assertTrue(self.stage.window["image"])
        self.stage.dismiss()
        self.assertEqual((self.stage.active, self.stage.window, rows(self.stage.cards)), (False, {}, []))
        self.chat.reply(status="Tamamlandı", text="Bitti.")
        self.assertFalse(self.stage.active)
        self.chat.ask("bir daha")
        self.assertTrue(self.stage.active)


PAGE = r"""
import sys
sys.path[:0] = [sys.argv[1] + "/src", sys.argv[1] + "/tests"]
from PySide6.QtCore import QEventLoop, QObject, Property, QTimer, QUrl, Signal, Slot, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickView
from yaver_linux.stage import Stage
import test_stage_jan02 as t
bad = []
qInstallMessageHandler(lambda _t, _c, m: bad.append(m))
class Backend(t.Fake):
    sent = []
    busyNow = Signal(); engine = True; stopped = 0
    stage = Property(QObject, lambda s: s._stage, constant=True)
    themeName = Property(str, lambda s: "obsidian", constant=True)
    reducedMotion = Property(bool, lambda s: True, constant=True)
    yaverViewMode = Property(str, lambda s: "orb", constant=True)
    desktopEngineBusy = Property(bool, lambda s: s.engine, notify=busyNow)
    @Slot(str, result=bool)
    def sendMessage(self, text): self.sent.append(text); return True
    @Slot()
    def stopDesktopEngine(self): self.stopped += 1
    @Slot(str, bool, "QVariantList", bool, result=str)
    def messageHtml(self, text, *_): return text
app = QGuiApplication([])
b = Backend(); b._stage = Stage(b, b)
v = QQuickView(); v.rootContext().setContextProperty("backend", b); v.setResizeMode(QQuickView.SizeRootObjectToView)
v.setSource(QUrl.fromLocalFile(sys.argv[1] + "/src/yaver_linux/ui/YaverPage.qml")); v.resize(760, 640); v.show()
def wait(ms=60):
    loop = QEventLoop(); QTimer.singleShot(ms, loop.quit); loop.exec()
root = v.rootObject()
def find(name, item=None):  # delegates are children of the scene, not of the QObject tree
    item = item or root
    if item.objectName() == name: return item
    return next((f for f in (find(name, c) for c in item.childItems()) if f is not None), None)
wait(); assert find("yaverEnergyOrbShader").property("visible") is not None and root.property("stageOpen") is False
b.ask("diski göster"); wait()
assert root.property("stageOpen") is True
assert find("yaverEnergyOrbShader").parentItem().parentItem().property("visible") is False, "the sphere is still there"
b.reply(status="Tamamlandı", text="Disk iyi.\n\n- **Kök:** %40\n- **Ev:** %55"); wait()
assert find("stageHeadline").property("text") == "Disk iyi."
assert find("stageTileBar").property("visible") is True
from PySide6.QtCore import QMetaObject
QMetaObject.invokeMethod(find("yaverStopButton"), "activate"); assert b.stopped == 1, "stop did not reach the desktop engine"
b._stage.dismiss(); wait(); assert find("yaverEnergyOrbShader").parentItem().parentItem().property("visible") is True
bad = [m for m in bad if "Shader" not in m and "shader" not in m]
assert not bad, bad
print("TAMAM")
"""


class PageTests(unittest.TestCase):
    def test_the_page_swaps_the_sphere_for_the_stage_and_back(self):
        done = subprocess.run([sys.executable, "-c", PAGE, str(ROOT)], capture_output=True, text=True, timeout=90,
                              env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        self.assertIn("TAMAM", done.stdout, done.stderr[-3000:])

    def test_the_app_creates_the_stage_and_feeds_it(self):
        source = (ROOT / "src/yaver_linux/controller.py").read_text(encoding="utf-8")
        self.assertIn("self._stage.tool_executed(record)", source)
        self.assertIn("self._stage.engine_step(step)", source)


if __name__ == "__main__":
    unittest.main()

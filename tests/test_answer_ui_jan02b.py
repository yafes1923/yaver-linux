"""The answer chooses its own look: real live steps in the chat, cards with a told format or real tool data, one length rule."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from yaver_linux.rich_content import parse_rich_blocks

ROOT = Path(__file__).resolve().parents[1]


LEAK = r"""
import sys, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path[:0] = [sys.argv[1] + "/src", sys.argv[1] + "/tests"]
from PySide6.QtCore import QEventLoop, QObject, Property, QTimer, QUrl, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickView
from yaver_linux.presentation import message_html
from yaver_linux.stage import Stage
import test_stage_jan02 as t
asked = []
class Server(BaseHTTPRequestHandler):
    def do_GET(self): asked.append(self.path); self.send_response(404); self.end_headers()
    def log_message(self, *_): pass
server = HTTPServer(("127.0.0.1", 0), Server); threading.Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_port}/"
class Backend(t.Fake):
    stage = Property(QObject, lambda s: s._stage, constant=True)
    themeName = Property(str, lambda s: "obsidian", constant=True)
    reducedMotion = Property(bool, lambda s: True, constant=True)
    yaverViewMode = Property(str, lambda s: "orb", constant=True)
    messages = Property("QVariantList", lambda s: s._told, lambda s, v: setattr(s, "_told", v), notify=t.Fake.messagesChanged)  # read by the subtitle line
    @Slot(str, bool, "QVariantList", bool, result=str)
    def messageHtml(self, text, sources, items, links): return message_html(text, sources, items, explicit_links=links)
app = QGuiApplication([])
def wait(ms):
    loop = QEventLoop(); QTimer.singleShot(ms, loop.quit); loop.exec()
def page(file=None, qml=None, **context):
    v = QQuickView(); v.setResizeMode(QQuickView.SizeRootObjectToView)
    for key, value in context.items(): v.rootContext().setContextProperty(key, value)
    if qml:
        from PySide6.QtQml import QQmlComponent
        part = QQmlComponent(v.engine()); part.setData(qml.encode(), QUrl.fromLocalFile(sys.argv[1] + "/src/yaver_linux/ui/Probe.qml")); item = part.create()
        assert item, part.errorString(); v.setContent(QUrl(), part, item)
    else: v.setSource(QUrl.fromLocalFile(sys.argv[1] + "/src/yaver_linux/ui/" + file))
    v.resize(900, 700); v.show(); return v
control = page(qml="import QtQuick\nText { text: '![x](%skontrol)'; textFormat: Text.MarkdownText }" % base)
wait(600); assert "/kontrol" in asked, ("the probe itself sees nothing", asked)
asked.clear()
b = Backend(); b._stage = Stage(b, b); v = page("YaverPage.qml", backend=b)
def both(name): return f"![x]({base}{name}-md?d=gizli) <img src='{base}{name}-html?d=gizli'> <img src={base}{name}-ham>"
b.ask("soru " + both("soru")); b.reply(status="Yanıtlanıyor", progressText="Adım " + both("adim")); wait(300)
b.reply(status="", progressText="", text=f"<img src='{base}bas'> Özet {both('ozet')}.\n\n## Başlık {both('baslik')}\n- **Disk:** dolu {both('deger')}\n- **Ad {both('ad')}:** kısa\n"
        f"- <img src='{base}yalin'>\n\nDüz yazı {both('yazi')}\n\n| a | b |\n|---|---|\n| {both('tablo')} | 2 |\n\n<details><summary>Fazla {both('fazla')}</summary>\n{both('ic')}\n</details>")
wait(900)
assert b._stage.scene == "answer" and any(c["kind"] == "tiles" for c in b._stage.cards._rows)
assert not asked, asked
for text in (f"<img src='{base}altyazi'>", f"<b>x</b> {both('altyazi')}"):
    probe = page(qml="import QtQuick\nStageTile { property string told: %r; info: ({title: told, value: told, detail: told}) }" % text.replace("'", ""), backend=b)
    wait(300)
assert not asked, asked
print("TAMAM")
"""


class NoLeakTests(unittest.TestCase):
    def test_an_answer_on_the_stage_asks_no_server_for_a_picture(self):
        done = subprocess.run([sys.executable, "-c", LEAK, str(ROOT)], capture_output=True, text=True, timeout=90,
                              env=dict(os.environ, QT_QPA_PLATFORM="offscreen", no_proxy="127.0.0.1"))
        self.assertIn("TAMAM", done.stdout, done.stderr[-3000:])

    def test_text_of_others_is_never_guessed_to_be_html(self):
        """AutoText turns "<img src=…>" into a request; so text that is not written here has to name its format."""
        ui = ROOT / "src/yaver_linux/ui"
        for name, texts in {"YaverPage.qml": ("yaverPage.subtitleText", "mixerWarningBanner.warningText"),
                            "TaskActionCard.qml": ("backend.desktopTasks.status", 'modelData.title + " · " + modelData.state'),
                            "SubsystemCard.qml": ('cardData.headline || "—"', 'cardData.subtitle || ""')}.items():
            source = (ui / name).read_text(encoding="utf-8")
            for text in texts:
                self.assertRegex(source, r"\btext: " + re.escape(text) + r"[;\s]+textFormat: Text\.PlainText", name)
        for path in sorted(ui.glob("*.qml")):
            self.assertNotIn("MarkdownText", path.read_text(encoding="utf-8"), path.name)

    def test_a_card_loads_no_picture_from_an_address_the_model_made_up(self):
        bad = "https://kotu.example/p.png?d=gizli"
        for kind, data in (("compare", {"products": [{"name": "A", "imageUrl": bad}]}),
                           ("news", {"items": [{"title": "A", "url": "https://ornek.org/a", "imageUrl": bad}]}),
                           ("video", {"title": "A", "url": "https://ornek.org/v", "thumbnailUrl": bad})):
            self.assertNotIn("kotu.example", json.dumps(parse_rich_blocks(f"```yaver-{kind}\n{json.dumps(data)}\n```")), kind)


if __name__ == "__main__":
    unittest.main()

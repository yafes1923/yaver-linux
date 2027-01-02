"""The answer chooses its own look: real live steps in the chat, cards with a told format or real tool data, one length rule."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication

from test_stage_jan02 import Fake, tool
from yaver_linux import answer_policy as A
from yaver_linux.rich_content import blocks_as_text, parse_rich_blocks, shown_answer, validate_calc_payload, validate_map_payload
from yaver_linux.stage import Stage, answer_cards

ROOT = Path(__file__).resolve().parents[1]


def rule(query, **values):
    return A.response_instructions(False, values, query)


def kinds(text):
    return [b["type"] for b in parse_rich_blocks(text) if b["type"] != "markdown"]


class LiveStepTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.chat = Fake()
        self.stage = Stage(self.chat)

    def test_the_chat_gets_the_steps_that_really_ran_and_no_total(self):
        self.chat.ask()
        self.assertEqual((self.stage.running, self.stage.progress, self.stage.planned), (True, [], False))
        self.chat.reply(status="Yanıtlanıyor", progressText="Diske bakıyorum.")
        self.stage.tool_executed(tool("system.disks_inspect"))
        self.chat.reply(progressText="Dosya arıyorum.")
        self.assertEqual(self.stage.progress, [{"title": "Diske bakıyorum", "status": "completed"}, {"title": "Dosya arıyorum", "status": "in_progress"}])
        self.assertFalse(self.stage.planned)
        self.assertGreaterEqual(self.stage.elapsedSeconds, 0)
        self.chat.reply(status="", progressText="", text="Bitti.")
        self.assertEqual((self.stage.running, self.stage.elapsedSeconds), (False, -1))
        self.assertEqual(self.stage.progress[-1]["status"], "", "a step without a result must not look done")

    def test_a_plan_of_the_model_is_the_only_source_of_a_ratio(self):
        self.chat.ask()
        self.chat.reply(status="Yanıtlanıyor", progressText="Görev adımlarını düzenliyorum.")
        self.stage.tool_executed(tool("task.update_plan", steps=[{"step": "Bul", "status": "completed"}, {"step": "Yaz", "status": "in_progress"}]))
        self.assertTrue(self.stage.planned)
        self.assertEqual(self.stage.progress, [{"title": "Bul", "status": "completed"}, {"title": "Yaz", "status": "in_progress"}])
        self.assertEqual(self.stage.stepCount, 0)
        self.chat.ask("başka soru")
        self.assertEqual((self.stage.planned, self.stage.progress), (False, []))

    def test_closing_the_stage_does_not_stop_the_steps_of_the_chat(self):
        self.chat.ask()
        self.stage.dismiss()
        self.chat.reply(status="Yanıtlanıyor", progressText="Arıyorum.")
        self.stage.tool_executed(tool("web.search"))
        self.assertEqual((self.stage.active, self.stage.running), (False, True))
        self.assertEqual(self.stage.progress, [{"title": "Arıyorum", "status": "completed"}])
        self.chat.reply(status="", progressText="", text="Bitti.")
        self.assertEqual((self.stage.active, self.stage.running), (False, False))

    def test_a_stop_without_text_ends_the_run(self):
        self.chat.ask()
        self.chat.busy = False
        self.chat.reply(status="Durduruldu")
        self.assertFalse(self.stage.running)

    def test_no_reader_is_left_without_a_producer(self):
        panel = (ROOT / "src/yaver_linux/ui/ChatPanel.qml").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"planSteps|progressPhase|modelData\.elapsedSeconds", panel))


class ToldFormatTests(unittest.TestCase):
    ASKED = {"compare": ("Fedora mı Debian mı kullanayım", "iPhone 15 ile Pixel 9 karşılaştır", "Vim ile Emacs arasındaki fark ne"),
             "calc": ("100 bin lira kredi aylık %3,5 faizle 12 ay taksiti ne kadar", "10.000 lira birikim yıllık %30 faizle 3 yılda ne olur",
                      "300 watt bilgisayar günde 5 saat ne kadar yakar", "50 GB oyun 100 Mbps ile kaç dakikada iner"),
             "map": ("İzmir'den Bursa'ya nasıl giderim", "Ankara İstanbul arası kaç km", "Galata Kulesi'ni haritada göster")}

    def test_the_told_format_is_the_shown_one(self):
        for kind, queries in self.ASKED.items():
            for query in queries:
                told = rule(query)
                self.assertEqual(kinds(told), [kind], query)
                raw = json.loads(re.search(r"```yaver-\w+\n(.*?)\n```", told, re.S).group(1))
                block = next(b for b in parse_rich_blocks(told) if b["type"] == kind)
                shown = json.dumps(block, ensure_ascii=False)
                if kind == "calc":
                    expected = dict(raw, annualRate=raw["monthlyRate"] * 12) if "monthlyRate" in raw else raw
                    for key, value in expected.items():
                        if key not in ("monthlyRate", "mode", "note"):
                            self.assertEqual(block["defaults"][key], value, (query, key))
                elif kind == "compare":
                    self.assertEqual([p["name"] for p in block["products"]], ["A", "B"])
                    for key in ("price", "specs", "pros", "cons"):
                        self.assertEqual(block["products"][0][key], raw["products"][0][key])
                else:
                    self.assertEqual((block["origin"], block["destination"]), (raw["origin"], raw["destination"]))
                self.assertNotIn("Örnek değer", shown, query)

    def test_ordinary_questions_pay_nothing(self):
        for query in ("Linux nedir", "bluetooth açık mı kapalı mı", "iki dosyayı karşılaştır", "ayarlar nerede", "iş bitince haber ver",
                      "1500'ün yüzde 18'i kaç", "100 dolar kaç TL", "neden işler nasıl gidiyor"):
            self.assertEqual(kinds(rule(query)), [], query)
            self.assertNotIn("Haber:", rule(query), query)

    def test_a_review_keeps_its_own_format(self):
        self.assertEqual(kinds(A.response_instructions(False, {}, "Fedora mı Debian mı daha iyi, incele", review=True)), [])


class LengthRuleTests(unittest.TestCase):
    def test_the_length_is_said_once(self):
        from yaver_linux.agent.codex_runtime import build_base_instructions
        base = build_base_instructions()
        self.assertEqual(base.count(A.LENGTH_RULE), 1)
        self.assertNotIn("Ayrıntı istenirse genişlet", base)
        self.assertIn("[YANIT BİÇİMİ] başka bir uzunluk", base)
        self.assertIn(A.LENGTH_RULE, rule("Linux nedir"))
        for query, values in (("Linux nedir", {"textResponseLength": "short"}), ("Linux nedir, ayrıntılı anlat", {})):
            self.assertNotIn(A.LENGTH_RULE, rule(query, **values))

    def test_no_detail_is_not_a_wish_for_detail(self):
        for text in ("ayrıntıya girme", "detay istemiyorum", "detaysız söyle"):
            self.assertFalse(A.wants_detail(text), text)
        for text in ("ayrıntılı anlat", "detayları ver", "kapsamlı açıkla"):
            self.assertTrue(A.wants_detail(text), text)


VIDEO = {"title": "Debian 13 Kurulumu", "url": "https://www.youtube.com/watch?v=abcdefghijk", "channel": "Açık Kanal", "duration": "12:30",
         "thumbnail_url": "https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg"}
NEWS = [{"title": "Yeni çekirdek sürümü yayımlandı", "url": "https://ornek.org/teknoloji/yeni-cekirdek-surumu-yayimlandi-123", "published": "2027-01-02T09:00:00+03:00", "provenance": "page_read"},
        {"title": "Uzay teleskobu fotoğraf gönderdi", "url": "https://haber.example.org/bilim/uzay-teleskobu-fotograf-gonderdi-456", "published": "2027-01-01T18:30:00+03:00", "provenance": "page_read"}]
NEWS_TEXT = ("Bugün iki gelişme var.\n\n### 1. Yeni çekirdek sürümü yayımlandı\n\nSürüm daha hızlı açılıyor.\n\nYayın: 2 Ocak 2027\n\n"
             "### 2. Uzay teleskobu fotoğraf gönderdi\n\nİlk kareler net.\n\nDevamını istersen birini seç.")


class RealResultCardTests(unittest.TestCase):
    def record(self, *videos, ok=True):
        return SimpleNamespace(capability="web.search_videos", ok=ok, data={"videos": list(videos)})

    def test_a_found_video_becomes_a_card_with_the_data_of_the_tool(self):
        text = "Şunu izle:\n\n1. [Debian kurulumu](https://youtu.be/abcdefghijk) — Açık Kanal · 12:30\n   Baştan sona kurulum.\n\nBaşka konu da arayabilirim."
        blocks = parse_rich_blocks(shown_answer(text, records=[self.record(VIDEO)]))
        self.assertEqual([b["type"] for b in blocks], ["markdown", "video", "markdown"])
        self.assertEqual((blocks[1]["title"], blocks[1]["channel"], blocks[1]["duration"], blocks[1]["summary"], blocks[1]["embedAllowed"]),
                         ("Debian 13 Kurulumu", "Açık Kanal", "12:30", "Baştan sona kurulum.", True))
        self.assertIn("Başka konu", blocks[2]["text"])

    def test_a_video_no_tool_returned_stays_text(self):
        text = "- [Uydurma](https://www.youtube.com/watch?v=zzzzzzzzzzz)"
        self.assertEqual(shown_answer(text, records=[self.record(VIDEO)]), "")
        self.assertEqual(shown_answer(text.replace("zzzzzzzzzzz", "abcdefghijk"), records=[self.record(VIDEO, ok=False)]), "")
        self.assertEqual(shown_answer("- [Bölüm](https://www.youtube.com/watch?v=abcdefghijk&t=90s)", records=[self.record(VIDEO)]), "")

    def test_news_get_address_and_date_from_the_verified_source(self):
        shown = shown_answer(NEWS_TEXT, news=NEWS)
        blocks = parse_rich_blocks(shown)
        self.assertEqual([b["type"] for b in blocks], ["markdown", "news", "markdown"])
        first, second = blocks[1]["items"]
        self.assertEqual((first["url"], first["domain"]), (NEWS[0]["url"], "ornek.org"))
        self.assertIn("2027", first["published"])
        self.assertEqual((first["summary"], second["summary"]), ("Sürüm daha hızlı açılıyor.", "İlk kareler net."))
        self.assertIn("Devamını istersen", blocks[2]["text"])
        self.assertEqual([c["kind"] for c in answer_cards(shown)], ["headline", "block", "prose"])

    def test_news_stay_text_when_one_is_unverified_or_would_be_cut(self):
        self.assertEqual(shown_answer(NEWS_TEXT, news=NEWS[:1]), "")
        self.assertEqual(shown_answer(NEWS_TEXT.replace("İlk kareler net.", "uzun cümle " * 40), news=NEWS), "")
        self.assertEqual(shown_answer(NEWS_TEXT), "")


class HonestCardTests(unittest.TestCase):
    def test_a_value_nobody_gave_is_called_an_example(self):
        note = validate_calc_payload('{"mode":"loan_emi","principal":50000}')["note"]
        self.assertIn("yıllık oran", note)
        self.assertIn("vade", note)
        self.assertNotIn("tutar", note)
        self.assertEqual(validate_calc_payload('{"mode":"loan_emi","principal":50000,"monthlyRate":3,"months":12}')["note"], "")

    def test_a_change_keeps_a_large_final_value(self):
        self.assertEqual(validate_calc_payload('{"mode":"percentage","operation":"change","base":12000,"percent":15000}')["defaults"]["percent"], 15000)

    def test_a_route_opens_directions_not_a_search_for_two_names(self):
        self.assertEqual(validate_map_payload('{"origin":"Ankara","destination":"Bolu"}')["mapUrl"],
                         "https://www.openstreetmap.org/directions?from=Ankara&to=Bolu")

    def test_a_copied_card_is_text(self):
        for query in ("Fedora mı Debian mı kullanayım", "Ankara İstanbul arası kaç km", "50 GB oyun 100 Mbps ile kaç dakikada iner"):
            copied = blocks_as_text(rule(query))
            self.assertNotIn("```", copied)
            self.assertNotIn('{"', copied)
        self.assertIn("- Özellik: ...", blocks_as_text(rule("Fedora mı Debian mı kullanayım")))
        for kept in ("```sh\nls\n```", "```yaver-compare\nbozuk\n```"):
            self.assertEqual(blocks_as_text(kept), kept)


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

FIT = LEAK.split("control = page")[0] + r"""
from PySide6.QtCore import QPointF
from PySide6.QtQuick import QQuickItem
b = Backend(); b._stage = Stage(b, b)
rows = "[{title: 'Büyük dosyaları seçip sıralıyorum', status: 'completed'}, {title: 'Listeyi yaz', status: 'pending'}]"
for qml in ("TaskProgressStrip { active: true; cancellable: true; expandedSteps: true; elapsedSeconds: 75; statusText: 'Büyük dosyaları sıralıyorum.'; steps: %s }" % rows,
            "VideoEmbedCard { videoData: ({title: 'Kurulum', sourceUrl: 'https://youtu.be/a', videoId: 'a'}) }"):
    for width in (194, 640):
        v = page(qml="import QtQuick\nimport QtQuick.Layouts\nItem { ColumnLayout { anchors.left: parent.left; anchors.right: parent.right\n%s } }" % qml, backend=b)
        v.resize(width, 700); wait(200)
        for item in v.rootObject().findChildren(QQuickItem):
            if item.isVisible() and item.width() and item.property("text"):
                edge = item.mapToItem(v.rootObject(), QPointF(item.width(), 0)).x()
                assert edge <= width, (qml[:20], width, item.property("text"), edge)
        shown = v.rootObject().findChild(QQuickItem, "videoStage")
        assert shown is None or shown.height() <= 230, shown.height()
print("TAMAM")
"""


class FitTests(unittest.TestCase):
    def test_steps_and_video_stay_inside_a_narrow_answer(self):
        done = subprocess.run([sys.executable, "-c", FIT, str(ROOT)], capture_output=True, text=True, timeout=60,
                              env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        self.assertIn("TAMAM", done.stdout, done.stderr[-3000:])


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

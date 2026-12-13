"""Focused automated tests for genuine streaming, streaming speech queue,
rich Markdown, semantic cards, tables, charts, syntax highlighting, PDF/file previews,
internet image safety, and QML loading.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtGui import QGuiApplication, QPainter, QPdfWriter
from PySide6.QtQml import QQmlComponent, QQmlEngine

from yaver_linux.agent.web_research import WebResearchToolService
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.preferences import Preferences
from yaver_linux.presentation import message_html
from yaver_linux.rich_content import (
    StreamingSpeechSegmenter,
    build_file_card,
    friendly_tool_progress,
    highlight_code_html,
    parse_rich_blocks,
    validate_chart_payload,
    validate_info_card_payload,
)
from test_voice_bargein_autonomy_scroll import FakeWorker, FullDuplexFakeAudio, _pcm_tone


def _ensure_gui_app():
    return QGuiApplication.instance() or QGuiApplication([])


class RichMarkdownAndSafetyTests(unittest.TestCase):
    def test_markdown_features_and_turkish_unicode(self):
        md = (
            "# Başlık Bir\n\n"
            "## Alt Başlık — Türkçe: çğıöşüÇĞİÖŞÜ\n\n"
            "**Kalın**, *italik*, ~~üstü çizili~~ ve `satır_içi_kod`.\n\n"
            "> Önemli alıntı satırı\n\n"
            "---\n\n"
            "- Birinci madde\n"
            "  - İç içe alt madde\n"
            "- [x] Tamamlanan görev\n"
            "- [ ] Bekleyen görev\n\n"
            "Disk sağlığı: Sağlıklı · RAM kullanımı: Yüksek · İşlem sonucu: Başarısız\n"
        )
        html = message_html(md, show_sources=False)
        self.assertIn("çğıöşüÇĞİÖŞÜ", html)
        self.assertIn("<b>Kalın</b>", html)
        self.assertIn("<i>italik</i>", html)
        self.assertIn("<s>üstü çizili</s>", html)
        self.assertIn("satır_içi_kod", html)
        self.assertIn("Önemli alıntı satırı", html)
        self.assertIn("&#9745;", html)
        self.assertIn("&#9744;", html)
        self.assertIn("#3EB472", html)  # Sağlıklı
        self.assertIn("#D4A742", html)  # Yüksek
        self.assertIn("#DC5C5C", html)  # Başarısız

    def test_malicious_html_scripts_and_unsafe_links_neutralized(self):
        evil = (
            '<script>alert("xss")</script>\n'
            '<img src="http://127.0.0.1/secret" onerror="alert(1)">\n'
            '<iframe src="https://evil.example"></iframe>\n'
            '[Tıkla](javascript:alert(1))\n'
            '[Yerel](http://127.0.0.1:8080/admin)\n'
        )
        html = message_html(evil, show_sources=True)
        self.assertNotIn("<script>", html)
        self.assertNotIn("<img ", html)
        self.assertNotIn("<iframe", html)
        self.assertNotIn("javascript:", html)
        self.assertNotIn('href="http://127.0.0.1', html)
        self.assertIn("&lt;script&gt;", html)

    def test_incomplete_streaming_markdown_does_not_break(self):
        partial = "## Linux Tarihi\n\n**1991 yılında Linus Torvalds tarafın"
        html = message_html(partial, show_sources=False)
        self.assertIn("Linux Tarihi", html)
        self.assertIn("1991 yılında", html)


class SyntaxHighlightingAndRichBlocksTests(unittest.TestCase):
    def test_syntax_highlighting_across_languages_and_secret_redaction(self):
        py_html = highlight_code_html("def yakit_hesapla(km: float):\n    # yorum\n    return km * 6.5\n", "python")
        self.assertIn("def", py_html)
        self.assertIn("# yorum", py_html)
        self.assertIn("<span ", py_html)

        for lang, sample in [
            ("bash", "echo 'merhaba' # test"),
            ("fish", "set -x PATH $PATH /usr/local/bin"),
            ("javascript", "const x = 42; // js"),
            ("json", '{"cpu": "Ryzen 5 7500F", "cores": 6, "ok": true}'),
            ("html", '<div class="card">Merhaba</div>'),
            ("css", "body { color: #22D3EE; margin: 12px; }"),
            ("sql", "SELECT name, rss FROM processes WHERE rss > 100;"),
            ("yaml", "mode: Root\nenabled: true"),
        ]:
            out = highlight_code_html(sample, lang)
            self.assertIn("<pre ", out, f"Highlighting failed for {lang}")

        # XSS inside code block must be strictly escaped!
        xss_html = highlight_code_html("<script>alert(1)</script>", "html")
        self.assertNotIn("<script>", xss_html)
        self.assertIn("&lt;script", xss_html)

        # Secrets must be redacted!
        sec_html = highlight_code_html("OPENAI_API_KEY=sk-1234567890abcdef1234567890", "bash")
        self.assertNotIn("sk-1234567890", sec_html)
        self.assertIn("Gizli bilgi", sec_html)

    def test_rich_blocks_tables_charts_cards_and_malformed_fallbacks(self):
        md = (
            "Özet metin.\n\n"
            "| Uygulama | RAM (MiB) |\n"
            "| --- | --- |\n"
            "| Brave | 1450 |\n"
            "| Python | 320 |\n\n"
            "```yaver-chart\n"
            '{"type":"bar","title":"RAM Kullanımı","unit":"MiB","items":[{"label":"Brave","value":1450},{"label":"Python","value":320}]}\n'
            "```\n\n"
            "```yaver-card\n"
            '{"title":"Sistem Sağlığı","tone":"success","badge":"Sağlıklı","items":[{"label":"Disk","value":"Sağlıklı","tone":"success"}]}\n'
            "```\n"
        )
        blocks = parse_rich_blocks(md, show_sources=True, streaming=False)
        types = [b["type"] for b in blocks]
        self.assertEqual(types, ["markdown", "table", "chart", "card"])
        tbl = blocks[1]
        self.assertEqual(tbl["alignments"], ["left", "right"])  # auto right-aligned numeric column!
        self.assertIn("Brave\t1450", tbl["copyText"])
        chart = blocks[2]
        self.assertEqual(chart["chartType"], "bar")
        self.assertEqual(len(chart["items"]), 2)
        self.assertAlmostEqual(chart["items"][0]["ratio"], 1.0, places=2)

        # Invalid chart data (NaN / empty / malformed JSON) never crashes!
        self.assertIsNone(validate_chart_payload("{broken json"))
        self.assertIsNone(validate_chart_payload('{"type":"bar","items":[]}'))
        self.assertIsNone(validate_chart_payload('{"type":"bar","items":[{"label":"X","value":"NaN"}]}'))
        self.assertIsNone(validate_info_card_payload("{broken"))

        # Negative values on pie safely switch to bar
        neg_pie = validate_chart_payload('{"type":"pie","items":[{"label":"A","value":10},{"label":"B","value":-5}]}')
        self.assertIsNotNone(neg_pie)
        self.assertEqual(neg_pie["chartType"], "bar")

        # Streaming unclosed chart fence shows graceful placeholder card
        streaming_blocks = parse_rich_blocks('Giriş.\n\n```yaver-chart\n{"type":"bar","title":"Yarım', streaming=True)
        self.assertEqual([b["type"] for b in streaming_blocks], ["markdown", "card"])
        self.assertIn("hazırlanıyor", streaming_blocks[1]["title"])

        # Malformed closed chart fence falls back safely to markdown
        bad_closed = parse_rich_blocks("```yaver-chart\n{bozuk}\n```", streaming=False)
        self.assertEqual(bad_closed[0]["type"], "markdown")


class FileAndPdfPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _ensure_gui_app()

    def test_real_pdf_and_text_file_preview_cards_and_missing_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p_pdf = Path(tmp) / "sistem-ozeti.pdf"
            writer = QPdfWriter(str(p_pdf))
            painter = QPainter(writer)
            painter.drawText(100, 200, "Yaver Linux Donanım Özeti — Test PDF")
            painter.end()

            card = build_file_card(p_pdf)
            self.assertIsNotNone(card)
            self.assertTrue(card["verified"])
            self.assertEqual(card["name"], "sistem-ozeti.pdf")
            self.assertGreater(card["sizeBytes"], 500)
            self.assertEqual(card["pageCount"], 1)
            self.assertTrue(card["previewImage"].startswith("data:image/png;base64,"))

            p_txt = Path(tmp) / "not.md"
            p_txt.write_text("# Başlık\nMerhaba dünya\n", encoding="utf-8")
            tcard = build_file_card(p_txt)
            self.assertIsNotNone(tcard)
            self.assertIn("Merhaba dünya", tcard["previewText"])

            # Non-existent file must never be reported as verified
            self.assertIsNone(build_file_card(Path(tmp) / "yok.pdf"))


class StreamingSpeechAndBargeInTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _ensure_gui_app()

    def test_streaming_speech_segmenter_skips_code_and_summarizes_tables_charts(self):
        seg = StreamingSpeechSegmenter(min_segment_chars=20)
        emitted = []
        chunks = [
            "Linux çekirdeği 1991 yılında ",
            "Linus Torvalds tarafından başlatıldı. ",
            "Açık kaynak ekosistemi hızla büyüdü.\n\n",
            "| Yıl | Olay |\n| --- | --- |\n| 1991 | İlk sürüm |\n\n",
            "```python\nprint('merhaba')\n```\n\n",
            "```yaver-chart\n{\"type\":\"bar\",\"items\":[{\"label\":\"A\",\"value\":1}]}\n```\n\n",
            "Ayrıntılı kaynak için https://kernel.org adresine bakabilirsin.",
        ]
        for ch in chunks:
            emitted.extend(seg.feed(ch))
        emitted.extend(seg.finish())

        # First sentence emitted immediately before the rest finished!
        self.assertGreaterEqual(len(emitted), 3)
        self.assertIn("1991 yılında", emitted[0])
        joined = " ".join(emitted)
        self.assertNotIn("print('merhaba')", joined)
        self.assertNotIn("https://kernel.org", joined)
        self.assertNotIn("| --- |", joined)
        self.assertIn("tabloda", joined)
        self.assertIn("grafikte", joined)

    def test_voice_conversation_incremental_streaming_playback_and_barge_in_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs = Preferences(tmp)
            prefs.set(sttModel="fixture-stt", ttsModel="fixture-tts", spokenReplies=True)
            audio = FullDuplexFakeAudio()
            stt = FakeWorker()
            tts = FakeWorker()
            voice = VoiceConversation(prefs, audio=audio, stt=stt, tts=tts)
            with patch.object(voice, "_preflight"):
                voice.start(True)
                audio.utterance.emit(_pcm_tone(0.4))
                stt.result.emit({"text": "linuxun tarihini anlat"})
                self.assertEqual(voice.state, "thinking")

                # Start streaming speech BEFORE full reply is completed!
                self.assertTrue(voice.start_stream_speech(voice_turn=True))
                voice.feed_stream_text("Linux 1991 yılında Helsinki Üniversitesinde geliştirildi. ")
                # Sentence 1 was immediately submitted to TTS while response is still streaming!
                self.assertEqual(len(tts.requests), 1)
                self.assertIn("1991", tts.requests[0]["text"])

                # Second sentence arrives while Sentence 1 is synthesizing
                voice.feed_stream_text("Bugün sunuculardan masaüstüne kadar her yerde kullanılıyor. ")
                self.assertEqual(len(voice._stream_text_queue), 1)

                # Sentence 1 finishes synthesis -> immediately plays on audio (keep_input=True) AND pre-synthesizes Sentence 2!
                tts.result.emit({"pcm": base64.b64encode(_pcm_tone(0.6)).decode(), "sampleRate": 22050})
                self.assertEqual(voice.state, "speaking")
                self.assertEqual(len(audio.play_calls), 1)
                self.assertTrue(audio.play_calls[0]["keep_input"])
                self.assertEqual(len(tts.requests), 2)  # Sentence 2 pre-synthesized in parallel!

                # Real latency metrics recorded!
                metrics = voice.last_speech_metrics
                self.assertIsNotNone(metrics["first_segment_ms"])
                self.assertIsNotNone(metrics["first_tts_ready_ms"])
                self.assertIsNotNone(metrics["first_audible_ms"])

                # User interrupts mid-stream (barge-in)!
                audio.bargeIn.emit(3.1)
                self.assertEqual(voice.state, "listening")
                self.assertEqual(len(voice._stream_text_queue), 0)
                self.assertEqual(len(voice._stream_pcm_queue), 0)
                self.assertFalse(voice._stream_speech_active)

                # Late stale TTS result from cancelled Sentence 2 MUST NOT play!
                play_count_before = len(audio.play_calls)
                tts.result.emit({"pcm": base64.b64encode(_pcm_tone(0.5)).decode(), "sampleRate": 22050})
                self.assertEqual(len(audio.play_calls), play_count_before)
                voice.close()


class WebImageSafetyAndQmlComponentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _ensure_gui_app()

    def test_web_search_images_filters_svg_private_ips_and_preserves_attribution(self):
        svc = WebResearchToolService()
        wiki_resp = json.dumps({
            "query": {
                "pages": {
                    "1": {
                        "title": "AMD Radeon RX 9060 XT",
                        "fullurl": "https://en.wikipedia.org/wiki/Radeon_RX_9000_series",
                        "thumbnail": {"source": "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Radeon_9060_XT.jpg/640px-Radeon_9060_XT.jpg"},
                    },
                    "2": {
                        "title": "Bad SVG",
                        "fullurl": "https://en.wikipedia.org/wiki/Bad",
                        "thumbnail": {"source": "https://upload.wikimedia.org/wikipedia/commons/a/ab/logo.svg"},
                    },
                    "3": {
                        "title": "SSRF Private",
                        "fullurl": "https://example.com/a",
                        "thumbnail": {"source": "http://127.0.0.1/internal.jpg"},
                    },
                }
            }
        }).encode("utf-8")

        with patch("yaver_linux.network.web.request", return_value=(200, {"content-type": "application/json"}, wiki_resp)):
            res = svc.web_search_images("AMD Radeon RX 9060 XT", max_images=3)
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["images"]), 1)
        self.assertEqual(res["images"][0]["domain"], "en.wikipedia.org")
        self.assertTrue(res["images"][0]["source_verified"])
        self.assertNotIn("svg", res["images"][0]["image_url"])

    def test_friendly_tool_progress_maps_real_capabilities(self):
        self.assertIn("donanım", friendly_tool_progress("system.hardware_inventory").casefold())
        self.assertIn("bellek", friendly_tool_progress("system.processes_inspect").casefold())
        self.assertIn("pdf", friendly_tool_progress("office.export_pdf").casefold())
        self.assertIn("fiyat", friendly_tool_progress("web.search", params={"query": "RX 9060 XT fiyat TL"}).casefold())

    def test_new_qml_components_compile_cleanly(self):
        engine = QQmlEngine()
        ui_dir = Path(__file__).resolve().parents[1] / "src/yaver_linux/ui"
        for name in ("ChartCard.qml", "TableCard.qml", "InfoBlockCard.qml", "FilePreviewCard.qml", "CommandField.qml", "MessageBody.qml", "ImageCard.qml"):
            comp = QQmlComponent(engine, QUrl.fromLocalFile(str(ui_dir / name)))
            self.assertFalse(comp.isError(), f"QML compile errors in {name}: {[e.toString() for e in comp.errors()]}")


if __name__ == "__main__":
    unittest.main()

"""Focused tests for Priority 3: Dynamic Chat Design & Sandboxed Video Embed Player.

Covers:
- Provider-agnostic typed rich schemas (yaver-chart timeseries/finance, yaver-finance,
  yaver-weather hourly+daily, yaver-compare, yaver-news, yaver-video, yaver-calc,
  yaver-map, yaver-details, yaver-system).
- Security sanitization: XSS/QML/JS injection, eval rejection, SSRF/private IP/SVG blocking,
  strict video embed host allowlist and privacy-friendly YouTube nocookie normalization.
- Enhanced build_file_card previews (PDF, DOCX, ODP, PPTX, ODS, XLSX, CSV).
- PySide6 QtWebEngineQuick & QtMultimedia availability in .venv.
- Offscreen QQmlComponent syntax, zero-warning instantiation, lazy loading, and single-video
  playback coordination (no live Wayland window opened).
"""
from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import tempfile
import unittest
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine

from yaver_linux.rich_content import (
    StreamingSpeechSegmenter,
    build_file_card,
    parse_rich_blocks,
    sanitize_video_embed_url,
    validate_calc_payload,
    validate_chart_payload,
    validate_compare_payload,
    validate_details_payload,
    validate_map_payload,
    validate_news_payload,
    validate_system_payload,
    validate_video_list_payload,
    validate_video_payload,
    validate_weather_card_payload,
)

UI_DIR = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui"


def _ensure_gui_app():
    return QGuiApplication.instance() or QGuiApplication([])


class _StubImages(QObject):
    ready = Signal(str, "QVariant")

    @Slot(str, str, result="QVariant")
    def resolve(self, url: str, request_id: str = ""):
        return {}


class _StubBackend(QObject):
    themeNameChanged = Signal()
    reducedMotionChanged = Signal()
    activeVideoIdChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._theme = "obsidian"
        self._active_video_id = ""
        self._images = _StubImages(self)
        self.opened_urls: list[str] = []
        self.copied_texts: list[str] = []

    @Property(str, notify=themeNameChanged)
    def themeName(self) -> str:
        return self._theme

    @Property(bool, notify=reducedMotionChanged)
    def reducedMotion(self) -> bool:
        return True

    @Property(QObject, constant=True)
    def images(self) -> QObject:
        return self._images

    @Property(str, notify=activeVideoIdChanged)
    def activeVideoId(self) -> str:
        return self._active_video_id

    @Slot(str)
    def setActiveVideoId(self, vid: str) -> None:
        val = str(vid or "")
        if val != self._active_video_id:
            self._active_video_id = val
            self.activeVideoIdChanged.emit()

    @Slot(str)
    def openSource(self, url: str) -> None:
        self.opened_urls.append(str(url or ""))

    @Slot(str)
    def openGeneratedFile(self, path: str) -> None:
        self.opened_urls.append(str(path or ""))

    @Slot(str)
    def openContainingFolder(self, path: str) -> None:
        self.opened_urls.append(str(path or ""))

    @Slot(str)
    def copyText(self, text: str) -> None:
        self.copied_texts.append(str(text or ""))

    @Slot(str, result=bool)
    def copyCommandText(self, text: str) -> bool:
        self.copied_texts.append(str(text or ""))
        return True

    @Slot(str, result=bool)
    def commandPreviewAllowed(self, text: str) -> bool:
        return True

    @Slot(str, str, result=str)
    def highlightCodeHtml(self, code: str, language: str = "") -> str:
        from yaver_linux.rich_content import highlight_code_html
        return highlight_code_html(code, language, theme=self._theme)

    @Slot(str, bool, "QVariant", bool, result=str)
    def messageHtml(self, text: str, show_sources: bool = False, verified_sources=None, explicit_links: bool = False) -> str:
        from yaver_linux.presentation import message_html
        return message_html(text, show_sources=show_sources)

    @Slot(str, bool, bool, result="QVariant")
    def richMessageBlocks(self, text: str, show_sources: bool = True, streaming: bool = False):
        return parse_rich_blocks(text, show_sources=show_sources, streaming=streaming, theme=self._theme)

    @Slot(int)
    def copyChatMessage(self, index: int) -> None:
        pass


class RichSchemasAndSecurityTests(unittest.TestCase):
    def test_plain_text_never_forced_into_cards(self):
        blocks = parse_rich_blocks("Merhaba! Bugün hava çok güzel, nasıl yardımcı olabilirim?")
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["type"], "markdown")

    def test_timeseries_and_finance_charts_positive_and_negative(self):
        fin_up = validate_chart_payload(json.dumps({
            "type": "finance",
            "title": "Dolar / TL",
            "symbol": "USD/TRY",
            "currency": "₺",
            "period": "1H",
            "price": 38.45,
            "changePct": 1.42,
            "items": [
                {"date": "Pzt", "price": 37.90},
                {"date": "Sal", "price": 38.10},
                {"date": "Çar", "price": 38.45},
            ],
        }))
        self.assertIsNotNone(fin_up)
        self.assertEqual(fin_up["chartType"], "finance")
        self.assertEqual(fin_up["changeDirection"], "up")
        self.assertIn("+%1,42", fin_up["changeDisplay"])
        self.assertTrue(fin_up["hasPrice"])

        # Auto-computed negative change from points via yaver-finance fence
        blocks = parse_rich_blocks(
            "```yaver-finance\n"
            '{"symbol":"BTC","currency":"USD","period":"24S","points":[{"time":"00:00","value":100000},{"time":"12:00","value":97500}]}\n'
            "```"
        )
        self.assertEqual(len(blocks), 1)
        fin_down = blocks[0]
        self.assertEqual(fin_down["type"], "chart")
        self.assertEqual(fin_down["chartType"], "finance")
        self.assertEqual(fin_down["changeDirection"], "down")
        self.assertAlmostEqual(fin_down["changePct"], -2.5, places=1)

        ts = validate_chart_payload(json.dumps({
            "type": "timeseries",
            "title": "CPU Sıcaklığı",
            "unit": "°C",
            "period": "Son 1 Saat",
            "labels": ["10:00", "10:15", "10:30"],
            "values": [48, 55, 52],
        }))
        self.assertIsNotNone(ts)
        self.assertEqual(ts["chartType"], "timeseries")
        self.assertEqual(len(ts["items"]), 3)

        # Reject NaN / Inf
        self.assertIsNone(validate_chart_payload('{"type":"finance","price":"Infinity","items":[{"label":"A","value":"NaN"}]}'))

    def test_weather_hourly_and_daily_with_yaver_weather_fence(self):
        payload = {
            "location": "İstanbul",
            "horizon": "Saatlik ve 7 Günlük Tahmin",
            "provider": "Open-Meteo",
            "current": {"temp": "18°C", "feelsLike": "17°C", "condition": "Parçalı bulutlu", "icon": "⛅", "wind": "14 km/s", "humidity": "%62"},
            "hourly": [
                {"time": "14:00", "icon": "☀️", "temp": 19, "precipProb": 10},
                {"time": "15:00", "icon": "⛅", "temp": "18°C", "precipProb": 25},
                {"time": "16:00", "icon": "🌧️", "temp": "16°C", "precipProb": 75},
            ],
            "days": [
                {"day": "Bugün", "icon": "⛅", "condition": "Parçalı bulutlu", "tempMin": "12°C", "tempMax": "19°C", "precipProb": 30},
            ],
        }
        blocks = parse_rich_blocks(f"```yaver-weather\n{json.dumps(payload)}\n```")
        self.assertEqual(len(blocks), 1)
        w = blocks[0]
        self.assertEqual(w["type"], "weather")
        self.assertEqual(len(w["hourly"]), 3)
        self.assertEqual(w["hourly"][0]["temp"], "19°C")
        self.assertEqual(w["hourly"][2]["precipProb"], 75)
        self.assertEqual(len(w["days"]), 1)

        # Hourly-only card is also valid
        hourly_only = validate_weather_card_payload(json.dumps({"location": "Ankara", "hourly": [{"time": "09:00", "temp": "10°C"}]}))
        self.assertIsNotNone(hourly_only)

    def test_compare_and_news_validation_and_ssrf_svg_rejection(self):
        cmp_ok = validate_compare_payload(json.dumps({
            "title": "Ekran Kartı Karşılaştırması",
            "winner": "RX 9060 XT",
            "verdict": "Linux açık kaynak sürücü uyumu nedeniyle RX 9060 XT öne çıkıyor.",
            "products": [
                {
                    "name": "RX 9060 XT",
                    "imageUrl": "https://upload.wikimedia.org/wikipedia/commons/test.jpg",
                    "price": "19.500 ₺",
                    "rating": 9.1,
                    "specs": {"VRAM": "16 GB", "Sürücü": "Mesa RADV"},
                    "pros": ["Açık kaynak sürücü"],
                    "cons": ["Stok sınırlı"],
                    "url": "https://www.amd.com/en/products/graphics.html",
                },
                {
                    "name": "Rakip Kart",
                    "imageUrl": "https://evil.example/xss.svg",  # SVG must be stripped
                    "url": "javascript:alert(1)",  # JS URL must be stripped
                    "price": "22.000 ₺",
                },
            ],
        }))
        self.assertIsNotNone(cmp_ok)
        self.assertEqual(cmp_ok["type"], "compare")
        self.assertTrue(cmp_ok["products"][0]["isWinner"])
        self.assertEqual(cmp_ok["products"][1]["imageUrl"], "")
        self.assertEqual(cmp_ok["products"][1]["url"], "")

        news = validate_news_payload(json.dumps({
            "title": "Linux Haberleri",
            "items": [
                {
                    "title": "KDE Plasma 6.3 Yayınlandı",
                    "source": "KDE",
                    "published": "2026-12-20",
                    "summary": "Wayland iyileştirmeleri ve performans güncellemeleri.",
                    "thumbnailUrl": "https://kde.org/announcements/plasma.png",
                    "url": "https://kde.org/announcements/plasma/6/6.3.0/",
                },
                {
                    "title": "Zararlı JS Link",
                    "url": "javascript:alert(1)",
                },
                {
                    "title": "SSRF Yerel Ağ",
                    "url": "http://127.0.0.1:8080/internal",
                },
                {
                    "title": "Private LAN",
                    "url": "http://192.168.1.1/admin",
                },
            ],
        }))
        self.assertIsNotNone(news)
        self.assertEqual(len(news["items"]), 1)
        self.assertEqual(news["items"][0]["source"], "KDE")

    def test_video_embed_url_sanitization_and_privacy_normalization(self):
        # YouTube watch -> youtube-nocookie.com/embed/<id>?autoplay=0&rel=0
        e, s, ok, prov, thumb = sanitize_video_embed_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42&autoplay=1")
        self.assertTrue(ok)
        self.assertEqual(prov, "youtube")
        self.assertEqual(e, "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?autoplay=0&rel=0")
        self.assertEqual(s, "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertIn("i.ytimg.com/vi/dQw4w9WgXcQ/", thumb)

        # youtu.be short link
        e2, _, ok2, prov2, _ = sanitize_video_embed_url("https://youtu.be/dQw4w9WgXcQ")
        self.assertTrue(ok2)
        self.assertEqual(prov2, "youtube")
        self.assertEqual(e2, "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?autoplay=0&rel=0")

        # Vimeo
        e3, s3, ok3, prov3, _ = sanitize_video_embed_url("https://vimeo.com/123456789")
        self.assertTrue(ok3)
        self.assertEqual(prov3, "vimeo")
        self.assertEqual(e3, "https://player.vimeo.com/video/123456789?autoplay=0&dnt=1")
        self.assertEqual(s3, "https://vimeo.com/123456789")

        # TED embed
        e4, _, ok4, prov4, _ = sanitize_video_embed_url("https://embed.ted.com/talks/linus_torvalds_the_mind_behind_linux")
        self.assertTrue(ok4)
        self.assertEqual(prov4, "ted")

        # Unknown public host -> embedAllowed=False, browser fallback sourceUrl kept
        e5, s5, ok5, prov5, _ = sanitize_video_embed_url("https://example.com/watch/demo")
        self.assertFalse(ok5)
        self.assertEqual(e5, "")
        self.assertEqual(s5, "https://example.com/watch/demo")
        self.assertEqual(prov5, "external")

        # Dangerous URLs rejected completely
        for bad in (
            "javascript:alert(1)",
            "file:///etc/passwd",
            "data:text/html,<script>alert(1)</script>",
            "http://127.0.0.1:8000/video",
            "https://localhost/embed/abc",
            "https://www.youtube.com/watch?v=../../etc/passwd",
        ):
            eb, sb, okb, _, _ = sanitize_video_embed_url(bad)
            self.assertFalse(okb, f"Must reject embed for {bad}")
            self.assertEqual(eb, "", f"Must empty embed for {bad}")
            self.assertEqual(sb, "", f"Must reject source for {bad}")

        # Turkish language verification metadata
        v = validate_video_payload(json.dumps({
            "title": "KDE Plasma Wayland Rehberi",
            "channel": "Linux Türkiye",
            "duration": "14:20",
            "lang": "tr",
            "requestedLang": "tr",
            "languageVerified": True,
            "url": "https://youtu.be/dQw4w9WgXcQ",
        }))
        self.assertIsNotNone(v)
        self.assertTrue(v["embedAllowed"])
        self.assertTrue(v["languageVerified"])
        self.assertEqual(v["langLabel"], "Türkçe")
        self.assertTrue(v["videoId"].startswith("vid_"))

        # Video list payload
        vlist = validate_video_list_payload(json.dumps({
            "videos": [
                {"title": "Video 1", "url": "https://youtu.be/dQw4w9WgXcQ"},
                {"title": "Bad", "url": "javascript:void(0)"},
                {"title": "Video 2", "url": "https://example.com/video2"},
            ]
        }))
        self.assertEqual(len(vlist), 2)
        self.assertTrue(vlist[0]["embedAllowed"])
        self.assertFalse(vlist[1]["embedAllowed"])

    def test_calculator_strict_whitelist_and_eval_rejection(self):
        # All 9 allowed modes pass
        for mode in ("unit", "currency_rate", "percentage", "loan_emi", "compound", "power_cost", "download_time", "bmi", "tip_split"):
            c = validate_calc_payload(json.dumps({"mode": mode}))
            self.assertIsNotNone(c, f"Mode {mode} must validate")
            self.assertEqual(c["type"], "calc")
            self.assertEqual(c["mode"], mode)

        # Reject arbitrary code / eval / unknown mode
        self.assertIsNone(validate_calc_payload(json.dumps({"mode": "percentage", "eval": "1+1"})))
        self.assertIsNone(validate_calc_payload(json.dumps({"mode": "percentage", "formula": "a * b"})))
        self.assertIsNone(validate_calc_payload(json.dumps({"mode": "percentage", "js": "alert(1)"})))
        self.assertIsNone(validate_calc_payload(json.dumps({"mode": "custom_script"})))

    def test_map_details_and_system_validation(self):
        # Non-OSM mapUrl is replaced by synthesized safe OSM URL
        m = validate_map_payload(json.dumps({
            "origin": "İstanbul",
            "destination": "Ankara",
            "distance": "450 km",
            "duration": "4 sa 40 dk",
            "lat": 41.0082,
            "lon": 28.9784,
            "destLat": 39.9334,
            "destLon": 32.8597,
            "mapUrl": "https://evil.example/phish",
        }))
        self.assertIsNotNone(m)
        self.assertTrue(m["mapUrl"].startswith("https://www.openstreetmap.org/"))
        self.assertTrue(m["isRoute"])

        # Details collapsed by default and redacts secrets
        det = validate_details_payload(json.dumps({
            "title": "Teşhis Çıktısı",
            "summary": "Özet bilgi",
            "expanded": True,  # Always forced collapsed by default
            "items": [{"label": "Kernel", "value": "6.12"}],
            "code": "OPENAI_API_KEY=sk-1234567890abcdef1234567890",
            "codeLanguage": "bash",
        }))
        self.assertIsNotNone(det)
        self.assertFalse(det["expanded"])
        self.assertNotIn("sk-1234567890", det["codeText"])

        # System metrics card
        sys_card = validate_system_payload(json.dumps({
            "title": "Sistem Kaynakları",
            "metrics": [
                {"label": "CPU", "value": 42, "unit": "%"},
                {"label": "RAM", "value": 28.5, "max": 32, "unit": "GiB"},
                {"label": "GPU Sıcaklık", "value": 64, "unit": "°C"},
            ],
        }))
        self.assertIsNotNone(sys_card)
        self.assertEqual(sys_card["type"], "system")
        self.assertAlmostEqual(sys_card["items"][0]["ratio"], 0.42, places=2)
        self.assertEqual(sys_card["items"][1]["tone"], "warning")  # 89% -> warning

    def test_speech_segmenter_skips_all_new_structured_blocks(self):
        seg = StreamingSpeechSegmenter(min_segment_chars=16)
        text = (
            "İşte istediğin video ve hesaplayıcı.\n\n"
            '```yaver-video\n{"title":"Test","url":"https://youtu.be/dQw4w9WgXcQ"}\n```\n\n'
            '```yaver-calc\n{"mode":"bmi","weightKg":75,"heightCm":175}\n```\n\n'
            '```yaver-map\n{"origin":"İzmir","destination":"Bursa"}\n```\n'
        )
        out = seg.feed(text) + seg.finish()
        joined = " ".join(out)
        self.assertIn("İşte istediğin video", joined)
        self.assertNotIn("dQw4w9WgXcQ", joined)
        self.assertNotIn("weightKg", joined)
        self.assertNotIn("Kod örneğini", joined)


class EnhancedFilePreviewCardTests(unittest.TestCase):
    def test_odp_pptx_xlsx_and_csv_file_preview_cards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 1. ODP presentation
            odp = root / "sunum.odp"
            with zipfile.ZipFile(odp, "w") as zf:
                zf.writestr(
                    "content.xml",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
                    ' xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"'
                    ' xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
                    '<office:body><office:presentation>'
                    '<draw:page draw:name="page1"><draw:frame><draw:text-box><text:p>Yaver Linux Tanıtım</text:p></draw:text-box></draw:frame></draw:page>'
                    '<draw:page draw:name="page2"><draw:frame><draw:text-box><text:p>Mimari ve Güvenlik</text:p></draw:text-box></draw:frame></draw:page>'
                    '</office:presentation></office:body></office:document-content>',
                )
            odp_card = build_file_card(odp)
            self.assertIsNotNone(odp_card)
            self.assertEqual(odp_card["category"], "presentation")
            self.assertEqual(odp_card["pageCount"], 2)
            self.assertEqual(odp_card["unitLabel"], "slayt")
            self.assertIn("Yaver Linux Tanıtım", odp_card["previewText"])

            # 2. PPTX presentation
            pptx = root / "rapor.pptx"
            with zipfile.ZipFile(pptx, "w") as zf:
                zf.writestr(
                    "ppt/slides/slide1.xml",
                    '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
                    ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                    '<a:t>Birinci Slayt</a:t></p:sld>',
                )
                zf.writestr(
                    "ppt/slides/slide2.xml",
                    '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
                    ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                    '<a:t>İkinci Slayt</a:t></p:sld>',
                )
            pptx_card = build_file_card(pptx)
            self.assertIsNotNone(pptx_card)
            self.assertEqual(pptx_card["category"], "presentation")
            self.assertEqual(pptx_card["pageCount"], 2)
            self.assertEqual(pptx_card["unitLabel"], "slayt")
            self.assertIn("Birinci Slayt", pptx_card["previewText"])

            # 3. XLSX spreadsheet
            xlsx = root / "butce.xlsx"
            with zipfile.ZipFile(xlsx, "w") as zf:
                zf.writestr(
                    "xl/workbook.xml",
                    '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    '<sheets><sheet name="Gelir" sheetId="1"/><sheet name="Gider" sheetId="2"/></sheets></workbook>',
                )
                zf.writestr(
                    "xl/sharedStrings.xml",
                    '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    '<si><t>Kategori</t></si><si><t>Tutar</t></si><si><t>Sunucu</t></si></sst>',
                )
                zf.writestr(
                    "xl/worksheets/sheet1.xml",
                    '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                    '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
                    '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>450</v></c></row>'
                    '</sheetData></worksheet>',
                )
            xlsx_card = build_file_card(xlsx)
            self.assertIsNotNone(xlsx_card)
            self.assertEqual(xlsx_card["category"], "spreadsheet")
            self.assertEqual(xlsx_card["pageCount"], 2)
            self.assertEqual(xlsx_card["unitLabel"], "çalışma sayfası")
            self.assertIn("Kategori · Tutar", xlsx_card["previewText"])
            self.assertIn("Sunucu · 450", xlsx_card["previewText"])

            # 4. CSV spreadsheet
            csv_file = root / "veriler.csv"
            csv_file.write_text("Ad,Değer\nCPU,45\nRAM,62\n", encoding="utf-8")
            csv_card = build_file_card(csv_file)
            self.assertIsNotNone(csv_card)
            self.assertEqual(csv_card["category"], "spreadsheet")
            self.assertEqual(csv_card["pageCount"], 3)
            self.assertEqual(csv_card["unitLabel"], "satır")


class VenvMultimediaAndOffscreenQmlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _ensure_gui_app()

    def test_venv_qtwebengine_and_qtmultimedia_available(self):
        for mod_name in ("PySide6.QtWebEngineQuick", "PySide6.QtWebEngineCore", "PySide6.QtMultimedia"):
            mod = importlib.import_module(mod_name)
            self.assertIsNotNone(mod)

    def _load_qml(self, engine: QQmlEngine, filename: str, props: dict | None = None, refs: list | None = None):
        warnings: list[str] = []

        def _handler(msg_type, context, message):
            text = str(message or "")
            if any(k in text for k in ("QML", "ReferenceError", "TypeError", "Cannot assign", "Unable to assign")):
                warnings.append(text)

        prev = qInstallMessageHandler(_handler)
        try:
            comp = QQmlComponent(engine, QUrl.fromLocalFile(str(UI_DIR / filename)))
            self.assertEqual(
                comp.status(),
                QQmlComponent.Status.Ready,
                f"{filename} failed to compile: {[e.toString() for e in comp.errors()]}",
            )
            obj = comp.createWithInitialProperties(props or {}) if props else comp.create()
            self.assertIsNotNone(obj, f"{filename} failed to instantiate: {[e.toString() for e in comp.errors()]}")
            self.assertEqual(warnings, [], f"{filename} emitted QML warnings: {warnings}")
            if refs is not None:
                refs.append((comp, obj))
            return obj
        finally:
            qInstallMessageHandler(prev)

    def test_all_qml_components_load_cleanly_offscreen(self):
        engine = QQmlEngine()
        stub = _StubBackend(engine)
        engine.rootContext().setContextProperty("backend", stub)

        refs: list = []
        self._load_qml(engine, "ChartCard.qml", {
            "chartData": validate_chart_payload(json.dumps({
                "type": "finance", "symbol": "USD/TRY", "currency": "₺", "price": 38.5, "changePct": 1.2,
                "items": [{"label": "Pzt", "value": 38.0}, {"label": "Sal", "value": 38.5}],
            })),
        }, refs)
        self._load_qml(engine, "WeatherCard.qml", {
            "weatherData": validate_weather_card_payload(json.dumps({
                "location": "İstanbul",
                "current": {"temp": "18°C", "condition": "Açık"},
                "hourly": [{"time": "14:00", "temp": "19°C", "precipProb": 10}],
                "days": [{"day": "Bugün", "tempMin": "12°C", "tempMax": "19°C", "precipProb": 20}],
            })),
        }, refs)
        self._load_qml(engine, "InfoBlockCard.qml", {
            "cardData": validate_system_payload(json.dumps({
                "title": "Sistem Kaynakları",
                "metrics": [{"label": "CPU", "value": 35, "unit": "%"}],
            })),
        }, refs)
        self._load_qml(engine, "FilePreviewCard.qml", {
            "files": [{"name": "rapor.odp", "ext": "odp", "category": "presentation", "typeLabel": "Sunum (ODP)", "sizeLabel": "24 KB", "pageCount": 5, "unitLabel": "slayt", "previewText": "Slayt 1: Giriş", "openable": True, "path": "/tmp/rapor.odp"}],
        }, refs)
        self._load_qml(engine, "ImageCard.qml", {
            "imageData": {"title": "Örnek", "image_url": "", "source_url": "https://example.com"},
            "galleryImages": [
                {"title": "Görsel 1", "image_url": "", "source_url": "https://example.com/1"},
                {"title": "Görsel 2", "image_url": "", "source_url": "https://example.com/2"},
            ],
            "galleryIndex": 0,
        }, refs)
        self._load_qml(engine, "ComparisonCard.qml", {
            "compareData": validate_compare_payload(json.dumps({
                "title": "GPU Karşılaştırma",
                "winner": "A",
                "verdict": "A daha verimli.",
                "products": [{"name": "A", "price": "10.000 ₺", "pros": ["Hızlı"]}, {"name": "B", "price": "12.000 ₺"}],
            })),
        }, refs)
        self._load_qml(engine, "NewsCard.qml", {
            "newsData": validate_news_payload(json.dumps({
                "title": "Haberler",
                "items": [{"title": "Başlık", "source": "Kaynak", "url": "https://kde.org"}],
            })),
        }, refs)
        self._load_qml(engine, "MapRouteCard.qml", {
            "mapData": validate_map_payload(json.dumps({
                "origin": "İstanbul", "destination": "İzmir", "distance": "480 km", "duration": "5 sa",
            })),
        }, refs)

        # ExpandableDetailsCard: collapsed by default, lazy body inactive
        det_obj = self._load_qml(engine, "ExpandableDetailsCard.qml", {
            "detailsData": validate_details_payload(json.dumps({
                "title": "Teknik Günlük", "summary": "Özet", "items": [{"label": "Mod", "value": "Wayland"}],
            })),
        }, refs)
        self.assertFalse(bool(det_obj.property("expanded")))
        det_loader = det_obj.findChild(QObject, "detailsBodyLoader")
        self.assertIsNotNone(det_loader)
        self.assertFalse(bool(det_loader.property("active")))

        # CalculatorCard: safe declarative math without eval
        calc_obj = self._load_qml(engine, "CalculatorCard.qml", {
            "calcData": validate_calc_payload(json.dumps({"mode": "percentage", "base": 200, "percent": 25, "operation": "of"})),
        }, refs)
        res_lbl = calc_obj.findChild(QObject, "calcResultPrimary")
        self.assertIsNotNone(res_lbl)
        self.assertEqual(str(res_lbl.property("text")), "50")

        # Also check download_time and bmi calculations in CalculatorCard
        calc_bmi = self._load_qml(engine, "CalculatorCard.qml", {
            "calcData": validate_calc_payload(json.dumps({"mode": "bmi", "weightKg": 75, "heightCm": 175})),
        }, refs)
        bmi_lbl = calc_bmi.findChild(QObject, "calcResultPrimary")
        self.assertIn("24,5", str(bmi_lbl.property("text")))
        self.assertIn("Normal", str(bmi_lbl.property("text")))

        # TaskProgressStrip: no fake progress bar without steps; deterministic ratio with real steps
        prog_no_steps = self._load_qml(engine, "TaskProgressStrip.qml", {
            "active": True, "statusText": "Kaynaklar taranıyor…", "steps": [],
        }, refs)
        bar_track = prog_no_steps.findChild(QObject, "taskProgressBarTrack")
        self.assertIsNotNone(bar_track)
        self.assertFalse(bool(bar_track.property("visible")))

        prog_steps = self._load_qml(engine, "TaskProgressStrip.qml", {
            "active": True,
            "statusText": "Doğrulanıyor",
            "steps": [
                {"title": "Adım 1", "status": "completed"},
                {"title": "Adım 2", "status": "in_progress"},
            ],
            "elapsedSeconds": 14,
        }, refs)
        self.assertEqual(int(prog_steps.property("completedSteps")), 1)
        self.assertEqual(int(prog_steps.property("totalSteps")), 2)
        self.assertAlmostEqual(float(prog_steps.property("stepRatio")), 0.5, places=2)

        # MessageBody with mixed rich blocks
        msg_body = self._load_qml(engine, "MessageBody.qml", {
            "message": (
                "Özet yanıt.\n\n"
                '```yaver-calc\n{"mode":"bmi","weightKg":75,"heightCm":175}\n```\n\n'
                '```yaver-video\n{"title":"Demo","url":"https://youtu.be/dQw4w9WgXcQ","lang":"tr","languageVerified":true}\n```\n'
            ),
            "streaming": False,
        }, refs)
        segs = msg_body.property("segments")
        self.assertEqual([s["type"] for s in segs], ["markdown", "calc", "video"])

        refs.clear()

    def test_video_embed_card_lazy_closed_by_default_and_single_active_coordination(self):
        engine = QQmlEngine()
        stub = _StubBackend(engine)
        engine.rootContext().setContextProperty("backend", stub)

        v1_data = validate_video_payload(json.dumps({"title": "Video 1", "url": "https://youtu.be/dQw4w9WgXcQ"}))
        v2_data = validate_video_payload(json.dumps({"title": "Video 2", "url": "https://vimeo.com/123456789"}))

        refs: list = []
        c1 = self._load_qml(engine, "VideoEmbedCard.qml", {"videoData": v1_data}, refs)
        c2 = self._load_qml(engine, "VideoEmbedCard.qml", {"videoData": v2_data}, refs)

        # Never autoplays: closed cover by default, WebEngine Loader inactive!
        self.assertFalse(bool(c1.property("playing")))
        self.assertFalse(bool(c2.property("playing")))
        l1 = c1.findChild(QObject, "videoWebEngineLoader")
        l2 = c2.findChild(QObject, "videoWebEngineLoader")
        self.assertIsNotNone(l1)
        self.assertIsNotNone(l2)
        self.assertFalse(bool(l1.property("active")))
        self.assertFalse(bool(l2.property("active")))

        # Test single-active coordination via backend.activeVideoId without booting Chromium in offscreen mode:
        # mark webEngineFailed=True temporarily so Loader stays inactive while testing playing state switch
        c1.setProperty("webEngineFailed", True)
        c1.setProperty("playing", True)
        stub.setActiveVideoId(v1_data["videoId"])
        self.assertTrue(bool(c1.property("playing")))

        # Another video becomes active -> first card immediately stops!
        stub.setActiveVideoId(v2_data["videoId"])
        self.assertFalse(bool(c1.property("playing")))

        # Visible=false stops playback cleanly
        c1.setProperty("playing", True)
        c1.setProperty("visible", False)
        self.assertFalse(bool(c1.property("playing")))

        refs.clear()


if __name__ == "__main__":
    unittest.main()

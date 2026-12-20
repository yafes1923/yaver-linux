"""Regression tests for visual freeze/presentation fixes and KDE Wayland physical cursor context (2026-12-20)."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QBuffer, QCoreApplication, QIODevice, QObject, QUrl, Property, Signal, Slot
from PySide6.QtGui import QColor, QGuiApplication, QImage
from PySide6.QtQml import QQmlComponent, QQmlEngine

from yaver_linux.agent import kde_themes as kt, kwin_native, screen_guide
from yaver_linux.agent.codex_runtime import CORE_TOP_LEVEL_CAPABILITIES
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.kde_personalize import KdePersonalizationService
from yaver_linux.agent.service import AgentService
from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from yaver_linux.network import image_worker
from yaver_linux.network.images import (
    CACHE_TTL_S,
    ERROR_CACHE_TTL_S,
    MAX_CACHE,
    MAX_QUEUE,
    POOL_WORKERS,
    ImageService,
)
from yaver_linux.security import Mode

from test_voice import FakeJob


def _make_png(width: int = 32, height: int = 24, color: str = "steelblue") -> bytes:
    img = QImage(width, height, QImage.Format.Format_RGB32)
    img.fill(QColor(color))
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def _pump(app: QCoreApplication, ms: int = 20) -> None:
    deadline = time.monotonic() + ms / 1000.0
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)


class ImageWorkerAndServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_image_worker_accepts_large_pling_png_and_enforces_6144_and_8mb_bounds(self) -> None:
        self.assertEqual(image_worker.MAX_IMAGE_BYTES, 8_000_000)
        # Valid 4K image (3840x2160) should be accepted and downscaled to <= 960x640 JPEG <= 500 KB
        big_png = _make_png(3840, 2160, "darkslategray")
        data_url = image_worker.raster(big_png, "image/png")
        self.assertTrue(data_url.startswith("data:image/jpeg;base64,"))
        self.assertLessEqual(len(data_url), 700_000)

        # Oversize bytes (> 8 MB) and oversize dimension (> 6144) fail closed
        with self.assertRaises(ValueError):
            image_worker.raster(b"a" * (image_worker.MAX_IMAGE_BYTES + 1), "image/png")
        with self.assertRaisesRegex(ValueError, "piksel"):
            image_worker.raster(_make_png(6145, 1), "image/png")

    def test_load_image_uses_8s_timeout_by_default(self) -> None:
        seen = {}

        def fake_request(url, *, limit, accept, timeout):
            seen["limit"] = limit
            seen["timeout"] = timeout
            return 200, {"content-type": "image/png"}, _make_png(16, 16)

        with patch.object(image_worker, "request", side_effect=fake_request), \
                patch.object(image_worker, "safe_url", side_effect=lambda u: u):
            res = image_worker.load_image("https://images.pling.com/img/theme.png")
        self.assertEqual(seen["limit"], 8_000_000)
        self.assertEqual(seen["timeout"], 8)
        self.assertTrue(res["data"].startswith("data:image/jpeg;base64,"))

    def test_local_file_uri_resolves_asynchronously_without_blocking_and_caches(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            img_path = Path(td) / "preview.png"
            img_path.write_bytes(_make_png(320, 200, "coral"))
            uri = img_path.as_uri()
            worker = FakeJob()
            svc = ImageService(worker=worker)
            events: list[tuple[str, dict]] = []
            svc.ready.connect(lambda u, r: events.append((u, r)))
            try:
                first = svc.resolve(uri, "req-1")
                second = svc.resolve(uri, "req-2")
                # Must return immediately (async off-thread) without blocking GUI thread
                self.assertEqual(first, {})
                self.assertEqual(second, {})
                deadline = time.monotonic() + 3.0
                while len(events) < 2 and time.monotonic() < deadline:
                    _pump(self.app, 15)
                self.assertEqual(len(events), 2)
                self.assertEqual({e[1]["request_id"] for e in events}, {"req-1", "req-2"})
                self.assertTrue(events[0][1]["data"].startswith("data:image/jpeg;base64,"))
                self.assertIn("320 × 200", events[0][1]["file_info"])
                # Cached call returns synchronously with requested id
                cached = svc.resolve(uri, "req-3")
                self.assertEqual(cached["request_id"], "req-3")
                self.assertTrue(cached["data"].startswith("data:image/jpeg;base64,"))
            finally:
                svc.close()

    def test_remote_in_flight_dedup_pool_bounds_and_short_error_ttl(self) -> None:
        self.assertEqual(MAX_CACHE, 48)
        self.assertEqual(MAX_QUEUE, 48)
        self.assertEqual(ERROR_CACHE_TTL_S, 30.0)
        self.assertEqual(CACHE_TTL_S, 300.0)

        # Default pool uses 3 parallel workers while preserving .worker compatibility
        default_svc = ImageService()
        try:
            self.assertEqual(len(default_svc._workers), POOL_WORKERS)
            self.assertIs(default_svc.worker, default_svc._workers[0])
        finally:
            default_svc.close()

        # In-flight dedup delivers to every waiting request_id on single fetch
        worker = FakeJob()
        svc = ImageService(worker=worker)
        events: list[tuple[str, dict]] = []
        svc.ready.connect(lambda u, r: events.append((u, r)))
        url = "https://images.pling.com/a.png"
        try:
            self.assertEqual(svc.resolve(url, "card-1"), {})
            self.assertEqual(svc.resolve(url, "card-2"), {})
            self.assertEqual(len(worker.requests), 1)
            worker.result.emit({"url": url, "request_id": "card-1", "data": "data:image/jpeg;base64,AAA"})
            self.assertEqual(len(events), 2)
            self.assertEqual([e[1]["request_id"] for e in events], ["card-1", "card-2"])

            # Error cache expires after 30s (whereas success cache stays 300s)
            err_url = "https://images.pling.com/err.png"
            svc.resolve(err_url, "e1")
            worker.failed.emit("timeout")
            self.assertIn("error", svc.resolve(err_url, "e2"))
            # Backdate error cache by 35s -> should prune and retry
            ts, payload = svc.cache[err_url]
            svc.cache[err_url] = (ts - 35.0, payload)
            self.assertEqual(svc.resolve(err_url, "e3"), {})
            self.assertEqual(len(worker.requests), 3)

            # Explicit retry() clears cached error immediately
            worker.failed.emit("timeout")
            self.assertIn("error", svc.resolve(err_url, "e4"))
            self.assertEqual(svc.retry(err_url, "e5"), {})
            self.assertEqual(len(worker.requests), 4)
        finally:
            svc.close()


class QmlImageCardAndChatPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_image_card_and_chat_panel_compile_and_have_non_looping_rules(self) -> None:
        ui_dir = Path(__file__).resolve().parents[1] / "src/yaver_linux/ui"
        engine = QQmlEngine()
        for name in ("ImageCard.qml", "ChatPanel.qml"):
            comp = QQmlComponent(engine, QUrl.fromLocalFile(str(ui_dir / name)))
            self.assertFalse(comp.isError(), f"{name}: {[e.toString() for e in comp.errors()]}")

        card_src = (ui_dir / "ImageCard.qml").read_text(encoding="utf-8")
        self.assertIn("Layout.maximumWidth: 560", card_src)
        self.assertIn("visible: true", card_src)
        self.assertIn("Önizleme yüklenemedi", card_src)
        self.assertIn("Tekrar dene", card_src)
        self.assertIn("resolvedKey", card_src)
        self.assertNotIn("Math.round(width / card.aspect)", card_src)

        chat_src = (ui_dir / "ChatPanel.qml").read_text(encoding="utf-8")
        self.assertIn("cacheBuffer: 4000", chat_src)
        self.assertIn("interval: 40", chat_src)
        self.assertIn("_earlierGrew", chat_src)

    def test_image_card_runtime_dedup_and_error_fallback_visibility(self) -> None:
        valid_jpeg_url = image_worker.raster(_make_png(16, 16, "teal"), "image/png")

        class FakeImages(QObject):
            ready = Signal(str, dict)

            def __init__(self):
                super().__init__()
                self.resolve_calls: list[tuple[str, str]] = []
                self.retry_calls: list[tuple[str, str]] = []
                self.next_result: dict = {}

            @Slot(str, str, result="QVariantMap")
            def resolve(self, url: str, request_id: str = "") -> dict:
                self.resolve_calls.append((url, request_id))
                return dict(self.next_result)

            @Slot(str, str, result="QVariantMap")
            def retry(self, url: str, request_id: str = "") -> dict:
                self.retry_calls.append((url, request_id))
                return {"data": valid_jpeg_url, "request_id": request_id}

        class FakeBackend(QObject):
            def __init__(self, imgs):
                super().__init__()
                self._imgs = imgs
                self.opened: list[str] = []

            @Property(QObject, constant=True)
            def images(self):
                return self._imgs

            @Property(str, constant=True)
            def themeMode(self):
                return "dark"

            @Property(bool, constant=True)
            def reducedMotion(self):
                return True

            @Slot(str)
            def openSource(self, url: str):
                self.opened.append(url)

        ui_dir = Path(__file__).resolve().parents[1] / "src/yaver_linux/ui"
        engine = QQmlEngine()
        imgs = FakeImages()
        imgs.next_result = {"error": "Görsel yüklenemedi."}
        backend = FakeBackend(imgs)
        engine.rootContext().setContextProperty("backend", backend)
        comp = QQmlComponent(engine, QUrl.fromLocalFile(str(ui_dir / "ImageCard.qml")))
        self.assertFalse(comp.isError(), [e.toString() for e in comp.errors()])

        initial = {
            "image_url": "https://images.pling.com/sample.png",
            "source_url": "https://store.kde.org/p/123",
            "title": "Örnek Tema",
            "request_id": "r1",
        }
        card = comp.createWithInitialProperties({"imageData": initial})
        self.assertIsNotNone(card)
        try:
            _pump(self.app, 20)
            # Single resolve call on creation (no double call from onImageDataChanged + onCompleted)
            self.assertEqual(imgs.resolve_calls, [("https://images.pling.com/sample.png", "r1")])
            # Card remains visible with fallback UI on error (no layout jump)
            self.assertTrue(bool(card.property("visible")))
            self.assertEqual(card.property("loadError"), "Görsel yüklenemedi.")
            retry_btn = card.findChild(QObject, "imageRetryButton")
            self.assertIsNotNone(retry_btn)
            self.assertTrue(bool(retry_btn.property("visible")))
            # Re-assigning same image_url + request_id does not re-trigger resolve()
            card.setProperty("imageData", dict(initial))
            _pump(self.app, 10)
            self.assertEqual(len(imgs.resolve_calls), 1)
            # Invoking retryImage() calls backend.images.retry and restores preview
            card.retryImage()
            _pump(self.app, 10)
            self.assertEqual(imgs.retry_calls, [("https://images.pling.com/sample.png", "r1")])
            self.assertEqual(card.property("loadError"), "")
            self.assertTrue(str(card.property("preview")).startswith("data:image/jpeg;base64,"))
        finally:
            card.deleteLater()
            _pump(self.app, 10)


class ThemeDedupTests(unittest.TestCase):
    def test_inspect_emits_one_primary_preview_per_theme_and_deduplicates(self) -> None:
        class StubKde:
            _store_cache_dir = None

            def _is_trusted_store_url(self, u: str) -> bool:
                return u.startswith("https://images.pling.com/")

            def _fetch_store_bytes(self, url: str, **_kw) -> bytes:
                cid = url.rsplit("/", 1)[-1]
                if "/data/" in url:
                    return (
                        f"<ocs><data><content><id>{cid}</id><name>Tema {cid}</name><typename>Global</typename>"
                        f"<previewpic1>https://images.pling.com/{cid}-1.png</previewpic1>"
                        f"<previewpic2>https://images.pling.com/{cid}-2.png</previewpic2>"
                        f"<previewpic3>https://images.pling.com/{cid}-3.png</previewpic3>"
                        f"<downloadname1>a.colors</downloadname1><downloadlink1>https://images.pling.com/a.colors</downloadlink1>"
                        "</content></data></ocs>"
                    ).encode()
                return b"[Colors:Window]\nBackgroundNormal=20,20,25\n"

        store = kt.ThemeStore(StubKde())
        res = store.inspect(["101", "102", "101"])
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["images"]), 2)
        self.assertEqual([img["image_url"] for img in res["images"]], [
            "https://images.pling.com/101-1.png",
            "https://images.pling.com/102-1.png",
        ])

    def test_research_personalization_deduplicates_results_and_preview_cards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            svc = KdePersonalizationService(Path(td), runner=Mock())
            dups = [
                {
                    "content_id": "201",
                    "title": "WhiteSur Dark",
                    "typename": "Global Themes",
                    "url": "https://store.kde.org/p/201",
                    "preview_image_url": "https://images.pling.com/201.png",
                    "plasma6_signal": "plasma6_verified_category",
                },
                {
                    "content_id": "201",
                    "title": "WhiteSur Dark Duplicate",
                    "typename": "Global Themes",
                    "url": "https://store.kde.org/p/201",
                    "preview_image_url": "https://images.pling.com/201.png",
                    "plasma6_signal": "plasma6_verified_category",
                },
                {
                    "content_id": "202",
                    "title": "Nordic",
                    "typename": "Global Themes",
                    "url": "https://store.kde.org/p/202",
                    "preview_image_url": "https://images.pling.com/202.png",
                    "plasma6_signal": "plasma6_verified_category",
                },
            ]
            with patch.object(svc, "installed_plasma_version", return_value="6.3.4"), \
                    patch.object(svc, "_list_color_schemes", return_value=("BreezeDark", ["BreezeDark"])), \
                    patch.object(svc, "_query_kde_store_ocs", return_value=dups), \
                    patch.object(svc.themes, "inspect", return_value={"themes": []}):
                out = svc.research_personalization("koyu tema", category="theme")
            self.assertEqual(len(out["results"]), 2)
            self.assertEqual(len(out["images"]), 2)
            self.assertEqual({img["source_url"] for img in out["images"]}, {
                "https://store.kde.org/p/201",
                "https://store.kde.org/p/202",
            })


class WaylandCursorAndGuideTests(unittest.TestCase):
    def _window_row(self, uid: str, cls: str, title: str, x: int, y: int, w: int, h: int, *, active: bool = False, stacking: int = 1, minimized: bool = False):
        return [uid, 1234, cls, cls, cls, title, x, y, w, h, active, minimized, False, True, False, False, False, False, stacking]

    def test_kwin_cursor_position_picks_topmost_stacked_window_and_relative_coords(self) -> None:
        u1 = "11111111-1111-4111-8111-111111111111"
        u2 = "22222222-2222-4222-8222-222222222222"
        u3 = "33333333-3333-4333-8333-333333333333"
        payload = {
            "cursor": [250.4, 180.6],
            "windows": [
                self._window_row(u1, "org.kde.dolphin", "Dolphin", 0, 0, 1000, 800, active=False, stacking=2),
                self._window_row(u2, "org.kde.kate", "notlar.txt — Kate", 100, 100, 600, 500, active=True, stacking=5),
                self._window_row(u3, "org.kde.konsole", "Konsole", 100, 100, 600, 500, active=False, stacking=9, minimized=True),
            ],
        }
        with patch.object(kwin_native, "_call", return_value=(":1.42", payload)):
            pos = kwin_native.cursor_position()
        self.assertEqual((pos["x"], pos["y"]), (250, 181))
        win = pos["window_under_cursor"]
        self.assertIsNotNone(win)
        self.assertEqual(win["app_id"], "org.kde.kate")
        self.assertEqual((win["relative_x"], win["relative_y"]), (150, 81))
        self.assertEqual(pos["active_window"]["app_id"], "org.kde.kate")

    def test_desktop_backend_cursor_context_without_screen_share_never_prompts_portal(self) -> None:
        screen_start = Mock(side_effect=AssertionError("Portal should not open"))
        adapter = DesktopBackendAdapter(enable_mcp=False, screen_start=screen_start, screen_allowed=lambda: False)
        fake_pos = {
            "x": 320,
            "y": 240,
            "window_under_cursor": {
                "window_id": 99,
                "uuid": "22222222-2222-4222-8222-222222222222",
                "title": "notlar.txt — Kate",
                "app_id": "org.kde.kate",
                "wm_class": "kate",
                "pid": 2000,
                "bounds": {"x": 100, "y": 100, "width": 800, "height": 600},
                "relative_x": 220,
                "relative_y": 140,
                "focused": True,
                "stacking": 4,
            },
            "active_window": {"window_id": 99, "app_id": "org.kde.kate", "title": "notlar.txt — Kate"},
            "duration_ms": 1.2,
            "backend": "kwin_native",
        }
        fake_tree = {
            "ok": True,
            "state": {
                "accessibility_tree": [
                    {
                        "name": "Toolbar",
                        "role": "tool bar",
                        "bounds": {"x": 100, "y": 100, "width": 800, "height": 200},
                        "children": [
                            {"name": "Kaydet", "role": "push button", "bounds": {"x": 300, "y": 225, "width": 80, "height": 32}},
                            {"name": "Aç", "role": "push button", "bounds": {"x": 120, "y": 225, "width": 60, "height": 32}},
                        ],
                    }
                ]
            },
        }
        with patch.object(kwin_native, "cursor_position", return_value=fake_pos), \
                patch.object(adapter, "get_app_state", return_value=fake_tree):
            ctx = adapter.get_cursor_context(include_crop=True)
        screen_start.assert_not_called()
        self.assertTrue(ctx["ok"])
        self.assertEqual((ctx["x"], ctx["y"]), (320, 240))
        self.assertEqual(ctx["element_under_cursor"]["name"], "Kaydet")
        self.assertEqual(ctx["element_under_cursor"]["role"], "push button")
        self.assertFalse(ctx["crop_included"])

    def test_desktop_backend_cursor_context_crops_and_ocrs_when_screen_share_active(self) -> None:
        portal = type("Portal", (), {"active": True})()
        adapter = DesktopBackendAdapter(enable_mcp=False, portal_session=portal, screen_allowed=lambda: True)
        fake_pos = {
            "x": 400,
            "y": 300,
            "window_under_cursor": {
                "window_id": 5,
                "uuid": "22222222-2222-4222-8222-222222222222",
                "title": "Kate",
                "app_id": "org.kde.kate",
                "bounds": {"x": 0, "y": 0, "width": 1280, "height": 720},
                "relative_x": 400,
                "relative_y": 300,
            },
            "active_window": None,
            "duration_ms": 0.9,
            "backend": "kwin_native",
        }
        frame = {
            "ok": True,
            "raw_bytes": _make_png(1280, 720, "navy"),
            "logical_size": (1280, 720),
            "monitor_pos": (0, 0),
        }
        with patch.object(kwin_native, "cursor_position", return_value=fake_pos), \
                patch.object(adapter, "get_app_state", return_value={"ok": False}), \
                patch.object(adapter, "_acquire_authorized_raw_frame", return_value=frame), \
                patch("yaver_linux.agent.ocr.extract_text_from_png", return_value={"text": "Kaydet düğmesi"}):
            ctx = adapter.get_cursor_context(include_crop=True)
        self.assertTrue(ctx["ok"])
        self.assertTrue(ctx["crop_included"])
        self.assertEqual(ctx["crop_bounds"], [240, 200, 320, 200])
        self.assertTrue(ctx["crop_image_data_url"].startswith("data:image/jpeg;base64,"))
        self.assertEqual(ctx["ocr_text"], "Kaydet düğmesi")

    def test_desktop_backend_cursor_context_blocks_sensitive_window_content(self) -> None:
        adapter = DesktopBackendAdapter(enable_mcp=False)
        fake_pos = {
            "x": 200,
            "y": 200,
            "window_under_cursor": {
                "window_id": 8,
                "uuid": "22222222-2222-4222-8222-222222222222",
                "title": "KeePassXC — Kasa",
                "app_id": "org.keepassxc.KeePassXC",
                "bounds": {"x": 100, "y": 100, "width": 600, "height": 400},
                "relative_x": 100,
                "relative_y": 100,
            },
            "active_window": None,
            "duration_ms": 1.0,
            "backend": "kwin_native",
        }
        with patch.object(kwin_native, "cursor_position", return_value=fake_pos), \
                patch.object(adapter, "get_app_state", side_effect=AssertionError("AT-SPI must not read sensitive window")):
            ctx = adapter.get_cursor_context(include_crop=True)
        self.assertTrue(ctx["ok"])
        self.assertTrue(ctx.get("blocked_by_policy"))
        self.assertIsNone(ctx["element_under_cursor"])
        self.assertFalse(ctx["crop_included"])

    def test_cursor_context_is_deferred_r0_and_discoverable_with_zero_core_budget_cost(self) -> None:
        self.assertNotIn("desktop.cursor_context", CORE_TOP_LEVEL_CAPABILITIES)
        with tempfile.TemporaryDirectory() as td:
            svc = AgentService(Path(td) / "rt", workspace_root=Path(td))
            spec = svc.registry.get("desktop.cursor_context")
            self.assertIsNotNone(spec)
            self.assertTrue(spec.read_only)
            server = YaverCoreMcpServer(svc)
            server._mode = Mode.ROOT
            server._build_mcp_tools()
            found = json.dumps(server._discover_deferred({"query": "fare imleç"}), ensure_ascii=False)
            self.assertIn("desktop_cursor_context", found.replace(".", "_"))

    def test_screen_guide_show_step_returns_final_cursor_xy(self) -> None:
        app = QGuiApplication.instance() or QGuiApplication([])
        _ = app

        class FakeLink:
            def __init__(self, on_samples, **_kw):
                self.on_samples = on_samples
                self.closed = False
                self.on_samples([[145.6, 265.2, "id1|Kate", True, 100, 200, 120, 90]])

            def close(self):
                self.closed = True

        class FakeActivity:
            def __init__(self):
                self.calls = 0

            def poll(self):
                self.calls += 1
                if self.calls >= 2:
                    return False, True
                return False, False

            def close(self):
                pass

        with patch.object(screen_guide, "STILL_S", 0.0):
            out = screen_guide.show_step([100, 200, 120, 90], "Buraya tıkla", wait_s=1.0,
                                         link_factory=FakeLink, activity_factory=FakeActivity)
        self.assertTrue(out["shown"])
        self.assertEqual(out["user_action"], "acted_on_target")
        self.assertEqual((out["cursor_x"], out["cursor_y"]), (146, 265))


if __name__ == "__main__":
    unittest.main()

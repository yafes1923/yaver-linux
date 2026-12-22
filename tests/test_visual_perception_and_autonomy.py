"""Comprehensive regression tests for adaptive visual perception, PipeWire quality,
regional magnification, OCR/AT-SPI cross-verification, coordinate mapping,
cancellation, security boundaries, and autonomous multi-step progress updates.
"""
from __future__ import annotations

import base64
import io
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from PySide6.QtGui import QGuiApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from yaver_linux.actions.portal import (
    LivePipeWireStream,
    prepare_vision_image,
    prepare_vision_png,
    validate_vision_url,
)
from yaver_linux.actions.screen_share import FramePreviewProvider
from yaver_linux.actions.screen_watch import signature as watch_signature
from yaver_linux.agent.codex_runtime import (
    CORE_TOP_LEVEL_CAPABILITIES,
    SCREEN_TOOL_CAPABILITIES,
    build_base_instructions,
    build_developer_instructions,
    build_dynamic_tools,
)
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.runtime import RuntimeTurnRequest
from yaver_linux.agent.visual_perception import (
    inspect_region_from_frame,
    prepare_overview_image,
    verify_crop_with_ocr,
)
from yaver_linux.rich_content import friendly_tool_progress
from yaver_linux.security import Mode, PolicyError


def _load_font(bold: bool, size: int):
    candidates = (
        ["/usr/share/fonts/noto/NotoSans-Bold.ttf", "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"]
        if bold
        else ["/usr/share/fonts/noto/NotoSans-Regular.ttf", "/usr/share/fonts/TTF/DejaVuSans.ttf"]
    )
    for c in candidates:
        if Path(c).exists():
            return ImageFont.truetype(c, size)
    return ImageFont.load_default()


def _make_busy_dark_ui_1080p(*, badge_number: str = "936", country: str = "Turkey") -> bytes:
    """Create a realistic 1920x1080 dark UI with busy textured artwork + tiny badge & low-contrast text."""
    rng = np.random.default_rng(11)
    yy, xx = np.mgrid[0:1080, 0:1920]
    r = np.clip(28 + 34 * np.sin(xx / 24) * np.cos(yy / 28) + rng.integers(-14, 15, (1080, 1920)), 0, 255).astype(np.uint8)
    g = np.clip(32 + 28 * np.cos((xx + yy) / 34) + rng.integers(-14, 15, (1080, 1920)), 0, 255).astype(np.uint8)
    b = np.clip(52 + 38 * np.sin((xx - yy) / 22) + rng.integers(-14, 15, (1080, 1920)), 0, 255).astype(np.uint8)
    arr = np.stack([r, g, b], axis=-1)
    # Translucent dark panel over busy background
    arr[110:980, 440:1480] = (arr[110:980, 440:1480] * 0.30 + np.array([18, 22, 30])).astype(np.uint8)
    img = Image.fromarray(arr, "RGB")
    draw = ImageDraw.Draw(img)
    draw.text((660, 165), "DemoVisualBench", fill=(232, 238, 244), font=_load_font(True, 22))
    draw.text((660, 200), f"Istanbul, {country}", fill=(158, 168, 180), font=_load_font(False, 13))
    draw.text((1250, 165), "Level", fill=(205, 215, 225), font=_load_font(False, 14))
    draw.ellipse([1298, 158, 1330, 190], fill=(24, 30, 38), outline=(217, 91, 67), width=2)
    draw.text((1303, 166), badge_number, fill=(238, 242, 248), font=_load_font(True, 11))
    draw.text((1250, 206), "LowContrast 482", fill=(112, 122, 136), font=_load_font(False, 11))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


class VisualPerceptionPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_live_pipewire_command_uses_constant_quantizer_not_default_cbr(self):
        stream = LivePipeWireStream(fd=-1, node=42, fps=4, autostart=False)
        cmd_y444 = stream._build_command(9, y444=True)
        cmd_fb = stream._build_command(9, y444=False)
        self.assertIn("video/x-raw,format=Y444", cmd_y444)
        self.assertIn("pass=quant", cmd_y444)
        self.assertIn("quantizer=2", cmd_y444)
        self.assertIn("pass=quant", cmd_fb)
        self.assertIn("quantizer=2", cmd_fb)
        self.assertNotIn("bitrate=200000", cmd_y444)

    def test_prepare_vision_image_preserves_1080p_on_busy_background_without_shrinking(self):
        busy_png = _make_busy_dark_ui_1080p()
        # Legacy prepare_vision_png shrinks complex 1080p frames well below 1080p due to 900KB PNG cap
        legacy = prepare_vision_png(busy_png)
        self.assertLessEqual(legacy["width"], 1280)

        # New adaptive prepare_vision_image preserves FULL 1920x1080 using crisp 4:4:4 JPEG!
        adaptive = prepare_vision_image(busy_png, detail="balanced")
        self.assertEqual(adaptive["width"], 1920)
        self.assertEqual(adaptive["height"], 1080)
        self.assertEqual(adaptive["original_width"], 1920)
        self.assertEqual(adaptive["original_height"], 1080)
        self.assertLessEqual(adaptive["bytes"], 1_350_000)
        self.assertTrue(
            adaptive["data_url"].startswith(("data:image/jpeg;base64,", "data:image/png;base64,"))
        )
        # Accepted by validate_vision_url, FramePreviewProvider, and ScreenWatch signature
        validate_vision_url(adaptive["data_url"])
        sig = watch_signature(adaptive)
        self.assertEqual(len(sig), 96 * 54 * 3)
        preview = FramePreviewProvider()
        preview.set_frame("tok1", adaptive["data_url"])
        from PySide6.QtCore import QSize
        img = preview.requestImage("tok1", QSize(), QSize())
        self.assertFalse(img.isNull())
        self.assertEqual(img.width(), 1920)

    def test_prepare_vision_image_keeps_lossless_png_for_clean_ui(self):
        img = Image.new("RGB", (1920, 1080), (18, 22, 28))
        draw = ImageDraw.Draw(img)
        draw.text((80, 80), "Clean Terminal UI 12345", fill=(230, 240, 245), font=_load_font(False, 16))
        buf = io.BytesIO()
        img.save(buf, "PNG")
        res = prepare_overview_image(buf.getvalue(), detail="balanced")
        self.assertEqual(res["format"], "png")
        self.assertEqual(res["width"], 1920)
        self.assertEqual(res["height"], 1080)

    def test_validate_vision_url_rejects_corrupt_and_oversized_inputs(self):
        for bad in (
            "",
            "https://example.org/x.png",
            "data:image/svg+xml;base64,PHN2Zz4=",
            "data:image/jpeg;base64,not-valid-jpeg",
            "data:image/png;base64,AAAA",
            "data:image/png;base64," + ("A" * 2_100_000),
        ):
            with self.assertRaises(PolicyError):
                validate_vision_url(bad)

    def test_inspect_region_crops_original_magnifies_maps_coords_and_reads_exact_badge(self):
        busy_png = _make_busy_dark_ui_1080p(badge_number="936", country="Turkey")
        # Test HiDPI/multi-monitor coordinate mapping (logical 960x540 at offset 1920,0 -> 1920x1080 pixels!).
        # Desktop-wide coordinates are "global"; "logical" means monitor-local, as in desktop.click.
        inspected = inspect_region_from_frame(
            busy_png,
            region={"x": 1920 + 620, "y": 74, "width": 65, "height": 34},
            coordinate_space="global",
            logical_size=(960, 540),
            monitor_position=(1920, 0),
            zoom=3.0,
            enhance="auto",
        )
        self.assertEqual(inspected["original_frame_size"], [1920, 1080])
        self.assertGreaterEqual(inspected["magnification"], 2.5)
        self.assertTrue(inspected["data_url"].startswith("data:image/png;base64,"))
        validate_vision_url(inspected["data_url"])

        # Verify reversible coordinate transform back to physical logical coordinates
        tf = inspected["crop_to_logical_transform"]
        center_crop_x = inspected["width"] / 2.0
        center_crop_y = inspected["height"] / 2.0
        mapped_lx = tf["offset_x"] + center_crop_x * tf["scale_x"]
        mapped_ly = tf["offset_y"] + center_crop_y * tf["scale_y"]
        self.assertAlmostEqual(mapped_lx, 1920 + 620 + 32.5, delta=3.0)
        self.assertAlmostEqual(mapped_ly, 74 + 17.0, delta=3.0)

        # Verify multi-source OCR reads EXACT '936' from the magnified original crop!
        ocr = verify_crop_with_ocr(
            inspected["_ocr_png"],
            alt_png=inspected["_ocr_alt_png"],
            transform=tf,
            cross_check=True,
        )
        self.assertTrue(ocr["ok"])
        self.assertIn("936", ocr["raw_preview"])
        self.assertGreater(len(ocr["items"]), 0)
        self.assertIn("logical_center", ocr["items"][0])

    def test_desktop_backend_inspect_region_cache_security_cancel_and_crop_click_mapping(self):
        busy_png = _make_busy_dark_ui_1080p(badge_number="936", country="Turkey")
        portal = Mock()
        portal.active = True
        portal.locked = False
        portal.generation = 7
        portal.streams = [(42, {"logical_size": (1920, 1080), "position": (0, 0)})]
        portal.settled_frame.return_value = None
        portal.live_frame_seq.return_value = 3
        portal.latest_frame.return_value = (3, time.monotonic(), busy_png)

        adapter = DesktopBackendAdapter(portal_session=portal, enable_mcp=False)
        adapter.focused_window = Mock(return_value={
            "ok": True,
            "window": {"app_id": "steam", "title": "Steam Community", "bounds": {"x": 400, "y": 100, "width": 1120, "height": 900}},
        })

        # 1. Overview capture caches the raw full-res frame in RAM
        cap = adapter.capture_authorized_screen(run_ocr=False)
        self.assertTrue(cap["ok"])
        self.assertEqual(cap["original_size"], [1920, 1080])
        self.assertEqual(cap["width"], 1920)
        self.assertIsNotNone(adapter._last_raw_frame)

        # 2. inspect_screen_region reuses cached native frame (zero redundant PipeWire read) and reads exact '936'
        reg = adapter.inspect_screen_region(x=1245, y=150, width=120, height=55, zoom=3.0, run_ocr=True, cross_check_ocr=True)
        self.assertTrue(reg["ok"])
        self.assertEqual(reg["source"], "cached_native_frame")
        self.assertIn("936", reg["ocr_text"])

        # 3. _to_logical_xy supports 'crop' coordinate space accurately
        lx, ly = adapter._to_logical_xy(reg["width"] // 2, reg["height"] // 2, coordinate_space="crop")
        self.assertAlmostEqual(lx, 1245 + 60, delta=6)
        self.assertAlmostEqual(ly, 150 + 27, delta=6)

        # A crop uses the current focused window, never the old frame relabelled as a different window.
        adapter.focused_window.return_value["window"] = {
            "app_id": "test", "title": "Another window", "bounds": {"x": 0, "y": 0, "width": 640, "height": 400}
        }
        moved = adapter.inspect_screen_region(preset="window", zoom=1, run_ocr=False)
        self.assertNotEqual(moved["source"], "cached_native_frame")

        # 4. Cancellation stops wait_ms promptly
        cancel = threading.Event()
        cancel.set()
        t0 = time.monotonic()
        cancelled = adapter.capture_authorized_screen(wait_ms=2500, cancel_event=cancel)
        self.assertFalse(cancelled["ok"])
        self.assertTrue(cancelled.get("cancelled"))
        self.assertLess(time.monotonic() - t0, 0.3)

        # 5. Sensitive window blocks capture AND wipes cached raw frame immediately
        adapter.focused_window = Mock(return_value={
            "ok": True,
            "window": {"app_id": "keepassxc", "title": "KeePassXC - Password Database"},
        })
        blocked = adapter.inspect_screen_region(x=100, y=100, width=200, height=100)
        self.assertFalse(blocked["ok"])
        self.assertTrue(blocked.get("blocked_by_policy"))
        self.assertIsNone(adapter._last_raw_frame)

        # 6. Close wipes RAM cache
        adapter.cache_raw_frame(busy_png)
        adapter.close()
        self.assertIsNone(adapter._last_raw_frame)

    def test_capability_registration_security_and_progress_updates(self):
        self.assertIn("desktop.inspect_region", CORE_TOP_LEVEL_CAPABILITIES)
        self.assertIn("desktop.inspect_region", SCREEN_TOOL_CAPABILITIES)

        reg = CapabilityRegistry()
        adapter = DesktopBackendAdapter(enable_mcp=False)
        adapter.register_capabilities(reg)
        spec = reg.get("desktop.inspect_region")
        self.assertIsNotNone(spec)
        self.assertTrue(spec.read_only)

        # Hidden when allow_screen_tools=False, visible (read-only) in BOTH Advice and Root when allowed
        _, lookup_off = build_dynamic_tools(reg, mode=Mode.ROOT, allow_screen_tools=False)
        self.assertNotIn("desktop_inspect_region", lookup_off)
        _, lookup_advice = build_dynamic_tools(reg, mode=Mode.ADVICE, allow_screen_tools=True)
        self.assertIn("desktop_inspect_region", lookup_advice)

        # Base & developer instructions encode general visual recovery & multi-step autonomy without Steam hardcoding
        base_txt = build_base_instructions()
        self.assertIn("desktop_inspect_region", base_txt)
        self.assertIn("OTONOM ÇOK ADIMLI SALT OKUNUR GÖREV TAMAMLAMA", base_txt)
        self.assertNotIn("Steam", base_txt)
        self.assertNotIn("936", base_txt)

        dev_txt = build_developer_instructions(
            RuntimeTurnRequest(
                conversation_id="c1",
                turn_id="t1",
                user_text="test",
                mode=Mode.ROOT,
                allow_screen_tools=True,
            )
        )
        self.assertIn("desktop_inspect_region", dev_txt)

        # Progress updates: sanitized custom note, default region note, secret redaction
        self.assertEqual(
            friendly_tool_progress("desktop.inspect_region"),
            "Bu bilgi küçük görünüyor, ilgili ekran bölgesini daha ayrıntılı inceliyorum.",
        )
        self.assertEqual(
            friendly_tool_progress(
                "desktop.inspect_region",
                params={"progress_tr": "İlk üç sonucu inceledim, ikisi ölçütlerine uyuyor."},
            ),
            "İlk üç sonucu inceledim, ikisi ölçütlerine uyuyor.",
        )
        self.assertEqual(
            friendly_tool_progress(
                "desktop.inspect_region",
                params={"progress_tr": "Bearer sk-secret-token leak"},
            ),
            "Bu bilgi küçük görünüyor, ilgili ekran bölgesini daha ayrıntılı inceliyorum.",
        )

    def test_mcp_server_emits_live_status_progress_for_region_inspection(self):
        reg = CapabilityRegistry()
        adapter = DesktopBackendAdapter(enable_mcp=False)
        adapter.register_capabilities(reg)
        agent_stub = Mock(gate_calls=0)
        agent_stub.registry = reg
        agent_stub.workspace_root = "/tmp"
        gate_dec = Mock(allowed=True, requires_approval=False, reason_tr="", suggestion_preview_tr="")
        agent_stub.gate.evaluate.return_value = gate_dec
        agent_stub.verifier.verify_step.return_value = None

        statuses: list[str] = []
        mcp = YaverCoreMcpServer(agent_stub, on_status_changed=statuses.append)
        mcp.configure_turn(mode=Mode.ADVICE, conversation_id="c1", turn_id="t1", allow_screen_tools=True)
        res = mcp._handle_tool_call(
            "desktop_inspect_region",
            {"preset": "top_right", "progress_tr": "Beş sonuçtan üçünü doğruladım, kalanları araştırıyorum."},
        )
        # Fails cleanly because no portal session is active, yet progress was emitted on start
        self.assertTrue(res["isError"])
        self.assertIn("Beş sonuçtan üçünü doğruladım, kalanları araştırıyorum.", statuses)


if __name__ == "__main__":
    unittest.main()

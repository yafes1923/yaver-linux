"""Automated unit & integration tests for Adaptive Intelligence & Resource-Aware Desktop Execution."""
from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PIL import Image, ImageDraw

from yaver_linux.agent.codex_runtime import (
    CORE_TOP_LEVEL_CAPABILITIES,
    SCREEN_TOOL_CAPABILITIES,
    build_base_instructions,
    build_dynamic_tools,
)
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.strategy_monitor import TurnStrategyMonitor
from yaver_linux.agent.visual_perception import detect_changed_bbox
from yaver_linux.rich_content import friendly_tool_progress
from yaver_linux.security import Mode


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class AdaptiveIntelligenceTests(unittest.TestCase):
    def test_detect_changed_bbox_isolates_local_hover_tooltip_and_ignores_distant_noise(self):
        base = Image.new("RGB", (1920, 1080), (22, 28, 36))
        after = base.copy()
        draw = ImageDraw.Draw(after)
        # Simulated hover card near pointer (600, 420)
        draw.rectangle((620, 400, 880, 520), fill=(36, 52, 74), outline=(120, 200, 255), width=2)
        draw.text((640, 430), "Level 142", fill=(245, 248, 252))
        # Distant taskbar clock tick on far bottom-right (1860, 1055)
        draw.rectangle((1840, 1045, 1910, 1075), fill=(255, 255, 255))

        raw_a = _png_bytes(base)
        raw_b = _png_bytes(after)

        same = detect_changed_bbox(raw_a, raw_a, anchor_xy=(600, 420))
        self.assertFalse(same["changed"])

        box = detect_changed_bbox(raw_a, raw_b, anchor_xy=(600, 420))
        self.assertTrue(box["changed"])
        # Must cover the hover card and exclude the distant bottom-right clock
        self.assertLessEqual(box["x"], 625)
        self.assertGreaterEqual(box["x"] + box["width"], 875)
        self.assertLess(box["x"] + box["width"], 1500)
        self.assertLess(box["y"] + box["height"], 900)

    def test_desktop_hover_exposes_tooltip_without_clicking_and_defaults_to_no_ocr(self):
        base = Image.new("RGB", (1920, 1080), (20, 26, 34))
        after = base.copy()
        draw = ImageDraw.Draw(after)
        draw.rectangle((520, 360, 780, 460), fill=(40, 60, 90), outline=(140, 210, 255), width=2)
        raw_a = _png_bytes(base)
        raw_b = _png_bytes(after)

        portal_input = MagicMock()
        portal_input.active = True
        portal_input._stream_size = (1920, 1080)
        portal_input._stream_position = (0, 0)
        portal_input.move_pointer_absolute = MagicMock()

        screen_portal = MagicMock()
        screen_portal.active = True
        screen_portal.control_active = True
        screen_portal.generation = 1
        screen_portal.streams = [(1, {"logical_size": (1920, 1080), "position": (0, 0)})]
        screen_portal.latest_frame = MagicMock(return_value=(11, 100.0, raw_b))

        screen_portal.live_frame_seq = MagicMock(return_value=11)
        adapter = DesktopBackendAdapter(portal_session=screen_portal, portal_input=portal_input, enable_mcp=False)
        adapter._last_target_app = "demo-app"
        adapter.focused_window = MagicMock(return_value={
            "ok": True,
            "window": {"app_id": "demo-app", "title": "Demo", "bounds": {"x": 0, "y": 0, "width": 1920, "height": 1080}},
        })
        adapter._run_portal_input = lambda fn, **kw: fn(portal_input)
        adapter.cache_raw_frame(raw_a, seq=10, logical_size=(1920, 1080), monitor_pos=(0, 0))

        res = adapter.portal_hover(x=500, y=380, wait_ms=100, capture_change=True, run_ocr=False)
        self.assertTrue(res["ok"])
        self.assertTrue(res["hover_changed"])
        self.assertEqual(res["ocr_backend"], "none")
        self.assertEqual(res["ocr_duration_ms"], 0)
        self.assertTrue(str(res.get("image_data_url", "")).startswith("data:image/"))
        portal_input.move_pointer_absolute.assert_called_once_with(500, 380, target_app="demo-app")
        # Never clicked
        portal_input.click_pointer.assert_not_called()

    def test_desktop_hover_mode_gating_and_inspect_region_default_no_ocr(self):
        self.assertIn("desktop.hover", CORE_TOP_LEVEL_CAPABILITIES)
        self.assertIn("desktop.hover", SCREEN_TOOL_CAPABILITIES)
        self.assertTrue(friendly_tool_progress("desktop.hover"))

        adapter = DesktopBackendAdapter(enable_mcp=False)
        reg = CapabilityRegistry()
        adapter.register_capabilities(reg)

        # Advice mode MUST hide desktop.hover (physical pointer movement)
        _, lookup_advice = build_dynamic_tools(reg, mode=Mode.ADVICE, allow_screen_tools=True)
        self.assertNotIn("desktop_hover", lookup_advice)

        # Root mode with screen tools MUST expose desktop.hover
        _, lookup_root = build_dynamic_tools(reg, mode=Mode.ROOT, allow_screen_tools=True)
        self.assertIn("desktop_hover", lookup_root)

        # Root mode without screen tools MUST hide desktop.hover
        _, lookup_no_screen = build_dynamic_tools(reg, mode=Mode.ROOT, allow_screen_tools=False)
        self.assertNotIn("desktop_hover", lookup_no_screen)

        # inspect_region default run_ocr must be False (resource-aware)
        spec = reg.get("desktop.inspect_region")
        self.assertIsNotNone(spec)
        self.assertIn("run_ocr=false", spec.description_tr)

    def test_strategy_monitor_detects_repetitive_cycles_heavy_visual_and_stagnation_bounded(self):
        mon = TurnStrategyMonitor()
        # 2 cycles -> no nudge yet
        for _ in range(2):
            self.assertEqual(mon.observe("desktop.click", {}), "")
            self.assertEqual(mon.observe("desktop.inspect_region", {"ocr_backend": "none"}), "")
            self.assertEqual(mon.observe("desktop.press_key", {}), "")
        # 3rd cycle -> triggers bounded nav_cycle nudge ONCE
        self.assertEqual(mon.observe("desktop.click", {}), "")
        self.assertEqual(mon.observe("desktop.inspect_region", {"ocr_backend": "none"}), "")
        nudge = mon.observe("desktop.press_key", {})
        self.assertIn("Strateji yeniden değerlendirme", nudge)
        self.assertIn("desktop_hover", nudge)

        # 4th cycle -> must NOT spam again
        self.assertEqual(mon.observe("desktop.click", {}), "")
        self.assertEqual(mon.observe("desktop.inspect_region", {"ocr_backend": "none"}), "")
        self.assertEqual(mon.observe("desktop.press_key", {}), "")

        # Heavy OCR/capture nudge triggers once at 5
        mon2 = TurnStrategyMonitor()
        notes = [mon2.observe("desktop.capture_screen", {"ocr_backend": "rapidocr_isolated", "frame_changed_vs_previous": True}) for _ in range(6)]
        self.assertEqual(sum(1 for n in notes if "Kaynak verimliliği" in n), 1)

        # Stagnant frame nudge triggers once at 2 consecutive unchanged frames
        mon3 = TurnStrategyMonitor()
        self.assertEqual(mon3.observe("desktop.capture_screen", {"frame_changed_vs_previous": False}), "")
        stag = mon3.observe("desktop.capture_screen", {"frame_changed_vs_previous": False})
        self.assertIn("önceki kareyle aynı kaldı", stag)
        self.assertEqual(mon3.observe("desktop.capture_screen", {"frame_changed_vs_previous": False}), "")

        # If hover was already used successfully (hover_changed=True), nav_cycle does NOT nag
        mon4 = TurnStrategyMonitor()
        mon4.observe("desktop.hover", {"ok": True, "hover_changed": True})
        for _ in range(4):
            mon4.observe("desktop.click", {})
            mon4.observe("desktop.inspect_region", {})
            self.assertEqual(mon4.observe("desktop.press_key", {}), "")

        # If prior hover failed or produced no preview (hover_changed=False), nav_cycle MUST still fire once
        mon5 = TurnStrategyMonitor()
        mon5.observe("desktop.hover", {"ok": False})
        mon5.observe("desktop.hover", {"ok": True, "hover_changed": False})
        notes5 = []
        for _ in range(3):
            mon5.observe("desktop.click", {})
            mon5.observe("desktop.capture_screen", {})
            notes5.append(mon5.observe("desktop.press_key", {}))
        self.assertTrue(any("Strateji yeniden değerlendirme" in n for n in notes5))

    def test_base_instructions_are_general_and_never_hardcode_steam(self):
        txt = build_base_instructions()
        self.assertIn("desktop_hover", txt)
        self.assertIn("ORTAM KEŞFİ", txt)
        self.assertNotIn("steam", txt.casefold())

    def test_portal_input_resolves_focused_non_jarvis_target_app_when_app_id_omitted(self):
        adapter = DesktopBackendAdapter(enable_mcp=False)
        adapter.focused_window = MagicMock(return_value={
            "ok": True,
            "window": {"app_id": "brave-browser", "title": "Demo App - Brave"},
        })
        self.assertEqual(adapter._resolve_target_app(""), "brave-browser")
        self.assertEqual(adapter._last_target_app, "brave-browser")

        adapter2 = DesktopBackendAdapter(enable_mcp=False)
        adapter2.focused_window = MagicMock(return_value={
            "ok": True,
            "window": {"app_id": "yaver-linux", "title": "Yaver Linux"},
        })
        self.assertEqual(adapter2._resolve_target_app(""), "")


if __name__ == "__main__":
    unittest.main()

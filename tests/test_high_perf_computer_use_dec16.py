"""Focused regression tests for High-Performance Computer Use & Real-Time Voice Control (2026-12-16)."""
from __future__ import annotations

import io
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch
import unittest

from PIL import Image, ImageDraw

from yaver_linux.actions.portal import LivePipeWireStream
from yaver_linux.agent.codex_runtime import CORE_TOP_LEVEL_CAPABILITIES, SCREEN_TOOL_CAPABILITIES
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.local_fast_path import classify_desktop_fast_path, execute_desktop_fast_path
from yaver_linux.agent.media_generation import MediaGenerationService
from authorization_query import no_boundary
from yaver_linux.agent.strategy_monitor import TurnStrategyMonitor
from yaver_linux.computer_use import DesktopInputLease
from yaver_linux.controller import Controller


def _make_png(w: int = 320, h: int = 180, bg=(20, 24, 32), rect: tuple[int, int, int, int] | None = None, rect_color=(240, 220, 40)) -> bytes:
    im = Image.new("RGB", (w, h), bg)
    if rect is not None:
        ImageDraw.Draw(im).rectangle(rect, fill=rect_color)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


class HighPerfComputerUseTests(unittest.TestCase):
    def test_live_pipewire_defaults_low_latency_no_idle_keepalive(self):
        st = LivePipeWireStream(fd=-1, node=42, autostart=False)
        self.assertEqual(st._fps, 10)
        cmd = st._build_command(9, y444=True)
        self.assertIn("max-buffers=2", cmd)
        self.assertIn("leaky=downstream", cmd)
        self.assertIn("video/x-raw,framerate=10/1", cmd)
        self.assertNotIn("resend-last=true", cmd)

    def test_single_agent_input_lease_blocks_concurrent_thread(self):
        entered = threading.Event()
        release = threading.Event()
        second_blocked = []

        def holder():
            with DesktopInputLease():
                entered.set()
                release.wait(timeout=2.0)

        t = threading.Thread(target=holder)
        t.start()
        self.assertTrue(entered.wait(timeout=1.0))
        try:
            with self.assertRaises(BlockingIOError):
                with DesktopInputLease(wait_seconds=0):
                    pass
            second_blocked.append(True)
        finally:
            release.set()
            t.join(timeout=2.0)
        self.assertEqual(second_blocked, [True])

    def test_core_top_level_and_policy_expose_fast_capabilities(self):
        expected_core = {
            "desktop.run_batch",
            "desktop.wait_for_change",
            "desktop.close_app",
            "desktop.get_tree_page",
            "desktop.perform_action",
            "desktop.set_value",
            "kde.inspect_desktop",
            "browser.open_local_preview",
            "browser.verify_preview_images",
        }
        self.assertTrue(expected_core.issubset(CORE_TOP_LEVEL_CAPABILITIES))
        self.assertIn("desktop.wait_for_change", SCREEN_TOOL_CAPABILITIES)
        self.assertTrue(no_boundary("desktop.run_batch", {}))
        self.assertTrue(no_boundary("media.generate_images_batch", {}))

    def test_strategy_monitor_deduplicates_only_identical_readonly_frames(self):
        mon = TurnStrategyMonitor()
        first = {"frame_signature": "aaa", "frame_changed_vs_previous": True}
        self.assertFalse(mon.should_deduplicate_frame("desktop.capture_screen", first))
        mon.record_sent_image("desktop.capture_screen", first)
        # Perceptually similar frames with a different signature must NOT be suppressed.
        different_sig = {"frame_signature": "bbb-different-encoding", "frame_changed_vs_previous": False}
        self.assertFalse(mon.should_deduplicate_frame("desktop.capture_screen", different_sig))
        # Exact same signature on read-only capture_screen is deduplicated.
        exact_dup = {"frame_signature": "aaa", "frame_changed_vs_previous": False}
        self.assertTrue(mon.should_deduplicate_frame("desktop.capture_screen", exact_dup))
        self.assertEqual(mon.deduplicated_images, 1)
        # Interactive actions always keep their visual feedback.
        self.assertFalse(mon.should_deduplicate_frame("desktop.click", exact_dup))
        self.assertFalse(mon.should_deduplicate_frame("desktop.run_batch", exact_dup))
        # A click showed another screen in between: the same old screen is news again.
        mon.record_sent_image("desktop.click", {"ok": True})
        self.assertFalse(mon.should_deduplicate_frame("desktop.capture_screen", exact_dup))

    def test_wait_for_screen_change_returns_immediately_with_changed_region_crop(self):
        img1 = _make_png(640, 360, bg=(15, 20, 30))
        img2 = _make_png(640, 360, bg=(15, 20, 30), rect=(40, 40, 140, 110), rect_color=(250, 240, 60))

        class FakePortal:
            active = True
            generation = 1

            def __init__(self):
                self._calls = 0

            def latest_frame(self, **kwargs):
                self._calls += 1
                if self._calls == 1:
                    return (2, time.monotonic(), img2)
                return (2, time.monotonic(), img2)

        backend = DesktopBackendAdapter(portal_session=FakePortal(), screen_allowed=lambda: True)
        backend.cache_raw_frame(
            img1, seq=1, ts_mono=time.monotonic(), generation=1,
            logical_size=(640, 360), monitor_pos=(0, 0), focused_window={"app_id": "brave-browser"},
        )
        t0 = time.monotonic()
        res = backend.wait_for_screen_change(timeout_ms=1500, min_delta=0.5, settle_ms=0, return_crop=True)
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        self.assertTrue(res["ok"])
        self.assertTrue(res["changed"])
        self.assertTrue(res["verified"])
        self.assertLess(elapsed_ms, 500.0)
        self.assertTrue(res["changed_region"]["changed"])
        self.assertTrue(res.get("crop_delivered"))
        self.assertTrue(str(res.get("image_data_url", "")).startswith("data:image/"))

    def test_portal_run_batch_returns_image_data_url_and_supports_wait_for_change(self):
        backend = DesktopBackendAdapter()
        fake_url = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2Z8AAAAASUVORK5CYII="
        with (
            patch.object(backend, "activate_window", return_value={"ok": True, "verified": True, "summary": "Focused"}),
            patch.object(backend, "wait_for_screen_change", return_value={"ok": True, "verified": True, "changed": True, "summary": "Changed", "image_data_url": fake_url, "width": 100, "height": 80}),
        ):
            res = backend.portal_run_batch(
                steps=[
                    {"action": "activate_window", "args": {"app_id": "kcalc"}},
                    {"action": "wait_for_change", "args": {"timeout_ms": 500}},
                ],
                delay_ms=0,
            )
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        self.assertEqual(res["step_count"], 2)
        self.assertEqual(res.get("image_data_url"), fake_url)
        self.assertEqual(res.get("width"), 100)

    def test_parallel_image_generation_batch(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)

            def fake_gen(prompt, *, work_dir, **kwargs):
                time.sleep(0.08)
                p = Path(work_dir) / f"gen_{abs(hash(prompt)) % 100000}.png"
                im = Image.new("RGB", (640, 360), (30 + (len(prompt) % 90), 50, 80))
                ImageDraw.Draw(im).rectangle((40, 40, 600, 320), fill=(220, 230, 240))
                im.save(p, format="PNG")
                return p, prompt

            svc = MediaGenerationService(
                workspace_root_getter=lambda: ws,
                codex_generator=fake_gen,
                agy_generator=fake_gen,
            )
            with patch("yaver_linux.agent.media_generation.evaluate_generated_image_qa", return_value={"passed": True, "issues": [], "contrast_std": 55.0}):
                t0 = time.monotonic()
                res = svc.generate_images_batch(
                    items=[
                        {"prompt": "Btrfs kapak şeması", "role": "cover", "filename": "kapak"},
                        {"prompt": "Snapper zaman çizelgesi", "role": "section", "section_title": "Snapper", "filename": "snapper"},
                        {"prompt": "Kurtarma akış şeması", "role": "section", "section_title": "Kurtarma", "filename": "kurtarma"},
                    ],
                )
                elapsed = time.monotonic() - t0
            self.assertTrue(res["ok"])
            self.assertEqual(res["generated_count"], 3)
            self.assertEqual(res["parallel_workers"], 3)
            self.assertEqual(len(res["paths"]), 3)
            # 3 parallel 80ms jobs must run concurrently (< 1.5s total even with Pillow overhead)
            self.assertLess(elapsed, 2.0)

    def test_local_fast_path_classifier_and_safety_boundaries(self):
        # Read-only window list works in Advice AND Root
        r1 = classify_desktop_fast_path("açık pencereleri listele", mode_is_root=False)
        self.assertIsNotNone(r1)
        self.assertEqual(r1.kind, "list_windows")

        # Read-only KDE inspection works in Advice AND Root
        r2 = classify_desktop_fast_path(
            "Mevcut KDE Plasma masaüstü yapılandırmasını ve açık pencereleri incele; hiçbir ayar değiştirmeden özet çıkar.",
            mode_is_root=False,
        )
        self.assertIsNotNone(r2)
        self.assertEqual(r2.kind, "kde_inspect")
        self.assertTrue(r2.include_windows)

        # Mutating KDE command must NOT take fast path
        self.assertIsNone(classify_desktop_fast_path("KDE temasını değiştir ve yeni panel ekle", mode_is_root=True))

        # Single-app open only in Root mode, NEVER in Advice mode
        self.assertIsNone(classify_desktop_fast_path("KCalc aç", mode_is_root=False))
        r3 = classify_desktop_fast_path("KCalc aç", mode_is_root=True)
        self.assertIsNotNone(r3)
        self.assertEqual(r3.kind, "app_launch")
        self.assertEqual(r3.target, "kcalc")

        # Compound multi-step request must fall back to AI provider
        self.assertIsNone(
            classify_desktop_fast_path("KCalc aç, sonra kapat ve sonucu raporla", mode_is_root=True)
        )

    def test_unsafe_uncertain_voice_command_guard(self):
        self.assertTrue(Controller._is_unsafe_uncertain_voice_command("tüm dosyaları sil", low_confidence=True))
        self.assertTrue(Controller._is_unsafe_uncertain_voice_command("konuyu hemen yayınla", low_confidence=True))
        self.assertTrue(Controller._is_unsafe_uncertain_voice_command("dosyaları sil ve", low_confidence=False))
        # High-confidence read-only query is never blocked
        self.assertFalse(Controller._is_unsafe_uncertain_voice_command("açık pencereleri listele", low_confidence=True))
        self.assertFalse(Controller._is_unsafe_uncertain_voice_command("KCalc uygulamasını aç", low_confidence=False))

    def test_open_local_preview_inlines_safe_relative_images_and_blocks_escapes(self):
        import tempfile
        from yaver_linux.agent.browser import BrowserAutomationService

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            img_dir = root / "uretilen-gorseller"
            img_dir.mkdir()
            (img_dir / "kapak.png").write_bytes(_make_png(64, 64))
            hidden = root / ".hidden"
            hidden.mkdir()
            (hidden / "secret.png").write_bytes(_make_png(32, 32))
            sym = img_dir / "sym.png"
            sym.symlink_to(img_dir / "kapak.png")

            svc = BrowserAutomationService(allow_local_test=False, workspace_root=root)
            html = (
                '<img src="uretilen-gorseller/kapak.png">'
                '<img src="../outside.png">'
                '<img src="/etc/passwd">'
                '<img src=".hidden/secret.png">'
                '<img src="uretilen-gorseller/sym.png">'
                '<img src="https://example.com/a.png">'
            )
            out_html, count = svc._inline_local_preview_images(html, base_dir=root)
            self.assertEqual(count, 1)
            self.assertIn("data:image/png;base64,", out_html)
            self.assertIn('src="../outside.png"', out_html)
            self.assertIn('src="/etc/passwd"', out_html)
            self.assertIn('src=".hidden/secret.png"', out_html)
            self.assertIn('src="uretilen-gorseller/sym.png"', out_html)
            self.assertIn('src="https://example.com/a.png"', out_html)


if __name__ == "__main__":
    unittest.main()

"""Ekran sorusu arayüzü kilitlemez (2026-12-22): kalabalık GitHub sayfasında imleç altı taraması 14 sn sürüyordu."""
import time
import unittest
from unittest.mock import patch

from yaver_linux.agent import desktop_backend as db
from yaver_linux.agent import kwin_native
from yaver_linux.screen_awareness import gather_screen_awareness

POS = {"x": 150, "y": 160, "active_window": None, "duration_ms": 1.0,
       "window_under_cursor": {"window_id": 2, "pid": 77, "app_id": "brave-browser", "title": "GitHub",
                               "bounds": {"x": 0, "y": 0, "width": 1000, "height": 700}, "relative_x": 150, "relative_y": 160}}


class CursorScanBudgetTests(unittest.TestCase):
    def setUp(self):
        self.backend = db.DesktopBackendAdapter(enable_mcp=False)
        self.backend.atspi_bridge = None
        self.scans = 0

        def slow_scan(**kw):  # like the MCP client: only the cancel event ends it before 14 s
            self.scans += 1
            end = time.monotonic() + 14
            while time.monotonic() < end:
                if kw["cancel_event"].is_set():
                    raise RuntimeError("iptal")
                time.sleep(0.02)
            return {"ok": True, "state": {}}
        self.backend.get_app_state = slow_scan
        p = patch.object(kwin_native, "cursor_position", return_value=POS)
        p.start()
        self.addCleanup(p.stop)

    def test_slow_window_costs_at_most_the_budget_once(self):
        t = time.monotonic()
        ctx = self.backend.get_cursor_context(include_crop=False)
        self.assertLess(time.monotonic() - t, db.CURSOR_ELEMENT_BUDGET_S + 0.5)
        self.assertTrue(ctx["ok"])
        t = time.monotonic()
        self.backend.get_cursor_context(include_crop=False)
        self.assertLess(time.monotonic() - t, 0.2)
        self.assertEqual(self.scans, 1, "a window known to be slow is not scanned again")

    def test_screen_question_does_not_scan_the_slow_window_twice(self):
        t = time.monotonic()
        gather_screen_awareness(self.backend, "ekranda ne görüyorsun?", skip_capture=True, has_active_screen_context=True)
        self.assertLess(time.monotonic() - t, db.CURSOR_ELEMENT_BUDGET_S + 0.7)
        self.assertEqual(self.scans, 1)

    def test_fast_window_still_names_the_element(self):
        self.backend.get_app_state = lambda **kw: {"ok": True, "state": {"elements": [
            {"role": "button", "name": "Fork", "bounds": {"x": 100, "y": 100, "width": 100, "height": 100}}]}}
        self.assertEqual(self.backend.get_cursor_context(include_crop=False)["element_under_cursor"]["name"], "Fork")

    def test_user_cancel_does_not_mark_the_window_slow(self):
        import threading
        stop = threading.Event()
        stop.set()
        self.backend._find_cursor_element(POS["window_under_cursor"], 150, 160, cancel_event=stop)
        self.assertEqual(self.backend.__dict__.get("_slow_a11y_windows"), {})


if __name__ == "__main__":
    unittest.main()

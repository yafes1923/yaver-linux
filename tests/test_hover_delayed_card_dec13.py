"""A hover card that opens after the first look is still read (2026-12-13).

Real failure: the user taught "fareyle üzerine gelince seviye görünüyor"; hover waited 450 ms, saw no
change and reported nothing, though the profile card opens after ~1 s.
"""
import io
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw

from yaver_linux.agent.desktop_backend import DesktopBackendAdapter


def _png(img):
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class DelayedHoverCardTests(unittest.TestCase):
    def _adapter(self, frames):
        portal_input = MagicMock()
        portal_input.active = True
        portal_input._stream_size = (1920, 1080)
        portal_input._stream_position = (0, 0)
        screen_portal = MagicMock()
        screen_portal.active = True
        screen_portal.control_active = True
        screen_portal.generation = 1
        screen_portal.streams = [(1, {"logical_size": (1920, 1080), "position": (0, 0)})]
        seq = iter(frames)
        state = {"cur": None}

        def latest(*_a, **_k):
            try:
                state["cur"] = next(seq)
            except StopIteration:
                pass
            return state["cur"]
        screen_portal.latest_frame = MagicMock(side_effect=latest)
        screen_portal.live_frame_seq = MagicMock(side_effect=lambda: (state["cur"] or (0,))[0])
        adapter = DesktopBackendAdapter(portal_session=screen_portal, portal_input=portal_input, enable_mcp=False)
        adapter._last_target_app = "demo-app"
        adapter.focused_window = MagicMock(return_value={
            "ok": True,
            "window": {"app_id": "demo-app", "title": "Demo", "bounds": {"x": 0, "y": 0, "width": 1920, "height": 1080}},
        })
        adapter._run_portal_input = lambda fn, **kw: fn(portal_input)
        return adapter

    def test_card_appearing_after_the_first_look_is_captured(self):
        base = Image.new("RGB", (1920, 1080), (20, 26, 34))
        card = base.copy()
        ImageDraw.Draw(card).rectangle((520, 360, 820, 520), fill=(40, 60, 90), outline=(140, 210, 255), width=2)
        raw_a, raw_card = _png(base), _png(card)
        adapter = self._adapter([(11, 100.0, raw_a), (12, 101.0, raw_card), (13, 102.0, raw_card)])
        adapter.cache_raw_frame(raw_a, seq=10, logical_size=(1920, 1080), monitor_pos=(0, 0))
        with patch.object(adapter, "_sleep_cancelable", return_value=True):
            res = adapter.portal_hover(x=500, y=380, wait_ms=450, capture_change=True)
        self.assertTrue(res["ok"])
        self.assertTrue(res["hover_changed"], res.get("summary"))
        self.assertGreaterEqual(res["wait_ms"], 1500)

    def test_row_highlight_does_not_hide_late_card(self):
        base = Image.new("RGB", (1920, 1080))
        row = base.copy()
        ImageDraw.Draw(row).rectangle((440, 370, 650, 390), fill="gray")
        card = row.copy()
        ImageDraw.Draw(card).rectangle((500, 400, 820, 610), fill="white")
        adapter = self._adapter([(11, 100., _png(row)), (12, 101., _png(card))])
        adapter.cache_raw_frame(_png(base), seq=10, logical_size=(1920, 1080), monitor_pos=(0, 0))
        with patch.object(adapter, "_sleep_cancelable", return_value=True):
            res = adapter.portal_hover(x=500, y=380, wait_ms=450, capture_change=True)
        self.assertGreater(res["changed_bbox_px"][3], 200)

    def test_nothing_appearing_is_still_reported_honestly(self):
        base = Image.new("RGB", (1920, 1080), (20, 26, 34))
        raw_a = _png(base)
        adapter = self._adapter([(11, 100.0, raw_a), (12, 101.0, raw_a)])
        adapter.cache_raw_frame(raw_a, seq=10, logical_size=(1920, 1080), monitor_pos=(0, 0))
        with patch.object(adapter, "_sleep_cancelable", return_value=True):
            res = adapter.portal_hover(x=500, y=380, wait_ms=450, capture_change=True)
        self.assertFalse(res["hover_changed"])
        self.assertIn("algılanmadı", res["summary"])


if __name__ == "__main__":
    unittest.main()

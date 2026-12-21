"""Kareli bekleme: küçük yerel değişim algılanır, yazı imleci sayılmaz, değişim olmasa da güncel kare döner."""
import io
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from test_input_v3_native import _FakeChange, _adapter

W, H = 480, 270


def _frame(*rects):
    import numpy as np
    a = np.full((H, W), 40, dtype=np.uint8)
    for x0, y0, x1, y1 in rects:
        a[y0:y1, x0:x1] = 220
    return a.tobytes()


class ChangeWaitTests(unittest.TestCase):
    def _wait(self, *later):
        a = _adapter()
        a.portal_session = type("S", (), {"generation": 1})()
        base = (1, 0.0, _frame())
        a._pre_input_change = (time.monotonic(), 1, base)
        frames = [(1, base[2])] + [(i + 2, raw) for i, raw in enumerate(later)]
        return a._wait_change_fast(stream=_FakeChange(frames), region=None, logical_size=None, min_delta=1.6,
                                   settle_s=0.1, deadline=time.monotonic() + 0.2,
                                   still_authorized=lambda: True, cancel_event=None)

    def test_small_menu_counts_as_a_change_on_the_full_screen(self):
        self.assertTrue(self._wait(_frame((100, 100, 130, 130)))["changed"])

    def test_blinking_caret_does_not(self):
        self.assertFalse(self._wait(_frame((100, 100, 102, 112)))["changed"])

    def test_wait_without_change_still_returns_the_current_frame(self):
        for changed in (False, True):
            a = _adapter()
            a.portal_session = type("S", (), {"active": True, "generation": 1, "capture": lambda *_a, **_k: b"", "streams": [(1, {"size": (1920, 1080)})]})()
            a.portal_input = SimpleNamespace(_stream_size=(1920, 1080))
            shot = {"ok": True, "image_data_url": "data:image/png;base64,AA==", "fresh_image": True, "width": 1280, "height": 720}
            fast = {"changed": changed, "delta": 2.0 if changed else 0.0, "samples": 1, "seq": 2,
                    "detected_ms": 1.0, "settled_ms": 2.0}
            with mock.patch.object(type(a), "native_windows", True), \
                    mock.patch.object(type(a), "_change_stream", return_value=_FakeChange([])), \
                    mock.patch.object(type(a), "_wait_change_fast", return_value=fast), \
                    mock.patch.object(type(a), "capture_authorized_screen", return_value=shot) as cap:
                res = a.wait_for_screen_change(timeout_ms=300, return_crop=True)
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["verified"], changed)
            self.assertEqual(res["image_data_url"], shot["image_data_url"])
            self.assertTrue(cap.call_args.kwargs["screen_settled"])


def _jpeg(green):
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (1920, 1080), (40, green, 80)).save(out, "JPEG")
    return out.getvalue()


OLD, NEW = _jpeg(0), _jpeg(255)


class AfterImageTests(unittest.TestCase):
    """Real ScreenShareSession, LivePipeWireStream and capture path over a synthetic stream; nothing else is mocked,
    because a mocked capture hid that no frame at all came back (2026-12-22, live 0/30)."""

    def _adapter(self, change_at=None, moving_until=0.0):
        import numpy as np
        from yaver_linux.actions.portal import LivePipeWireStream
        from yaver_linux.actions.screen_share import ScreenShareSession
        s = LivePipeWireStream(-1, 1, autostart=False)
        s._running, s._idle_paused = True, False
        w, h = s.CHANGE_SIZE
        stop, t0 = threading.Event(), time.monotonic()

        def feed(level, frame):
            with s._lock:
                now = time.monotonic()
                s._change_gap, s._change_ts = now - s._change_ts, now
                s._change = np.full((h, w), level, np.uint8).tobytes()
                s._change_seq += 1
                s._frame, s._frame_ts = frame, time.monotonic()
                s._seq += 1
                s._cond.notify_all()

        def run():
            changed, due, step = False, time.monotonic() + 0.25, 0
            while not stop.wait(0.002):
                t = time.monotonic()
                if change_at is not None and not changed and t - t0 >= change_at:
                    changed, due = True, t
                if t >= due:
                    moving = changed and t - t0 < moving_until
                    step += 1
                    feed((120 + 60 * (step % 2)) if moving else 200 if changed else 40, NEW if changed and not moving else OLD)
                    due = t + (0.03 if moving else 0.25)
        s._change_ts = time.monotonic() - 0.25
        feed(40, OLD)
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(stop.set)
        portal_type = type("P", (ScreenShareSession,), {
            "active": True, "locked": False, "fd": 9, "generation": 1, "_live_stream": s, "__del__": lambda _s: None,
            "streams": [(1, {"size": (1920, 1080), "position": (0, 0)})]})
        a = _adapter()
        a.portal_session = portal_type.__new__(portal_type)
        a.portal_input = SimpleNamespace(_stream_size=(1920, 1080), presence_marker=None)
        a._screen_allowed = None
        for name, value in (("native_windows", True),):
            patcher = mock.patch.object(type(a), name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        window = {"ok": True, "window": {"title": "x", "app_id": "kate", "window_id": 1,
                                         "bounds": {"x": 0, "y": 0, "width": 100, "height": 100}}}
        patcher = mock.patch.object(type(a), "focused_window", return_value=window)
        patcher.start()
        self.addCleanup(patcher.stop)
        return a

    def _click(self, a):
        a._last_mutation_mono = time.monotonic()
        a._mark_pre_input_frame()
        started = time.monotonic()
        res = a._with_after_image({"ok": True, "summary": "Tıklandı."}, True, settle_s=0.25)
        return res, time.monotonic() - started, a._last_raw_frame["raw_bytes"] if a._last_raw_frame else None

    def test_still_screen_returns_the_current_frame_and_says_nothing_happened(self):
        for phase in (0.02, 0.14):
            a = self._adapter()
            time.sleep(phase)
            res, took, _raw = self._click(a)
            self.assertTrue(res.get("image_data_url"))
            self.assertIn("görünür tepki yok", res["summary"])
            self.assertLess(took, 1.2)

    def test_reaction_is_waited_for_and_shown(self):
        res, _took, raw = self._click(self._adapter(change_at=0.15))
        self.assertTrue(res.get("image_data_url"))
        self.assertEqual(raw, NEW)
        self.assertIn("Sonraki ekran bu yanıtta", res["summary"])

    def test_long_movement_is_not_called_settled(self):
        _res, _took, raw = self._click(self._adapter(change_at=0.1, moving_until=0.9))
        self.assertEqual(raw, NEW)

    def test_wait_for_change_returns_a_frame_through_the_real_session(self):
        for change_at in (None, 0.15):
            a = self._adapter(change_at=change_at)
            a._mark_pre_input_frame()
            res = a.wait_for_screen_change(timeout_ms=500, return_crop=True)
            self.assertEqual(res["verified"], change_at is not None)
            self.assertTrue(res.get("image_data_url"), res["summary"])


if __name__ == "__main__":
    unittest.main()

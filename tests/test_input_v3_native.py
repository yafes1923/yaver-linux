import os
import unittest
from unittest.mock import patch

from yaver_linux.agent import kwin_native
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter

UUID = "3f2504e0-4f89-11d3-9a0c-0305e82c3301"


def _row(uuid=UUID, pid=4242, cls="org.kde.kate", caption="notes.txt — Kate", active=True, minimized=False):
    return [uuid, pid, cls, "kate", cls, caption, 10.0, 20.5, 800, 600,
            active, minimized, False, True, False, False, False, False]


def _snap(*rows, locked=False):
    windows = [kwin_native._to_window(r) for r in rows]
    active = [w for w in windows if w["focused"]]
    return {"locked": locked, "windows": windows, "active": active[0] if len(active) == 1 else None,
            "duration_ms": 1.0}


def _adapter(native=True):
    with patch.dict(os.environ, {"YAVER_INPUT_ENGINE": "v3"}):
        a = DesktopBackendAdapter(enable_mcp=False, native_kwin=native, expected_sha256="0" * 64,
                                  binary_path=__file__)
    return a


class WindowIdTests(unittest.TestCase):
    def test_id_is_53_bit_fnv1a_of_normalized_uuid(self):
        h = 0xCBF29CE484222325
        for b in UUID.encode():
            h = ((h ^ b) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
        expected = h & ((1 << 53) - 1)
        self.assertEqual(kwin_native.window_id_from_uuid(UUID), expected)
        self.assertEqual(kwin_native.window_id_from_uuid("{" + UUID.upper() + "}"), expected)
        self.assertLess(expected, 1 << 53)

    def test_row_maps_to_mcp_compatible_window(self):
        w = kwin_native._to_window(_row())
        self.assertEqual(w["app_id"], "org.kde.kate")
        self.assertEqual(w["bounds"], {"x": 10, "y": 20, "width": 800, "height": 600})
        self.assertTrue(w["focused"])
        self.assertFalse(w["hidden"])
        self.assertEqual(w["uuid"], UUID)

    def test_malformed_rows_are_dropped(self):
        self.assertIsNone(kwin_native._to_window(["not-a-uuid"] + _row()[1:]))
        self.assertIsNone(kwin_native._to_window(_row()[:5]))
        bad = _row()
        bad[6] = "10"
        self.assertIsNone(kwin_native._to_window(bad))

    def test_script_bodies_never_interpolate_window_data(self):
        for body in (kwin_native._SNAPSHOT_BODY, kwin_native._ACTIVATE_BODY):
            self.assertNotIn("{caption}", body)
            self.assertIn("req.token", body)


class NativeFocusTests(unittest.TestCase):
    def test_v3_focus_read_uses_kwin_without_mcp(self):
        a = _adapter()
        with patch.object(kwin_native, "snapshot", return_value=_snap(_row())), \
                patch.object(a, "_call_mcp_json", side_effect=AssertionError("MCP used")):
            fw = a.focused_window(fresh=True)
        self.assertTrue(fw["ok"])
        self.assertEqual(fw["backend"], "kwin_native")
        self.assertEqual(fw["window"]["window_id"], kwin_native.window_id_from_uuid(UUID))

    def test_locked_session_or_no_active_window_fails_closed(self):
        a = _adapter()
        with patch.object(kwin_native, "snapshot", side_effect=kwin_native.LockedSession()), \
                patch.object(a, "_call_mcp_json", side_effect=AssertionError("MCP used")):
            self.assertFalse(a.focused_window(fresh=True)["ok"])
        with patch.object(kwin_native, "snapshot", return_value=_snap(_row(active=False))), \
                patch.object(a, "_call_mcp_json", side_effect=AssertionError("MCP used")):
            self.assertFalse(a.focused_window(fresh=True)["ok"])

    def test_unavailable_kwin_falls_back_to_mcp_and_latches_after_three(self):
        a = _adapter()
        mcp = {"focused_window": {"window_id": 7, "app_id": "x", "title": "t", "pid": 9}}
        with patch.object(kwin_native, "snapshot", side_effect=kwin_native.NativeUnavailable()) as snap, \
                patch.object(a, "_call_mcp_json", return_value=(True, mcp)):
            for _ in range(4):
                fw = a.focused_window(fresh=True)
                self.assertEqual(fw["backend"], "computer_use_linux_mcp")
        self.assertEqual(snap.call_count, 3)
        self.assertFalse(a.native_windows)

    def test_native_requires_production_opt_in(self):
        a = _adapter(native=False)
        self.assertFalse(a.native_windows)
        with patch.object(kwin_native, "snapshot", side_effect=AssertionError("native used")), \
                patch.object(a, "_call_mcp_json", return_value=(False, {})):
            self.assertFalse(a.focused_window(fresh=True)["ok"])


class NativeActivationTests(unittest.TestCase):
    def test_single_match_is_activated_and_verified_natively(self):
        a = _adapter()
        other = "6fa459ea-ee8a-3ca4-894e-db77e160355e"
        before = _snap(_row(active=False), _row(uuid=other, cls="org.kde.dolphin", caption="Home", active=True))
        after = _snap(_row(active=True), _row(uuid=other, cls="org.kde.dolphin", caption="Home", active=False))
        wid = kwin_native.window_id_from_uuid(UUID)
        with patch.object(kwin_native, "snapshot", side_effect=[before, after, after]), \
                patch.object(kwin_native, "activate", return_value=True) as act, \
                patch.object(a, "_call_mcp_json", side_effect=AssertionError("MCP used")):
            res = a.activate_window(window_id=wid, app_id="org.kde.kate")
        act.assert_called_once_with(UUID)
        self.assertTrue(res["ok"] and res["focus_verified"])
        self.assertEqual(res["backend"], "kwin_native")
        self.assertEqual(a._last_target_window_id, wid)

    def test_ambiguous_target_is_not_activated_natively(self):
        a = _adapter()
        other = "6fa459ea-ee8a-3ca4-894e-db77e160355e"
        snap = _snap(_row(active=False), _row(uuid=other, caption="other — Kate", active=False))
        with patch.object(kwin_native, "snapshot", return_value=snap), \
                patch.object(kwin_native, "activate") as act, \
                patch.object(a, "_call_mcp_json", return_value=(False, {"error": "x"})):
            res = a.activate_window(app_id="org.kde.kate")
        act.assert_not_called()
        self.assertFalse(res["ok"])


if __name__ == "__main__":
    unittest.main()


class ChangeChannelTests(unittest.TestCase):
    def _stream(self):
        from yaver_linux.actions.portal import LivePipeWireStream
        return LivePipeWireStream(5, 77, serial=123, fps=4, autostart=False)

    def test_tee_pipeline_adds_downscaled_gray_branch_only_with_fd(self):
        st = self._stream()
        plain = st._build_command(9)
        self.assertNotIn("tee", plain)
        cmd = st._build_command(9, change_fd=11)
        self.assertIn("tee", cmd)
        self.assertIn("video/x-raw,format=GRAY8,width=480,height=270", cmd)
        self.assertIn("fd=11", cmd)
        self.assertIn("fd=1", cmd)
        self.assertEqual(cmd.count("pipewiresrc"), 1)
        branch = cmd[len(cmd) - 1 - cmd[::-1].index("t."):]
        # videorate holds the newest buffer of a damage-driven stream; the change branch must not use it.
        self.assertNotIn("videorate", branch)
        self.assertIn("keepalive-time=250", cmd)

    def test_reader_keeps_only_newest_whole_frame(self):
        st = self._stream()
        size = 480 * 270
        r, w = os.pipe()
        import threading
        th = threading.Thread(target=st._read_change, args=(r,))
        th.start()
        os.write(w, bytes([1]) * size + bytes([2]) * (size // 2))
        os.write(w, bytes([2]) * (size - size // 2))
        os.close(w)
        th.join(2)
        self.assertEqual(st._change, bytes([2]) * size)
        self.assertGreaterEqual(st._change_seq, 1)

    def test_mock_process_factory_disables_channel(self):
        from yaver_linux.actions.portal import LivePipeWireStream
        st = LivePipeWireStream(5, 77, process_factory=lambda *a: None, autostart=False)
        self.assertIsNone(st.change_size)
        self.assertIsNone(st.latest_change())


class _FakeChange:
    change_size = (480, 270)

    def __init__(self, frames):
        self.frames = frames  # list of (seq, raw)
        self.calls = 0

    def latest_change(self, *, wait_after_seq=None, wait_timeout_s=0.0, cancel=None):
        newer = [f for f in self.frames if wait_after_seq is None or f[0] > wait_after_seq]
        if not newer:
            return None
        f = newer[0] if wait_after_seq is not None else self.frames[-1]
        return (f[0], 0.0, f[1])


class FastWaitTests(unittest.TestCase):
    def _frame(self, val=0, box=None):
        import numpy as np
        a = np.zeros((270, 480), dtype=np.uint8)
        if box:
            x0, y0, x1, y1 = box
            a[y0:y1, x0:x1] = val
        return a.tobytes()

    def _run(self, frames, region, pre=None):
        import time
        a = _adapter()
        a.portal_session = type("S", (), {"generation": 1})()
        a._pre_input_change = pre
        return a._wait_change_fast(stream=_FakeChange(frames), region=region, logical_size=(1920, 1080),
                                   min_delta=0.4, settle_s=0.1, deadline=time.monotonic() + 0.3,
                                   still_authorized=lambda: True, cancel_event=None)

    def test_change_inside_region_is_detected_after_pre_input_baseline(self):
        import time
        base = (1, 0.0, self._frame())
        menu = self._frame(200, (100, 100, 150, 160))
        res = self._run([(1, base[2]), (2, menu)], [400, 400, 200, 240], pre=(time.monotonic(), 1, base))
        self.assertTrue(res["changed"])
        self.assertGreater(res["delta"], 0.4)

    def test_change_outside_region_is_ignored(self):
        import time
        base = (1, 0.0, self._frame())
        elsewhere = self._frame(200, (0, 0, 40, 40))
        res = self._run([(1, base[2]), (2, elsewhere)], [1200, 600, 200, 200], pre=(time.monotonic(), 1, base))
        self.assertFalse(res["changed"])

    def test_stale_or_foreign_generation_baseline_is_not_used(self):
        import time
        old = (1, 0.0, self._frame(200, (100, 100, 150, 160)))
        now = self._frame(200, (100, 100, 150, 160))
        res = self._run([(5, now)], [400, 400, 200, 240], pre=(time.monotonic() - 5, 1, old))
        self.assertFalse(res["changed"])

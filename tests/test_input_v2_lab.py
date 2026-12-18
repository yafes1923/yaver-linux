"""The lab is not a selectable desktop backend."""
import io
import os
import threading
import unittest
import uuid
from unittest.mock import Mock, patch

from PIL import Image

from experiments.input_v2.engine import APP, TITLE, LabEngine, panel_color, valid
from experiments.input_v2.probe import Probe
from experiments.input_v2.report import pair
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter


class LabTests(unittest.TestCase):
    def setUp(self):
        self.pid = os.getpid() + 12345
        self.window = dict(pid=self.pid, app_id=APP, wm_class=APP, focused=True, hidden=False,
                           title=TITLE, client_type="wayland", window_id=77,
                           bounds=dict(x=10, y=13, width=480, height=248))
        self.host = DesktopBackendAdapter(input_allowed=lambda: True, screen_allowed=lambda: True)
        self.host.focused_window = Mock(return_value={"ok": True, "window": self.window})
        self.probe = self.enterContext(patch("experiments.input_v2.engine.Probe")).return_value
        self.probe.pid = self.pid
        self.receipt = [str(uuid.uuid4()), 10, 12.875, 480, 248]
        self.probe.read.return_value = self.receipt

    def bind(self):
        engine = LabEngine(self.host, self.pid, 77)
        self.addCleanup(engine.close)
        return engine

    def test_never_self(self):
        with self.assertRaises(ValueError):
            Probe(os.getpid())
        self.assertFalse(valid(dict(self.window, pid=os.getpid()), os.getpid(), 77))

    def test_wrong_binding_fails_and_disconnects(self):
        self.window["window_id"] = 71
        with self.assertRaises(PermissionError):
            self.bind()
        self.probe.close.assert_called_once()

    def test_no_cached_fallback_or_geometry_rounding_after_bind(self):
        engine = self.bind()
        self.assertTrue(engine.focused_window()["verified"])
        for bad in (None, [str(uuid.uuid4()), *self.receipt[1:]], [self.receipt[0], 10, 13, 480, 248]):
            self.probe.read.return_value = bad
            with self.assertRaises(PermissionError):
                engine.focused_window(fresh=False)

    def test_permission_revocation_and_tool_denial(self):
        host = DesktopBackendAdapter(input_allowed=lambda: False)
        with self.assertRaises(PermissionError):
            LabEngine(host, self.pid, 77)
        self.probe.read.assert_not_called()
        engine = self.bind()
        self.host.enable_mcp = False
        with self.assertRaises(PermissionError):
            engine.focused_window()

    def test_cancellation_and_constitution_deny(self):
        engine = self.bind()
        self.probe.read.reset_mock()
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(InterruptedError):
            engine.focused_window(cancel_event=cancel)
        with patch("experiments.input_v2.engine.assess_step_constitution", return_value=Mock(decision="deny")):
            with self.assertRaises(PermissionError):
                engine.focused_window()
        self.probe.read.assert_not_called()

    def test_unrelated_pixels_do_not_count(self):
        buf = io.BytesIO()
        im = Image.new("RGB", (64, 64), "white")
        im.paste("black", (24, 24, 40, 40))
        im.save(buf, format="PNG")
        self.assertIs(panel_color(buf.getvalue(), (32, 32), (16, 16)), False)
        with self.assertRaises(ValueError):
            panel_color(buf.getvalue(), (32, 32), (32, 32))

    def test_stale_generation_is_not_visual_success(self):
        engine = self.bind()
        base = dict(frame_seq=99, generation=1, logical_size=(64, 64), monitor_pos=(0, 0))
        engine._acquire_authorized_raw_frame = Mock(return_value=dict(base, ok=True, frame_seq=100, generation=2))
        self.assertFalse(engine.wait_panel(base, (20, 20), True, threading.Event())["ok"])

    def test_game_blocks_motion_before_dispatch(self):
        engine = self.bind()
        engine.portal_input = Mock(active=True)
        with patch("yaver_linux.agent.portal_input.detect_active_fullscreen_game", return_value="game"):
            self.assertFalse(engine.move(50, 55, threading.Event())["ok"])
        engine.portal_input.move_pointer_absolute.assert_not_called()

    def test_lease_refusal_does_not_dispatch(self):
        engine = self.bind()
        engine.portal_input = Mock(active=True)
        with patch("yaver_linux.agent.desktop_backend.DesktopInputLease") as lease:
            lease.return_value.__enter__.side_effect = BlockingIOError()
            self.assertFalse(engine.move(50, 55, threading.Event())["ok"])
        engine.portal_input.move_pointer_absolute.assert_not_called()

    def test_nearest_rank(self):
        self.assertEqual(pair(range(1, 21)), [10.5, 19])

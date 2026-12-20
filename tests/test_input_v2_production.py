"""Production KWin revalidation, explicit targeting and scoped PipeWire feedback."""
import io
import os
import threading
import time
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.input_v2 import LockedSession, matches
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.visual_perception import frames_visual_diff, visual_comparator


class FocusTests(unittest.TestCase):
    def setUp(self):
        self.app = 'org.example.editor'
        self.window = dict(pid=os.getpid()+1, window_id=912, app_id=self.app, wm_class=self.app,
                           title='Editor', focused=True, hidden=False,
                           bounds=dict(x=23, y=56, width=450, height=620))
        self.receipt = (':1.99', [str(uuid.uuid4()), self.window['pid'], self.app,
                                  'Editor', 23.25, 56, 450, 620])
        self.host = DesktopBackendAdapter(input_allowed=lambda: True)
        self.host.input_engine = 'v2'
        self.host._read_focus = Mock(return_value=dict(ok=True, verified=True, window=self.window))
        self.cancel = threading.Event()
        factory = patch('yaver_linux.agent.input_v2.Probe')
        self.probe = factory.start().return_value
        self.addCleanup(factory.stop)
        self.probe.read.return_value = self.receipt

    def scope(self):
        return self.host._input_focus_scope(self.app, 912, self.cancel)

    def test_one_binding_per_input_live_reads_and_cleanup(self):
        for _ in range(2):
            with self.scope():
                self.assertTrue(self.host.focused_target(self.app))
                self.assertEqual(self.host.focused_window(fresh=True)['backend'], 'kwin_v2')
                self.assertFalse(self.host.focused_target(self.app, window_id=913))
        self.assertEqual(self.host._read_focus.call_count, 2)
        self.assertEqual(self.probe.read.call_count, 4)
        self.assertEqual(self.probe.close.call_count, 2)
        self.assertIsNone(self.host._focus_scope.current)

    def test_identity_geometry_title_owner_and_interruption_fail_closed(self):
        owner, data = self.receipt
        for changed in [None, (':1.100', data), (owner, [str(uuid.uuid4()), *data[1:]]),
                        (owner, [*data[:3], 'Other', *data[4:]]),
                        (owner, [*data[:4], 23.35, *data[5:]]), TimeoutError()]:
            with self.subTest(changed=changed), self.scope():
                self.probe.read.side_effect = [self.receipt, changed, self.receipt]
                self.assertTrue(self.host.focused_target(self.app))
                self.assertFalse(self.host.focused_target(self.app))
                self.assertFalse(self.host.focused_target(self.app))

    def test_missing_scripting_uses_fresh_v1_only_before_binding(self):
        self.probe.read.side_effect = RuntimeError()
        with self.scope():
            self.assertTrue(self.host.focused_target(self.app))
            self.assertTrue(self.host.focused_target(self.app))
        self.assertEqual(self.host._read_focus.call_count, 2)
        self.probe.read.assert_called_once()

    def test_post_input_requires_new_receipt_and_reads_mcp_on_focus_drift(self):
        other = dict(self.window, title='Another window', window_id=913)
        with self.scope():
            self.assertTrue(self.host.focused_target(self.app))
            self.assertEqual(self.host._focus_after_input(self.cancel), self.window)
            self.host._read_focus.assert_called_once()
            owner, payload = self.receipt
            self.probe.read.return_value = owner, [*payload[:3], 'Another window', *payload[4:]]
            self.host._read_focus.return_value = dict(ok=True, window=other)
            self.assertEqual(self.host._focus_after_input(self.cancel), other)
            self.assertFalse(self.host.focused_target(self.app))
            self.assertEqual(self.host._read_focus.call_count, 2)
            self.cancel.set()
            self.assertEqual(self.host._focus_after_input(self.cancel), {})
            self.assertEqual(self.host._read_focus.call_count, 2)

    def test_lock_and_revocation_do_not_fall_back(self):
        self.probe.read.side_effect = LockedSession()
        with self.scope():
            self.assertFalse(self.host.focused_target(self.app))
        with self.scope():
            self.host._input_allowed = lambda: False
            self.assertFalse(self.host.focused_target(self.app))
        self.host._read_focus.assert_not_called()

    def test_cancel_before_read(self):
        self.cancel.set()
        with self.scope():
            self.assertFalse(self.host.focused_target(self.app))
        self.probe.read.assert_not_called()
        self.host._read_focus.assert_not_called()

    def test_invalid_witness_or_window_not_bound(self):
        for window in [dict(self.window, pid=os.getpid()), dict(self.window, hidden=True),
                       dict(self.window, minimized=True), dict(self.window, focused=False),
                       dict(self.window, window_id=None)]:
            self.assertFalse(matches(self.receipt, window))
        self.assertFalse(matches((':1.99', ['invalid']), self.window))

    def test_window_id_passes_through_registry(self):
        registry = CapabilityRegistry()
        self.host.register_capabilities(registry)
        for name, args in [('hover', dict(x=45, y=65)), ('press_key', dict(key='Escape'))]:
            params = registry.validate_params('desktop.'+name, dict(args, app_id=self.app, window_id=912))
            with patch.object(self.host, '_run_portal_input', return_value={'ok': False}) as dispatch:
                registry.get('desktop.'+name).handler(params, {}, SimpleNamespace(cancel_event=self.cancel))
                self.assertEqual(dispatch.call_args.kwargs['window_id'], 912)

    def test_default_requires_native_kde_wayland_gui(self):
        from yaver_linux.agent.desktop_backend import _select_input_engine
        class Gui:
            @staticmethod
            def instance():
                return Gui()

            def platformName(self):
                return "wayland"

        with patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "KDE", "XDG_SESSION_TYPE": "wayland"}, clear=True):
            with patch("PySide6.QtGui.QGuiApplication", Gui):
                self.assertEqual(_select_input_engine(), "v3")
                os.environ["XDG_SESSION_TYPE"] = "x11"
                self.assertEqual(_select_input_engine(), "v1")
                os.environ.update(XDG_SESSION_TYPE="wayland", XDG_CURRENT_DESKTOP="GNOME")
                self.assertEqual(_select_input_engine(), "v1")

    def test_engine_selection(self):
        for setting, expected in [('v1', 'v1'), ('v2', 'v2'), ('v3', 'v3'), ('invalid', 'v1')]:
            with patch.dict(os.environ, YAVER_INPUT_ENGINE=setting):
                self.assertEqual(DesktopBackendAdapter().input_engine, expected)


def frame(mark=False):
    im = Image.new("RGB", (200, 100))
    if mark:
        im.paste('white', (100, 0, 200, 100))
    buf = io.BytesIO()
    im.save(buf, 'PNG')
    return buf.getvalue()


class RegionTests(unittest.TestCase):
    def setUp(self):
        self.portal = SimpleNamespace(active=True, generation=4, locked=False)
        self.host = DesktopBackendAdapter(portal_session=self.portal, screen_allowed=lambda: True)
        self.host.input_engine = 'v2'
        self.base, self.new = frame(), frame(True)
        self.host.cache_raw_frame(self.base, logical_size=(100, 50), seq=8, generation=4)
        self.portal.latest_frame = Mock(return_value=(9, time.monotonic(), self.new))

    def test_region_scaled_and_no_outside_image(self):
        result = self.host.wait_for_screen_change(region=[50, 0, 50, 50], settle_ms=0)
        self.assertTrue(result['verified'])
        self.assertNotIn('image_data_url', result)
        self.assertEqual(result['mean_pixel_delta'], 255)

    def test_ignore_outside_and_reject_bad_bounds(self):
        compare = visual_comparator(self.base, region=[0, 0, 50, 50], logical_size=(100, 50))
        self.assertEqual(compare(self.new), 0)
        self.assertEqual(visual_comparator(self.base)(self.new), frames_visual_diff(self.base, self.new))
        self.assertFalse(self.host.wait_for_screen_change(region=[90, 0, 50, 50])['ok'])
        self.portal.latest_frame.assert_not_called()

    def test_no_release_after_generation_change(self):
        def rotate(**kwargs):
            self.portal.generation += 1
            return 9, time.monotonic(), self.new
        self.portal.latest_frame.side_effect = rotate
        result = self.host.wait_for_screen_change(settle_ms=0)
        self.assertFalse(result['ok'])
        self.assertNotIn('image_data_url', result)


class PortalPacingTests(unittest.TestCase):
    def test_fast_click_preserves_button_order_and_hold(self):
        from yaver_linux.agent.portal_input import WaylandPortalInputController
        portal = WaylandPortalInputController()
        events = Mock()
        with patch.object(portal, 'set_pointer_button', events.button), \
                patch('yaver_linux.agent.portal_input.time.sleep', events.sleep):
            portal.click_pointer('left', settle=False)
        self.assertEqual([entry[0] for entry in events.mock_calls], ['button', 'sleep', 'button'])
        self.assertEqual(events.mock_calls[0].args, ('left', True))
        self.assertEqual(events.mock_calls[1].args, (0.016,))
        self.assertEqual(events.mock_calls[2].args, ('left', False))

    def test_fast_single_key_still_releases_and_modifiers_remain_paced(self):
        from PySide6.QtDBus import QDBusMessage
        from yaver_linux.agent.portal_input import WaylandPortalInputController
        portal = WaylandPortalInputController()
        portal._guard_target = Mock()
        portal._session_handle = '/org/freedesktop/portal/desktop/session/test'
        portal._bus = Mock()
        portal._bus.call.return_value.type.return_value = QDBusMessage.MessageType.ReplyMessage
        with patch('yaver_linux.agent.portal_input.time.sleep') as sleep, \
                patch("yaver_linux.agent.portal_input._dbus_uint32", side_effect=int):
            portal.send_shortcut('Escape', target_app='fixture', pace_single_key=False)
            sleep.assert_not_called()
            msgs = [entry.args[0] for entry in portal._bus.call.call_args_list]
            self.assertEqual(len(msgs), 2)
            self.assertEqual(msgs[0].arguments()[2], msgs[1].arguments()[2])
            self.assertEqual([msg.arguments()[3] for msg in msgs], [1, 0])
            portal.send_shortcut('Ctrl+F', target_app='fixture', pace_single_key=False)
            self.assertEqual(sleep.call_count, 2)

class GameProtectionTests(unittest.TestCase):
    def test_game_scan_checks_uid_of_matching_processes_on_each_call(self):
        from yaver_linux.agent.portal_input import detect_active_fullscreen_game
        ordinary = Mock()
        ordinary.name.return_value = 'editor'
        foreign = Mock()
        foreign.name.return_value = 'fixture-game'
        foreign.uids.return_value.real = os.getuid() + 1
        owner = Mock()
        owner.name.return_value = 'FIXTURE-GAME'
        owner.uids.return_value.real = os.getuid()
        with patch('yaver_linux.agent.portal_input.ACTIVE_GAME_BINARIES', {'fixture-game'}), \
                patch('yaver_linux.agent.portal_input.psutil.process_iter',
                      side_effect=[[ordinary, foreign, owner], [ordinary, foreign]]):
            self.assertEqual(detect_active_fullscreen_game(), 'fixture-game')
            self.assertEqual(detect_active_fullscreen_game(), '')
        ordinary.uids.assert_not_called()
        self.assertEqual(foreign.uids.call_count, 2)
        owner.uids.assert_called_once()

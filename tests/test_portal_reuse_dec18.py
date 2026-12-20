"""Reuse a live KDE grant without authorizing a fresh grant."""
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication

from yaver_linux.actions.portal import Response
from yaver_linux.actions.screen_share import ScreenCastTransport, ScreenShareSession
from yaver_linux.agent.contracts import ActionPlanStep, ExecutionPlan, RiskLevel
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.policy import PermissionGate
from yaver_linux.agent.portal_input import WaylandPortalInputController
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.security import Mode, PolicyError


class PortalReuseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.transport = Mock()
        self.share = ScreenShareSession(transport=self.transport, presence=lambda: True, frames=Mock())
        self.addCleanup(self.share.stop)

    def test_pending_active_and_scope_changes(self):
        p = self.share
        with tempfile.TemporaryFile() as stream:
            p.request(Mode.ROOT, True, monitor_name='A')
            generation = p.generation
            p.request(Mode.ROOT, True)
            self.transport.begin.assert_called_once()
            self.transport.begin.call_args.args[0](dict(
                session='/org/freedesktop/portal/desktop/session/fixture', streams=[(42, {})], devices=3, unified_control=True,
                locked=False, fd=stream.fileno()))
            self.assertTrue(p.control_active, p.status)
            for _ in range(10):
                p.request(Mode.ROOT, True, monitor_name='A')
            self.assertEqual(p.generation, generation)
            self.transport.begin.assert_called_once()
            with self.assertRaises(PolicyError):
                p.request(Mode.ROOT)
            p.request(Mode.ROOT, True, monitor_name='B')
            self.assertEqual(self.transport.begin.call_count, 2)
            self.assertFalse(p.control_active)
            p.request(Mode.ADVICE, True)
            self.assertEqual(self.transport.begin.call_count, 3)
            self.assertFalse(self.transport.begin.call_args.kwargs['request_control'])

    def test_active_input_and_pending_input_are_preserved(self):
        pi = WaylandPortalInputController()
        for active in (True, False):
            pi._active, pi._pending = active, not active
            pi.request_session(Mode.ROOT, explicit_gesture=True)
            self.assertEqual((pi.active, pi.pending), (active, not active))
            with self.assertRaises(PolicyError):
                pi.request_session(Mode.ADVICE, explicit_gesture=True)

    @patch('PySide6.QtDBus.QDBusPendingCallWatcher')
    def test_cancelled_request_never_opens_fallback(self, watcher):
        watcher.return_value.reply.return_value.arguments.return_value = [False]
        transport = Mock(epoch=1)
        received = []
        ScreenCastTransport._begin_unified(transport, received.append, Mock())
        watcher.return_value.finished.connect.call_args.args[0]()
        created = transport.request.call_args.args[-1]
        self.share.disconnect_request = Mock()
        response = Response(self.share, '/fixture', created)
        response.response(1, {})
        self.assertEqual(received, [{'error': True, 'cancelled': True}])
        transport._begin_screencast_only.assert_not_called()

    def test_persist_only_the_requested_monitor_and_device_scope(self):
        store = Mock()
        for types, devices in [([1, 1], 3), ([2], 3), ([1], 7), ([1], 1)]:
            data = dict(streams=[(i + 1, {'source_type': t}) for i, t in enumerate(types)], devices=devices)
            self.assertFalse(ScreenCastTransport._save_restore(Mock(), store, data, combined=True))
        store.remote_desktop.return_value.save.assert_not_called()

    def backend(self):
        b = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
        b.portal_session = self.share
        b.portal_input = SimpleNamespace(active=True, pending=False, _shared_session=True,
                                         _session_handle='/fixture', request_session=Mock())
        b._input_allowed = b._screen_allowed = lambda: True
        b._screen_start = Mock()
        b._screen_stop = Mock()
        b._on_gui = lambda fn: fn()
        b._portal_consent_wait_s = 0
        return b

    def test_denied_unified_does_not_prompt_again(self):
        b = self.backend()
        b.portal_input.active = b.portal_input._shared_session = False
        self.share.active = True
        self.assertTrue(b.screen_share('start')['ok'])
        b._screen_start.assert_not_called()
        result = b.request_control_permission()
        self.assertFalse(result['ok'])
        self.assertTrue(result['do_not_retry'])
        b._screen_start.assert_called_once_with(False, upgrade_to_control=True)
        b.portal_input.request_session.assert_not_called()

    def test_gate_leaves_consent_to_kde_but_respects_a_stopped_share(self):
        b = self.backend()
        registry = CapabilityRegistry()
        b.register_capabilities(registry)
        gate = PermissionGate(registry, desktop_control_authorized_fn=lambda: True,
                              desktop_service=SimpleNamespace(desktop_backend=b))
        step = ActionPlanStep('s', 'desktop.screen_share_start', 'Paylaşım')
        plan = ExecutionPlan('p', 'Paylaşım', 'Paylaşım', Mode.ROOT.value, (step,),
                             RiskLevel.MEDIUM, time.monotonic())
        p = self.share
        self.assertFalse(gate.evaluate(plan, Mode.ROOT).requires_approval)  # KDE shows its own window
        p.active = p.control_active = True
        p.locked = False
        p.handle = '/other'
        self.assertFalse(gate.evaluate(plan, Mode.ROOT).requires_approval)
        p.handle = '/fixture'
        self.assertFalse(gate.evaluate(plan, Mode.ROOT).requires_approval)
        p.disable_control()
        self.assertTrue(gate.evaluate(plan, Mode.ROOT).requires_approval)
        with self.assertRaises(PolicyError):
            b._start_share_step({'reuse_share_only': True}, None)
        b._screen_start.assert_not_called()

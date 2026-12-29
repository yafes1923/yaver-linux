"""TDD regression tests for TasksPage 'Plan oluştur' (Controller.prepareTask) flow."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from PySide6.QtCore import QCoreApplication

from yaver_linux.actions.controller import ActionService
from yaver_linux.actions.native_alpm import digest
from yaver_linux.actions.package_policy import make_review
from yaver_linux.controller import Controller
from yaver_linux.security import Mode


class _FakeJob:
    def __init__(self):
        self.requests = []
        self._result_cb = []
        self._failed_cb = []
        self.result = Mock(connect=lambda cb: self._result_cb.append(cb))
        self.failed = Mock(connect=lambda cb: self._failed_cb.append(cb))

    def submit(self, data, timeout=12000):
        self.requests.append(data)
        return True

    def emit_result(self, payload):
        for cb in list(self._result_cb):
            cb(payload)

    def cancel(self):
        pass


class PlanActionFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _make_controller(self, td):
        with patch('yaver_linux.audio.conversation.discover_models', return_value={}):
            c = Controller(Path(td), auto_connect=False)
        c.preferences.values['spokenReplies'] = False
        c.actions.close()
        job = _FakeJob()
        registry = Mock()
        registry.resolve.return_value = json.dumps({'id': 'steam.desktop', 'name': 'Steam', 'program': '/usr/bin/steam', 'fingerprint': 'fp1'})
        launcher = Mock(return_value='Simüle başlatma gönderildi')
        c._actions = ActionService(Path(td) / 'actions', c, worker=job, registry=registry, launcher=launcher, presence=lambda: True)
        c._actions.changed.connect(c.stateChanged)
        return c, job, launcher

    def test_empty_and_unrecognized_requests_are_blocked_with_clear_turkish_error(self):
        with tempfile.TemporaryDirectory() as td:
            c, job, _ = self._make_controller(td)
            try:
                self.assertFalse(c.prepareTask(''))
                self.assertFalse(c.prepareTask('   \t\n '))
                self.assertEqual(c.actions.history, [])

                # Unrecognized request returns False AND sets a clear Turkish error message!
                self.assertFalse(c.prepareTask('kahve yap ve getir'))
                self.assertIn('desteklenen', c.actions.status.lower())
                self.assertEqual(c.actions.history, [])
                self.assertEqual(job.requests, [])
            finally:
                c.close()

    def test_disk_usage_readonly_plan_works_in_advice_and_does_not_mark_completed_before_run(self):
        with tempfile.TemporaryDirectory() as td:
            c, job, _ = self._make_controller(td)
            try:
                self.assertEqual(c.mode, Mode.ADVICE.value)
                self.assertTrue(c.prepareTask('disk kullanımını göster'))
                self.assertEqual(c.actions.preview['action'], 'disk.usage')
                self.assertEqual(c.actions.preview['riskNumber'], 0)
                self.assertTrue(c.actions.canExecute)
                # Newly planned task is NEVER recorded as completed/Tamamlandı!
                self.assertEqual(c.actions.history[0]['state'], 'Planlandı')
                self.assertEqual(c.actions.history[0]['displayState'], 'Bekliyor')
                self.assertEqual(job.requests, [])

                # User explicitly executes safe read-only plan
                c.actions.execute()
                self.assertEqual(len(job.requests), 1)
                job.emit_result({'id': c.actions.plan.id, 'text': 'Kök bölüm: %42 dolu'})
                self.assertEqual(c.actions.output, 'Kök bölüm: %42 dolu')
                self.assertEqual(c.actions.history[0]['state'], 'Tamamlandı')
                self.assertEqual(c.actions.history[0]['displayState'], 'Başarılı')
            finally:
                c.close()

    def test_steam_plan_never_auto_launches_even_with_auto_open_enabled_and_enforces_modes(self):
        with tempfile.TemporaryDirectory() as td:
            c, _, launcher = self._make_controller(td)
            try:
                # 1. Advice mode: plan created, cannot execute/approve, never launches, never marked completed
                self.assertTrue(c.prepareTask('steam aç'))
                self.assertEqual(c.actions.preview['action'], 'desktop.open')
                self.assertEqual(c.actions.preview['riskNumber'], 1)
                self.assertFalse(c.actions.canExecute)
                self.assertEqual(c.actions.history[0]['state'], 'Planlandı')
                self.assertEqual(c.actions.history[0]['displayState'], 'Bekliyor')
                c.actions.approve()
                launcher.assert_not_called()

                # 2. Root mode WITH autoOpenApps=True (including async desktop.resolve path!):
                # 'Plan oluştur' MUST STILL stop at plan/review (never auto-launch!)
                c.setMode('Root')
                c.setAutoOpenApps(True)
                c.actions._resolve_async = True
                self.assertTrue(c.prepareTask('steam aç'))
                req_id = c.actions.request_id
                c.actions._result({'id': req_id, 'target': json.dumps({'id': 'steam.desktop', 'name': 'Steam', 'program': '/usr/bin/steam', 'fingerprint': 'fp1'})})
                launcher.assert_not_called()
                self.assertEqual(c.actions.preview['state'], 'Onay bekliyor')
                self.assertEqual(c.actions.history[0]['state'], 'Onay bekliyor')
                self.assertEqual(c.actions.history[0]['displayState'], 'Onay bekliyor')
                self.assertEqual(c.actions.history[0]['displayStatusKind'], 'pending')
                # Explicit approval is required to launch (simulated)
                c.actions._resolve_async = False
                c.actions.setDesktopAllowed(True)
                c.actions.approve()
                launcher.assert_called_once()
            finally:
                c.close()

    def test_system_update_plan_uses_same_package_security_pipeline_and_clears_stale_action_card(self):
        with tempfile.TemporaryDirectory() as td:
            c, _, _ = self._make_controller(td)
            try:
                # First create an action plan, then switch to 'sistemi güncelle' -> stale action card clears!
                self.assertTrue(c.prepareTask('disk kullanımını göster'))
                self.assertTrue(bool(c.actions.preview.get('id')))

                with patch('yaver_linux.agent.app_install._package_family', return_value=('arch', 'CachyOS')), \
                     patch.object(c.packages.worker, 'submit', return_value=True) as submit_mock:
                    self.assertTrue(c.prepareTask('sistemi güncelle'))
                    submit_mock.assert_called_once_with({'operation': 'update', 'package': '', 'mode': 'Sadece Öneri'}, timeout=30000)
                # Stale action preview cleared cleanly
                self.assertFalse(bool(c.actions.preview.get('id')))
                # In Öneri mode, package review cannot be approved!
                review = make_review('update', '', 'Sadece Öneri', [{'name': 'mesa', 'old': '25.0', 'new': '25.1', 'source': 'extra', 'operation': 'update', 'download': 1024, 'installed_size': 2048}])
                c.packages._preview({'review': review, 'digest': digest(review), 'fresh': True})
                self.assertFalse(c.packages.canApprove)
                # Must NOT appear as completed in task history
                self.assertFalse(any(h['state'] == 'Tamamlandı' for h in c.actions.history))
            finally:
                c.close()


if __name__ == '__main__':
    unittest.main()

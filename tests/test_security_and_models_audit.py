"""Work Packages F, G, H, L audit regression tests:
- Strict 5-way error classification (session vs model vs brave_quota vs network vs internal)
- Secret redaction in logs and diagnostics
- Double-click / race-condition guard on action/package execution & approval
- Corrupted preferences resilience (never elevates Advice -> Root or crashes)
- Extremely long / empty / malformed user inputs
"""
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
from yaver_linux.preferences import Preferences
from yaver_linux.security import Mode, PolicyError, redact


class SecurityAndModelsAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_error_categories_strictly_separate_session_model_brave_network_internal(self):
        with tempfile.TemporaryDirectory() as td:
            with patch('yaver_linux.audio.conversation.discover_models', return_value={}):
                c = Controller(Path(td), auto_connect=False)
            try:
                self.assertEqual(c.errorCategory, '')

                # 1. Session auth issue
                c.provider.failure_category = 'model_auth'
                c._provider_error('Yapay zekâ modelinin oturumu doğrulanamadı. Yeniden giriş gerekli.')
                self.assertEqual(c.errorCategory, 'session')

                # 2. Selected model issue
                c.provider.failure_category = 'model_quota'
                c._provider_error('Yapay zekâ modelinin kullanım sınırına ulaşıldı.')
                self.assertEqual(c.errorCategory, 'model')

                # 3. Brave quota issue
                c._network.error_code = 'quota_daily'
                c._network_error('Brave günlük arama kotası doldu (50/50).')
                self.assertEqual(c.errorCategory, 'brave_quota')

                # 4. General network issue
                c._network.error_code = 'dns'
                c._network_error('Sunucu adresi çözümlenemedi (DNS).')
                self.assertEqual(c.errorCategory, 'network')

                # 5. Internal application error
                c._error_scope = 'global'
                c._error = 'İşlem kaydı yazılamadı. Disk alanını kontrol et.'
                self.assertEqual(c.errorCategory, 'internal')
            finally:
                c.close()

    def test_corrupted_preferences_and_retired_modes_fail_safe_to_advice(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'preferences.json'
            # 1. Corrupted JSON falls back cleanly to safe defaults
            p.write_text('{not valid json!!!', encoding='utf-8')
            prefs = Preferences(td)
            self.assertEqual(prefs.values['selectedMode'], Mode.ADVICE.value)
            self.assertFalse(prefs.values['autoOpenApps'])

            # 2. Retired/unknown mode NEVER elevates to Root or keeps autoOpenApps
            p.write_text(json.dumps({'selectedMode': 'Temel', 'autoOpenApps': True, 'selectedModel': 12345}), encoding='utf-8')
            prefs2 = Preferences(td)
            self.assertEqual(prefs2.values['selectedMode'], Mode.ADVICE.value)
            self.assertFalse(prefs2.values['autoOpenApps'])
            self.assertEqual(prefs2.values['selectedModel'], '')  # wrong type rejected!

    def test_action_double_approval_cannot_launch_twice_and_advice_blocks_all_mutations(self):
        with tempfile.TemporaryDirectory() as td:
            registry = Mock()
            registry.resolve.return_value = json.dumps({'id': 'steam.desktop', 'name': 'Steam', 'program': '/usr/bin/steam', 'fingerprint': 'fp1'})
            launcher = Mock(return_value='Simüle açıldı')
            worker = Mock()
            worker.result = Mock(connect=lambda cb: None)
            worker.failed = Mock(connect=lambda cb: None)
            worker.submit = Mock(return_value=True)
            worker.cancel = Mock()
            svc = ActionService(Path(td) / 'actions', worker=worker, registry=registry, launcher=launcher, presence=lambda: True)
            try:
                # In Sadece Öneri mode, approval is blocked
                self.assertTrue(svc.propose('steam aç', review_required=True))
                svc.approve()
                launcher.assert_not_called()

                # In Root mode, approving twice launches ONLY ONCE!
                svc.set_mode(Mode.ROOT)
                svc.setDesktopAllowed(True)
                self.assertTrue(svc.propose('steam aç', review_required=True))
                svc.approve()
                svc.approve()  # second click MUST be a no-op!
                launcher.assert_called_once()
            finally:
                svc.close()

    def test_package_double_approve_and_stale_digest_are_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            with patch('yaver_linux.audio.conversation.discover_models', return_value={}):
                c = Controller(Path(td), auto_connect=False)
            try:
                c.setMode('Root')
                review = make_review('update', '', 'Root', [{'name': 'mesa', 'old': '25.0', 'new': '25.1', 'source': 'extra', 'operation': 'update', 'download': 1024, 'installed_size': 2048}])
                good_digest = digest(review)
                c.packages._busy = True
                c.packages._preview({'review': review, 'digest': good_digest, 'fresh': True})
                self.assertTrue(c.packages.canApprove)
                # 1. Approval without active local window focus is blocked and clears approval readiness
                c.packages.presence = lambda: False
                with patch.object(c.packages.process, 'start') as start_mock:
                    c.packages.approve(False, '', good_digest)
                    start_mock.assert_not_called()
                self.assertIn('etkin yerel Yaver penceresinde', c.packages.output)
                self.assertFalse(c.packages.canApprove)

                # 2. Wrong/stale digest must fail cleanly without starting pkexec
                c.packages._busy = True
                c.packages._preview({'review': review, 'digest': good_digest, 'fresh': True})
                c.packages.presence = lambda: True
                with patch.object(c.packages.process, 'start') as start_mock:
                    c.packages.approve(False, '', 'wrong-digest')
                    start_mock.assert_not_called()
                self.assertIn('değişti', c.packages.output)

                # 3. Double-approve while busy is a no-op
                c.packages._busy = True
                c.packages._preview({'review': review, 'digest': good_digest, 'fresh': True})
                c.packages._busy = True
                with patch.object(c.packages.process, 'start') as start_mock:
                    c.packages.approve(False, '', good_digest)
                    start_mock.assert_not_called()
            finally:
                c.close()

    def test_secret_redaction_and_input_boundaries(self):
        leaked = 'Authorization: Bearer my-secret-token-123 sk-1234567890abcdef /home/alice/gizli.txt'
        cleaned = redact(leaked)
        self.assertNotIn('my-secret-token-123', cleaned)
        self.assertNotIn('sk-1234567890abcdef', cleaned)
        self.assertNotIn('/home/alice/', cleaned)

        with tempfile.TemporaryDirectory() as td:
            with patch('yaver_linux.audio.conversation.discover_models', return_value={}):
                c = Controller(Path(td), auto_connect=False)
            try:
                # Empty and oversized inputs rejected safely
                self.assertFalse(c.sendMessage('   '))
                self.assertFalse(c.sendMessage('x' * 12001))
                self.assertIn('12.000', c.errorMessage)
            finally:
                c.close()


if __name__ == '__main__':
    unittest.main()

"""Regression tests for Codex multi-window quota display and usageLimitExceeded classification."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from PySide6.QtCore import QCoreApplication

from yaver_linux.providers.codex import CodexProvider
from yaver_linux.providers.failure import model_failure


class CodexQuotaAndFailureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_weekly_exhausted_with_1_percent_5h_window_is_displayed_honestly_with_reset_time(self):
        p = CodexProvider()
        emitted = []
        p.quotaChanged.connect(emitted.append)
        # Exact sanitized shape returned by Codex 0.171.0 account/rateLimits/read
        p._quota({
            'ordinaryUsageAllowed': False,
            'rateLimits': {
                'limitId': 'codex',
                'primary': {'usedPercent': 1, 'windowDurationMins': 300, 'resetsAt': 1795355339},
                'secondary': {'usedPercent': 100, 'windowDurationMins': 10080, 'resetsAt': 1795372903},
                'planType': 'plus',
                'rateLimitReachedType': 'rate_limit_reached',
            },
            'rateLimitUpsell': {'reset_at': 1795372903},
        })
        self.assertEqual(len(emitted), 1)
        label = emitted[0]
        self.assertIn('5 saat %1', label)
        self.assertIn('Haftalık %100', label)
        self.assertIn('limit doldu', label)
        self.assertIn('yenilenme:', label)
        self.assertTrue(p._quota_reset_hint)
        self.assertEqual(p._quota_exhausted_window, 'Haftalık')

        # A subsequent usageLimitExceeded turn failure enriches the user message with verified reset time
        p.busy = True
        p.thread_id = 't1'
        p.turn_id = 'turn1'
        errors = []
        p.error.connect(errors.append)
        p._dispatch({
            'method': 'turn/completed',
            'params': {
                'threadId': 't1',
                'turn': {
                    'id': 'turn1',
                    'status': 'failed',
                    'error': {
                        'message': 'You hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro)',
                        'codexErrorInfo': 'usageLimitExceeded',
                    },
                },
            },
        })
        self.assertEqual(p.failure_category, 'model_quota')
        self.assertIn('Haftalık', p.last_failure)
        self.assertIn(p._quota_reset_hint, p.last_failure)
        self.assertNotIn('chatgpt.com/explore/pro', p.last_failure)

    def test_both_windows_available_shows_5h_and_weekly_without_false_limit(self):
        p = CodexProvider()
        emitted = []
        p.quotaChanged.connect(emitted.append)
        p._quota({
            'ordinaryUsageAllowed': True,
            'rateLimits': {
                'primary': {'usedPercent': 5, 'windowDurationMins': 300, 'resetsAt': 1795355339},
                'secondary': {'usedPercent': 42, 'windowDurationMins': 10080, 'resetsAt': 1795372903},
            },
        })
        self.assertEqual(emitted[-1], 'Abonelik kotası: 5 saat %5 · Haftalık %42 kullanıldı')
        self.assertEqual(p._quota_reset_hint, '')

    def test_single_primary_window_payload_stays_backward_compatible(self):
        p = CodexProvider()
        emitted = []
        p.quotaChanged.connect(emitted.append)
        p._quota({'rateLimits': {'primary': {'usedPercent': 12}}})
        self.assertEqual(emitted[-1], 'Abonelik kotası: %12 kullanıldı')

    def test_rate_limits_updated_notification_with_null_windows_does_not_wipe_valid_quota(self):
        p = CodexProvider()
        emitted = []
        p.quotaChanged.connect(emitted.append)
        p._quota({
            'ordinaryUsageAllowed': False,
            'rateLimits': {
                'primary': {'usedPercent': 1, 'windowDurationMins': 300},
                'secondary': {'usedPercent': 100, 'windowDurationMins': 10080},
            },
        })
        # Real Codex emits limitId='premium' with primary=None, secondary=None right before error
        p._dispatch({
            'method': 'account/rateLimits/updated',
            'params': {'rateLimits': {'limitId': 'premium', 'primary': None, 'secondary': None}},
        })
        self.assertEqual(len(emitted), 1)  # Did NOT overwrite with 'bilgisi sunulmadı'

    def test_failure_classification_distinguishes_quota_rate_limit_auth_access_and_network(self):
        self.assertEqual(model_failure({'codexErrorInfo': 'usageLimitExceeded', 'message': 'anything'})[0], 'model_quota')
        self.assertEqual(model_failure({'message': 'HTTP 429 too many requests'})[0], 'model_rate_limit')
        self.assertEqual(model_failure({'message': 'HTTP 401 token expired'})[0], 'model_auth')
        self.assertEqual(model_failure({'message': 'HTTP 403 permission denied'})[0], 'model_access')
        self.assertEqual(model_failure({'message': 'DNS name resolution failed'})[0], 'dns')
        self.assertEqual(model_failure({'message': 'TLS certificate verify failed'})[0], 'tls')
        self.assertEqual(model_failure({'message': 'request timed out'})[0], 'model_timeout')
        self.assertEqual(model_failure({'message': 'connection refused'})[0], 'network')


if __name__ == '__main__':
    unittest.main()

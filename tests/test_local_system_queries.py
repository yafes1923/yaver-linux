"""Tests for Stage 2: Model-independent natural Turkish local system & telemetry queries."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest

from yaver_linux.actions.catalog import recognize
from yaver_linux.controller import Controller
from yaver_linux.local_system import classify_local_query, execute_local_query, _format_fans


class LocalSystemQueryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QCoreApplication.instance() or QCoreApplication([])

    def test_1_natural_turkish_and_typo_classification(self):
        expected = {
            'işlemcim kaç derece': ('system.local', {'aspect': 'cpu_temp'}),
            'islemcim kac derece': ('system.local', {'aspect': 'cpu_temp'}),
            'işlemci kullanımım ne kadar': ('system.local', {'aspect': 'cpu_usage'}),
            'cpu kullanimim ne kadar': ('system.local', {'aspect': 'cpu_usage'}),
            'ram kullanımım ne kadar': ('system.local', {'aspect': 'ram'}),
            'bellekte ne kadar bos yer var': ('system.local', {'aspect': 'ram'}),
            'ekran kartım ne': ('system.local', {'aspect': 'gpu_info'}),
            'ekran kartım kaç derece': ('system.local', {'aspect': 'gpu_temp'}),
            'diskimde ne kadar yer var': ('disk.usage', {}),
            'fanlar kaç devir dönüyor': ('system.local', {'aspect': 'fans'}),
            'kernel sürümüm kaç': ('system.local', {'aspect': 'kernel'}),
            'şu an hangi çekirdek yüklü': ('system.local', {'aspect': 'kernel'}),
            'internet bağlantım var mı': ('system.local', {'aspect': 'network'}),
            'wayland mı x11 mi kullanıyorum': ('system.local', {'aspect': 'os_desktop'}),
        }
        for q, want in expected.items():
            with self.subTest(query=q):
                self.assertEqual(classify_local_query(q), want)

    def test_2_online_release_and_comparison_queries_are_not_hijacked(self):
        non_local = (
            'linux kernel son sürüm kaç',
            'firefox son sürüm kaç',
            'amd mi intel mi daha mantıklı',
            'restic ile borgbackup karşılaştır',
            'pipewire ses sorunu nasıl çözülür',
            'cachyos son güncellemede ne değişmiş',
            'işlemci sıcaklığı kaç olmalı',
            'en iyi ekran kartı hangisi',
            'brave aç',
        )
        for q in non_local:
            with self.subTest(query=q):
                self.assertIsNone(classify_local_query(q))
        # Brave aç still routes to desktop.open
        self.assertEqual(recognize('brave aç'), ('desktop.open', {'app': 'brave'}))

    def test_3_fan_missing_sensor_vs_zero_rpm_distinction(self):
        missing = _format_fans([])
        self.assertIn('okunamadı', missing)
        self.assertIn('durduğu anlamına gelmez', missing)

        zero_rpm = _format_fans([{'name': 'amdgpu', 'label': 'fan1', 'value': None, 'rawValue': 0.0}])
        self.assertIn('0 RPM', zero_rpm)
        self.assertNotIn('okunamadı', zero_rpm)

        spinning = _format_fans([{'name': 'nct6775', 'label': 'fan1', 'value': 1240, 'rawValue': 1240.0}])
        self.assertIn('1240 RPM', spinning)

    def test_4_works_with_model_disconnected_and_quota_exhausted_zero_api_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = Controller(Path(tmp), auto_connect=False, memory_directory=Path(tmp) / 'personal')
            ctrl.preferences.values['spokenReplies'] = False
            try:
                # Model is NOT authenticated and simulates quota exhaustion
                self.assertFalse(ctrl.authenticated)
                ctrl.provider.failure_category = 'model_quota'
                with patch.object(ctrl.codex_provider, 'send') as codex_send, \
                        patch.object(ctrl.openai_provider, 'send') as openai_send, \
                        patch.object(ctrl.network, 'search') as net_search:
                    for q in (
                        'işlemcim kaç derece',
                        'işlemci kullanımım ne kadar',
                        'ram kullanımım ne kadar',
                        'ekran kartım ne',
                        'ekran kartım kaç derece',
                        'fanlar kaç devir dönüyor',
                        'kernel sürümüm kaç',
                        'internet bağlantım var mı',
                    ):
                        with self.subTest(query=q):
                            ctrl.clearConversation()
                            ok = ctrl.sendMessage(q)
                            self.assertTrue(ok)
                            for _ in range(100):
                                if not ctrl.busy:
                                    break
                                QTest.qWait(25)
                            self.assertFalse(ctrl.busy)
                            ans = ctrl.messages[-1]['text']
                            self.assertTrue(ans.strip(), f'Empty answer for {q}')
                            self.assertNotIn('bağlanıp', ans.casefold())
                    codex_send.assert_not_called()
                    openai_send.assert_not_called()
                    net_search.assert_not_called()

                    # Brave aç in Öneri mode preserves safe advice behavior (no auto launch)
                    ctrl.clearConversation()
                    with patch.object(ctrl.actions, 'launcher') as launcher:
                        self.assertTrue(ctrl.sendMessage('brave aç'))
                        for _ in range(100):
                            if not ctrl.busy:
                                break
                            QTest.qWait(25)
                        launcher.assert_not_called()
            finally:
                ctrl.close()


if __name__ == '__main__':
    unittest.main()

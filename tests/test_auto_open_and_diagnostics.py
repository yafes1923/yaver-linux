"""Automated tests for direct safe application launch in Basic mode and real measurement system diagnostics."""
import json, os, tempfile, unittest
from pathlib import Path
from unittest.mock import Mock, patch
from PySide6.QtCore import QCoreApplication
from yaver_linux.controller import Controller
from yaver_linux.security import Mode, PolicyError
from yaver_linux.actions.catalog import recognize, SAFE_AUTO_OPEN_ACTIONS
from yaver_linux.actions.readonly import execute
from yaver_linux.intents import network_intent

class AutoOpenAndDiagnosticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_actual_qml_consent_buttons(self):
        import subprocess, sys
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run([sys.executable, str(root / 'tests/fixtures/auto_open_ui.py')],
                                cwd=root, capture_output=True, text=True, timeout=12)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, '')

    def test_safe_auto_open_actions_boundary(self):
        self.assertIn('desktop.open', SAFE_AUTO_OPEN_ACTIONS)
        self.assertIn('browser.open', SAFE_AUTO_OPEN_ACTIONS)
        self.assertIn('steam.start', SAFE_AUTO_OPEN_ACTIONS)
        self.assertNotIn('desktop.close', SAFE_AUTO_OPEN_ACTIONS)
        self.assertNotIn('desktop.focus', SAFE_AUTO_OPEN_ACTIONS)
        self.assertNotIn('folder.create', SAFE_AUTO_OPEN_ACTIONS)
        self.assertNotIn('package.install', SAFE_AUTO_OPEN_ACTIONS)
        self.assertNotIn('package.remove', SAFE_AUTO_OPEN_ACTIONS)
        self.assertNotIn('system.update', SAFE_AUTO_OPEN_ACTIONS)

    def test_slowness_recognition_covers_turkish_possessives_and_variants(self):
        queries = [
            'Bilgisayarım neden kasıyor?',
            'bilgisayar neden kasıyor',
            'bilgisayarım niye kasıyor',
            'sistemim neden kasıyor',
            'sistem neden yavaş',
            'sistemim neden yavaş',
            'bilgisayarım neden yavaş',
            'bilgisayarım çok yavaşladı',
            'bilgisayarım donuyor',
            'bilgisayarım takılıyor',
            'neden kasıyor?',
            'pc neden kasıyor',
            'laptop neden kasıyor',
            'performans analizi yap',
            'kasma nedenini bul',
            'darboğaz analizi yap',
        ]
        for q in queries:
            with self.subTest(query=q):
                rec = recognize(q)
                self.assertIsNotNone(rec, f"Query '{q}' was not recognized")
                self.assertEqual(rec[0], 'system.slowness')
                self.assertIsNone(network_intent(q), f"Query '{q}' should not route to web search")

    def test_slowness_execution_contains_real_measurements_and_explicit_fallbacks(self):
        fake_tele = {
            'available': True,
            'gpu': {'name': 'AMD Radeon RX 9060 XT', 'usage': 15.0},
            'friendlyTemperatures': [{'title': 'İşlemci sıcaklığı', 'value': 45.0}],
            'fans': [{'title': 'Ekran kartı fanı', 'value': 1200}],
        }
        runner = Mock(side_effect=[(0, ''), (0, '{"__CURSOR":"fixture","MESSAGE":"fixture error\\ncontinued"}\n'), (0, 'Failed to allocate a graphics buffer for a swapchain\n')])
        with patch('yaver_linux.telemetry.TelemetryReader.sample', return_value=fake_tele):
            result = execute('system.slowness', {}, runner=runner, structured=True)
            self.assertIn('grafik tamponu ayırma hatası', result['text'])
            self.assertNotIn('Bilgisayarının genel durumu iyi', result['text'])
            out = result['details']
            self.assertIn('Gerçek Sistem Ölçümleri', out)
            self.assertIn('CPU %', out)
            self.assertIn('GPU: %15.0', out)
            self.assertIn('RAM: %', out)
            self.assertIn('Swap: %', out)
            self.assertIn('Disk (/): %', out)
            self.assertIn('Maks 45 °C', out)
            self.assertIn('En çok kaynak tüketen süreçler', out)
            self.assertIn('Fan: 1200 RPM', out)
            self.assertIn('son en fazla 30 hata kaydı: 1', out)
            self.assertEqual(runner.call_count, 3)
            self.assertIn('--user', runner.call_args.args[0])
            self.assertIn('--output-fields=__CURSOR', runner.call_args_list[1].args[0])

        fake_tele_none = {'available': True, 'gpu': {}, 'friendlyTemperatures': [], 'fans': []}
        with patch('yaver_linux.telemetry.TelemetryReader.sample', return_value=fake_tele_none):
            out_none = execute('system.slowness', {}, runner=Mock(return_value=(0, '')), structured=True)['details']
            self.assertIn('GPU: Ölçülemiyor', out_none)
            self.assertIn('Desteklenen sensör ölçümü alınamadı', out_none)
            self.assertIn('Fan: Ölçülemiyor', out_none)
            self.assertIn('Not (Ölçülemeyen alanlar)', out_none)

    def test_root_mode_legacy_permission_and_subsequent_direct_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            b = Controller(tmp_path, auto_connect=False)
            b.preferences.values['spokenReplies'] = False
            b.setMode('Root')
            try:
                # Root mode directly allows ordinary safe non-destructive app launches.
                self.assertTrue(b.actions.autoOpenAllowed)

                # Step 1: Explicit manual opt-out pauses launch for review.
                b.setAutoOpenApps(False)
                self.assertFalse(b.actions.autoOpenAllowed)
                target_payload = json.dumps({'id': 'org.kde.dolphin.desktop', 'name': 'Dolphin', 'program': '/usr/bin/dolphin', 'desktop': '/usr/share/applications/org.kde.dolphin.desktop', 'fingerprint': 'abc'})
                with patch.object(b.provider, 'send') as cloud, \
                     patch.object(b.actions.worker, 'submit', return_value=True), \
                     patch.object(b.actions.registry, 'resolve', return_value=target_payload), \
                     patch.object(b.actions.registry, 'verify', return_value=True), \
                     patch.object(b.actions, 'launcher') as launcher:
                    self.assertTrue(b.sendMessage("Dolphin'i aç"))
                    b.actions.worker.result.emit({'id': b.actions.request_id, 'target': target_payload})
                    self.assertIn('doğrudan açılması için izin', b.messages[-1]['text'])
                    self.assertEqual(b.actions.state, 'Onay bekliyor')
                    launcher.assert_not_called()
                    cloud.assert_not_called()

                # Step 2: Re-enabling permission immediately runs the pending Dolphin launch.
                with patch.object(b.actions, 'launcher', return_value='Dolphin açıldı.') as launcher, \
                     patch.object(b.actions.registry, 'verify', return_value=True), \
                     patch.object(b.actions, 'presence', return_value=True):
                    b.setAutoOpenApps(True)
                    self.assertTrue(b.preferences.values['autoOpenApps'])
                    self.assertTrue(b.actions.autoOpenAllowed)
                    launcher.assert_called_once()
                    self.assertEqual(b.actions.state, 'Tamamlandı')
                    self.assertIn('Dolphin açıldı', b.messages[-1]['text'])

                # Step 3: Subsequent safe launch in Root mode executes directly without extra confirmation.
                steam_target = json.dumps({'id': 'steam.desktop', 'name': 'Steam', 'program': '/usr/bin/steam', 'desktop': '/usr/share/applications/steam.desktop', 'fingerprint': 'def'})
                with patch.object(b.provider, 'send') as cloud, \
                     patch.object(b.actions.worker, 'submit', return_value=True), \
                     patch.object(b.actions.registry, 'resolve', return_value=steam_target), \
                     patch.object(b.actions.registry, 'verify', return_value=True), \
                     patch.object(b.actions, 'launcher', return_value='Steam açıldı.') as launcher, \
                     patch.object(b.actions, 'presence', return_value=True):
                    self.assertTrue(b.sendMessage("Steam'i aç"))
                    b.actions.worker.result.emit({'id': b.actions.request_id, 'target': steam_target})
                    launcher.assert_called_once()
                    self.assertEqual(b.actions.state, 'Tamamlandı')
                    self.assertIn('Steam açıldı', b.messages[-1]['text'])
                    cloud.assert_not_called()

                # Step 4: Advice mode blocks execution even when autoOpenApps preference is True.
                b.setMode('Sadece Öneri')
                self.assertFalse(b.actions.desktopAllowed)
                with patch.object(b.provider, 'send') as cloud, \
                     patch.object(b.actions.worker, 'submit', return_value=True), \
                     patch.object(b.actions.registry, 'resolve', return_value=target_payload), \
                     patch.object(b.actions, 'launcher') as launcher:
                    self.assertTrue(b.sendMessage("Dolphin'i aç"))
                    b.actions.worker.result.emit({'id': b.actions.request_id, 'target': target_payload})
                    launcher.assert_not_called()
                    self.assertIn('Öneri modunda açma/kapatma/odaklama yapılmaz', b.messages[-1]['text'])
                    cloud.assert_not_called()

                # Step 5: Risky actions (desktop.close) NEVER benefit from auto-open.
                b.setMode('Root')
                b.setAutoOpenApps(True)
                with patch.object(b.actions.window_control, 'snapshot', return_value={'window': '1', 'pid': 100}), \
                     patch.object(b.actions.registry, 'verify', return_value=True), \
                     patch.object(b.actions.window_control, 'close') as closer:
                    self.assertTrue(b.sendMessage("Dolphin'i kapat"))
                    b.actions.worker.result.emit({'id': b.actions.request_id, 'target': target_payload})
                    self.assertEqual(b.actions.state, 'Onay bekliyor')
                    closer.assert_not_called()
            finally:
                b.close()

    def test_chat_consent_without_login_updates_original_request_and_persists(self):
        target = json.dumps({'id': 'org.kde.dolphin.desktop', 'name': 'Dolphin',
                             'program': '/fixture/dolphin', 'fingerprint': 'one'})
        with tempfile.TemporaryDirectory() as tmp:
            b = Controller(Path(tmp), auto_connect=False)
            b.preferences.values['spokenReplies'] = False
            b.setMode('Root')
            b.setAutoOpenApps(False)
            try:
                with patch.object(b.actions.worker, 'submit', return_value=True), \
                     patch.object(b.actions.registry, 'verify'), \
                     patch.object(b.actions, 'presence', return_value=True), \
                     patch.object(b.actions, 'launcher', return_value='Dolphin: Başlatma isteği gönderildi.') as launcher, \
                     patch.object(b.provider, 'send') as cloud:
                    self.assertFalse(b.authenticated)
                    self.assertTrue(b.sendMessage("Dolphin'i aç"))
                    b.actions.worker.result.emit({'id': b.actions.request_id, 'target': target})
                    original = len(b.messages) - 1
                    self.assertTrue(b.sendMessage('Uygulamaları doğrudan açmaya izin ver.'))
                    launcher.assert_called_once()
                    self.assertFalse(b.busy)
                    self.assertIn('Başlatma isteği', b.messages[original]['text'])
                    self.assertIn('tercihlere kaydedildi', b.messages[-1]['text'])
                    cloud.assert_not_called()
            finally:
                b.close()
            b = Controller(Path(tmp), auto_connect=False)
            try:
                self.assertTrue(b.actions.autoOpenAllowed)
                self.assertFalse(b.actions.desktopAllowed)
            finally:
                b.close()

    def test_sync_browser_consent_and_open_recheck_presence(self):
        target = json.dumps({'id': 'brave.desktop', 'name': 'Brave', 'program': '/fixture/brave'})
        with tempfile.TemporaryDirectory() as tmp:
            b = Controller(Path(tmp), auto_connect=False)
            b.preferences.values['spokenReplies'] = False
            b.setMode('Root')
            try:
                with patch.object(b.actions.registry, 'resolve', return_value=target), \
                     patch.object(b.actions, 'presence', return_value=True), \
                     patch.object(b.actions, 'launcher', return_value='Brave: Başlatma isteği gönderildi.') as launcher:
                    # Direct launch works immediately in Root mode when presence is verified.
                    self.assertTrue(b.sendMessage('YouTube aç'))
                    self.assertEqual(launcher.call_count, 1)
                    self.assertFalse(b.busy)
                    # Even if desktopAllowed was cleared before focus, active presence launches cleanly.
                    b.actions.setDesktopAllowed(False)
                    self.assertTrue(b.sendMessage('YouTube aç'))
                    self.assertEqual(launcher.call_count, 2)
                    # Without active local presence, launch is strictly blocked.
                    with patch.object(b.actions, 'presence', return_value=False):
                        self.assertTrue(b.sendMessage('YouTube aç'))
                        self.assertEqual(launcher.call_count, 2)
                    # Explicit disable reverts to pending approval.
                    b.setAutoOpenApps(False)
                    self.assertTrue(b.sendMessage('YouTube aç'))
                    self.assertEqual(launcher.call_count, 2)
                    self.assertEqual(b.actions.state, 'Onay bekliyor')
            finally:
                b.close()

    def test_async_auto_open_checks_target_and_permission_at_completion(self):
        target = json.dumps({'id': 'org.kde.dolphin.desktop', 'name': 'Dolphin',
                             'program': '/fixture/dolphin', 'fingerprint': 'one'})
        for condition in ('revoked', 'absent', 'changed'):
            with self.subTest(condition=condition), tempfile.TemporaryDirectory() as tmp:
                b = Controller(Path(tmp), auto_connect=False)
                b.preferences.values['spokenReplies'] = False
                b.setMode('Root')
                try:
                    with patch.object(b.actions.worker, 'submit', return_value=True), \
                         patch.object(b.actions.registry, 'verify') as verify, \
                         patch.object(b.actions, 'presence', return_value=True) as presence, \
                         patch.object(b.actions, 'launcher') as launcher:
                        b.setAutoOpenApps(True)
                        b.sendMessage("Dolphin'i aç")
                        if condition == 'revoked': b.setAutoOpenApps(False)
                        elif condition == 'absent': presence.return_value = False
                        else: verify.side_effect = PolicyError('Uygulama kaydı değişti.')
                        b.actions.worker.result.emit({'id': b.actions.request_id, 'target': target})
                        launcher.assert_not_called()
                        self.assertFalse(b.busy)
                        self.assertEqual(b.actions.state, 'Başarısız' if condition == 'changed' else 'Onay bekliyor')
                finally:
                    b.close()

    def test_unavailable_diagnostic_sources_are_not_reported_as_healthy(self):
        telemetry = {'gpu': {}, 'friendlyTemperatures': [], 'fans': []}
        for failure in ((1, 'Access denied'), PolicyError('timeout'), OSError('unavailable')):
            with self.subTest(failure=failure), patch('yaver_linux.telemetry.TelemetryReader.sample', return_value=telemetry):
                runner = Mock(side_effect=failure) if isinstance(failure, Exception) else Mock(return_value=failure)
                out = execute('system.slowness', {}, runner=runner, structured=True)['details']
                self.assertIn('Servis durumu ölçülemiyor', out)
                self.assertIn('sistem hata günlüğü okunamadı', out)
                self.assertNotIn('Başarısız servis yok', out)
                self.assertNotIn('genel olarak rahat', out)

    def test_failed_services_and_later_available_fan_are_reported(self):
        telemetry = {'gpu': {}, 'friendlyTemperatures': [],
                     'fans': [{'value': None}, {'value': 900}]}
        runner = Mock(side_effect=[(0, 'fixture.service loaded failed failed Fixture\n'), (0, ''), (0, '')])
        with patch('yaver_linux.telemetry.TelemetryReader.sample', return_value=telemetry):
            out = execute('system.slowness', {}, runner=runner, structured=True)['details']
        self.assertIn('1 hatalı servis (fixture.service)', out)
        self.assertIn('Fan: 900 RPM', out)
        self.assertNotIn('900 RPM/%', out)

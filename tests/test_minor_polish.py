"""Regression tests for minor UX polish: stale plan status clearing, quiet simple logs,
temporary voice transcript cleanup, consistent voice display states, separated status
indicators, natural Turkish error messages, and restart persistence.
"""
import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import QCoreApplication

from yaver_linux.actions.catalog import Approvals, make_plan
from yaver_linux.actions.controller import ActionService
from yaver_linux.actions.native_alpm import digest
from yaver_linux.actions.package_policy import make_review
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.controller import Controller
from yaver_linux.event_presenter import summarize_events, technical_events
from yaver_linux.preferences import Preferences
from yaver_linux.security import Mode, PolicyError
from test_voice import FakeAudio, FakeJob, tone


class _FakeActionWorker:
    def __init__(self):
        self.requests = []
        self._result = []
        self._failed = []
        self.result = Mock(connect=lambda cb: self._result.append(cb))
        self.failed = Mock(connect=lambda cb: self._failed.append(cb))

    def submit(self, data, timeout=12000):
        self.requests.append(data)
        return True

    def cancel(self):
        pass


class MinorPolishTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _make_controller(self, td):
        with patch('yaver_linux.audio.conversation.discover_models', return_value={}):
            c = Controller(Path(td), auto_connect=False)
        c.preferences.values['spokenReplies'] = False
        c.actions.close()
        worker = _FakeActionWorker()
        registry = Mock()
        registry.resolve.return_value = json.dumps({
            'id': 'steam.desktop', 'name': 'Steam', 'program': '/usr/bin/steam', 'fingerprint': 'fp1',
        })
        launcher = Mock(return_value='Simüle başlatma')
        c._actions = ActionService(Path(td) / 'actions', c, worker=worker, registry=registry, launcher=launcher, presence=lambda: True)
        c._actions.changed.connect(c.stateChanged)
        return c

    def test_1_rejected_plan_status_clears_when_switching_to_package_and_back_preserving_history(self):
        with tempfile.TemporaryDirectory() as td:
            c = self._make_controller(td)
            try:
                # 1. Plan steam aç and reject it -> status says 'Kullanıcı planı reddetti...'
                self.assertTrue(c.prepareTask('steam aç'))
                c.actions.reject()
                self.assertIn('reddetti', c.actions.status)
                self.assertEqual(len(c.actions.history), 1)
                self.assertEqual(c.actions.history[0]['state'], 'Reddedildi')

                # 2. Create package plan 'sistemi güncelle' -> old rejected status MUST clear, history MUST remain!
                with patch('yaver_linux.agent.app_install._package_family', return_value=('arch', 'CachyOS')), \
                     patch.object(c.packages.worker, 'submit', return_value=True):
                    self.assertTrue(c.prepareTask('sistemi güncelle'))
                self.assertEqual(c.actions.status, '')
                self.assertEqual(c.actions.preview, {})
                self.assertEqual(len(c.actions.history), 2)
                self.assertEqual(c.actions.history[1]['state'], 'Reddedildi')

                # 3. Package plan fails -> then switch back to 'disk kullanımını göster' -> old package error MUST clear!
                c.packages._error('Önizleme deneme hatası')
                self.assertEqual(c.packages.output, 'Önizleme deneme hatası')
                self.assertTrue(c.prepareTask('disk kullanımını göster'))
                self.assertEqual(c.packages.output, '')
                self.assertEqual(c.packages.review, {})
                self.assertEqual(c.packages.backupStatus, '')
                self.assertEqual(c.actions.preview['action'], 'disk.usage')
                self.assertIn('Plan hazır', c.actions.status)
                self.assertEqual(len(c.actions.history), 3)
            finally:
                c.close()

    def test_2_simple_logs_filter_microphone_and_status_noise_while_keeping_meaningful_and_technical(self):
        raw = [
            {'time': '2026-11-22T00:05:01+03:00', 'kind': 'ses', 'level': 'Bilgi', 'detail': 'Mikrofon kaydı başladı · {"rate": 48000}'},
            {'time': '2026-11-22T00:05:02+03:00', 'kind': 'ses', 'level': 'Bilgi', 'detail': 'Qt mikrofon durumu · {"state": "ActiveState", "error": "NoError"}'},
            {'time': '2026-11-22T00:05:03+03:00', 'kind': 'ses', 'level': 'Bilgi', 'detail': 'Mikrofon kaydı durdu · {}'},
            {'time': '2026-11-22T00:05:04+03:00', 'kind': 'ses', 'level': 'Bilgi', 'detail': 'Ses durumu değişti: listening → transcribing · {}'},
            {'time': '2026-11-22T00:05:05+03:00', 'kind': 'sohbet', 'level': 'Bilgi', 'detail': "Mesaj Codex'e gönderiliyor; olay günlüğünde içerik yok."},
            {'time': '2026-11-22T00:05:06+03:00', 'kind': 'sohbet', 'level': 'Bilgi', 'detail': 'Yanıt durumu: completed'},
            {'time': '2026-11-22T00:05:06+03:00', 'kind': 'araştırma_tanı', 'level': 'Bilgi', 'detail': json.dumps({'stage': 'timing_summary', 'total_ms': 4200})},
            {'time': '2026-11-22T00:05:07+03:00', 'kind': 'sohbet', 'level': 'Bilgi', 'detail': 'Yanıt durumu: failed'},
            {'time': '2026-11-22T00:05:08+03:00', 'kind': 'ses', 'level': 'Uyarı', 'detail': 'Ses işlemi duraklatıldı: Mikrofon çıkarıldı · {}'},
            {'time': '2026-11-22T00:05:09+03:00', 'kind': 'hata', 'level': 'Hata', 'detail': 'Model sunucusuna bağlantı kurulamadı.'},
        ]
        simple = summarize_events(raw, tz_name='Europe/Istanbul')
        summaries = [row['summary'] for row in simple]
        joined = '\n'.join(summaries)
        for noisy in ('Mikrofon kaydı başladı', 'Mikrofon kaydı durdu', 'Qt mikrofon durumu', 'Yanıt durumu: completed', 'Ses durumu değişti', "Codex'e gönderiliyor"):
            self.assertNotIn(noisy, joined)
        # timing_summary supersedes duplicate plain 'Soru yanıtlandı' in same minute
        self.assertTrue(any('Sorunuz yanıtlandı · 4,2 saniye' in s for s in summaries), summaries)
        self.assertFalse(any(s == 'Soru yanıtlandı' for s in summaries), summaries)
        # Real errors are preserved as Hata
        self.assertTrue(any(r['summary'] == 'İşlem başarısız oldu' and r['level'] == 'Hata' for r in simple), simple)
        self.assertTrue(any('Mikrofon çıkarıldı' in r['summary'] and r['level'] == 'Hata' for r in simple), simple)
        self.assertTrue(any('Model sunucusuna bağlantı kurulamadı' in r['summary'] and r['level'] == 'Hata' for r in simple), simple)
        # Technical view keeps ALL sanitized raw records
        tech = technical_events(raw, tz_name='Europe/Istanbul')
        self.assertEqual(len(tech), len(raw))
        self.assertEqual(tech[0]['fullTime'], '22 Kasım 2026 · 00:05')

    def test_3_voice_transcript_clears_after_chat_append_cancel_and_new_session(self):
        with tempfile.TemporaryDirectory() as td:
            c = self._make_controller(td)
            audio, stt, tts = FakeAudio(), FakeJob(), FakeJob()
            c._voice.close()
            c._voice = VoiceConversation(c.preferences, c, audio=audio, stt=stt, tts=tts)
            c._voice.message.connect(c._voice_message)
            try:
                with patch.object(c._voice, '_preflight'):
                    c._voice.start(True)
                    audio.pcm.emit(tone() + b'\0' * 40000)
                    stt.result.emit({'text': '2+2'})
                    # Message is in real chat history AND temporary transcript is cleared!
                    self.assertTrue(any(m['role'] == 'user' and m['text'] == '2+2' for m in c.messages))
                    self.assertEqual(c._voice.transcript, '')

                    # Simulate manual transcript lingering then cancelled via stop()
                    c._voice._transcript = 'Yarım kalan konuşma'
                    c._voice.stop()
                    self.assertEqual(c._voice.transcript, '')
                    # Chat messages remain intact
                    self.assertGreaterEqual(len(c.messages), 2)

                    # New session never carries old transcript
                    c._voice._transcript = 'Eski metin'
                    c._voice.start(True)
                    self.assertEqual(c._voice.transcript, '')
            finally:
                c.close()

    def test_4_voice_display_states_are_consistent_and_recover_from_error_without_idle_spam(self):
        with tempfile.TemporaryDirectory() as td:
            prefs = Preferences(td)
            audio, stt, tts = FakeAudio(), FakeJob(), FakeJob()
            voice = VoiceConversation(prefs, audio=audio, stt=stt, tts=tts)
            diags = []
            voice.diagnostic.connect(lambda msg, data: diags.append(msg))
            try:
                self.assertEqual(voice.displayState, 'Dinlemiyor')
                # Repeated stop() while idle must NOT spam 'Ses durumu değişti: idle → idle'
                voice.stop()
                voice.stop()
                self.assertFalse(any('idle → idle' in m for m in diags), diags)

                with patch.object(voice, '_preflight'):
                    voice.start(True)
                    self.assertEqual(voice.displayState, 'Dinliyor')
                    audio.pcm.emit(tone() + b'\0' * 40000)
                    self.assertEqual(voice.displayState, 'Yanıt hazırlanıyor')
                    stt.result.emit({'text': 'Merhaba'})
                    self.assertEqual(voice.displayState, 'Yanıt hazırlanıyor')
                    self.assertIn('Yanıt hazırlanıyor', voice.status)
                    voice.reply('Selam!', True)
                    self.assertEqual(voice.displayState, 'Yanıt hazırlanıyor')
                    tts.result.emit({'pcm': base64.b64encode(tone()).decode(), 'sampleRate': 16000})
                    self.assertEqual(voice.displayState, 'Konuşuyor')
                    self.assertFalse(voice.microphoneActive)

                    # Error state recovers cleanly on stop() without leaving microphoneStatus stuck
                    voice._error('Mikrofon kaydı kesildi.')
                    self.assertEqual(voice.displayState, 'Hata oluştu')
                    self.assertIn('hatası', voice.microphoneStatus)
                    voice.stop()
                    self.assertEqual(voice.displayState, 'Dinlemiyor')
                    self.assertNotIn('hatası', voice.microphoneStatus)
            finally:
                voice.close()

    def test_5_model_availability_separated_from_authentication_and_simplified_errors(self):
        with tempfile.TemporaryDirectory() as td:
            c = self._make_controller(td)
            try:
                self.assertFalse(c.authenticated)
                self.assertFalse(c.modelAvailable)

                # Authenticated but model list empty -> NOT modelAvailable!
                c._authenticated_changed(True)
                self.assertTrue(c.authenticated)
                self.assertFalse(c.modelAvailable)

                # Saved model missing from provider list -> warning set, NOT modelAvailable!
                c._saved_model = 'gpt-6.1-terra'
                c._models_changed([{'id': 'gpt-6.2-sol', 'name': 'GPT-6.2-Sol', 'default': True, 'inputModalities': ['text']}])
                self.assertTrue(c.authenticated)
                self.assertFalse(c.modelAvailable)
                self.assertTrue(bool(c.modelWarning))

                # Select available model -> modelAvailable becomes True with clean label!
                c.selectModel('gpt-6.2-sol')
                self.assertTrue(c.modelAvailable)
                self.assertEqual(c.selectedModelLabel, 'GPT-6.2-Sol')

                # Simplified Turkish stale approval error
                plan = make_plan('desktop.open', {'app': 'steam'}, Mode.ROOT, '{}')
                gate = Approvals()
                with self.assertRaises(PolicyError) as ctx:
                    gate.consume('missing-token', plan, Mode.ROOT)
                self.assertIn('yeniden onaylayın', str(ctx.exception))
            finally:
                c.close()

    def test_7_model_and_voice_preferences_persist_across_restart(self):
        with tempfile.TemporaryDirectory() as td:
            c1 = self._make_controller(td)
            try:
                c1._authenticated_changed(True)
                c1._models_changed([
                    {'id': 'gpt-6.2-sol', 'name': 'GPT-6.2-Sol', 'default': True, 'inputModalities': ['text']},
                    {'id': 'gpt-6.1-terra', 'name': 'GPT-6.1-Terra', 'default': False, 'inputModalities': ['text']},
                ])
                c1.selectModel('gpt-6.1-terra')
                c1.voice.selectEngine('pocket', 'female_1')
            finally:
                c1.close()

            c2 = self._make_controller(td)
            try:
                self.assertEqual(c2.selectedModel, 'gpt-6.1-terra')
                self.assertEqual(c2.voice.ttsEngine, 'pocket')
                self.assertEqual(c2.voice.pocketVoice, 'female_1')
                c2._authenticated_changed(True)
                c2._models_changed([
                    {'id': 'gpt-6.2-sol', 'name': 'GPT-6.2-Sol', 'default': True, 'inputModalities': ['text']},
                    {'id': 'gpt-6.1-terra', 'name': 'GPT-6.1-Terra', 'default': False, 'inputModalities': ['text']},
                ])
                self.assertEqual(c2.selectedModel, 'gpt-6.1-terra')
                self.assertTrue(c2.modelAvailable)
            finally:
                c2.close()


if __name__ == '__main__':
    unittest.main()

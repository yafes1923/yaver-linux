"""Desktop voice lifecycle regressions; microphone/playback are explicitly fake."""
import base64
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).parent)]
from PySide6.QtCore import QCoreApplication,QObject
from PySide6.QtTest import QTest
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.preferences import Preferences
from test_voice import FakeAudio,FakeJob,tone, wait_for_microphone
from yaver_linux.audio.providers import FasterWhisperSTT
from unittest.mock import Mock


class SttLifecycleTests(unittest.TestCase):
 def test_model_stays_loaded_and_threads_do_not_exceed_physical_cores(self):
  engine=FasterWhisperSTT();model=Mock();model.supported_languages=['tr']
  model.transcribe.return_value=([Mock(text='Bitcoin ve Yaver',no_speech_prob=.1,avg_logprob=-.2)],Mock(language='tr'))
  with patch('yaver_linux.audio.providers.stt_files',return_value=Path('/fixture/turbo')), \
       patch('faster_whisper.WhisperModel',return_value=model) as factory, \
       patch('psutil.cpu_count',return_value=2):
   for _ in range(3):self.assertEqual(engine.transcribe(tone(),'/fixture/turbo'),'Bitcoin ve Yaver')
  self.assertEqual(factory.call_count,1);self.assertEqual(engine.model_loads,1)
  self.assertEqual(factory.call_args.kwargs['cpu_threads'],2)
  self.assertEqual(model.transcribe.call_args.kwargs['language'],'tr')
  self.assertIn('Bitcoin',model.transcribe.call_args.kwargs['hotwords'])


class VoiceStabilityTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.audio=FakeAudio();self.stt=FakeJob();self.tts=FakeJob()
  self.voice=VoiceConversation(Preferences(self.tmp.name),audio=self.audio,stt=self.stt,tts=self.tts)
  self.preflight=patch.object(self.voice,'_preflight');self.preflight.start()
 def tearDown(self):self.voice.close();self.preflight.stop();self.tmp.cleanup()
 def question(self):
  self.audio.utterance.emit(tone());self.stt.result.emit({'text':'Türkçe soru'})
 def speech(self):
  self.voice.reply('Kısa cevap.')
  self.tts.result.emit({'pcm':base64.b64encode(tone()).decode(),'sampleRate':16000})
 def test_twenty_continuous_cycles_with_interrupt_error_retry_and_mode_switch(self):
  self.voice.start(True);QTest.qWait(1)
  children=len(self.voice.findChildren(QObject));timer_ids=(id(self.voice.phase_timer),id(self.voice.resume_timer))
  for i in range(20):
   self.assertTrue(self.voice.microphoneActive)
   self.question();self.assertEqual(self.voice.state,'thinking');self.assertFalse(self.voice.microphoneActive)
   self.speech();self.assertEqual(self.voice.state,'speaking');self.assertFalse(self.voice.microphoneActive)
   if i%4==0:self.voice.interruptSpeech()
   else:self.audio.playbackDone.emit()
   self.assertTrue(self.voice.continuous);self.assertEqual(self.voice.state,'relistening')
   self.audio.playbackDone.emit();self.assertEqual(self.voice.state,'relistening')
   self.assertTrue(wait_for_microphone(self.voice))
   if i in (6,14):
    self.audio.failed.emit('Mikrofon bağlantısı kesildi.')
    self.assertTrue(self.voice.canRetry);self.assertTrue(self.voice.continuous)
    self.voice.retry()
   self.assertTrue(self.voice.microphoneActive)
  self.assertEqual(len(self.voice.findChildren(QObject)),children)
  self.assertEqual((id(self.voice.phase_timer),id(self.voice.resume_timer)),timer_ids)
  self.voice.stop()
  for _ in range(2):
   self.voice.pressToTalk();self.assertFalse(self.voice.continuous)
   self.question();self.voice.release();self.speech();self.audio.playbackDone.emit()
   self.assertFalse(self.voice.active);self.assertEqual(self.voice.state,'idle')
  self.voice.start(True);self.assertTrue(self.voice.microphoneActive)
 def test_unexpected_microphone_close_has_bounded_recovery_instead_of_silent_lock(self):
  self.voice.start(True);self.audio.inputActive.emit(False)
  self.assertTrue(self.voice.phase_timer.isActive());self.assertFalse(self.voice.microphoneActive)
  self.assertIn('kesildi',self.voice.microphoneStatus)
  self.voice._phase_timeout();self.assertTrue(self.voice.canRetry);self.assertTrue(self.voice.continuous)
  self.voice.retry();self.assertTrue(self.voice.microphoneActive)
 def test_stop_clears_muted_old_turn_before_new_session(self):
  self.voice.start(True);self.question();self.voice.interruptSpeech();self.voice.stop()
  self.voice.start(True);self.question();self.voice.reply('Yeni cevap.')
  self.assertEqual(self.voice.state,'synthesizing');self.assertEqual(len(self.tts.requests),1)
 def test_busy_synthesizer_fails_recoverably(self):
  self.voice.start(True);self.question()
  with patch.object(self.tts,'submit',return_value=False):self.voice.reply('Cevap')
  self.assertTrue(self.voice.canRetry);self.assertTrue(self.voice.continuous)
 def test_metadata_only_reply_does_not_send_empty_text_to_synthesizer(self):
  self.voice.start(True);self.question();self.voice.reply('Kaynak: https://example.org')
  self.assertFalse(self.tts.requests);self.assertEqual(self.voice.state,'relistening')

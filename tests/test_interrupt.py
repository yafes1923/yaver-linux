import base64
from pathlib import Path
import sys,tempfile,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).parent)]
from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.preferences import Preferences
from test_voice import FakeAudio,FakeJob,tone, wait_for_microphone

class InterruptTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.audio,self.stt,self.tts=FakeAudio(),FakeJob(),FakeJob()
  self.voice=VoiceConversation(Preferences(self.tmp.name),audio=self.audio,stt=self.stt,tts=self.tts)
  self.preflight=patch.object(self.voice,'_preflight');self.preflight.start()
 def tearDown(self):self.voice.close();self.preflight.stop();self.tmp.cleanup()
 def question(self):
  self.audio.utterance.emit(tone());self.stt.result.emit({'text':'Soru'})
 def speak(self):
  self.voice.reply('Yanıt');self.tts.result.emit({'pcm':base64.b64encode(tone()).decode(),'sampleRate':16000})
 def test_five_continuous_turns_with_manual_interrupt_and_stale_events(self):
  self.voice.start(True)
  for i in range(5):
   self.assertTrue(self.voice.microphoneActive);self.question();self.speak()
   self.assertFalse(self.voice.microphoneActive)
   if i%2==0:self.voice.interruptSpeech()
   else:self.audio.playbackDone.emit()
   self.assertEqual(self.voice.state,'relistening');self.assertTrue(self.voice.continuous)
   self.audio.playbackDone.emit();self.tts.result.emit({'pcm':base64.b64encode(tone()).decode(),'sampleRate':16000})
   self.assertEqual(self.voice.state,'relistening');self.assertTrue(wait_for_microphone(self.voice))
   self.assertTrue(self.voice.microphoneActive)
  self.assertEqual(self.audio.started,6)
 def test_two_ptt_turns_cancel_generation_or_playback_without_locking(self):
  for i in range(2):
   self.voice.pressToTalk();self.question();self.voice.release();self.voice.reply('Yanıt')
   if i:self.tts.result.emit({'pcm':base64.b64encode(tone()).decode(),'sampleRate':16000})
   self.voice.interruptSpeech();self.assertEqual(self.voice.state,'idle');self.assertFalse(self.voice.active)
   self.audio.playbackDone.emit();self.assertFalse(self.voice.microphoneActive)
 def test_interrupt_while_thinking_mutes_pending_reply_then_resumes(self):
  self.voice.start(True);self.question();self.voice.interruptSpeech()
  self.assertEqual(self.voice.state,'thinking');self.assertFalse(self.voice.microphoneActive)
  self.voice.reply('Geç yanıt');self.assertFalse(self.tts.requests)
  self.assertTrue(wait_for_microphone(self.voice))
 def test_interruption_clears_pending_cloud_recording_without_sending(self):
  self.voice.preferences.set(sttEngine='openai');self.voice.start(True);self.audio.utterance.emit(tone())
  self.assertEqual(self.voice.state,'stt_permission');self.voice.interruptSpeech()
  self.assertEqual(self.voice._pending_pcm,b'');self.assertTrue(self.voice.continuous)
  self.voice.confirmApiTranscription(True);self.assertFalse(self.voice.api_stt.busy)
 def test_visual_typed_reply_pauses_continuous_input_until_actual_answer(self):
  self.voice.start(True);self.assertTrue(self.voice.microphoneActive)
  self.voice.holdVisualReply()
  self.assertTrue(self.voice.awaiting_reply);self.assertEqual(self.voice.state,'thinking')
  self.assertFalse(self.voice.microphoneActive);self.assertTrue(self.voice.continuous)
  self.audio.utterance.emit(tone());self.stt.result.emit({'text':'late noise'})
  self.assertFalse(self.stt.requests);self.assertEqual(self.voice.state,'thinking')
  self.voice.reply('Ekranda terminal var.',True)
  self.assertEqual(self.voice.state,'synthesizing');self.assertTrue(self.tts.requests)
  self.tts.result.emit({'pcm':base64.b64encode(tone()).decode(),'sampleRate':16000})
  self.audio.playbackDone.emit()
  self.assertTrue(wait_for_microphone(self.voice));self.assertTrue(self.voice.continuous)

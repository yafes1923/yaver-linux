from pathlib import Path
import sys,tempfile,unittest
from unittest.mock import Mock,patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).parent)]
from PySide6.QtCore import QCoreApplication
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.audio.openai_stt import transcribe
from yaver_linux.audio.providers import FasterWhisperSTT
from yaver_linux.credentials import SecretStore
from yaver_linux.preferences import Preferences
from test_voice import FakeAudio,FakeJob,tone

class ConsentTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.p=Preferences(self.tmp.name)
  self.audio=FakeAudio();self.stt=FakeJob();self.voice=VoiceConversation(self.p,audio=self.audio,stt=self.stt,tts=FakeJob())
  self.preflight=patch.object(self.voice,'_preflight');self.preflight.start()
  self.submit=patch.object(self.voice.api_stt,'submit',return_value=True);self.api=self.submit.start()
 def tearDown(self):self.voice.close();self.submit.stop();self.preflight.stop();self.tmp.cleanup()
 def record(self):self.voice.start(True);self.audio.utterance.emit(tone())
 def test_auto_local_failure_cannot_spend_without_per_recording_consent(self):
  self.p.set(sttEngine='auto',sttApiConfigured=True);self.record();self.stt.failed.emit('local failure')
  self.assertEqual(self.voice.state,'stt_permission');self.assertFalse(self.api.called)
  self.voice.confirmApiTranscription(True);self.assertEqual(self.api.call_count,1)
  self.voice.confirmApiTranscription(True);self.assertEqual(self.api.call_count,1)
  self.assertEqual(self.voice._pending_pcm,b'')
 def test_explicit_api_selection_also_requires_consent_and_deny_never_submits(self):
  self.p.set(sttEngine='openai',sttApiConfigured=True);self.record()
  self.assertFalse(self.stt.requests);self.assertFalse(self.api.called)
  self.voice.confirmApiTranscription(False);self.assertFalse(self.api.called)
  self.assertTrue(self.voice.continuous);self.assertTrue(self.voice.canRetry)
  self.assertEqual(self.voice._pending_pcm,b'')
 def test_stopped_recording_cannot_reuse_late_permission(self):
  self.p.set(sttEngine='openai',sttApiConfigured=True);self.record();self.voice.stop()
  self.voice.confirmApiTranscription(True);self.assertFalse(self.api.called)
 def test_paid_adapter_refuses_before_secret_lookup_or_network(self):
  store=Mock();connection=Mock()
  with self.assertRaisesRegex(ValueError,'açık izin'):transcribe(tone(),False,store,connection)
  store.get.assert_not_called();connection.assert_not_called()
 def test_no_key_means_no_network_even_after_consent(self):
  store=Mock();store.get.return_value='';connection=Mock()
  with self.assertRaisesRegex(ValueError,'anahtarı'):transcribe(tone(),True,store,connection)
  connection.assert_not_called()
 def test_api_protocol_fixture_and_remote_error_body_never_reaches_user(self):
  store=Mock();store.get.return_value='test-only-value'
  connection=Mock();reply=connection.return_value.getresponse.return_value
  reply.status=200;reply.read.return_value=b'{"text":"Bitcoin"}'
  self.assertEqual(transcribe(tone(),True,store,connection),'Bitcoin')
  args=connection.return_value.request.call_args
  self.assertEqual(args.args[:2],('POST','/v1/audio/transcriptions'))
  self.assertIn(b'whisper-1',args.kwargs['body'])
  reply.status=429;reply.read.return_value=b'secret remote error'
  with self.assertRaisesRegex(ValueError,'kota') as error:transcribe(tone(),True,store,connection)
  self.assertNotIn('secret',str(error.exception))
 def test_silence_cannot_hallucinate_technical_terms(self):
  model=FasterWhisperSTT();model.model=Mock()
  with patch.object(model,'load'):
   self.assertEqual(model.transcribe(b'\0'*16000,'fixture'),'')
  model.model.transcribe.assert_not_called()

class CredentialTests(unittest.TestCase):
 def test_secret_only_goes_through_stdin_not_command_or_file(self):
  runner=Mock(return_value=Mock(returncode=0,stdout=''));store=SecretStore(runner)
  with patch('yaver_linux.credentials.shutil.which',return_value='/usr/bin/secret-tool'):
   store.store('brave-search','test-only-value')
  args=runner.call_args
  self.assertNotIn('test-only-value',str(args.args));self.assertEqual(args.kwargs['input'],'test-only-value')
 def test_secret_tool_error_is_static_and_never_echoes_remote_details(self):
  runner=Mock(return_value=Mock(returncode=2,stdout='PRIVATE',stderr='PRIVATE'))
  with patch('yaver_linux.credentials.shutil.which',return_value='/usr/bin/secret-tool'):
   with self.assertRaises(ValueError) as error:SecretStore(runner).store('openai-stt','test-only-value')
  self.assertNotIn('PRIVATE',str(error.exception))

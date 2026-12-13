import base64,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).parent)]
from PySide6.QtCore import QCoreApplication
from yaver_linux.controller import Controller
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.actions.management import parse_updates
from yaver_linux.security import Mode,PolicyError
from test_voice import FakeAudio,FakeJob,tone, wait_for_microphone

class DesktopRoutingTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.audio=FakeAudio();self.stt=FakeJob();self.tts=FakeJob()
  with patch('yaver_linux.controller.VoiceConversation',side_effect=lambda p,parent:VoiceConversation(p,parent,audio=self.audio,stt=self.stt,tts=self.tts)):
   self.backend=Controller(Path(self.tmp.name),auto_connect=False)
 def tearDown(self):self.backend.close();self.tmp.cleanup()
 def test_basic_r0_is_automatic_and_correlated_without_model_call(self):
  b=self.backend;b.setMode('Root')
  with patch.object(b.actions.worker,'submit',return_value=True) as submit,patch.object(b.provider,'send') as cloud:
   self.assertTrue(b.sendMessage('CPU ve RAM kullanımını göster'));self.assertTrue(b.busy)
   self.assertEqual(submit.call_args.args[0]['action'],'system.metrics')
   b.actions.worker.result.emit({'id':b.actions.plan.id,'text':'CPU %10, RAM %20'})
   self.assertFalse(b.busy);self.assertIn('CPU %10',b.messages[-1]['text']);cloud.assert_not_called()
 def finish_voice(self):
  self.tts.result.emit({'pcm':base64.b64encode(tone()).decode(),'sampleRate':16000});self.audio.playbackDone.emit();self.assertTrue(wait_for_microphone(self.backend.voice))
 def test_voice_read_and_message_plan_resume_listening_without_leaking_message_context(self):
  b=self.backend;b.setMode('Root')
  with patch.object(b.voice,'_preflight'),patch.object(b.actions.worker,'submit',return_value=True):
   b.voice.start(True);self.audio.utterance.emit(tone());self.stt.result.emit({'text':'CPU ve RAM kullanımını göster'})
   b.actions.worker.result.emit({'id':b.actions.plan.id,'text':'CPU ve RAM ölçüldü.'});self.finish_voice()
   self.assertTrue(b.voice.microphoneActive)
   self.audio.utterance.emit(tone());self.stt.result.emit({'text':"WhatsApp'tan Ahmet'e yarın saat 8'de gel diye yaz"});self.finish_voice()
   self.assertTrue(b.voice.continuous);self.assertTrue(b.voice.microphoneActive)
   self.assertNotIn('yarın saat',str(b._live_context));self.assertFalse(b._turn_recordable)
 def test_garbled_target_and_voice_yes_do_not_approve_or_call_model(self):
  b=self.backend
  with patch.object(b.provider,'send') as cloud:
   self.assertTrue(b.sendMessage("WhatsApp'tan şuna bir şey yaz"));self.assertIn('net değil',b.messages[-1]['text']);cloud.assert_not_called()
   self.assertIsNone(b.desktopTasks.engine.plan)
   with patch.object(b.desktopTasks,'approve') as approve,patch.object(b.actions,'approve') as single:
    b.sendMessage('evet');approve.assert_not_called();single.assert_not_called();cloud.assert_not_called()
 def test_read_store_failure_completes_chat_instead_of_leaving_busy(self):
  b=self.backend;b.setMode('Root');save=b.actions.store.save;calls=[]
  def fail_during_execution(*args):
   calls.append(1)
   if len(calls)==2:raise ValueError('fixture storage failure')
   return save(*args)
  with patch.object(b.actions.store,'save',side_effect=fail_during_execution),patch.object(b.actions.worker,'submit') as submit:
   self.assertTrue(b.sendMessage('CPU ve RAM kullanımını göster'))
   self.assertFalse(b.busy);self.assertFalse(b.actions.busy);submit.assert_not_called()
   self.assertIn('kaydedilemedi',b.messages[-1]['text'])
 def test_normal_update_r2_critical_r3_and_all_real_execution_disabled(self):
  b=self.backend;b.setMode('Root');b.actions.updates=parse_updates('brave 1 -> 2');b.actions.propose('Sistemi güncelle')
  self.assertEqual(b.actions.preview['riskNumber'],2);self.assertFalse(b.actions.canExecute)
  b.actions.updates=parse_updates('linux-cachyos 1 -> 2');b.actions.propose('Sistemi güncelle')
  self.assertEqual(b.actions.preview['riskNumber'],3)
  with self.assertRaises(PolicyError):b.actions.gate.issue(b.actions.plan,Mode.ADVICE)
 def test_model_vision_requires_explicit_modality_and_never_uploads_screen(self):
  from yaver_linux.providers.codex import CodexProvider
  provider=CodexProvider();models=[];provider.modelsChanged.connect(models.append)
  try:
   provider._models({'data':[{'id':'image-model','inputModalities':['text','image','unknown']},{'id':'legacy'}, {'id':'null','inputModalities':None},None]})
   self.assertEqual([m['inputModalities'] for m in models[-1]],[['text','image'],[],[]])
   self.backend._models=models[-1];self.backend._model='legacy';self.assertIn('doğrulanmadı',self.backend.visionStatus)
   self.backend._model='image-model';self.assertIn('girdisi bildiriyor',self.backend.visionStatus)
   self.assertIn('göndermiyor',self.backend.visionStatus)
  finally:provider.close()
 def test_vision_commands_consent_downscale_and_codex_payload(self):
  from PySide6.QtCore import QBuffer,QIODevice
  from PySide6.QtGui import QImage,QColor
  from yaver_linux.actions.portal import vision_intent,prepare_vision_png
  from yaver_linux.providers.codex import CodexProvider
  for cmd in ('Ekranımda ne var?','Bu hatayı incele','Açık pencereye bak','Ekran görüntüsünü yorumla'):
   self.assertTrue(vision_intent(cmd),cmd)
  for bad in ('1. Ekranımda ne var?','Ekranımda ne var; id','Disk kullanımımı göster'):
   self.assertIsNone(vision_intent(bad),bad)
  big=QImage(2400,1800,QImage.Format.Format_RGB32);big.fill(QColor(20,40,70))
  buf=QBuffer();buf.open(QIODevice.OpenModeFlag.WriteOnly);big.save(buf,'PNG');raw_png=bytes(buf.data());buf.close()
  scaled=prepare_vision_png(raw_png,max_side=1280,max_bytes=900_000)
  self.assertLessEqual(scaled['width'],1280);self.assertLessEqual(scaled['height'],1280)
  self.assertTrue(scaled['data_url'].startswith('data:image/png;base64,'))
  b=self.backend;b._authenticated=True
  b._models=[{'id':'legacy','inputModalities':['text']},{'id':'vision','inputModalities':['text','image']}]
  b._model='vision'
  with patch.object(b.provider,'send') as cloud,patch.object(b.desktopTasks.portal,'capture_async',return_value=1) as cap:
   self.assertTrue(b.sendMessage('Ekranımda ne var?'))
   self.assertIn('Sadece Öneri',b.messages[-1]['text']);cap.assert_not_called();cloud.assert_not_called()
   b.setMode('Root');b._model='legacy'
   self.assertTrue(b.sendMessage('Bu hatayı incele'))
   self.assertIn('desteklemiyor',b.messages[-1]['text']);cap.assert_not_called();cloud.assert_not_called()
   b._model='vision'
   self.assertTrue(b.sendMessage('Açık pencereye bak'))
   self.assertIn('Ekran Paylaşımını Aç',b.messages[-1]['text']);cap.assert_not_called();cloud.assert_not_called()
   b.desktopTasks.portal.active=True;b.desktopTasks.portal.generation=1;b._screen_auto_epoch=1
   self.assertTrue(b.sendMessage('Ekranımda ne var?'))
   self.assertTrue(b.busy);b.desktopTasks.portal.captured.emit(1,scaled)
   self.assertFalse(b.visionPending);self.assertFalse(b._turn_recordable)
   cloud.assert_called_once();b._completed('completed');cloud.reset_mock()
   self.assertTrue(b.sendMessage('Bu hatayı incele'))
   b.desktopTasks.portal.captured.emit(1,scaled)
   self.assertFalse(b.visionPending);b.approveVisionSend()
   self.assertFalse(b.visionPending);self.assertEqual(b.visionPreview,'')
   cloud.assert_called_once()
   self.assertTrue(cloud.call_args.kwargs['image_url'].startswith('data:image/png;base64,'))
   b.approveVisionSend();self.assertEqual(cloud.call_count,1)
   b._completed('completed')
  p=CodexProvider();sent=[]
  p.ready=True;p.authenticated=True;p._request=lambda m,params,cb,**kw:(sent.append((m,params)),cb({'thread':{'ephemeral':True,'id':'t1'}}) if m=='thread/start' else None)
  try:
   p.send('Merhaba','vision',image_url=scaled['data_url'])
   self.assertEqual(sent[-1][0],'turn/start')
   self.assertEqual(sent[-1][1]['input'],[{'type':'text','text':'Merhaba'},{'type':'image','url':scaled['data_url']}])
  finally:p.close()

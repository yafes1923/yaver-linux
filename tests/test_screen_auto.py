"""Session-scoped cloud consent and uninterrupted, request-only screen analysis."""
import os,subprocess,sys,tempfile
from pathlib import Path
from unittest.mock import Mock,patch
from test_daily_completion import QtTests
from test_screen_share import png
from yaver_linux.controller import Controller
from yaver_linux.actions.portal import prepare_vision_png,vision_intent
from test_vision_language import QUESTIONS


class AutomaticScreenTests(QtTests):
 def test_production_qml_consent_choices_and_cancellation(self):
  fixture=Path(__file__).parent/'fixtures/screen_consent_ui.py'
  result=subprocess.run([sys.executable,str(fixture)],capture_output=True,text=True,timeout=15,
                        env=dict(os.environ,QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software'))
  self.assertEqual(result.returncode,0,result.stdout+result.stderr)
  self.assertIn('"permission_revoked": true',result.stdout)
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.b=Controller(Path(self.tmp.name));self.addCleanup(self.b.close)
  self.wait(lambda:self.b.memory.ready)
  self.b.preferences.values['spokenReplies']=False
  self.b.setMode('Root');self.b._authenticated=True
  self.b._models=[{'id':'vision','inputModalities':['image','text']}];self.b._model='vision'
  self.portal=self.b.desktopTasks.portal
  self.portal.transport=Mock();self.portal.presence=lambda:True
  self.cloud=patch.object(self.b.provider,'send').start();self.addCleanup(patch.stopall)
  self.capture=patch.object(self.portal,'capture_async',side_effect=lambda:self.portal.generation).start()
 def share(self):
  self.b.startScreenShare();self.assertTrue(self.b.screenPending)
  self.portal.pending=False;self.portal.active=True;self.portal.locked=False
  self.portal.timer.start(120000)
 def frame(self):self.portal.captured.emit(self.portal.generation,prepare_vision_png(png()))
 def test_start_requests_system_permission_without_image_before_valid_grant(self):
  self.portal.transport.begin.assert_not_called();self.assertFalse(self.b.screenAutoAnalyze)
  self.share();self.assertTrue(self.b.screenAutoAnalyze)
  self.capture.assert_not_called();self.cloud.assert_not_called()
  self.assertNotIn('screenAutoAnalyze',self.b.preferences.values)
 def test_typed_question_sends_one_fresh_frame_without_preview_or_foreground(self):
  self.share();self.portal.presence=lambda:False
  with patch.object(self.b.voice,'holdVisualReply') as hold:
   self.assertTrue(self.b.sendMessage('Ekranımda ne görüyorsun?'))
   hold.assert_called_once();self.cloud.assert_not_called();self.frame()
  self.assertFalse(self.b.visionPending);self.assertEqual(self.b.visionPreview,'')
  self.assertTrue(self.b.busy);self.cloud.assert_called_once()
  self.assertTrue(self.cloud.call_args.kwargs['image_url'].startswith('data:image/png;base64,'))
  self.b._delta('Ekranda test penceresi var.');self.b._completed('completed')
  self.assertFalse(self.b.busy)
  self.assertTrue(self.b.sendMessage('Terminaldeki hata ne anlama geliyor?'));self.frame()
  self.assertEqual(self.capture.call_count,2);self.assertEqual(self.cloud.call_count,2)
  self.assertNotIn('data:image',str(self.b.events));self.assertFalse(self.b.memory.conversations)
 def test_single_start_never_creates_a_per_frame_preview(self):
  self.share();self.assertTrue(self.b.screenAutoAnalyze)
  self.b.sendMessage('Ekranımda ne var?');self.frame()
  self.assertFalse(self.b.visionPending)
  self.b.approveVisionSend();self.cloud.assert_called_once()
 def test_stop_revokes_pending_frame_and_restart_does_not_inherit_permission(self):
  self.share();self.b.sendMessage('Ekranımda ne var?');epoch=self.portal.generation
  self.b.stopScreenShare();self.assertFalse(self.b.screenAutoAnalyze);self.assertFalse(self.b.busy)
  self.portal.captured.emit(epoch,prepare_vision_png(png()));self.cloud.assert_not_called()
  self.share();self.cloud.assert_not_called()
  self.b.sendMessage('Ekranımda ne var?');self.frame()
  self.assertFalse(self.b.visionPending);self.cloud.assert_called_once()
 def test_noise_cannot_cancel_voice_visual_turn_but_explicit_stop_can(self):
  self.share();self.b._voice_message('Yaver, şu anda ekranımda ne var?')
  self.assertTrue(self.b.busy);self.assertEqual(self.b.messages[-1]['source'],'voice')
  self.b.voice.awaiting_reply=True
  with patch.object(self.b.voice,'reply') as reply,patch.object(self.b.provider,'cancel') as cancel:
   self.b._voice_message('mikrofondaki belirsiz gürültü')
   self.assertTrue(self.b.busy);self.assertTrue(self.b.voice.awaiting_reply)
   reply.assert_not_called();cancel.assert_not_called()
   self.frame();self.b._voice_message('Yaver, ekran paylaşımını durdur')
   cancel.assert_called();self.assertFalse(self.b.screenAutoAnalyze)
   self.b._delta('GECIKMIS GIZLI KARE');self.assertNotIn('GIZLI',self.b.messages[-1]['text'])
   self.b._completed('completed');self.assertFalse(self.b.busy)
 def test_explicit_cancel_stops_analysis_but_preserves_current_session_consent(self):
  self.share();self.b.sendMessage('Ekranımda ne var?')
  self.b.sendMessage('Görüntü analizini iptal et')
  self.frame();self.cloud.assert_not_called();self.assertFalse(self.b.busy)
  self.assertTrue(self.b.screenAutoAnalyze)
 def test_model_support_and_mode_limits_are_enforced(self):
  self.share();self.b._models[0]['inputModalities']=['text']
  self.b.sendMessage('Ekranımda ne var?');self.capture.assert_not_called();self.cloud.assert_not_called()
  self.assertIn('desteklemiyor',self.b.messages[-1]['text'])
  self.b.setMode('Sadece Öneri');self.assertFalse(self.b.screenAutoAnalyze)
  self.b.startScreenShare();self.assertFalse(self.b.screenPending)
  self.b.sendMessage('Ekranımda ne var?');self.capture.assert_not_called()
 def test_disconnect_and_lock_revoke_consent(self):
  self.share();self.b._authenticated_changed(False);self.assertFalse(self.b.screenAutoAnalyze)
  self.b._authenticated=True;self.portal.stop();self.share()
  self.portal.set_locked(True);self.assertFalse(self.b.screenAutoAnalyze)
 def test_voice_screen_variants_share_the_same_intent(self):
  for text in ('Yaver, şu anda ekranımda ne var?','Şimdi ekranımda ne görüyorsun?','Ekranımda ne var?'):
   self.assertIsNotNone(vision_intent(text),text)
 def test_actual_failed_screen_questions_use_image_route(self):
  self.share()
  for text in ('Evet şu anda ekranımda ne görüyorsun?',
               'Ekranımda ne görüyorsun şu anda?',
               'Şu anda ne görüyorsun?',
               'Evet, Yaver, şu an ekranımda ne görüyorsun?',
               'Şuna bak', 'Buradaki hata ne?', 'Ne görüyorsun?',
               'Bu ekrandaki yazıyı oku', 'Nereye tıklayayım?',
               'Ekranımda ne görüyorsun?'):
   with patch.object(self.b,'_deliver_model') as text_only:
    self.assertTrue(self.b.sendMessage(text),text)
    self.assertIsNotNone(self.b._vision_capture,text)
    self.frame();self.assertFalse(self.b.visionPending)
    self.assertTrue(self.cloud.call_args.kwargs.get('image_url'),text)
    text_only.assert_not_called()
    self.b._completed('completed')
 def test_screen_question_detection_does_not_capture_quoted_or_negative_requests(self):
  for text in ('Ekranımı analiz etme.',
               '“Ekranımda ne görüyorsun?” cümlesini İngilizceye çevir.',
               'Bu cümlede ekranımda ne görüyorsun yazıyor.',
               'Şu anda ne düşünüyorsun?',
               'Ekranımda ne görüyorsun?; rm -rf /tmp/example'):
   self.assertIsNone(vision_intent(text,True),text)
 def test_contextual_requests_need_active_sharing(self):
  for text in ('Şuna bak','Buradaki hata ne?','Ne görüyorsun?','Nereye tıklayayım?'):
   self.assertTrue(vision_intent(text,True),text)
   self.assertIsNone(vision_intent(text,False),text)
 def test_typed_and_voice_start_commands_request_same_portal(self):
  for voice in (False,True):
   self.b._from_voice=voice
   self.b.sendMessage('Ekran Paylaşımını Aç')
   self.assertTrue(self.b.screenPending);self.b.stopScreenShare()
  self.assertEqual(self.portal.transport.begin.call_count,2)
 def test_unrelated_voice_does_not_discard_visual_capture(self):
  self.share();self.b.sendMessage('Ekranımda ne var?')
  with patch.object(self.b.voice,'reply'):
   self.b._voice_message('belirsiz mikrofon sesi')
  self.assertIsNotNone(self.b._vision_capture);self.cloud.assert_not_called()
 def test_catalog_change_during_capture_fails_without_sticking_busy(self):
  self.share();self.b.sendMessage('Ekranımda ne var?');self.b._model='other'
  self.frame();self.assertFalse(self.b.busy);self.cloud.assert_not_called()
  self.assertIn('gönderilmedi',self.b.messages[-1]['text'])
 def test_all_requested_phrases_typed_and_final_stt_bind_to_current_image(self):
  self.share()
  for voice in (False,True):
   for text in QUESTIONS:
    with self.subTest(voice=voice,text=text),patch.object(self.b,'_deliver_model') as text_only:
     previous=self.cloud.call_count
     if voice:self.b._voice_message(text)
     else:self.assertTrue(self.b.sendMessage(text))
     self.assertIsNotNone(self.b._vision_capture)
     self.assertEqual(self.b._vision_capture['query'],text)
     self.assertEqual(self.b.messages[-1]['source'],'voice' if voice else 'typed')
     self.assertEqual(self.cloud.call_count,previous)
     prepared=prepare_vision_png(png())
     self.portal.captured.emit(self.portal.generation,prepared)
     self.assertEqual(self.cloud.call_count,previous+1)
     self.assertEqual(self.cloud.call_args.kwargs['image_url'],prepared['data_url'])
     self.assertEqual(self.cloud.call_args.args[1],'vision')
     self.assertTrue(self.cloud.call_args.args[0].startswith(text))
     text_only.assert_not_called()
     self.b._delta('Sentetik test yanıtı.');self.b._completed('completed')
     self.assertFalse(self.b.busy)
  self.assertEqual(self.capture.call_count,2*len(QUESTIONS))
 def test_normal_conversation_never_acquires_a_frame(self):
  self.share()
  for text in ('Selam, nasılsın?','Bana kısa bir hikâye anlat.',
               'Ekranımda ne var cümlesini İngilizceye çevir.'):
   with self.subTest(text=text),patch.object(self.b,'_deliver_model') as plain:
    self.assertTrue(self.b.sendMessage(text))
    self.capture.assert_not_called();self.cloud.assert_not_called()
    self.wait(lambda:plain.called)
    plain.assert_called_once();self.b._completed('completed')
 def test_explicit_question_without_share_or_after_disconnect_never_calls_model(self):
  for stopped in (False,True):
   if stopped:self.share();self.portal.stop()
   for text in ('Ekranımda ne açık?','Ekranımı kontrol eder misin?',
                'Bu ekrandaki yazıyı oku. Test kodunu aynen söyle.',
                'İyidir benden de. Şu anda ekranımda ne var?'):
    with self.subTest(stopped=stopped,text=text):
     self.assertTrue(self.b.sendMessage(text))
     self.assertIn('Ekran Paylaşımını Aç',self.b.messages[-1]['text'])
     self.capture.assert_not_called();self.cloud.assert_not_called()
     self.assertFalse(self.b.busy)
 def test_capture_failure_and_model_failure_are_not_successes(self):
  from yaver_linux.security import PolicyError
  self.share();self.capture.side_effect=PolicyError('Kare alınamadı.')
  self.b.sendMessage('Ekrana bir bak.')
  self.assertIn('Kare alınamadı',self.b.messages[-1]['text'])
  self.assertFalse(self.b.busy);self.cloud.assert_not_called()
  self.capture.side_effect=lambda:self.portal.generation
  self.b.sendMessage('Ekranımda ne açık?')
  self.portal.captured.emit(self.portal.generation,{'error':'PipeWire karesi alınamadı.'})
  self.assertFalse(self.b.screenActive);self.assertFalse(self.b.busy)
  self.assertIn('PipeWire',self.b.messages[-1]['text']);self.cloud.assert_not_called()
  self.share();self.b.sendMessage('Ekrana bir bak.');self.frame()
  self.b.provider.completed.emit('failed')
  self.b.provider.error.emit('Görsel model bağlantısı kesildi.')
  self.assertFalse(self.b.busy)
  self.assertEqual(self.b.messages[-1]['status'],'Tamamlanamadı')
  self.assertIn('bağlantısı kesildi',self.b.errorMessage)
 def test_each_question_waits_for_a_new_capture_and_rejects_old_generation(self):
  self.share();self.b.sendMessage('Ekrana bir bak.');self.frame()
  old=self.portal.generation;self.b._completed('completed')
  self.b.stopScreenShare();self.share()
  self.b.sendMessage('Burada ne yazıyor?')
  self.portal.captured.emit(old,prepare_vision_png(png()))
  self.assertEqual(self.cloud.call_count,1)
  self.assertIsNotNone(self.b._vision_capture)
  self.frame();self.assertEqual(self.cloud.call_count,2)
  self.assertEqual(self.capture.call_count,2);self.b._completed('completed')

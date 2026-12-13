import base64,json,math,struct,sys,tempfile,unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import Mock,patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).parent)]
from PySide6.QtCore import QCoreApplication
from yaver_linux.answer_policy import local_time_kind,time_answer
from yaver_linux.audio.devices import PcmNormalizer
from yaver_linux.audio.providers import FasterWhisperSTT,speech_summary
from yaver_linux.audio.vad import VoiceDetector,rms
from yaver_linux.network.controller import NetworkTools
from yaver_linux.network.images import ImageService
from yaver_linux.network.image_policy import verified_images
from yaver_linux.network.brave import parse_results
from yaver_linux.controller import Controller
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.preferences import Preferences
from test_voice import FakeAudio,FakeJob,tone

class PcmQualityTests(unittest.TestCase):
 def test_pcm16_mono_is_lossless_across_odd_byte_boundaries(self):
  raw=tone();normal=PcmNormalizer(16000,1,'int16')
  out=b''.join(normal.convert(raw[i:i+137]) for i in range(0,len(raw),137))+normal.flush()
  self.assertEqual(out,raw)
 def test_downsampling_filters_12khz_instead_of_aliasing_into_speech_band(self):
  raw=b''.join(struct.pack('<h',round(12000*math.sin(2*math.pi*12000*i/48000))) for i in range(24000))
  normal=PcmNormalizer(48000,1,'int16');out=normal.convert(raw)+normal.flush()
  self.assertEqual(len(out),16000)
  self.assertLess(rms(out[200:-200]),rms(raw)/100)
 def test_vad_short_pause_preserves_both_speech_parts(self):
  detector=VoiceDetector(silence_ms=1200)
  self.assertIsNone(detector.feed(tone()+b'\0'*28800))
  result=detector.feed(tone()+b'\0'*42000)
  self.assertIsNotNone(result);self.assertGreater(len(result),len(tone())*2)
 def test_quiet_but_audible_speech_is_not_dropped_by_absolute_rms_gate(self):
  raw=b''.join(struct.pack('<h',round(70*math.sin(i*.1))) for i in range(8000))
  self.assertLess(rms(raw),.003)
  engine=FasterWhisperSTT();engine.model=Mock();engine.model.transcribe.return_value=([Mock(text='Palandöken',no_speech_prob=.1,avg_logprob=-.2)],Mock(language='tr'))
  with patch.object(engine,'load'):
   self.assertEqual(engine.transcribe(raw,'fixture'),'Palandöken')
  self.assertEqual(engine.model.transcribe.call_args.kwargs['language'],'tr')
 def test_auto_language_is_explicitly_opt_in(self):
  engine=FasterWhisperSTT();engine.model=Mock();engine.model.transcribe.return_value=([],Mock(language='tr'))
  with patch.object(engine,'load'):engine.transcribe(tone(),'fixture',language='auto')
  self.assertIsNone(engine.model.transcribe.call_args.kwargs['language'])

class AnswerQualityTests(unittest.TestCase):
 def test_date_and_time_are_local_and_turkish(self):
  self.assertEqual(local_time_kind('Bugün ayın kaçı?'),'date')
  self.assertEqual(local_time_kind('Bugün hangi gün?'),'date')
  self.assertEqual(local_time_kind('Saat kaç?'),'time')
  now=datetime(2026,11,3,9,45,tzinfo=timezone.utc)
  self.assertEqual(time_answer('date',now),'3 Kasım 2026 Salı.')
  self.assertEqual(time_answer('time',now),'Saat 12:45 (TSİ).')
  midnight_tr=datetime(2026,11,3,21,0,tzinfo=timezone.utc)
  self.assertEqual(time_answer('date',midnight_tr),'4 Kasım 2026 Çarşamba.')
  self.assertEqual(time_answer(local_time_kind('Dün hangi gündü?'),midnight_tr),'3 Kasım 2026 Salı.')
  self.assertEqual(time_answer(local_time_kind('Yarın ayın kaçı?'),midnight_tr),'5 Kasım 2026 Perşembe.')
 def test_short_but_many_sentences_are_still_limited_to_three(self):
  self.assertEqual(speech_summary('Bir cümle. İkinci cümle. Üçüncü cümle. Dördüncü cümle.'),'Bir cümle. İkinci cümle. Üçüncü cümle.')
 def test_sources_urls_and_machine_timestamps_stay_off_tts(self):
  text='Bitcoin 100 dolar.\nVeri zamanı: 2026-11-03T08:22:30+00:00\nKaynak: https://example.org/api\nErişim: 2026-11-03T09:00:00Z'
  spoken=speech_summary(text);self.assertNotIn('http',spoken);self.assertNotIn('2026',spoken);self.assertNotIn('Erişim',spoken)
 def test_explicit_detail_can_expand(self):
  text='Kısa bir açıklama. '*7
  self.assertGreater(len(speech_summary(text,True)),len(speech_summary(text)))

class ImageAssociationTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def test_normal_web_and_news_thumbnails_are_never_automatic_images(self):
  row={'url':'https://news.example.org/giresun','title':'Giresun hava durumu','thumbnail':{'src':'https://img.example.org/weather.png'}}
  for kind,data in [('web',{'web':{'results':[row]}}),('news',{'results':[row]})]:
   self.assertEqual(parse_results(data,kind)['images'],[])
 def test_matching_source_and_query_need_actual_page_image_reference(self):
  image={'source_url':'https://example.org/kde','image_url':'https://img.example.org/kde.png','title':'KDE masaüstü'}
  hit={'url':image['source_url'],'title':'KDE Plasma'}
  reader=Mock(return_value={'title':'KDE Plasma','text':'KDE masaüstü','image_urls':[image['image_url']]})
  self.assertEqual(len(verified_images('KDE görsel ara',[image],[hit],reader)),1)
  reader.return_value['image_urls']=[]
  self.assertEqual(verified_images('KDE görsel ara',[image],[hit],reader),[])
 def test_unrelated_giresun_image_is_rejected_for_date_or_other_query(self):
  image={'source_url':'https://example.org/weather','image_url':'https://img.example.org/giresun.png','title':'Giresun hava durumu'}
  hit={'url':image['source_url'],'title':image['title']};reader=Mock()
  self.assertEqual(verified_images('KDE görsel ara',[image],[hit],reader),[]);reader.assert_not_called()
 def test_unreadable_source_is_silently_omitted(self):
  image={'source_url':'https://example.org/kde','image_url':'https://img.example.org/kde.png','title':'KDE'}
  self.assertEqual(verified_images('KDE görsel ara',[image],[{'url':image['source_url'],'title':'KDE'}],Mock(side_effect=OSError())),[])
 def test_shared_weather_words_cannot_match_the_wrong_city(self):
  image={'source_url':'https://example.org/giresun','image_url':'https://img.example.org/giresun.png','title':'Giresun hava durumu'}
  hit={'url':image['source_url'],'title':image['title']};reader=Mock()
  self.assertEqual(verified_images('Erzurum hava durumu görsel ara',[image],[hit],reader),[])
  reader.assert_not_called()
 def test_requested_photo_suffix_is_not_a_subject_keyword(self):
  image={'source_url':'https://example.org/palandoken','image_url':'https://img.example.org/palandoken.png','title':'Palandöken'}
  page={'title':'Palandöken','text':'Palandöken dağı','image_urls':[image['image_url']]}
  self.assertEqual(len(verified_images("Palandöken'in fotoğraflarını göster",[image],[{'url':image['source_url'],'title':'Palandöken'}],Mock(return_value=page))),1)
 def test_same_url_late_image_from_old_request_cannot_replace_new_preview(self):
  job=FakeJob();service=ImageService(worker=job);events=[];service.ready.connect(lambda *args:events.append(args))
  url='https://img.example.org/picture.jpg'
  try:
   service.resolve(url,'old');service.invalidate();service.resolve(url,'new')
   job.result.emit({'url':url,'request_id':'old','data':'data:image/jpeg;base64,AAA'})
   self.assertFalse(events)
   job.result.emit({'url':url,'request_id':'new','data':'data:image/jpeg;base64,BBB'})
   self.assertEqual(events[-1][1]['request_id'],'new')
  finally:service.close()
 def test_old_network_response_with_same_query_is_discarded(self):
  job=FakeJob();tools=NetworkTools(worker=job);received=[];tools.answer.connect(received.append)
  tools.context={'conversation_id':'A','turn_id':'one'};tools.search('KDE');old=dict(tools._request_context)
  tools.cancel();tools.context={'conversation_id':'A','turn_id':'two'};tools.search('KDE');new=dict(tools._request_context)
  job.result.emit(dict(text='old',sources=[],**old));self.assertFalse(received)
  job.result.emit(dict(text='new',sources=[],**new));self.assertEqual(received[-1]['text'],'new')
  tools.cancel()
 def test_date_does_not_search_show_images_or_accept_previous_conversation_result(self):
  with tempfile.TemporaryDirectory() as folder:
   backend=Controller(Path(folder),auto_connect=False)
   try:
    with patch.object(backend.network.worker,'submit') as web,patch.object(backend.voice,'reply'):
     self.assertTrue(backend.sendMessage('Bugün ayın kaçı?'));web.assert_not_called()
     self.assertEqual(backend.messages[-1]['images'],[]);self.assertEqual(backend.messages[-1]['sources'],[])
     before=list(backend.messages)
     backend._network_answer({'conversation_id':'old','turn_id':'old','text':'Giresun','images':[{}],'sources':[]})
     self.assertEqual(backend.messages,before)
   finally:backend.close()

class LocalFallbackTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def test_failure_retries_previous_local_model_once_without_paid_api(self):
  with tempfile.TemporaryDirectory() as folder:
   prefs=Preferences(folder);prefs.set(sttModel='turbo',sttFallbackModel='old-base')
   audio,job=FakeAudio(),FakeJob();voice=VoiceConversation(prefs,audio=audio,stt=job,tts=FakeJob())
   try:
    with patch.object(voice,'_preflight'),patch('yaver_linux.audio.conversation.stt_files'),patch.object(voice.api_stt,'submit') as paid:
     voice.start(True);audio.utterance.emit(tone());job.failed.emit('Turbo failed')
     self.assertEqual(job.requests[-1]['model'],'old-base');self.assertEqual(len(job.requests),2)
     job.failed.emit('Base failed');self.assertEqual(len(job.requests),2);paid.assert_not_called()
     self.assertTrue(voice.canRetry)
   finally:voice.close()

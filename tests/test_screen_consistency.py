"""Visual conversation scope must outlive background summary freshness."""
from unittest.mock import patch
import json
from test_daily_completion import QtTests
import test_screen_auto as auto
from test_screen_watch import frame


class ConsistencyTests(QtTests):
    setUp=auto.AutomaticScreenTests.setUp
    share=auto.AutomaticScreenTests.share

    def answer(self,query='Hangi sayfa açık?',answer='ALFA sayfası açık.',color='red'):
        self.b.sendMessage(query)
        self.portal.captured.emit(self.portal.generation,frame(color))
        self.b._delta(answer);self.b._completed('completed')

    def test_expired_observation_does_not_turn_screen_followup_into_blind_text(self):
        self.share();self.answer()
        self.b._screen_watch.last_seen=0
        with patch.object(self.b,'_deliver_model') as blind:
            self.b.sendMessage('Peki şimdi neredeyim?')
            self.assertIsNotNone(self.b._vision_capture)
            self.portal.captured.emit(self.portal.generation,frame('blue'))
            self.assertEqual(self.cloud.call_args.kwargs['image_url'],frame('blue')['data_url'])
            blind.assert_not_called()

    def test_successful_user_image_answer_updates_observation_and_visual_dialogue(self):
        self.share();self.answer()
        self.assertIn('ALFA',self.b._screen_watch.summary)
        self.assertTrue(self.b._visual_topic_valid())

    def test_followup_during_background_cancellation_still_requests_its_own_new_frame(self):
        self.share();self.answer()
        self.b._watch_background=True
        self.b._watch_token=(self.portal.generation,self.b._model,self.b._mode)
        self.b._screen_watch.sending=True
        with patch.object(self.b.provider,'cancel') as cancel:
            self.b.sendMessage('Peki şimdi neredeyim?');cancel.assert_called_once()
            self.b._completed('interrupted');self.b._watch_resume_question()
        self.assertIsNotNone(self.b._vision_capture)
        self.portal.captured.emit(self.portal.generation,frame('blue'))
        self.assertTrue(self.cloud.call_args.kwargs['image_url'])

    def test_page_change_and_followup_never_reuses_previous_image(self):
        self.share();self.answer()
        for text in ('Bu sayfa ne?', 'Burayı anlat', 'Şimdi ne açtım?', 'Bu sayfa hakkında bilgi ver.'):
            with self.subTest(text=text):
                count=self.cloud.call_count
                self.assertTrue(self.b.sendMessage(text));self.assertIsNotNone(self.b._vision_capture)
                self.assertEqual(self.cloud.call_count,count)
                self.portal.captured.emit(self.portal.generation,frame('blue'))
                self.assertEqual(self.cloud.call_count,count+1)
                self.assertEqual(self.cloud.call_args.kwargs['image_url'],frame('blue')['data_url'])
                self.b._delta('BETA sayfası açık.');self.b._completed('completed')

    def test_ten_followups_preserve_dialogue_scope_but_each_binds_new_pixels(self):
        self.share();self.answer()
        for i in range(10):
            query=('Peki şimdi neredeyim?','Bu sayfa ne?','Burayı anlat','Şimdi ne açtım?','Bu sayfa hakkında bilgi ver.')[i%5]
            color='blue' if i%2 else 'green'
            self.b._screen_watch.last_seen=0
            if i%2:self.b._voice_message(query)
            else:self.b.sendMessage(query)
            self.assertIsNotNone(self.b._vision_capture)
            self.portal.captured.emit(self.portal.generation,frame(color))
            self.assertEqual(self.cloud.call_args.kwargs['image_url'],frame(color)['data_url'])
            self.assertIn('YENİ görüntü önceliklidir',self.cloud.call_args.args[0])
            self.b._delta('BETA sayfası açık.');self.b._completed('completed')
        self.assertEqual(self.cloud.call_count,11)

    def test_stop_or_new_conversation_clears_private_visual_dialogue(self):
        self.share();self.answer(answer='PRIVATE SCREEN CONTENT')
        self.b.clearConversation()
        self.assertFalse(self.b._visual_topic_valid());self.assertIsNone(self.b._visual_dialogue)
        self.answer();self.b.stopScreenShare()
        self.assertIsNone(self.b._visual_dialogue);self.assertFalse(self.b._visual_topic_valid())
        self.b.sendMessage('Ekranımda ne var?')
        self.assertIn('Ekran Paylaşımını Aç',self.b.messages[-1]['text'])

    def test_failed_or_cancelled_analysis_does_not_commit_partial_context(self):
        self.share();self.answer()
        for status in ('failed','interrupted'):
            self.b.sendMessage('Peki şimdi neredeyim?')
            self.portal.captured.emit(self.portal.generation,frame('blue'))
            self.b._delta('PRIVATE PARTIAL');self.b._completed(status)
            self.assertNotIn('PARTIAL',self.b._screen_watch.summary)
            self.assertNotIn('PARTIAL',self.b._visual_dialogue['answer'])
            self.assertTrue(self.b._visual_topic_valid())

    def test_greetings_and_explicit_physical_location_do_not_get_images(self):
        self.share();self.answer()
        for query in ('Selam, nasılsın?','GPS konumum nerede?','Şimdi ne düşünüyorsun?','Şimdi nasılsın?'):
            before=self.capture.call_count
            with patch.object(self.b,'_deliver_model') as plain:
                self.b.sendMessage(query);self.wait(lambda:plain.called)
                self.assertEqual(self.capture.call_count,before)
                self.b._completed('completed')

    def test_visual_followup_uses_dialogue_referents_without_a_noun_or_verb_whitelist(self):
        self.share();self.answer()
        for query in ('Bu forumun amacı nedir?', 'Buradaki karakterlerin özellikleri neler?',
                      'Bununla ne yapılır?', 'Bunu değerlendirebilir misin?',
                      'Şimdi ne yaptım?', 'Şimdi ne açtın?', 'Bu neden böyle görünüyor?'):
            with self.subTest(query=query):
                self.b.sendMessage(query);self.assertIsNotNone(self.b._vision_capture)
                self.portal.captured.emit(self.portal.generation,frame('green'))
                self.b._delta('Güncel BETA görüntüsü.');self.b._completed('completed')

    def test_informal_misspelled_and_elliptic_screen_questions(self):
        self.share();self.answer()
        for query in ('jarvis bi baksana nerdeyim şuan','bu neyin nesi ya',
                      'burayı bi anlatsana','simdi ne acmisim ben',
                      'şu ekrandakini açıklar mısın','burdaki şeyi anlatırmısın',
                      'tarayıcıda açtıgım sey ne','peki burda yazanları okurmusun',
                      'dönüp dolaşıp hangi sayfaya geldik','ne açmışım ben'):
            with self.subTest(query=query):
                self.b.sendMessage(query);self.assertIsNotNone(self.b._vision_capture)
                self.portal.captured.emit(self.portal.generation,frame('blue'))
                self.b._delta('Güncel görünüm.');self.b._completed('completed')

    def test_explicit_network_topic_still_goes_to_existing_network_tool(self):
        self.share();self.answer()
        previous=self.capture.call_count
        with patch.object(self.b._network,'market') as market:
            self.b.sendMessage('Şimdi Bitcoin kaç dolar?')
            market.assert_called_once();self.assertEqual(self.capture.call_count,previous)
            self.b._completed('completed')

    def test_metadata_records_route_ages_rpc_input_and_wait_without_private_content(self):
        self.share();self.answer(answer='PRIVATE SCREEN CONTENT')
        self.b._watch_background=True;self.b._watch_token=(self.portal.generation,self.b._model,self.b._mode)
        self.b.sendMessage('Peki şimdi neredeyim?')
        self.b._completed('interrupted');self.b._watch_resume_question()
        self.portal.captured.emit(self.portal.generation,frame('blue'))
        self.b.provider.inputSubmitted.emit({'image':True})
        self.b._delta('BETA');self.b._completed('completed')
        rows=[json.loads(e['detail']) for e in self.b.events if e['kind']=='ekran_tanı']
        rpc=next(r for r in rows if r['stage']=='model_input')
        self.assertEqual(rpc['route'],'visual');self.assertTrue(rpc['image_included'])
        self.assertTrue(rpc['waited_for_background']);self.assertIsNotNone(rpc['last_frame_age_ms'])
        self.assertIsNotNone(rpc['last_analysis_age_ms'])
        related=[r for r in rows if r.get('request_id')==rpc['request_id']]
        self.assertTrue(any(r['stage']=='deferred' for r in related))
        self.assertTrue(any(r['stage']=='completed' and r['image_included'] for r in related))
        self.assertNotIn('PRIVATE',str(rows));self.assertNotIn('data:image',str(rows))

import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import json
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import QCoreApplication, QUrl
from yaver_linux.preferences import Preferences
from yaver_linux.network.providers import DEFAULT_SEARCH_ENDPOINT, VERIFIED_PUBLIC_PROVIDERS
from yaver_linux.network.web import api_results
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.audio.models import stt_files, tts_files, STT_FILES, discover_models
from yaver_linux.audio.providers import FasterWhisperSTT
from yaver_linux.intents import network_intent
from test_voice import FakeAudio, FakeJob


class Phase32Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app=QCoreApplication.instance() or QCoreApplication([])

    def test_public_default_without_overwriting_existing_custom_choice(self):
        with tempfile.TemporaryDirectory() as directory:
            preferences=Preferences(directory)
            self.assertEqual(preferences.values['searchEndpoint'],DEFAULT_SEARCH_ENDPOINT)
            self.assertEqual(DEFAULT_SEARCH_ENDPOINT,'')
            self.assertTrue(VERIFIED_PUBLIC_PROVIDERS)
            preferences.set(searchEndpoint='https://custom.example.org/search',addressName='Fixture')
            reloaded=Preferences(directory)
            self.assertEqual(reloaded.values['searchEndpoint'],'https://custom.example.org/search')
            self.assertEqual(reloaded.values['addressName'],'Fixture')
            preferences.set(searchEndpoint='')
            self.assertEqual(Preferences(directory).values['searchEndpoint'],DEFAULT_SEARCH_ENDPOINT)

    def test_html_and_redirects_are_never_accepted_as_search_json(self):
        fixture=json.dumps({'results':[{'url':'https://docs.example.org/a','title':'Fixture'}]}).encode()
        for status,mime in ((200,'text/html'),(302,'application/json'),(202,'text/html'),(200,'')):
            with self.subTest(status=status,mime=mime),self.assertRaises(ValueError):
                api_results('fixture','https://search.example.org/search',fetch=lambda _: (status,{'content-type':mime},fixture))
        self.assertEqual(len(api_results('fixture','https://search.example.org/search',fetch=lambda _: (200,{'content-type':'application/json; charset=utf-8'},fixture))),1)

    def test_explicit_web_search_and_arbitrary_technical_research(self):
        for question in ('/ara hava yolu şirketleri','/ara herhangi bir konu',"AMD'nin en son sürücü gelişmeleri neler?",
                         "CachyOS'ta belirli bir hatanın çözümü nedir?",'Bir yazılımın son sürümü nedir?'):
            self.assertEqual(network_intent(question)[0],'search',question)
        self.assertEqual(network_intent('Hava durumu nasıl?')[0],'weather')
        self.assertIsNone(network_intent('Bilgisayarımı nasıl güncellerim?')) # local distro verification route

    def test_incomplete_whisper_cannot_trigger_sdk_tokenizer_download(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'model.bin').write_bytes(b'fixture')
            with patch.dict(sys.modules,{'faster_whisper':None}):
                with self.assertRaisesRegex(ValueError,'tokenizer.json'):
                    FasterWhisperSTT().transcribe(b'fixture',str(root))
            for name in STT_FILES: (root/name).write_bytes(b'fixture')
            self.assertEqual(stt_files(str(root)),root)
            (root/'tokenizer.json').write_bytes(b'')
            with self.assertRaises(ValueError): stt_files(str(root))

    def test_tts_language_and_bounded_config_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            voice=Path(directory)/'fixture.onnx'; voice.write_bytes(b'fixture')
            config=Path(str(voice)+'.json')
            config.write_text(json.dumps({'language':{'code':'en_US'}}))
            with self.assertRaises(ValueError): tts_files(str(voice))
            config.write_text(json.dumps({'language':{'code':'tr_TR'}}))
            self.assertEqual(tts_files(str(voice)),voice)
            config.write_bytes(b' '*65537)
            with self.assertRaises(ValueError): tts_files(str(voice))

    def test_missing_assets_disable_voice_actions_without_opening_microphone(self):
        with tempfile.TemporaryDirectory() as directory:
            preferences=Preferences(directory); audio=FakeAudio()
            # Isolate both TTS paths from a developer's installed Pocket/Piper assets.
            preferences.set(sttModel=str(Path(directory)/'absent-stt'),ttsModel=str(Path(directory)/'absent-tts.onnx'),
                            pocketPython=str(Path(directory)/'absent-pocket'))
            voice=VoiceConversation(preferences,audio=audio,stt=FakeJob(),tts=FakeJob())
            try:
                voice.checkModels()
                self.assertFalse(voice.canRecord); self.assertFalse(voice.canPreview)
                self.assertIn('STT:',voice.setupStatus); self.assertIn('TTS:',voice.setupStatus)
                voice.start(False)
                self.assertEqual(audio.started,0)
                self.assertEqual(voice.localModelPath('https://private.example.org/model'),'')
                self.assertEqual(voice.localModelPath(QUrl.fromLocalFile('/tmp/fixture with space.onnx').toString()),'/tmp/fixture with space.onnx')
            finally: voice.close()

    def test_independent_asset_status_does_not_claim_model_loaded(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); stt=root/'base'; stt.mkdir()
            for name in STT_FILES: (stt/name).write_bytes(b'fixture')
            prefs=Preferences(root); prefs.set(sttModel=str(stt),spokenReplies=False,
                                               ttsModel=str(root/'absent-tts.onnx'),pocketPython=str(root/'absent-pocket'))
            voice=VoiceConversation(prefs,audio=FakeAudio(),stt=FakeJob(),tts=FakeJob())
            try:
                with patch('yaver_linux.audio.conversation.importlib.util.find_spec',return_value=object()): voice.checkModels()
                self.assertTrue(voice.canRecord); self.assertFalse(voice.canPreview)
                self.assertIn('yükleme/kalite testi bekliyor',voice.setupStatus)
                voice.preferences.set(spokenReplies=True)
                self.assertFalse(voice.canRecord)
            finally: voice.close()

    def test_source_open_dispatch_preserves_exact_https_url_and_rejects_unsafe_urls(self):
        from yaver_linux.controller import Controller
        with tempfile.TemporaryDirectory() as directory:
            controller=Controller(Path(directory))
            try:
                with patch('yaver_linux.controller.QDesktopServices.openUrl',return_value=True) as open_url:
                    controller.openSource('https://docs.kernel.org/')
                    self.assertEqual(open_url.call_args.args[0].toString(),'https://docs.kernel.org/')
                    for url in ('file:///tmp/private','https://127.0.0.1/','https://x.example.org/?token=private'):
                        controller.openSource(url)
                    self.assertEqual(open_url.call_count,1)
            finally: controller.close()

    def test_known_local_and_hf_cache_discovery_never_needs_network_or_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); cache=root/'hub/models--Systran--faster-whisper-base'
            revision='a'*40; snapshot=cache/'snapshots'/revision; snapshot.mkdir(parents=True)
            (cache/'refs').mkdir(); (cache/'refs/main').write_text(revision)
            for name in STT_FILES: (snapshot/name).write_bytes(b'fixture')
            voice=root/'data/piper/tr_TR-dfki-medium.onnx'; voice.parent.mkdir(parents=True); voice.write_bytes(b'fixture')
            Path(str(voice)+'.json').write_text(json.dumps({'language':{'code':'tr_TR'}}))
            found=discover_models(root/'models',root/'data',root/'hub')
            self.assertEqual(found['sttModel'],str(snapshot)); self.assertEqual(found['ttsModel'],str(voice))
            (snapshot/'tokenizer.json').unlink() # generated fixture, never user data
            self.assertNotIn('sttModel',discover_models(root/'models',root/'data',root/'hub'))

    def test_malformed_result_url_is_skipped_and_http_page_failure_keeps_search_evidence(self):
        import http.client
        from yaver_linux.network.web import research
        raw=json.dumps({'results':[{'url':None},{'url':'https://news.example.org/a','title':'Fixture'}]}).encode()
        results=api_results('fixture','https://search.example.org/search',fetch=lambda _:(200,{'content-type':'application/json'},raw))
        self.assertEqual(len(results),1)
        with patch('yaver_linux.network.web.read_page',side_effect=http.client.RemoteDisconnected()):
            result=research('fixture','https://search.example.org/search',api=lambda *_:results,
                            reader=lambda _: (_ for _ in ()).throw(http.client.RemoteDisconnected()))
        self.assertTrue(result['evidence'][0]['snippet_only'])

    def test_note_and_history_survive_controller_restart_in_isolated_data(self):
        import time
        from PySide6.QtTest import QTest
        from yaver_linux.controller import Controller
        def wait_for(predicate):
            deadline=time.monotonic()+3
            while not predicate() and time.monotonic()<deadline: QTest.qWait(10)
            self.assertTrue(predicate())
        with tempfile.TemporaryDirectory() as directory:
            controller=Controller(Path(directory))
            try:
                wait_for(lambda: controller.memory.ready and not controller.memory.busy)
                self.assertTrue(controller.sendMessage('Yaver, Faz 3.2 test tercihini hatırla.'))
                wait_for(lambda: not controller.busy and not controller.memory.busy)
                self.assertEqual(len(controller.memory.memories),1)
            finally: controller.close()
            controller=Controller(Path(directory))
            try:
                wait_for(lambda: controller.memory.ready and not controller.memory.busy)
                self.assertIn('Faz 3.2',controller.memory.memories[0]['text'])
                self.assertEqual(len(controller.memory.conversations),1)
                controller.openConversation(controller.memory.conversations[0]['id'])
                wait_for(lambda: not controller.busy and not controller.memory.busy)
                self.assertEqual(len(controller.messages),2)
            finally: controller.close()

    def test_ptt_transcript_web_route_and_spoken_answer_with_fake_audio_engines(self):
        import base64
        from yaver_linux.controller import Controller
        from test_voice import tone
        with tempfile.TemporaryDirectory() as directory:
            controller=Controller(Path(directory)); controller.voice.close()
            audio=FakeAudio(); stt=FakeJob(); tts=FakeJob()
            voice=VoiceConversation(controller.preferences,parent=controller,audio=audio,stt=stt,tts=tts)
            controller._voice=voice; voice.message.connect(controller._voice_message)
            try:
                with patch.object(voice,'_preflight'),patch.object(controller.network.worker,'submit',return_value=True) as web:
                    voice.start(False); audio.pcm.emit(tone()); voice.release()
                    self.assertEqual(stt.requests[-1]['op'],'stt'); self.assertFalse(voice.microphoneActive)
                    stt.result.emit({'text':'Bugün Linux dünyasında neler oldu?'})
                    self.assertEqual(web.call_args.args[0]['op'],'news')
                    self.assertEqual(web.call_args.args[0]['research_plan']['news_scope'],'linux')
                    self.assertEqual(controller.messages[0]['source'],'voice')
                    controller.network.worker.result.emit(dict({'text':'Deneme kaynağıyla sınama yanıtı.','sources':[]},**controller.network._request_context))
                    self.assertEqual(tts.requests[-1]['op'],'tts')
                    tts.result.emit({'pcm':base64.b64encode(tone()).decode(),'sampleRate':16000})
                    self.assertEqual(voice.state,'speaking'); self.assertTrue(audio.played)
                    audio.playbackDone.emit()
                    self.assertFalse(voice.active); self.assertFalse(voice.microphoneActive)
            finally: controller.close()

    def test_real_speech_worker_reports_two_missing_asset_errors_without_hanging(self):
        import os
        import subprocess
        with tempfile.TemporaryDirectory() as directory:
            payload=[{'op':'stt','model':str(Path(directory)/'missing-whisper'),'pcm':'AAA='},
                     {'op':'tts','model':str(Path(directory)/'missing.onnx'),'text':'Merhaba'}]
            env=os.environ.copy(); env['PYTHONPATH']=str(Path(__file__).resolve().parents[1]/'src')
            result=subprocess.run([sys.executable,'-m','yaver_linux.audio.worker'],
                                  input=''.join(json.dumps(row)+'\n' for row in payload),
                                  text=True,capture_output=True,env=env,timeout=3)
            self.assertEqual(result.returncode,0,result.stderr)
            replies=[json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual(len(replies),2)
            self.assertTrue(all(row.get('error') for row in replies))
            self.assertNotIn(directory,result.stdout)


if __name__=='__main__': unittest.main()

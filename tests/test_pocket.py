import base64
from pathlib import Path
import sys,tempfile,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).parent)]
from PySide6.QtCore import QCoreApplication
from yaver_linux.audio.synthesis import SpeechSynthesis,PocketJob
from yaver_linux.audio.pocket import assets
from yaver_linux.preferences import Preferences
from test_voice import FakeJob

class Job(FakeJob):
    def __init__(self): super().__init__();self.busy=False;self.command=[]
    def submit(self,data,**kwargs): self.busy=True;return super().submit(data,**kwargs)
    def cancel(self): self.busy=False;super().cancel()
    def shutdown(self): self.cancel()

class PocketTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app=QCoreApplication.instance() or QCoreApplication([])
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.prefs=Preferences(self.tmp.name)
        self.pocket=Job();self.piper=Job();self.tts=SpeechSynthesis(self.prefs,pocket=self.pocket,piper=self.piper)
        self.results=[];self.tts.result.connect(self.results.append)
        self.asset_patch=patch('yaver_linux.audio.synthesis.assets',return_value=('/python312','/cached'))
        self.asset_patch.start()
    def tearDown(self): self.tts.close();self.asset_patch.stop();self.tmp.cleanup()
    def request(self): self.tts.submit({'op':'tts','text':'Merhaba','model':'piper.onnx','speed':1})
    def test_default_male_voice_and_no_invalid_emotion_parameter(self):
        self.request()
        self.assertEqual(self.prefs.values['ttsEngine'],'pocket')
        request=self.pocket.requests[-1]
        self.assertEqual(request['voice'],'male_1');self.assertNotIn('emotion',request)
        self.assertEqual(self.pocket.command[0],'/python312')
    def test_piper_fallback_during_cooldown_and_late_pocket_reply_is_ignored(self):
        self.request();self.pocket.failed.emit('failure')
        self.assertEqual(len(self.piper.requests),1)
        self.pocket.result.emit({'pcm':'stale'})
        self.assertFalse(self.results)
        self.piper.result.emit({'pcm':'good','sampleRate':22050})
        self.assertEqual(self.results[0]['engine'],'piper')
        self.request();self.assertEqual(len(self.pocket.requests),1)
        self.assertEqual(len(self.piper.requests),2)
    def test_cancel_discards_late_completion_without_starting_fallback(self):
        self.request();self.tts.cancel()
        self.pocket.result.emit({'pcm':'stale'});self.pocket.failed.emit('late')
        self.assertFalse(self.results);self.assertFalse(self.piper.requests)
    def test_idle_piper_model_is_kept_warm_until_explicit_close(self):
        self.prefs.set(ttsEngine='piper');self.request()
        self.piper.busy=False;self.piper.result.emit({'pcm':'good'})
        before=self.piper.cancelled;self.tts.cancel()
        self.assertEqual(self.piper.cancelled,before)
    def test_missing_cache_does_not_download_and_falls_back(self):
        self.asset_patch.stop()
        with patch('yaver_linux.audio.synthesis.assets',side_effect=ValueError('missing')):
            self.request()
        self.asset_patch.start()
        self.assertFalse(self.pocket.requests);self.assertEqual(len(self.piper.requests),1)
    def test_cache_validation_never_substitutes_remote_repository(self):
        with self.assertRaises(ValueError): assets({'pocketPython':sys.executable,'pocketModel':'nonexistent-repo','pocketVoice':'male_1'})
    def test_cancelled_pocket_request_cannot_consume_next_request_reply(self):
        job=PocketJob()
        try:
            job.identity=2;job.busy=True
            from unittest.mock import Mock
            fake=Mock();fake.readAllStandardOutput.return_value=b'{"id":1,"pcm":"stale"}\n{"id":2,"pcm":"fresh"}\n'
            original=job.process;job.process=fake
            seen=[];job.result.connect(seen.append);job._read()
            self.assertEqual(seen,[{'id':2,'pcm':'fresh'}])
            job.process=original
        finally: job.shutdown()
    def test_failed_worker_restarts_after_cooldown_and_success_restores_pocket(self):
        now=[0];self.tts.clock=lambda:now[0]
        self.request();self.pocket.failed.emit('crashed')
        self.piper.busy=False;self.piper.result.emit({'pcm':'fallback'})
        now[0]=31;self.request()
        self.assertEqual(len(self.pocket.requests),2)
        self.pocket.busy=False;self.pocket.result.emit({'pcm':'recovered'})
        self.assertEqual(self.results[-1]['pcm'],'recovered');self.assertEqual(self.tts.engine,'pocket')
    def test_repeated_crashes_have_at_most_two_automatic_restarts(self):
        now=[0];self.tts.clock=lambda:now[0]
        for i in range(5):
            self.request()
            if self.tts.engine=='pocket':self.pocket.failed.emit('crashed')
            self.piper.busy=False;self.piper.result.emit({'pcm':'fallback'})
            now[0]+=31
        self.assertEqual(len(self.pocket.requests),3)
        self.assertEqual(len(self.piper.requests),5)
    def test_busy_piper_is_a_visible_failure_not_a_stranded_request(self):
        self.prefs.set(ttsEngine='piper');failures=[];self.tts.failed.connect(failures.append)
        with patch.object(self.piper,'submit',return_value=False):self.request()
        self.assertFalse(self.tts.busy);self.assertTrue(failures)

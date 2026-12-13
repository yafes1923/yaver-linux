"""Qt enum namespaces, zero-argument slots, bounded completion and recovery."""
import base64
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import Mock
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).parent)]
from PySide6.QtCore import QBuffer, QCoreApplication, QIODevice, QObject, Signal
from PySide6.QtTest import QTest
from PySide6.QtMultimedia import QAudio
try:
    from PySide6.QtMultimedia import QtAudio
except ImportError:
    QtAudio=QAudio
from yaver_linux.audio.devices import AudioDevices
from yaver_linux.audio.process import AudioProcess
import test_voice_session
from test_voice import tone


class AudioCompletionTests(unittest.TestCase):
    def setUp(self):
        self.audio=AudioDevices()
        self.done=[]; self.errors=[]
        self.audio.playbackDone.connect(lambda:self.done.append(True))
        self.audio.failed.connect(self.errors.append)
        self.sink=Mock()
        self.sink.error.return_value=QtAudio.Error.NoError
        self.sink.state.return_value=QtAudio.State.ActiveState
        self.audio.sink=self.sink
        self.audio.output_buffer=QBuffer(self.audio)
        self.audio.output_buffer.setData(b'\0'*100)
        self.audio.output_buffer.open(QIODevice.OpenModeFlag.ReadOnly)

    def tearDown(self): self.audio.close()

    def test_active_native_enum_is_not_misclassified_as_audio_error(self):
        self.audio._inspect_output()
        self.assertEqual(self.errors,[])
        self.assertIs(self.audio.sink,self.sink)

    def test_real_buffer_end_and_native_idle_complete_exactly_once(self):
        self.sink.state.return_value=QtAudio.State.IdleState
        self.audio._inspect_output()
        self.assertFalse(self.done)  # Idle before PCM is consumed is not success.
        self.audio.output_buffer.readAll()
        self.audio._inspect_output(); self.audio._inspect_output()
        self.assertEqual(self.done,[True])
        self.assertEqual(self.errors,[])
        self.assertIsNone(self.audio.sink)
        self.sink.stop.assert_called_once()
        self.sink.reset.assert_not_called()

    def test_manual_stop_discards_native_buffer_without_drain_or_completion(self):
        self.audio.playback_pcm=b'pending audio'
        self.audio.stop_output()
        self.sink.reset.assert_called_once()
        self.sink.stop.assert_not_called()
        self.assertEqual(self.audio.playback_pcm,b'')
        self.assertIsNone(self.audio.output_buffer)
        self.assertFalse(self.done)

    def test_polling_completes_if_backend_state_signal_is_missing(self):
        self.sink.state.return_value=QtAudio.State.IdleState
        self.audio.output_buffer.readAll()
        self.audio._meter()
        self.assertEqual(self.done,[True])

    def test_timeout_pauses_instead_of_faking_playback_completion(self):
        self.audio.playback_deadline=time.monotonic()-1
        self.audio._meter()
        self.assertFalse(self.done)
        self.assertEqual(len(self.errors),1)
        self.assertIn('Yeniden dene',self.errors[0])
        self.assertIsNone(self.audio.sink)

    def test_qt_state_receivers_are_registered_without_legacy_enum_arguments(self):
        meta=self.audio.metaObject()
        for name in ('_output_state()','_input_state()'):
            index=meta.indexOfSlot(name)
            self.assertGreaterEqual(index,0)
            self.assertEqual(meta.method(index).parameterCount(),0)

    def test_late_signal_from_obsolete_sink_is_ignored(self):
        class Emitter(QObject): changed=Signal()
        old=Emitter()
        old.changed.connect(self.audio._output_state)
        self.sink.error.return_value=QtAudio.Error.IOError
        old.changed.emit()
        self.assertFalse(self.errors)
        self.assertIs(self.audio.sink,self.sink)


# Reuse setup without collecting the base class twice.
class VoiceRecoveryTests(unittest.TestCase):
    setUpClass=classmethod(test_voice_session.ContinuousVoiceTests.setUpClass.__func__)
    setUp=test_voice_session.ContinuousVoiceTests.setUp
    tearDown=test_voice_session.ContinuousVoiceTests.tearDown

    def test_missing_playback_done_leaves_continuous_session_recoverable(self):
        self.voice.start(True)
        self.audio.utterance.emit(tone())
        self.stt.result.emit({'text':'Özel konuşma içeriği'})
        self.voice.reply('Yanıt')
        self.tts.result.emit({'pcm':base64.b64encode(tone()).decode(),'sampleRate':16000})
        self.assertTrue(self.voice.phase_timer.isActive())
        self.voice._phase_timeout()
        self.assertTrue(self.voice.continuous)
        self.assertTrue(self.voice.canRetry)
        self.assertFalse(self.voice.microphoneActive)
        self.voice.retry()
        self.assertTrue(self.voice.microphoneActive)
        self.assertFalse(self.voice.phase_timer.isActive())

    def test_ptt_error_retry_requires_a_new_press_and_diagnostics_exclude_speech(self):
        seen=[]
        self.voice.diagnostic.connect(lambda message,data:seen.append((message,data)))
        self.voice.pressToTalk()
        self.voice._transcript='Özel konuşma içeriği'
        self.voice._error('Ses servisi yanıt vermedi.')
        self.assertTrue(self.voice.canRetry)
        self.assertFalse(self.voice.active)
        self.voice.retry()
        self.assertEqual(self.voice.state,'idle')
        self.assertFalse(self.voice.microphoneActive)
        self.voice.pressToTalk()
        self.assertTrue(self.voice.microphoneActive)
        self.assertNotIn('Özel konuşma içeriği',str(seen))
        self.assertTrue({'active','continuous','canRecord','listening','speaking'}<=self.voice.snapshot().keys())


class AudioProcessDiagnosticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app=QCoreApplication.instance() or QCoreApplication([])

    def test_duplicate_capture_event_is_dropped_without_dropping_new_identical_audio(self):
        script = """import sys, json
request = json.loads(sys.stdin.readline())
for sequence in (1, 1, 2):
    print(json.dumps({'event': 'utterance', 'sequence': sequence, 'pcm': 'AQI='}), flush=True)
print(json.dumps({'event': 'ack', 'id': request['id']}), flush=True)
sys.stdin.readline()
"""
        audio = AudioProcess(command=[sys.executable, '-c', script])
        seen = []
        audio.utterance.connect(seen.append)
        try:
            audio.refresh()
            for _ in range(100):
                QTest.qWait(20)
                if not audio.pending:
                    break
            self.assertEqual(seen, [b'\x01\x02', b'\x01\x02'])
        finally:
            audio.close()

    def test_device_diagnostics_reach_parent_and_stderr_redacts_private_data(self):
        script="""import sys,json
request=json.loads(sys.stdin.readline())
print('api_key=private-fixture /home/example/private',file=sys.stderr,flush=True)
print(json.dumps({'event':'diagnostic','message':'Qt çıkış durumu','data':{'state':'IdleState'}}),flush=True)
print(json.dumps({'event':'ack','id':request['id']}),flush=True)
sys.stdin.readline()
"""
        audio=AudioProcess(command=[sys.executable,'-c',script]); seen=[]
        audio.diagnostic.connect(lambda message,data:seen.append((message,data)))
        try:
            audio.refresh()
            for _ in range(100):
                if len(seen)>=2: break
                QTest.qWait(20)
            self.assertIn(('Qt çıkış durumu',{'state':'IdleState'}),seen)
            self.assertTrue(any(message=='Ses süreci tanılama çıktısı' for message,_ in seen))
            self.assertNotIn('private-fixture',str(seen))
            self.assertNotIn('/home/example',str(seen))
        finally:
            audio.close()
        self.assertFalse(audio.pending)

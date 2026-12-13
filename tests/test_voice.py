import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import base64
import math
import struct
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import QObject, QCoreApplication, Signal
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.audio.devices import PcmNormalizer
from yaver_linux.audio.vad import VoiceDetector, rms
from yaver_linux.audio.providers import spoken_text, FasterWhisperSTT, PiperTTS
from yaver_linux.preferences import Preferences


def wait_for_microphone(voice):
    from PySide6.QtTest import QTest
    for _ in range(150):
        if voice.microphoneActive:
            return True
        QTest.qWait(10)
    return voice.microphoneActive


def tone(seconds=0.3, rate=16000):
    return b''.join(struct.pack('<h', int(8000 * math.sin(i * 2 * math.pi * 220 / rate))) for i in range(int(rate * seconds)))


class FakeJob(QObject):
    result = Signal(dict)
    failed = Signal(str)
    def __init__(self):
        super().__init__(); self.requests = []; self.cancelled = 0
    def submit(self, data, **kwargs): self.requests.append(data); return True
    def cancel(self): self.cancelled += 1


class FakeAudio(QObject):
    pcm = Signal(bytes)
    utterance = Signal(bytes)
    level = Signal(float)
    outputLevel = Signal(float)
    inputActive = Signal(bool)
    playbackDone = Signal()
    failed = Signal(str)
    devices = Signal(list, list)
    def __init__(self):
        super().__init__(); self.started = 0; self.played = []; self.recording=False
        self.detector=VoiceDetector(); self.pcm.connect(self._feed)
    def _feed(self, pcm):
        if self.recording:
            result=self.detector.feed(pcm)
            if result: self.stop_input(); self.utterance.emit(result)
    def start_input(self, device): self.started += 1; self.recording=True; self.inputActive.emit(True)
    def stop_input(self): self.recording=False; self.detector.reset(); self.inputActive.emit(False)
    def configure_capture(self, continuous, silence_ms, threshold):
        self.detector=VoiceDetector(threshold=threshold,silence_ms=silence_ms,automatic=continuous)
    def finish_input(self):
        result=self.detector.finish(); self.stop_input()
        if result: self.utterance.emit(result)
    def play(self, *args): self.played.append(args)
    def stop_output(self): pass
    def refresh(self): self.devices.emit([{'id':'mic', 'name':'Mikrofon'}], [{'id':'speaker', 'name':'Hoparlör'}])


class VoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QCoreApplication.instance() or QCoreApplication([])
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.audio, self.stt, self.tts = FakeAudio(), FakeJob(), FakeJob()
        preferences=Preferences(Path(self.tmp.name))
        preferences.set(sttModel=str(Path(self.tmp.name)/'missing-stt'),ttsModel=str(Path(self.tmp.name)/'missing-tts.onnx'))
        self.voice = VoiceConversation(preferences, audio=self.audio, stt=self.stt, tts=self.tts)
        self.preflight = patch.object(self.voice, '_preflight')
        self.preflight.start()
        self.messages = []
        self.voice.message.connect(self.messages.append)
    def tearDown(self):
        self.voice.close(); self.preflight.stop(); self.tmp.cleanup()
    def utterance(self): self.audio.pcm.emit(tone() + b'\0' * 40000)

    def test_microphone_off_until_explicit_session_and_after_stop(self):
        self.assertEqual(self.audio.started, 0)
        self.utterance(); self.assertFalse(self.stt.requests)
        self.voice.start(True); self.assertTrue(self.voice.microphoneActive)
        self.voice.stop(); self.utterance()
        self.assertFalse(self.voice.microphoneActive)
        self.assertFalse(self.stt.requests)

    def test_turkish_conversation_half_duplex_and_actual_levels(self):
        self.voice.start(True)
        self.audio.level.emit(.4); self.assertEqual(self.voice.inputLevel, .4)
        self.utterance()
        self.assertFalse(self.voice.microphoneActive)
        self.assertEqual(self.voice.state, 'transcribing')
        self.stt.result.emit({'text': 'Erzurum’da hava nasıl?'})
        self.assertEqual(self.messages, ['Erzurum’da hava nasıl?'])
        self.assertEqual(self.voice.transcript, self.messages[0])
        self.voice.reply('Bugün hava serin.', True)
        self.assertEqual(self.voice.state, 'synthesizing')
        self.tts.result.emit({'pcm': base64.b64encode(tone()).decode(), 'sampleRate': 16000})
        self.assertEqual(self.voice.state, 'speaking')
        self.assertFalse(self.voice.microphoneActive)
        self.audio.outputLevel.emit(.6); self.assertEqual(self.voice.outputLevel, .6)
        self.audio.playbackDone.emit()
        self.assertTrue(wait_for_microphone(self.voice))
        self.assertEqual(self.audio.started, 2)

    def test_stop_discards_late_stt_tts_and_never_reopens_microphone(self):
        self.voice.start(True); self.utterance(); self.voice.stop()
        self.stt.result.emit({'text': 'gecikmiş istek'})
        self.tts.result.emit({'pcm': base64.b64encode(tone()).decode(), 'sampleRate': 16000})
        self.audio.playbackDone.emit()
        self.assertEqual(self.messages, [])
        self.assertFalse(self.audio.played)
        self.assertFalse(self.voice.microphoneActive)

    def test_ptt_release_and_no_spoken_reply(self):
        self.voice.preferences.set(spokenReplies=False)
        self.voice.start(False)
        self.audio.pcm.emit(tone())
        self.voice.release()
        self.stt.result.emit({'text':'Merhaba Yaver'})
        self.voice.reply('Merhaba.', True)
        self.assertFalse(self.voice.active)
        self.assertFalse(self.tts.requests)

    def test_device_change_and_errors_stop_capture(self):
        self.voice.start(True)
        self.voice.selectDevices('mic', 'speaker')
        self.assertTrue(self.voice.active)
        self.assertTrue(self.voice.canRetry)
        self.voice.retry()
        self.audio.failed.emit('Mikrofon çıkarıldı')
        self.assertEqual(self.voice.state, 'error')
        self.assertFalse(self.voice.microphoneActive)

    def test_missing_model_blocks_microphone(self):
        self.preflight.stop()
        self.voice.start(True)
        self.assertEqual(self.audio.started, 0)
        self.assertEqual(self.voice.state, 'error')
        self.preflight.start()

    def test_failed_ai_reply_resumes_listening_without_speaking_or_resubmitting(self):
        self.voice.start(True); self.utterance()
        self.stt.result.emit({'text': 'merhaba'})
        self.voice.reply('', False)
        self.assertFalse(self.tts.requests)
        self.assertTrue(self.voice.active)
        self.assertEqual(self.voice.state,'relistening')
        self.assertFalse(self.voice.microphoneActive)


class AudioMathTests(unittest.TestCase):
    def test_silence_noise_and_bounded_vad(self):
        detector = VoiceDetector(max_seconds=1)
        self.assertIsNone(detector.feed(b'\0' * 64000))
        self.assertLessEqual(len(detector.preroll), 25)
        self.assertIsNone(detector.feed(tone(.02) + b'\0' * 32000))
        pcm = detector.feed(tone(2))
        self.assertIsNotNone(pcm)
        self.assertLessEqual(len(pcm), 32000)
        self.assertAlmostEqual(rms(tone()), .17, delta=.01)

    def test_stereo_float_resampling_and_chunk_boundaries(self):
        data = b''.join(struct.pack('<ff', math.sin(i * .03) * .5, math.sin(i * .03) * .5) for i in range(4800))
        normalizer=PcmNormalizer(48000, 2, 'float')
        whole = normalizer.convert(data)+normalizer.flush()
        streaming = PcmNormalizer(48000, 2, 'float')
        pieces = b''.join(streaming.convert(data[i:i+331]) for i in range(0, len(data), 331))+streaming.flush()
        self.assertEqual(whole, pieces)
        self.assertEqual(len(whole), 3200)

    def test_local_model_paths_are_required_without_download(self):
        with self.assertRaises(ValueError): FasterWhisperSTT().transcribe(tone(), 'base')
        with self.assertRaises(ValueError): PiperTTS().synthesize('Merhaba', 'missing.onnx')

    def test_technical_pronunciation_and_code_not_read(self):
        self.assertEqual(spoken_text('CPU 42 °C GPU'), 'işlemci kırk iki  derece ekran kartı')
        self.assertNotIn('sudo', spoken_text('```bash\nsudo dangerous\n```'))

    def test_turkish_numbers_dates_and_time(self):
        self.assertEqual(spoken_text('2026-11-01 14:30 %42 -3,5'), 'bir Kasım iki bin yirmi altı saat on dört otuz yüzde kırk iki eksi üç virgül beş')


if __name__ == '__main__': unittest.main()

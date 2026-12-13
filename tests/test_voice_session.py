import base64
import json
from array import array
from pathlib import Path
import sys
import tempfile
import subprocess
import os
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.audio.devices import output_pcm, output_format
from yaver_linux.audio.providers import FasterWhisperSTT
from yaver_linux.audio.vad import VoiceDetector
from yaver_linux.preferences import Preferences
from test_voice import FakeAudio, FakeJob, tone, wait_for_microphone


class ContinuousVoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app=QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        prefs=Preferences(self.directory.name)
        prefs.set(sttModel='fixture-stt',ttsModel='fixture-tts')
        self.audio,self.stt,self.tts=FakeAudio(),FakeJob(),FakeJob()
        self.voice=VoiceConversation(prefs,audio=self.audio,stt=self.stt,tts=self.tts)
        self.check=patch.object(self.voice,'_preflight')
        self.check.start()

    def tearDown(self):
        self.voice.close(); self.check.stop(); self.directory.cleanup()

    def speak(self): self.audio.pcm.emit(tone()+b'\0'*42000)

    def test_five_continuous_cycles_half_duplex_and_stop_during_resume(self):
        received=[]; self.voice.message.connect(received.append)
        self.voice.start(True)
        for index in range(5):
            self.assertTrue(self.voice.microphoneActive)
            self.speak()
            self.assertEqual(self.voice.state,'transcribing')
            self.assertFalse(self.voice.microphoneActive)
            self.stt.result.emit({'text':f'Soru {index}'})
            self.assertEqual(self.voice.state,'thinking')
            self.voice.reply(f'Yanıt {index}')
            self.tts.result.emit({'pcm':base64.b64encode(tone()).decode(),'sampleRate':16000})
            self.assertEqual(self.voice.state,'speaking')
            self.assertFalse(self.voice.microphoneActive)
            count=len(self.stt.requests)
            self.audio.pcm.emit(tone())
            self.assertEqual(len(self.stt.requests),count)
            self.audio.playbackDone.emit()
            self.assertEqual(self.voice.state,'relistening')
            self.assertFalse(self.voice.microphoneActive)
            if index<4:
                self.assertTrue(wait_for_microphone(self.voice))
            self.assertTrue(self.voice.continuous)
        self.voice.stop()
        QTest.qWait(300)
        self.assertFalse(self.voice.microphoneActive)
        self.assertFalse(self.voice.active)
        self.assertEqual(len(received),5)
        self.assertEqual(self.audio.started,5)

    def test_errors_pause_session_and_retry_never_automatically_reissues_a_question(self):
        self.voice.start(True); self.speak()
        self.stt.failed.emit('Whisper çözemedi')
        self.assertTrue(self.voice.continuous)
        self.assertTrue(self.voice.canRetry)
        self.assertFalse(self.voice.microphoneActive)
        count=len(self.stt.requests)
        self.audio.playbackDone.emit()
        QTest.qWait(300)
        self.assertFalse(self.voice.microphoneActive)
        self.voice.retry()
        self.assertTrue(self.voice.microphoneActive)
        self.assertEqual(len(self.stt.requests),count)

    def test_ptt_cancel_cannot_end_continuous_and_ptt_waits_for_release(self):
        self.voice.start(True)
        self.voice.pressToTalk(); self.voice.release(); self.voice.cancelPushToTalk()
        self.assertTrue(self.voice.continuous)
        self.assertTrue(self.voice.microphoneActive)
        self.voice.stop()
        self.voice.pressToTalk()
        self.audio.pcm.emit(tone()+b'\0'*96000)
        self.assertEqual(self.stt.requests,[])
        self.voice.release()
        self.assertEqual(len(self.stt.requests),1)
        self.voice.cancelPushToTalk()  # Late button cancellation after release.
        self.assertTrue(self.voice.active)
        self.stt.result.emit({'text':'Tek soru'})
        self.voice.reply('Tek yanıt')
        self.tts.result.emit({'pcm':base64.b64encode(tone()).decode(),'sampleRate':16000})
        self.audio.playbackDone.emit()
        QTest.qWait(300)
        self.assertFalse(self.voice.active)
        self.assertFalse(self.voice.microphoneActive)

    def test_late_capture_and_playback_events_cannot_open_mic_while_thinking(self):
        self.voice.start(True); self.speak()
        self.stt.result.emit({'text':'Soru'})
        self.audio.inputActive.emit(True)
        self.audio.playbackDone.emit()
        self.assertFalse(self.voice.microphoneActive)
        self.assertFalse(self.audio.recording)
        self.assertEqual(self.voice.state,'thinking')

    def test_detection_preferences_are_bounded_persistent_and_preview_keeps_session(self):
        self.voice.configureDetection(1800,.025)
        prefs=Preferences(self.directory.name)
        self.assertEqual(prefs.values['vadSilenceMs'],1800)
        self.assertEqual(prefs.values['vadThreshold'],.025)
        self.voice.start(True)
        self.voice.preview()
        self.assertTrue(self.voice.continuous)
        self.assertTrue(self.voice.microphoneActive)

    def test_stopping_pending_voice_answer_cannot_restart_tts_as_typed_reply(self):
        self.voice.start(True); self.speak()
        self.stt.result.emit({'text':'Soru'})
        self.voice.stop()
        self.voice.reply('Gecikmiş sesli yanıt',True,voice_turn=True)
        self.assertFalse(self.tts.requests)
        self.assertEqual(self.voice.state,'idle')
        self.assertFalse(self.voice.active)
        # Typed-answer speech is still a separate supported feature.
        self.voice.reply('Yazılı sohbet yanıtı',True)
        self.assertEqual(len(self.tts.requests),1)


class SpeechSignalTests(unittest.TestCase):
    def test_short_pause_keeps_utterance_and_ptt_never_ends_on_silence(self):
        detector=VoiceDetector(silence_ms=1200)
        self.assertIsNone(detector.feed(tone()+b'\0'*25600))
        self.assertIsNotNone(detector.feed(tone()+b'\0'*40000))
        ptt=VoiceDetector(automatic=False)
        self.assertIsNone(ptt.feed(tone()+b'\0'*128000))
        self.assertIsNotNone(ptt.finish())
        ptt=VoiceDetector(automatic=False)
        self.assertIsNone(ptt.feed(tone()+b'\0'*800000))
        self.assertTrue(ptt.limit_reached)
        self.assertIsNone(ptt.feed(tone()))
        self.assertLessEqual(len(ptt.finish()),640000)

    def test_mono_samples_reach_both_stereo_channels_at_same_level(self):
        original=array('h',[-30000,-100,0,100,30000]).tobytes()
        stereo=array('h',output_pcm(original,22050,22050,2))
        self.assertEqual(stereo[::2],stereo[1::2])
        self.assertEqual(stereo[::2],array('h',original))
        resampled=array('h',output_pcm(original,16000,48000,2))
        self.assertEqual(len(resampled),30)
        self.assertEqual(resampled[::2],resampled[1::2])

    def test_output_negotiation_uses_stereo_preferred_rate_and_mono_fallback(self):
        from PySide6.QtMultimedia import QAudioFormat
        preferred=QAudioFormat(); preferred.setSampleRate(48000)
        device=Mock(); device.preferredFormat.return_value=preferred
        device.isFormatSupported.side_effect=lambda fmt:fmt.channelCount()==2 and fmt.sampleRate()==48000
        fmt=output_format(device,22050)
        self.assertEqual((fmt.channelCount(),fmt.sampleRate()),(2,48000))
        self.assertEqual(fmt.channelConfig(),QAudioFormat.ChannelConfig.ChannelConfigStereo)
        device.isFormatSupported.side_effect=lambda fmt:fmt.channelCount()==1
        self.assertEqual(output_format(device,22050).channelCount(),1)

    def test_whisper_language_and_jarvis_hint_are_passed_without_larger_model(self):
        stt=FasterWhisperSTT()
        stt.model=Mock()
        stt.model.transcribe.return_value=([Mock(text='Yaver merhaba',no_speech_prob=.1)],None)
        with patch.object(stt,'load'):
            self.assertEqual(stt.transcribe(tone(),'fixture'),'Yaver merhaba')
        options=stt.model.transcribe.call_args.kwargs
        self.assertEqual(options['language'],'tr')
        self.assertEqual(options['task'],'transcribe')
        self.assertIn('Yaver',options['initial_prompt'])
        for term in ('Yaver','Bitcoin','Ethereum','CachyOS','Linux','KDE','Steam','GitHub','Python','Codex'):
            self.assertIn(term,options['hotwords'])


class VoiceGuiIntegrationTests(unittest.TestCase):
    def test_five_voice_turns_retry_and_shared_memory_in_real_qml(self):
        root=Path(__file__).resolve().parents[1]
        result=subprocess.run([sys.executable,str(root/'tests/fixtures/voice_session.py')],
                              cwd=root,capture_output=True,text=True,timeout=18)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertEqual(result.stderr,'')
        report=json.loads(result.stdout)
        self.assertEqual(report['cycles'],5)
        self.assertTrue(report['context_reused'])
        self.assertTrue(report['memory_after_reopen'])
        self.assertEqual(report['archived_voice_messages'],10)
        self.assertFalse(report['overlap'])

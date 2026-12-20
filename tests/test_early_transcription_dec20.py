"""Speech is transcribed while the end-of-speech silence is still being counted, and used only if it is the final recording."""
import base64
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, Signal

from test_voice import FakeAudio, FakeJob, tone
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.audio.vad import VoiceDetector
from yaver_linux.preferences import Preferences

FRAME = VoiceDetector.frame_bytes


def feed(detector, pcm):
    early, final = [], None
    for i in range(0, len(pcm) - FRAME + 1, FRAME):
        final = detector.feed(pcm[i:i + FRAME]) or final
        if detector.early is not None:
            early.append(detector.early)
            detector.early = None
    return early, final


class DetectorTests(unittest.TestCase):
    def test_pause_snapshot_is_the_final_recording(self):
        early, final = feed(VoiceDetector(use_silero=False), tone() + b"\0" * 42000)
        self.assertTrue(final)
        self.assertEqual(early, [final])

    def test_resumed_speech_withdraws_the_snapshot(self):
        early, final = feed(VoiceDetector(use_silero=False), tone() + b"\0" * 16000 + tone() + b"\0" * 42000)
        self.assertEqual(early[1], b"")
        self.assertNotEqual(early[0], final)
        self.assertEqual(early[2], final)

    def test_push_to_talk_never_guesses(self):
        early, final = feed(VoiceDetector(use_silero=False, automatic=False), tone() + b"\0" * 42000)
        self.assertEqual((early, final), ([], None))


class EarlyAudio(FakeAudio):
    earlyUtterance = Signal(bytes)


class ConversationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        prefs = Preferences(self.directory.name)
        prefs.set(sttModel="fixture-stt", ttsModel="fixture-tts")
        self.prefs, self.audio, self.stt = prefs, EarlyAudio(), FakeJob()
        self.voice = VoiceConversation(prefs, audio=self.audio, stt=self.stt, tts=FakeJob())
        check = patch.object(self.voice, "_preflight")
        check.start()
        self.addCleanup(self.directory.cleanup)
        self.addCleanup(check.stop)
        self.addCleanup(self.voice.close)
        self.heard = []
        self.voice.message.connect(self.heard.append)
        self.voice.start(True)

    def sent(self):
        return [base64.b64decode(r["pcm"]) for r in self.stt.requests]

    def test_ready_early_text_is_used_without_a_second_decode(self):
        self.audio.earlyUtterance.emit(b"aa")
        self.stt.result.emit({"text": "Saat kaç"})
        self.assertEqual((self.heard, self.voice.state), ([], "listening"))
        self.audio.utterance.emit(b"aa")
        self.assertEqual((self.heard, self.sent()), (["Saat kaç"], [b"aa"]))

    def test_final_waits_for_the_running_early_decode(self):
        self.audio.earlyUtterance.emit(b"aa")
        self.audio.utterance.emit(b"aa")
        self.assertEqual(self.voice.state, "transcribing")
        self.stt.result.emit({"text": "Saat kaç"})
        self.assertEqual((self.heard, self.sent()), (["Saat kaç"], [b"aa"]))

    def test_half_sentence_is_never_sent(self):
        self.audio.earlyUtterance.emit(b"aa")
        self.stt.result.emit({"text": "Dosyayı sil"})
        self.audio.earlyUtterance.emit(b"")
        self.audio.utterance.emit(b"aabb")
        self.stt.result.emit({"text": "Dosyayı silme"})
        self.assertEqual((self.heard, self.sent()), (["Dosyayı silme"], [b"aa", b"aabb"]))

    def test_stale_running_decode_is_dropped_then_the_final_is_decoded(self):
        self.audio.earlyUtterance.emit(b"aa")
        self.audio.earlyUtterance.emit(b"")
        self.audio.utterance.emit(b"aabb")
        self.stt.result.emit({"text": "Dosyayı sil"})
        self.assertEqual((self.heard, self.voice.state), ([], "transcribing"))
        self.stt.result.emit({"text": "Dosyayı silme"})
        self.assertEqual((self.heard, self.sent()), (["Dosyayı silme"], [b"aa", b"aabb"]))

    def test_failed_guess_is_silent_and_the_final_still_decodes(self):
        self.audio.earlyUtterance.emit(b"aa")
        self.stt.failed.emit("hata")
        self.assertEqual(self.voice.state, "listening")
        self.audio.utterance.emit(b"aa")
        self.stt.result.emit({"text": "Saat kaç"})
        self.assertEqual((self.heard, self.sent()), (["Saat kaç"], [b"aa", b"aa"]))

    def test_stop_discards_the_guess_and_cloud_recognition_never_guesses(self):
        self.audio.earlyUtterance.emit(b"aa")
        self.voice.stop()
        self.stt.result.emit({"text": "Saat kaç"})
        self.assertEqual(self.heard, [])
        self.prefs.values["sttEngine"] = "openai"
        self.voice.start(True)
        self.audio.earlyUtterance.emit(b"bb")
        self.assertEqual(self.sent(), [b"aa"])


if __name__ == "__main__":
    unittest.main()

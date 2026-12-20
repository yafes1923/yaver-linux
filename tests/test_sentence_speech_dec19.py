"""Speech starts at the first finished sentence and keeps natural Turkish pauses (phase 6, task 8.2)."""
import base64
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

from test_voice_bargein_autonomy_scroll import FakeWorker, FullDuplexFakeAudio, _pcm_tone
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.preferences import Preferences
from yaver_linux.rich_content import StreamingSpeechSegmenter


def setUpModule():
    global _app
    _app = QCoreApplication.instance() or QCoreApplication([])


def stream(text, step=4):
    """[(characters received when the segment was released, segment)], last ones at len(text)+1."""
    s, out = StreamingSpeechSegmenter(), []
    for i in range(0, len(text), step):
        out += [(min(len(text), i + step), seg) for seg in s.feed(text[i:i + step])]
    return out + [(len(text) + 1, seg) for seg in s.finish()]


class SentenceBoundaryTests(unittest.TestCase):
    def first_before_end(self, text, ends_with):
        at, seg = stream(text)[0]
        self.assertTrue(seg.endswith(ends_with), seg)
        self.assertLessEqual(at, text.index(ends_with) + len(ends_with) + 5, "speech waited for later text")

    def test_short_opening_sentence_does_not_hold_the_answer_back(self):
        self.first_before_end("Tamam. Hesap makinesini açtım ve işlemi yaptım. Ekrandaki sonuç on iki. Başka bir şey?",
                              "işlemi yaptım.")

    def test_ordinal_is_not_a_boundary_and_does_not_block_the_next_one(self):
        text = "Toplantı 3. katta yapılacak ve yarım saat sürecek. Katılım zorunlu değil. Notları gönderirim."
        self.first_before_end(text, "yarım saat sürecek.")

    def test_abbreviations_and_initials_stay_inside_their_sentence(self):
        text = ("Dr. Ayşe Yılmaz bugün saat 14.30'da arayacak. Randevu için kimlik vb. belgeleri hazırla lütfen. "
                "Kitabı M. Akif yazmış ve II. baskısı çıkmış. Adres değişmedi.")
        segs = [s for _, s in stream(text)]
        self.assertEqual(segs[0], "Dr. Ayşe Yılmaz bugün saat 14.30'da arayacak.")
        self.assertEqual(segs[1], "Randevu için kimlik vb. belgeleri hazırla lütfen.")
        self.assertEqual(segs[2], "Kitabı M. Akif yazmış ve II. baskısı çıkmış.")

    def test_list_items_are_released_as_they_finish_with_a_pause(self):
        text = ("Şunları yaptım:\n- Dosyayı yedekledim\n- Eski sürümü kaldırdım\n- Yeni sürümü kurdum\n"
                "- Ayarları geri yükledim\n\nHepsi çalışıyor.")
        out = stream(text)
        self.assertLess(out[0][0], text.index("- Ayarları"))
        joined = " ".join(s for _, s in out)
        self.assertIn("Dosyayı yedekledim. Eski sürümü kaldırdım. Yeni sürümü kurdum. Ayarları geri yükledim.", joined)

    def test_soft_line_wrap_is_not_a_pause(self):
        self.assertEqual([s for _, s in stream("Bu cümle satır sonunda\nbölünmüş ama tek cümle olarak okunmalı.")],
                         ["Bu cümle satır sonunda bölünmüş ama tek cümle olarak okunmalı."])

    def test_nothing_is_lost_or_repeated_for_any_chunk_size(self):
        text = ("Tamam. Sürüm 3.14 kuruldu ve 2. deneme de geçti. Dr. Kaya onayladı! Peki şimdi ne yapalım? "
                "İstersen günlükleri de temizleyebilirim… Karar senin.")
        for step in (1, 3, 7, 50, 500):
            self.assertEqual(" ".join(s for _, s in stream(text, step)), text, step)


class StreamedVoiceTurnTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.prefs = Preferences(tmp.name)
        self.prefs.set(sttModel="fixture-stt", ttsModel="fixture-tts", spokenReplies=True)
        self.audio, self.stt, self.tts = FullDuplexFakeAudio(), FakeWorker(), FakeWorker()
        self.voice = VoiceConversation(self.prefs, audio=self.audio, stt=self.stt, tts=self.tts)
        self.addCleanup(self.voice.close)
        p = patch.object(self.voice, "_preflight")
        p.start()
        self.addCleanup(p.stop)

    def ask(self, **kw):
        self.voice.start(True)
        self.audio.utterance.emit(_pcm_tone(0.4))
        self.stt.result.emit({"text": "bunu anlat"})
        self.assertTrue(self.voice.start_stream_speech(voice_turn=True, **kw))

    def synthesized(self):
        self.tts.result.emit({"pcm": base64.b64encode(_pcm_tone(0.3)).decode(), "sampleRate": 22050})

    def spoken(self, sentences):
        """Everything sent to the synthesizer when text arrives much faster than it can be spoken."""
        for i in range(sentences):
            self.voice.feed_stream_text(f"Bu yanıtın {i + 100} numaralı cümlesi burada bitiyor. ")
        self.voice.finish_stream_speech(True, voice_turn=True)
        for _ in range(sentences * 2):
            if self.voice._stream_tts_in_flight:
                self.synthesized()
            if self.voice._stream_playing:
                self.voice._playback_done()
        return [r["text"] for r in self.tts.requests]

    def test_short_preference_also_limits_streamed_speech(self):
        self.ask()
        self.assertEqual(len(self.spoken(30)), 3)

    def test_detailed_speech_never_skips_a_sentence_in_the_middle(self):
        self.ask(detailed=True)
        got = self.spoken(30)
        self.assertEqual(got, [f"Bu yanıtın {i + 100} numaralı cümlesi burada bitiyor." for i in range(8)])

    def test_waiting_for_the_model_between_sentences_is_not_a_playback_error(self):
        self.ask()
        self.voice.feed_stream_text("Dosyaları şimdi inceliyorum ve sayıyorum. ")
        self.synthesized()
        self.voice._playback_done()
        self.assertFalse(self.voice.phase_timer.isActive(), "a long tool call would end in a false audio error")
        self.assertEqual(self.voice.state, "thinking")
        self.voice.feed_stream_text("Toplam on iki dosya buldum ve hepsi sağlam. ")
        self.assertEqual(len(self.tts.requests), 2)
        self.assertTrue(self.voice.phase_timer.isActive())

    def test_new_answer_stops_the_sound_of_the_previous_one(self):
        self.ask()
        self.voice.feed_stream_text("Önceki yanıtın ilk cümlesi okunuyor şimdi. ")
        before, stops = self.tts.cancelled, []
        self.voice.stopOutput.connect(lambda: stops.append(1))
        self.assertTrue(self.voice.start_stream_speech(voice_turn=True))
        self.assertGreater(self.tts.cancelled, before)
        self.assertTrue(stops)

    def typed_answer(self):
        self.assertTrue(self.voice.start_stream_speech())
        self.voice.feed_stream_text("Önceki yanıtın ilk cümlesi okunuyor şimdi. ")
        self.synthesized()
        self.assertEqual(self.voice.state, "speaking")

    def test_new_typed_message_silences_the_old_answer_at_once(self):
        self.typed_answer()
        stops = []
        self.voice.stopOutput.connect(lambda: stops.append(1))
        self.assertTrue(self.voice.stop_current_answer())
        self.assertTrue(stops)
        self.assertNotIn(self.voice.state, ("speaking", "synthesizing"))
        self.voice.feed_stream_text("Eski yanıtın devamı artık okunmamalı. ")
        self.assertEqual(len(self.tts.requests), 1)
        self.typed_answer()  # the next answer, or the result of a steered turn, is spoken normally
        self.assertEqual(len(self.tts.requests), 2)

    def test_notices_are_not_cut_by_a_new_message(self):
        for flag in ("_speaking_announcement", "_speaking_approval_notice", "_speaking_live_guidance"):
            self.voice._state = "speaking"
            setattr(self.voice, flag, True)
            self.assertFalse(self.voice.stop_current_answer(), flag)
            setattr(self.voice, flag, False)


if __name__ == "__main__":
    unittest.main()

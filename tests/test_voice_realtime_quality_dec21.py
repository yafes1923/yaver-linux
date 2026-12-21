"""Focused regression tests for Section 4 (Natural Voice Communication) root-cause fixes (2026-12-21)."""
from __future__ import annotations

import math
from pathlib import Path
import struct
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, Mock, patch

import numpy as np
from PySide6.QtCore import QCoreApplication

from yaver_linux.audio import vad as vad_mod
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.audio.process import AudioProcess
from yaver_linux.audio.providers import FasterWhisperSTT, strip_technical_output
from yaver_linux.audio.text import normalize
from yaver_linux.audio.vad import VoiceDetector, rms
from yaver_linux.audio.wake_word import WakeWordMonitor
from yaver_linux.preferences import Preferences
from yaver_linux.rich_content import StreamingSpeechSegmenter

from test_voice_bargein_autonomy_scroll import (
    FakeWorker,
    FullDuplexFakeAudio,
    _pcm_silence,
    _pcm_tone,
)


def setUpModule():
    global _app
    _app = QCoreApplication.instance() or QCoreApplication([])


class VadRealtimeQualityTests(unittest.TestCase):
    def test_promote_barge_in_seeds_silero_counters_so_short_dur_is_not_dropped(self) -> None:
        fake_silero = MagicMock()
        fake_silero.available = True
        fake_silero.feed_pcm.return_value = [(0.86, 0.03)]

        det = VoiceDetector(threshold=0.018, silence_ms=600, automatic=True, use_silero=False)
        det._silero = fake_silero
        det.set_barge_in_monitoring(True)

        # Short "Dur!" triggers Silero barge-in under AEC
        triggered = False
        for _ in range(10):
            if det.feed_barge_in(_pcm_tone(0.02, amp=0.03), playback_rms=0.22, output_volume=0.8, aec_active=True):
                triggered = True
                break
        self.assertTrue(triggered)
        self.assertGreaterEqual(det._silero_speech_frames, 6)
        self.assertGreaterEqual(det._silero_peak_prob, 0.55)
        self.assertGreaterEqual(det.voiced, 7)

        # User already finished saying "Dur!" right when barge-in triggered -> only silence follows
        fake_silero.feed_pcm.return_value = [(0.02, 0.0002)]
        utt = det.feed(_pcm_silence(0.80))
        self.assertIsNotNone(utt, "Short barge-in command ('Dur!') must not be dropped by _recording() Silero gate")
        self.assertGreater(len(utt), 0)

    def test_post_tts_decay_guard_blocks_immediate_speaker_echo_tail(self) -> None:
        # Without AEC: ~180 ms (9 frames) post-TTS decay guard
        det = VoiceDetector(threshold=0.018, silence_ms=600, automatic=True, use_silero=False)
        det.set_barge_in_monitoring(True)
        det.feed_barge_in(_pcm_tone(0.04, amp=0.01), playback_rms=0.20, output_volume=1.0, aec_active=False)
        det.set_barge_in_monitoring(False)
        self.assertEqual(det._post_tts_guard_frames, 9)

        # Feed 9 frames (180 ms) of loud speaker tail right after TTS finishes -> completely ignored
        self.assertIsNone(det.feed(_pcm_tone(0.18, amp=0.25)))
        self.assertEqual(det.frames, [])
        self.assertEqual(det.voiced, 0)

        # Normal user speech right after guard window is captured cleanly
        utt = det.feed(_pcm_tone(0.20, amp=0.25) + _pcm_silence(0.70))
        self.assertIsNotNone(utt)

        # With AEC active: shorter ~80 ms (4 frames) guard
        det.set_barge_in_monitoring(True)
        det.feed_barge_in(_pcm_tone(0.04, amp=0.005), playback_rms=0.20, output_volume=1.0, aec_active=True)
        det.set_barge_in_monitoring(False)
        self.assertEqual(det._post_tts_guard_frames, 4)

    def test_short_turkish_command_onset_included_and_7_frame_threshold(self) -> None:
        fake_silero = MagicMock()
        fake_silero.available = True
        fake_silero.feed_pcm.return_value = [(0.78, 0.014)]

        det = VoiceDetector(threshold=0.018, silence_ms=600, automatic=True, use_silero=False)
        det._silero = fake_silero

        # 7 frames (140 ms) of speech ("Bu ne?" / "Dur") below high_snr_fallback -> onset included, voiced == 7
        self.assertIsNone(det.feed(_pcm_tone(0.14, amp=0.02)))
        self.assertEqual(det.voiced, 7)

        fake_silero.feed_pcm.return_value = [(0.02, 0.0001)]
        utt = det.feed(_pcm_silence(0.70))
        self.assertIsNotNone(utt, "140 ms short Turkish command must be captured cleanly")

        # Brief 3-frame (60 ms) impulsive noise is still rejected
        fake_silero.feed_pcm.return_value = [(0.78, 0.014)]
        det.feed(_pcm_tone(0.06, amp=0.02))
        fake_silero.feed_pcm.return_value = [(0.02, 0.0001)]
        self.assertIsNone(det.feed(_pcm_silence(0.70)))

    def test_vectorized_rms_matches_scalar_fallback(self) -> None:
        samples_list = [
            b"",
            b"\x01",
            _pcm_silence(0.04),
            _pcm_tone(0.06, amp=0.18, freq=310.0) + b"\x7f",  # odd byte tail
        ]
        for buf in samples_list:
            vec = rms(buf)
            with patch.object(vad_mod, "_np", None):
                scalar = rms(buf)
            self.assertAlmostEqual(vec, scalar, places=6)


class WakeWordRealtimeQualityTests(unittest.TestCase):
    def test_single_breath_wake_plus_long_command_emits_leading_window_instead_of_dropping(self) -> None:
        class _AlwaysSpeechSilero:
            available = True

            def _ensure_loaded(self):
                return True

            def reset(self):
                pass

            def feed_pcm(self, pcm):
                return [(0.92, 0.05)]

        mon = WakeWordMonitor(sensitivity=0.50, use_silero=False)
        mon._silero = _AlwaysSpeechSilero()
        mon.configure(enabled=True, sensitivity=0.50)

        speech_chunk = _pcm_tone(0.032, amp=0.08)
        events = []
        # Feed 4.0 s (>3.2 s) of unbroken single-breath speech ("Yaver uyan bugün hava nasıl olacak...")
        for i in range(125):
            evt = mon._feed_frame(speech_chunk, 10.0 + i * 0.032)
            if evt is not None:
                events.append(evt)

        self.assertEqual(len(events), 1, "Long single-breath speech should emit one leading wake verification burst")
        self.assertEqual(events[0].kind, "verify_burst")
        # ~2.2 s leading window (69 * 1024 bytes = 70656 bytes = 2.208 s)
        self.assertEqual(len(events[0].pcm), 69 * 1024)
        self.assertEqual(mon.last_burst.get("reason"), "long_head_candidate")

        # After a real pause (>= 10 silent chunks), suppression clears so a new wake burst can work again
        quiet = b"\x00\x00" * 512
        for i in range(12):
            mon._feed_frame(quiet, 20.0 + i * 0.032)
        self.assertFalse(mon._suppress_until_silence)

    def test_adaptive_noise_floor_stops_silero_polling_on_steady_fan_noise(self) -> None:
        calls = []

        class _FanSilero:
            available = True

            def _ensure_loaded(self):
                return True

            def reset(self):
                pass

            def feed_pcm(self, pcm):
                calls.append(len(pcm))
                return [(0.03, 0.006)]  # non-speech fan hum

        mon = WakeWordMonitor(sensitivity=0.50, use_silero=False)
        mon._silero = _FanSilero()
        mon.configure(enabled=True, sensitivity=0.50)

        # Steady ambient fan hum at RMS ~0.006 (above fixed 0.0022 floor)
        fan_frame = struct.pack("<h", 200) * 512  # rms = 200 / 32768 ~= 0.0061
        for i in range(40):
            mon._feed_frame(fan_frame, 1.0 + i * 0.032)
        calls_after_warmup = len(calls)

        # Next 50 frames (~1.6 s) of the same fan hum should NOT keep calling Silero!
        for i in range(50):
            mon._feed_frame(fan_frame, 3.0 + i * 0.032)
        self.assertEqual(len(calls), calls_after_warmup, "Silero should stop firing on adapted steady fan noise")
        self.assertLess(calls_after_warmup, 30)

        # Real user speech (~0.06 RMS) immediately wakes Silero again
        speech_frame = _pcm_tone(0.032, amp=0.08)
        mon._feed_frame(speech_frame, 5.0)
        self.assertGreater(len(calls), calls_after_warmup)


class ProvidersAndTextRealtimeTests(unittest.TestCase):
    def test_short_recording_uses_relaxed_logprob_threshold_avoiding_double_decode(self) -> None:
        class _WindowModel:
            supported_languages = ["tr"]
            replies = []

            def __init__(self, *_, **__):
                self.widths = []

            def encode(self, features):
                self.widths.append(features.shape[-1])

            def transcribe(self, audio, **_):
                features = np.zeros((128, 3000), np.float32)
                features[:, :150] = 1
                self.encode(features)
                text, logprob = self.replies.pop(0)
                seg = types.SimpleNamespace(text=text, no_speech_prob=0.0, avg_logprob=logprob, compression_ratio=1.0)
                return iter([seg]), types.SimpleNamespace(language="tr", duration_after_vad=0.8)

        def _run(pcm, replies):
            stt = FasterWhisperSTT()
            mod = types.SimpleNamespace(WhisperModel=type("WM", (_WindowModel,), {"replies": list(replies)}))
            with patch.dict(sys.modules, {"faster_whisper": mod}), patch("yaver_linux.audio.providers.stt_files", lambda p: p):
                out = stt.transcribe(pcm, "fixture")
            return out, stt.model.widths

        # Short recording (1.0 s < 2.5 s) with avg_logprob=-0.45 (>= -0.55) -> single short decode!
        out_short, widths_short = _run(_pcm_tone(1.0, amp=0.20), [("Dur", -0.45), ("Dur", -0.20)])
        self.assertEqual(out_short, "Dur")
        self.assertEqual(widths_short, [1500])

        # Short recording with very low logprob (-0.65 < -0.55) -> still falls back to full decode
        out_low, widths_low = _run(_pcm_tone(1.0, amp=0.20), [("Dır", -0.65), ("Dur", -0.20)])
        self.assertEqual(out_low, "Dur")
        self.assertEqual(widths_low, [1500, 3000])

        # Longer recording (3.0 s >= 2.5 s) with avg_logprob=-0.45 (< -0.30) -> still uses strict -0.30 & re-decodes
        out_long, widths_long = _run(_pcm_tone(3.0, amp=0.20), [("Sat kaş", -0.45), ("Saat kaç", -0.20)])
        self.assertEqual(out_long, "Saat kaç")
        self.assertEqual(widths_long, [1500, 3000])

    def test_short_command_vad_filter_min_speech_110ms_and_duration_after_vad_012s(self) -> None:
        stt = FasterWhisperSTT()
        stt.model = Mock()
        stt.model.transcribe.return_value = (
            [types.SimpleNamespace(text="Kapat", no_speech_prob=0.05, avg_logprob=-0.25, compression_ratio=1.0)],
            types.SimpleNamespace(language="tr", duration_after_vad=0.14),
        )
        with patch.object(stt, "load"):
            out = stt.transcribe(_pcm_tone(0.4, amp=0.2), "fixture")
        self.assertEqual(out, "Kapat")
        vad_params = stt.model.transcribe.call_args.kwargs["vad_parameters"]
        self.assertEqual(vad_params["min_speech_duration_ms"], 110)

        # Under 0.12 s still filtered cleanly
        stt.model.transcribe.return_value = (
            [types.SimpleNamespace(text="Kapat", no_speech_prob=0.05, avg_logprob=-0.25, compression_ratio=1.0)],
            types.SimpleNamespace(language="tr", duration_after_vad=0.09),
        )
        with patch.object(stt, "load"):
            self.assertEqual(stt.transcribe(_pcm_tone(0.4, amp=0.2), "fixture"), "")

    def test_strip_technical_output_deduplicates_code_placeholder_and_summarizes_tables(self) -> None:
        raw = (
            "İki örnek hazırladım.\n"
            "```python\nprint(1)\n```\n"
            "İkinci örnek:\n"
            "```python\nprint(2)\n```\n"
            "```bash\necho 3\n```\n"
            "| Paket | Eski | Yeni |\n"
            "| --- | --- | --- |\n"
            "| linux | 6.18 | 6.19 |\n"
            "| mesa | 24.1 | 24.2 |\n"
        )
        cleaned = strip_technical_output(raw, keep_code_placeholder=True)
        self.assertEqual(cleaned.count("Kod bloğu ekranda gösteriliyor."), 1)
        self.assertEqual(cleaned.count("Ayrıntılar tabloda gösteriliyor."), 1)
        self.assertNotIn("linux, 6.18, 6.19", cleaned)
        self.assertNotIn("mesa, 24.1, 24.2", cleaned)

    def test_numeric_ranges_read_with_ile_without_breaking_negatives(self) -> None:
        self.assertEqual(normalize("12-15 derece"), "on iki ile on beş derece")
        self.assertEqual(normalize("1-3 cümle"), "bir ile üç cümle")
        self.assertEqual(normalize("12 - 15 derece"), "on iki ile on beş derece")
        self.assertEqual(normalize("1–3 cümle"), "bir ile üç cümle")
        self.assertEqual(normalize("-5 derece"), "eksi beş derece")
        self.assertEqual(normalize("-5 - -2 derece"), "eksi beş ile eksi iki derece")
        self.assertEqual(
            normalize("2026-11-01 14:30 %42 -3,5"),
            "bir Kasım iki bin yirmi altı saat on dört otuz yüzde kırk iki eksi üç virgül beş",
        )


class ConversationProcessAndSegmenterTests(unittest.TestCase):
    def test_transcribed_resets_mute_reply_so_barge_in_dur_confirmation_is_spoken(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prefs = Preferences(td)
            prefs.set(sttModel="fixture-stt", ttsModel="fixture-tts", spokenReplies=True)
            audio = FullDuplexFakeAudio()
            stt = FakeWorker()
            tts = FakeWorker()
            voice = VoiceConversation(prefs, audio=audio, stt=stt, tts=tts)
            self.addCleanup(voice.close)
            with patch.object(voice, "_preflight"):
                voice.start(True)
                # Turn 1 is awaiting reply & actively speaking
                audio.utterance.emit(_pcm_tone(0.4))
                stt.result.emit({"text": "uzun bir konu anlat"})
                voice.start_stream_speech(voice_turn=True)
                voice.feed_stream_text("Bu çok uzun bir yanıtın ilk cümlesi olarak okunuyor. ")
                voice._set("speaking", "Konuşuyor")

                # User interrupts mid-reply -> _on_barge_in sets _mute_reply = True
                audio.bargeIn.emit(3.0)
                self.assertTrue(voice._mute_reply)

                # User says "Dur" -> _transcribed resets _mute_reply = False before emitting message
                audio.utterance.emit(_pcm_tone(0.3))
                stt.result.emit({"text": "Dur"})
                self.assertFalse(voice._mute_reply)

                # Controller replies "Durduruldu." -> MUST be spoken, NOT swallowed!
                before = len(tts.requests)
                voice.reply("Durduruldu.", True, voice_turn=True)
                self.assertEqual(len(tts.requests), before + 1)
                self.assertIn("Durduruldu", tts.requests[-1]["text"])

    def test_audio_process_and_device_worker_support_keep_input_on_wake_config(self) -> None:
        proc = AudioProcess()
        self.addCleanup(proc.close)
        sent = []
        proc._send = lambda data: sent.append(data)
        proc.configure_wake_word(True, 0.55, "/tmp/m", keep_input=True)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["op"], "wake_config")
        self.assertTrue(sent[0]["keep_input"])

        worker_src = Path("src/yaver_linux/audio/device_worker.py").read_text(encoding="utf-8")
        self.assertIn("keep_input=bool(request.get('keep_input',False))", worker_src)

    def test_wake_stt_idle_ms_matches_env_unload_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prefs = Preferences(td)
            with patch.dict("os.environ", {}, clear=False):
                import os
                old = os.environ.pop("YAVER_STT_IDLE_UNLOAD_S", None)
                try:
                    voice = VoiceConversation(prefs, audio=None)
                    self.addCleanup(voice.close)
                    self.assertEqual(voice._wake_stt.idle_timer.interval(), 60_000)
                    env = voice._wake_stt.process.processEnvironment()
                    self.assertEqual(env.value("YAVER_STT_IDLE_UNLOAD_S"), "60")
                finally:
                    if old is not None:
                        os.environ["YAVER_STT_IDLE_UNLOAD_S"] = old

    def test_segmenter_first_segment_emits_early_at_10_chars_and_on_110_char_clause_boundary(self) -> None:
        # 1. Short meaningful opening sentence (13 chars >= 10, < 24) emits immediately!
        seg = StreamingSpeechSegmenter()
        first = seg.feed("Hava güneşli. Devamı geliyor")
        self.assertEqual(first, ["Hava güneşli."])

        # 2. Long opening sentence (>110 chars) without period emits early at comma/colon boundary!
        seg2 = StreamingSpeechSegmenter()
        long_opening = (
            "Bugün Erzurum'da hava parçalı bulutlu ve serin geçecek, "
            "öğleden sonra yer yer hafif rüzgâr etkisini gösterebilir ve akşam saatlerinde serinlik artabilir"
        )
        emitted = seg2.feed(long_opening)
        self.assertEqual(len(emitted), 1)
        self.assertTrue(emitted[0].endswith(","))
        self.assertIn("serin geçecek,", emitted[0])
        tail = seg2.finish()
        self.assertEqual(len(tail), 1)
        self.assertIn("serinlik artabilir", tail[0])

    def test_segmenter_clean_for_speech_strips_paths_and_capability_ids(self) -> None:
        cleaned = StreamingSpeechSegmenter._clean_for_speech(
            "Raporu /home/testuser/Projects/yaver-linux/ab_v4_sonra/rapor.md konumuna "
            "yazdım (files.write_text) ve ab_v4_sonra/ozet.html dosyasını web.read_pages ile doğruladım."
        )
        self.assertNotIn("/home/testuser", cleaned)
        self.assertNotIn("files.write_text", cleaned)
        self.assertNotIn("web.read_pages", cleaned)
        self.assertNotIn("ab_v4_sonra/ozet.html", cleaned)
        self.assertIn("ilgili dosya", cleaned)


if __name__ == "__main__":
    unittest.main()

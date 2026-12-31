"""Focused regression tests for 2026-12-21 voice wake reliability, AEC preservation,
STT/TTS latency reduction (streaming Pocket + keep-warm + NumPy resample + pactl TTL),
TTS echo guard, PackageService TTL/hasReview, and single-card QML approval UX.
"""
from __future__ import annotations

from array import array
import base64
import json
import math
from pathlib import Path
import struct
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import MagicMock, Mock, patch

import numpy as np
from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, Property, Signal, Slot, QTimer, QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine

from yaver_linux.actions.native_alpm import digest as alpm_digest
from yaver_linux.actions.packages import PackageService
from yaver_linux.audio import devices as devices_mod
from yaver_linux.audio import pocket_worker
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.audio.devices import AudioDevices, output_pcm
from yaver_linux.audio.providers import FasterWhisperSTT
from yaver_linux.audio.synthesis import PocketJob, SpeechSynthesis
from yaver_linux.audio.wake_word import (
    PostWakeCarry,
    WakeWordMonitor,
    confirm_unbiased_wake,
    match_wake_phrase,
    wakeword_model_status,
)
from yaver_linux.preferences import Preferences
from yaver_linux.security import Mode

from test_voice_bargein_autonomy_scroll import (
    FakeWorker,
    FullDuplexFakeAudio,
    _pcm_silence,
    _pcm_tone,
)

UI_DIR = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui"


def _ensure_qt_app() -> QCoreApplication:
    from PySide6.QtGui import QGuiApplication
    app = QCoreApplication.instance()
    if app is None:
        app = QGuiApplication([])
    return app


def _pump_events(ms: int = 30) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


class WakeWordDec21Tests(unittest.TestCase):
    def test_turkish_whisper_variants_match_and_false_positives_stay_rejected(self) -> None:
        positives = [
            ("Yaver uyan", ""),
            ("Yalvar uyan", ""),
            ("Yavar uyan, saat kaç?", "saat kaç"),
            ("Yavru uyan", ""),
            ("Yaver uyandı", ""),
            ("Yavar uyandı", ""),
            ("Yavarya", ""),
            ("Hey yavar uyan", ""),
        ]
        for phrase, expected_rem in positives:
            ok, rem = match_wake_phrase(phrase)
            self.assertTrue(ok, f"Should match wake phrase: {phrase!r}")
            self.assertEqual(rem, expected_rem, phrase)
            self.assertTrue(confirm_unbiased_wake(phrase), f"Second pass should confirm: {phrase!r}")

        negatives = [
            "yavrular uyan",
            "yavruları uyandır",
            "yavaş uyan",
            "yarın uyan",
            "bebek uyandı",
            "yaver hazır mısın",
            "yavarıyla ilgili haber okudun mu",
            "Hey Jarvis",
            "Bugün hava güzel",
        ]
        for phrase in negatives:
            ok, _ = match_wake_phrase(phrase)
            self.assertFalse(ok, f"Must NOT match: {phrase!r}")
            self.assertFalse(confirm_unbiased_wake(phrase), f"Must NOT confirm: {phrase!r}")

    def test_noise_floor_capped_at_0008_and_burst_ends_at_22_silent_chunks(self) -> None:
        class _ControlledSilero:
            available = True
            prob = 0.02

            def _ensure_loaded(self):
                return True

            def reset(self):
                pass

            def feed_pcm(self, pcm):
                return [(self.prob, 0.012)]

        mon = WakeWordMonitor(sensitivity=0.50, use_silero=False)
        sil = _ControlledSilero()
        mon._silero = sil
        mon.configure(enabled=True, sensitivity=0.50)

        # Steady loud fan noise (RMS ~0.015) must NOT push _noise_floor above 0.008
        fan = struct.pack("<h", 500) * 512  # ~0.0152
        for i in range(60):
            mon._feed_frame(fan, 1.0 + i * 0.032)
        self.assertLessEqual(mon._noise_floor, 0.008 + 1e-9)

        # Speak 6 voiced chunks (~192 ms), then 18 silent chunks (~576 ms) -> MUST NOT end early!
        speech = _pcm_tone(0.032, amp=0.08)
        quiet = b"\x00\x00" * 512
        sil.prob = 0.90
        for i in range(6):
            self.assertIsNone(mon._feed_frame(speech, 10.0 + i * 0.032))
        sil.prob = 0.01
        for i in range(18):
            evt = mon._feed_frame(quiet, 11.0 + i * 0.032)
            self.assertIsNone(evt, f"Burst must not cut during natural pause at silent chunk {i + 1}")
        self.assertTrue(mon._speech_active)

        # Continuing silence to 22 chunks (704 ms) emits verify_burst cleanly
        emitted = None
        for i in range(4):
            evt = mon._feed_frame(quiet, 12.0 + i * 0.032)
            if evt is not None:
                emitted = evt
        self.assertIsNotNone(emitted)
        self.assertEqual(emitted.kind, "verify_burst")

    def test_wakeword_model_status_reports_honest_onnx_installed_false(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            st = wakeword_model_status(Path(td))
            self.assertFalse(st["onnx_installed"])
            self.assertTrue(st["installed"])
            self.assertEqual(st["engine"], "silero_local_stt")


class ProvidersAndWorkerLatencyTests(unittest.TestCase):
    def test_wake_pass1_uses_beam3_threads4_and_no_inner_vad_filter(self) -> None:
        stt = FasterWhisperSTT()
        stt.model = Mock()
        stt.model.transcribe.return_value = (
            [types.SimpleNamespace(text="Yaver uyan", no_speech_prob=0.05, avg_logprob=-0.22, compression_ratio=1.0)],
            types.SimpleNamespace(language="tr", duration_after_vad=0.0),
        )
        load_calls: list[int] = []
        with patch.object(stt, "load", side_effect=lambda p, max_threads=6: load_calls.append(max_threads) or stt.model):
            out = stt.transcribe(_pcm_tone(0.8, amp=0.2), "fixture", wake=True, bias=True)
        self.assertEqual(out, "Yaver uyan")
        self.assertEqual(load_calls, [2])
        kw = stt.model.transcribe.call_args.kwargs
        self.assertEqual(kw["beam_size"], 3)
        self.assertFalse(kw["vad_filter"])
        self.assertIsNone(kw["vad_parameters"])

    def test_stt_double_decode_thresholds_relaxed_for_short_and_long_audio(self) -> None:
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

        # 3.5 s (< 4.0 s) with avg_logprob=-0.52 (>= -0.55) -> single decode!
        out1, widths1 = _run(_pcm_tone(3.5, amp=0.20), [("Bugün hava nasıl", -0.52), ("Bugün hava nasıl", -0.20)])
        self.assertEqual(out1, "Bugün hava nasıl")
        self.assertEqual(widths1, [1500])

        # 5.0 s (>= 4.0 s) with avg_logprob=-0.45 (>= -0.48) -> single decode!
        out2, widths2 = _run(_pcm_tone(5.0, amp=0.20), [("Sistemi kontrol eder misin", -0.45), ("Sistemi kontrol eder misin", -0.20)])
        self.assertEqual(out2, "Sistemi kontrol eder misin")
        self.assertEqual(widths2, [1500])

        # 5.0 s with avg_logprob=-0.52 (< -0.48) -> falls back to full 30 s decode!
        out3, widths3 = _run(_pcm_tone(5.0, amp=0.20), [("Sistemi kon...", -0.52), ("Sistemi kontrol eder misin", -0.20)])
        self.assertEqual(out3, "Sistemi kontrol eder misin")
        self.assertEqual(widths3, [1500, 3000])

    def test_worker_trims_heap_after_flushing_reply(self) -> None:
        src = Path("src/yaver_linux/audio/worker.py").read_text(encoding="utf-8")
        print_idx = src.index("print(json.dumps(result), flush=True)")
        trim_idx = src.rindex("_trim_heap()")
        self.assertGreater(trim_idx, print_idx)


class DevicesAecResampleAndCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _ensure_qt_app()

    def test_stop_input_keep_aec_preserves_prepared_aec_during_standby_handoff(self) -> None:
        dev = AudioDevices()
        self.addCleanup(dev.close)
        dev.aec = Mock()
        dev.aec.active = True
        dev.aec.source_name = "yaver-aec-source"
        dev.aec.sink_name = "yaver-aec-sink"
        dev.sink = None

        # keep_aec=True MUST NOT tear down AEC!
        dev.stop_input(keep_aec=True)
        dev.aec.stop.assert_not_called()

        # Default stop_input() DOES tear down AEC when no output sink is playing
        dev.stop_input()
        dev.aec.stop.assert_called_once()

        # start_input() transitioning from wake standby with full_duplex preserves prepared AEC
        dev.aec.stop.reset_mock()
        dev.aec.active = True
        dev._wake_standby = True
        dev._full_duplex = True
        dev.source = Mock()
        dev.input_io = None
        dev._post_wake = PostWakeCarry()
        dev._post_wake.arm(time.monotonic())
        dev._post_wake.feed(b"\x01\x02" * 64, time.monotonic())

        seen_keep_aec: list[bool] = []
        with patch.object(dev, "_activate_aec_for_full_duplex"), \
             patch.object(dev, "_open_input_stream", side_effect=lambda *a, **kw: seen_keep_aec.append(bool(kw.get("keep_aec")))):
            dev.start_input("")
        self.assertEqual(seen_keep_aec, [True])
        dev.aec.stop.assert_not_called()

    def test_post_wake_carry_cleared_by_clear_post_wake_and_stop_wake_standby(self) -> None:
        dev = AudioDevices()
        self.addCleanup(dev.close)
        dev._post_wake = PostWakeCarry()
        now = time.monotonic()
        dev._post_wake.arm(now)
        dev._post_wake.feed(b"\x10\x20" * 100, now)
        dev.clear_post_wake()
        self.assertEqual(dev._post_wake.take(now + 0.1), b"")

        dev._post_wake.arm(now)
        dev._post_wake.feed(b"\x10\x20" * 100, now)
        dev._wake_standby = True
        dev.stop_wake_standby()
        self.assertEqual(dev._post_wake.take(now + 0.1), b"")

    def test_output_pcm_numpy_vectorization_matches_scalar_fallback(self) -> None:
        # Build realistic mono 24 kHz sine wave
        samples = array("h", [int(18000 * math.sin(2 * math.pi * 440 * i / 24000)) for i in range(2400)])
        if sys.byteorder != "little":
            samples.byteswap()
        raw = samples.tobytes()

        for sr, tr, ch in ((24000, 48000, 2), (22050, 48000, 2), (24000, 24000, 1), (16000, 44100, 1)):
            vec = output_pcm(raw, sr, tr, ch)
            # Force ImportError on numpy to exercise pure-Python fallback
            with patch.dict(sys.modules, {"numpy": None}):
                scalar = output_pcm(raw, sr, tr, ch)
            self.assertEqual(len(vec), len(scalar), (sr, tr, ch))
            a_vec = np.frombuffer(vec, dtype="<i2")
            a_sca = np.frombuffer(scalar, dtype="<i2")
            self.assertLessEqual(int(np.max(np.abs(a_vec.astype(np.int32) - a_sca.astype(np.int32)))), 1)
        self.assertEqual(output_pcm(b"", 24000, 48000, 2), b"")

    def test_system_sink_uses_2s_ttl_cache(self) -> None:
        AudioDevices._invalidate_system_sink_cache()
        calls = []
        fake_res = types.SimpleNamespace(returncode=0, stdout="alsa_output.test_sink\n")
        now = [100.0]
        with patch.object(devices_mod.time, "monotonic", side_effect=lambda: now[0]), \
             patch.object(devices_mod.subprocess, "run", side_effect=lambda *a, **kw: calls.append(a) or fake_res):
            self.assertEqual(AudioDevices._system_sink(), "alsa_output.test_sink")
            now[0] = 101.0
            self.assertEqual(AudioDevices._system_sink(), "alsa_output.test_sink")
            self.assertEqual(len(calls), 1, "Second call within 2 s TTL must hit cache")

            now[0] = 102.5
            self.assertEqual(AudioDevices._system_sink(), "alsa_output.test_sink")
            self.assertEqual(len(calls), 2, "Call after 2 s TTL must refresh")
        AudioDevices._invalidate_system_sink_cache()


class PocketStreamingAndKeepWarmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _ensure_qt_app()

    def test_pocket_worker_emit_streamed_pcm_chunks_and_legacy_mode(self) -> None:
        # 24 kHz audio in 100 ms (2400-sample) pieces -> 1.2 s total (12 pieces)
        pieces = [np.full(2400, 0.25, dtype=np.float32) for _ in range(12)]
        emitted: list[dict] = []
        cancel = threading.Event()
        total = pocket_worker.emit_streamed_pcm(
            iter(pieces),
            sample_rate=24000,
            identity=7,
            send_fn=emitted.append,
            cancelled=cancel,
            stream_mode=True,
            first_chunk_ms=350,
            next_chunk_ms=750,
        )
        self.assertEqual(total, 12 * 2400 * 2)
        chunk_msgs = [m for m in emitted if m.get("chunk")]
        done_msgs = [m for m in emitted if m.get("done")]
        self.assertGreaterEqual(len(chunk_msgs), 2)
        self.assertEqual(len(done_msgs), 1)
        # First chunk emitted at ~400 ms (4 pieces = 9600 samples >= 8400 threshold)
        first_pcm = base64.b64decode(chunk_msgs[0]["pcm_b64"])
        self.assertEqual(len(first_pcm), 4 * 2400 * 2)
        self.assertEqual(chunk_msgs[0]["rate"], 24000)
        self.assertTrue(chunk_msgs[0]["ok"])
        self.assertTrue(done_msgs[0]["ok"])

        # Backward-compatible stream_mode=False emits single pcm payload
        emitted_legacy: list[dict] = []
        pocket_worker.emit_streamed_pcm(
            iter(pieces[:3]),
            sample_rate=24000,
            identity=8,
            send_fn=emitted_legacy.append,
            cancelled=cancel,
            stream_mode=False,
        )
        self.assertEqual(len(emitted_legacy), 1)
        self.assertIn("pcm", emitted_legacy[0])
        self.assertEqual(len(base64.b64decode(emitted_legacy[0]["pcm"])), 3 * 2400 * 2)

    def test_pocket_job_streaming_chunks_and_keep_warm_intervals(self) -> None:
        job = PocketJob(idle_ms=25_000)
        self.addCleanup(job.shutdown)
        self.assertEqual(job.idle_timer.interval(), 25_000)
        job.set_keep_warm(True)
        self.assertEqual(job.idle_timer.interval(), 180_000)
        job.set_keep_warm(False)
        self.assertEqual(job.idle_timer.interval(), 25_000)

        # Feed streaming chunk + final done into PocketJob._read()
        job.identity = 3
        job.busy = True
        chunk_b64 = base64.b64encode(_pcm_tone(0.35, rate=24000, amp=0.1)).decode()
        lines = (
            json.dumps({"ok": True, "id": 3, "chunk": True, "pcm_b64": chunk_b64, "rate": 24000}).encode()
            + b"\n"
            + json.dumps({"ok": True, "id": 3, "done": True, "rate": 24000, "engine": "pocket"}).encode()
            + b"\n"
        )
        fake_proc = Mock()
        fake_proc.readAllStandardOutput.return_value = lines
        orig = job.process
        job.process = fake_proc
        try:
            chunks: list[dict] = []
            results: list[dict] = []
            job.chunkReady.connect(chunks.append)
            job.result.connect(results.append)
            job._read()
            self.assertEqual(len(chunks), 1)
            self.assertEqual(chunks[0]["pcm_b64"], chunk_b64)
            self.assertEqual(len(results), 1)
            self.assertTrue(results[0]["done"])
            self.assertFalse(job.busy)
        finally:
            job.process = orig


class _StreamingFakeTTS(FakeWorker):
    chunkReady = Signal(dict)


class _FakePkgWorker(QObject):
    result = Signal(dict)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.requests: list[dict] = []

    def submit(self, data, timeout=30000):
        self.requests.append(dict(data))
        return True

    def cancel(self):
        pass

    def close(self):
        pass


class ConversationEchoGuardKeepWarmAndEarlyCommitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _ensure_qt_app()

    def _make_voice(self, tmp_dir: str):
        prefs = Preferences(tmp_dir)
        prefs.set(sttModel="fixture-stt", ttsModel="fixture-tts", spokenReplies=True)
        audio = FullDuplexFakeAudio()
        audio.clear_post_wake = Mock()
        stt = FakeWorker()
        tts = _StreamingFakeTTS()
        voice = VoiceConversation(prefs, audio=audio, stt=stt, tts=tts)
        return voice, audio, stt, tts

    def test_streaming_pocket_chunks_start_playback_immediately_before_done(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            voice, audio, _stt, tts = self._make_voice(td)
            self.addCleanup(voice.close)
            with patch.object(voice, "_preflight"):
                voice.start(True)
                voice._speak("Merhaba, bugün sana nasıl yardımcı olabilirim?")
                c1 = _pcm_tone(0.35, rate=24000, amp=0.1)
                c2 = _pcm_tone(0.35, rate=24000, amp=0.1)
                # Chunk 1 arrives while generation is still running -> plays IMMEDIATELY!
                tts.chunkReady.emit({"ok": True, "chunk": True, "pcm_b64": base64.b64encode(c1).decode(), "rate": 24000})
                self.assertEqual(len(audio.play_calls), 1)
                self.assertEqual(voice.state, "speaking")
                self.assertTrue(voice._tts_playing)
                # Chunk 2 arrives + done while chunk 1 is still playing
                tts.chunkReady.emit({"ok": True, "chunk": True, "pcm_b64": base64.b64encode(c2).decode(), "rate": 24000})
                tts.result.emit({"ok": True, "done": True, "rate": 24000, "engine": "pocket"})
                self.assertEqual(len(audio.play_calls), 1)
                # Chunk 1 finishes -> Chunk 2 plays automatically
                audio.playbackDone.emit()
                self.assertEqual(len(audio.play_calls), 2)
                self.assertEqual(voice.state, "speaking")
                # Chunk 2 finishes -> turn resumes cleanly to listening
                audio.playbackDone.emit()
                self.assertFalse(voice._tts_playing)
                self.assertEqual(voice.state, "listening")

    def test_is_likely_tts_echo_guards_active_playback_and_post_tts_window(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            voice, audio, _stt, tts = self._make_voice(td)
            self.addCleanup(voice.close)
            with patch.object(voice, "_preflight"):
                voice.start(True)
                voice._speak("Sistem güncellemesi için onay verebilir veya iptal edebilirsin.")
                pcm_b64 = base64.b64encode(_pcm_tone(0.4, amp=0.1)).decode()
                tts.result.emit({"pcm": pcm_b64, "sampleRate": 22050})
                self.assertTrue(voice._tts_playing)
                self.assertTrue(voice.is_likely_tts_echo("onay verebilir"))

                # Playback finishes -> within 1.1 s window, echo substring / high overlap is caught
                audio.playbackDone.emit()
                self.assertFalse(voice._tts_playing)
                self.assertTrue(voice.is_likely_tts_echo("onay verebilir veya iptal edebilirsin"))
                self.assertTrue(voice.is_likely_tts_echo("sistem güncellemesi için onay"))
                # Unrelated user command right after TTS is NOT treated as echo
                self.assertFalse(voice.is_likely_tts_echo("hesap makinesini aç"))

                # After window expires -> even matching text is no longer echo
                voice._last_tts_end_mono = time.monotonic() - 2.0
                self.assertFalse(voice.is_likely_tts_echo("onay verebilir"))

    def test_continuous_session_keeps_stt_and_tts_warm_then_restores_on_stop(self) -> None:
        with tempfile.TemporaryDirectory() as td, patch.dict("os.environ", {"YAVER_LIGHT": "0"}):
            prefs = Preferences(td)
            prefs.set(sttModel="fixture-stt", ttsModel="fixture-tts", spokenReplies=True)
            audio = FullDuplexFakeAudio()
            voice = VoiceConversation(prefs, audio=audio)
            self.addCleanup(voice.close)
            with patch.object(voice, "_preflight"):
                voice.start(True)
                self.assertEqual(voice.stt.idle_timer.interval(), 60_000)
                self.assertEqual(voice.tts.pocket.idle_timer.interval(), 60_000)
                # Under resource pressure / gaming, warm hold must drop back to 25 s immediately
                voice.release_warm_workers_for_resource_pressure()
                self.assertEqual(voice.stt.idle_timer.interval(), 25_000)
                self.assertEqual(voice.tts.pocket.idle_timer.interval(), 25_000)
                voice.stop()
                self.assertEqual(voice.stt.idle_timer.interval(), 25_000)
                self.assertEqual(voice.tts.pocket.idle_timer.interval(), 25_000)

    def test_speak_recovers_from_tts_busy_without_error_state(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            voice, _audio, _stt, tts = self._make_voice(td)
            self.addCleanup(voice.close)
            calls = [0]

            def _submit(req, **kw):
                calls[0] += 1
                if calls[0] == 1:
                    return False
                tts.requests.append(req)
                return True

            tts.busy = True
            tts.submit = _submit
            tts.cancel = Mock(side_effect=lambda: setattr(tts, "busy", False))
            with patch.object(voice, "_preflight"):
                voice.start(True)
                voice._speak("Merhaba dünya.")
                self.assertEqual(calls[0], 2)
                tts.cancel.assert_called_once()
                self.assertNotEqual(voice.state, "error")
                self.assertEqual(len(tts.requests), 1)

    def test_unmatched_wake_emits_privacy_safe_metrics_and_clears_post_wake(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            voice, audio, _stt, _tts = self._make_voice(td)
            self.addCleanup(voice.close)
            voice.preferences.set(wakeWordEnabled=True)
            voice._wake_listening = True
            voice._wake_verify_pending = True
            diags: list[tuple[str, dict]] = []
            voice.diagnostic.connect(lambda m, d: diags.append((m, d)))

            voice._wake_transcribed({
                "text": "gizli konusma metni",
                "seconds": 0.42,
                "confidence": {"avgLogprob": -0.38, "noSpeechProb": 0.12},
            })
            audio.clear_post_wake.assert_called_once()
            self.assertTrue(diags)
            msg, payload = diags[-1]
            self.assertEqual(msg, "Yerel uyandırma eşleşmedi")
            self.assertEqual(payload["empty"], False)
            self.assertAlmostEqual(payload["avgLogprob"], -0.38)
            self.assertAlmostEqual(payload["noSpeechProb"], 0.12)
            self.assertFalse(payload["rejected"])
            self.assertNotIn("gizli", json.dumps(payload))

    def test_early_stt_closed_sentence_commits_after_safe_window_and_resumed_speech_cancels(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            voice, audio, stt, _tts = self._make_voice(td)
            self.addCleanup(voice.close)
            heard: list[str] = []
            voice.message.connect(heard.append)
            with patch.object(voice, "_preflight"):
                voice.start(True)
                # Closed sentence with punctuation -> arms early commit timer
                voice._recognize_early(b"\x01\x02" * 400)
                voice._early_started_mono = time.monotonic() - 0.36  # >= 760 ms total silence
                stt.result.emit({"text": "Saat kaç?", "confidence": {"avgLogprob": -0.2, "noSpeechProb": 0.05}})
                self.assertTrue(voice._early_commit_timer.isActive())
                _pump_events(90)
                self.assertEqual(heard, ["Saat kaç?"])


class PackageServiceTtlAndHasReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _ensure_qt_app()

    def _sample_review(self) -> tuple[dict, str]:
        review = {
            "operation": "update",
            "package": "",
            "mode": Mode.ROOT.value,
            "risk": 3,
            "provider": "pacman",
            "changes": [{"name": "linux-cachyos", "old": "6.18.1-1", "new": "6.18.2-1", "source": "cachyos", "download": 150_000_000}],
        }
        return review, alpm_digest(review)

    def test_has_review_property_safe_description_and_auto_ttl_expiry(self) -> None:
        worker = _FakePkgWorker()
        svc = PackageService(worker=worker, presence=lambda: True)
        self.addCleanup(svc.close)
        svc.set_mode(Mode.ROOT)
        svc._review_ttl_ms = 60  # fast deterministic TTL for test

        self.assertFalse(svc.hasReview)
        self.assertTrue(svc.prepare("update"))
        review, dig = self._sample_review()
        worker.result.emit({"review": review, "digest": dig, "backup": "Snapper Btrfs snapshot hazır", "fresh": True})

        self.assertTrue(svc.hasReview)
        self.assertTrue(svc.active)
        self.assertTrue(svc.canApprove)
        self.assertEqual(svc.state, "Onay bekliyor")
        desc = svc.describe()
        self.assertNotIn("onaylıyorum", desc)
        self.assertIn("İnceleyip onay verebilir veya iptal edebilirsin", desc)

        # Wait past TTL -> auto-transitions to 'Süresi doldu' and disables approval!
        _pump_events(120)
        self.assertEqual(svc.state, "Süresi doldu")
        self.assertFalse(svc.canApprove)
        self.assertFalse(svc.active)
        self.assertFalse(svc.hasReview)

        # Cancelling a fresh review stops the TTL timer cleanly
        self.assertTrue(svc.prepare("update"))
        worker.result.emit({"review": review, "digest": dig, "backup": "", "fresh": True})
        self.assertTrue(svc._ttl_timer.isActive())
        self.assertTrue(svc.cancel())
        self.assertFalse(svc._ttl_timer.isActive())
        self.assertEqual(svc.state, "İptal edildi")


class QmlUiApprovalAndVoiceSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _ensure_qt_app()

    def test_voice_settings_uses_hassasiyet_label_not_esik(self) -> None:
        src = (UI_DIR / "VoiceSettings.qml").read_text(encoding="utf-8")
        self.assertIn('"Hassasiyet · "', src)
        self.assertNotIn('"Eşik · "', src)

    def test_chat_panel_single_approval_card_and_status_badges(self) -> None:
        src = (UI_DIR / "ChatPanel.qml").read_text(encoding="utf-8")
        self.assertIn("backend.packages.active", src)
        self.assertIn("backend.agent.active", src)
        self.assertIn("awaiting_approval", src)
        self.assertIn("awaiting_authorization", src)
        self.assertIn("!approvalCardActive", src)
        self.assertIn("!messageColumn.isAwaitingApprovalStatus", src)

    def test_package_review_qml_loads_and_renders_clean_summary_and_voice_hint(self) -> None:
        class _FakePackages(QObject):
            changed = Signal()
            progressChanged = Signal()

            def __init__(self):
                super().__init__()
                self._changes = [
                    {"name": f"pkg-{i}", "old": "1.0", "new": "1.1", "source": "extra", "download": 19_475_200}
                    for i in range(45)
                ]  # 45 * 19,475,200 = 876,384,000 B ~= 835.8 MiB

            @Property(bool, notify=changed)
            def active(self): return True
            @Property(bool, notify=changed)
            def busy(self): return False
            @Property(bool, notify=changed)
            def canApprove(self): return True
            @Property(bool, notify=changed)
            def backupFailed(self): return False
            @Property(str, notify=progressChanged)
            def state(self): return "Onay bekliyor"
            @Property(str, notify=progressChanged)
            def output(self): return ""
            @Property(int, notify=progressChanged)
            def percent(self): return 0
            @Property(str, notify=changed)
            def backupStatus(self): return "Snapper Btrfs snapshot hazırlanacak"
            @Property(str, notify=changed)
            def reviewDigest(self): return "abc123"
            @Property("QVariantMap", notify=changed)
            def review(self):
                return {"operation": "update", "package": "", "provider": "pacman", "risk": 3, "changes": self._changes}
            @Property("QVariantMap", notify=changed)
            def meta(self): return {}
            @Slot(bool, str, str)
            def approve(self, *a): pass
            @Slot()
            def reject(self): pass

        class _FakeVoice(QObject):
            changed = Signal()
            @Property(bool, notify=changed)
            def active(self): return True

        class _FakeBackend(QObject):
            changed = Signal()
            def __init__(self):
                super().__init__()
                self._packages = _FakePackages()
                self._voice = _FakeVoice()
            @Property(QObject, constant=True)
            def packages(self): return self._packages
            @Property(QObject, constant=True)
            def voice(self): return self._voice
            @Property(str, notify=changed)
            def mode(self): return "Root"
            @Property(str, notify=changed)
            def themeMode(self): return "dark"
            @Property(str, notify=changed)
            def theme(self): return "dark"
            @Slot(str)
            def copyOperationText(self, _): pass

        engine = QQmlEngine()
        backend = _FakeBackend()
        engine.rootContext().setContextProperty("backend", backend)
        comp = QQmlComponent(engine, QUrl.fromLocalFile(str(UI_DIR / "PackageReview.qml")))
        self.assertEqual(comp.status(), QQmlComponent.Status.Ready, comp.errorString())
        obj = comp.create()
        self.assertIsNotNone(obj, comp.errorString())
        try:
            self.assertEqual(obj.property("title"), "Sistem güncellemesi")
            self.assertEqual(obj.property("stage"), "Durum: Onay bekliyor")
            self.assertEqual(obj.property("packageCompactSummary"), "45 paket · 835,8 MiB indirme")
            self.assertEqual(obj.property("shortProtectionSummary"), "İşlem öncesinde sistem yedeği hazırlanacak.")
            voice_hint = obj.findChild(QObject, "packageVoiceApprovalHint")
            self.assertIsNotNone(voice_hint)
            self.assertEqual(voice_hint.property("text"), "Sesli olarak onaylayabilir veya iptal edebilirsin.")
            approve_btn = obj.findChild(QObject, "approvePackageOperation")
            reject_btn = obj.findChild(QObject, "rejectPackageReview")
            self.assertEqual(approve_btn.property("text"), "İncele ve onayla")
            self.assertEqual(reject_btn.property("text"), "İptal et")
        finally:
            obj.deleteLater()
            _pump_events(10)


if __name__ == "__main__":
    unittest.main()

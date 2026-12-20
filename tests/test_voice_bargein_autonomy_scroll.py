"""Focused automated tests for full-duplex voice barge-in, Root mode autonomy,
adaptive fast scrolling, live PipeWire frame buffer, and responsiveness.
"""
from __future__ import annotations

import base64
import io
import math
import struct
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QBuffer, QCoreApplication, QIODevice, QObject, Signal
from PySide6.QtGui import QColor, QImage, QPainter

from yaver_linux.actions.portal import LivePipeWireStream, prepare_vision_png
from yaver_linux.agent.contracts import ActionPlanStep, ExecutionPlan, RiskLevel, TrustBoundary
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.desktop_control import DesktopControlService
from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.policy import PermissionGate
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.system_ops import SystemOpsService
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.audio.devices import AudioDevices
from yaver_linux.audio.vad import VoiceDetector
from yaver_linux.preferences import Preferences
from yaver_linux.security import Mode


def _ensure_qapp():
    return QCoreApplication.instance() or QCoreApplication([])


def _pcm_tone(seconds: float, amp: float = 0.25, freq: float = 340.0, rate: int = 16000) -> bytes:
    n = int(rate * seconds)
    return b"".join(
        struct.pack("<h", max(-32767, min(32767, int(math.sin(2 * math.pi * freq * i / rate) * 32767 * amp))))
        for i in range(n)
    )


def _pcm_silence(seconds: float, rate: int = 16000) -> bytes:
    return b"\x00\x00" * int(rate * seconds)


def _make_striped_page_jpg(scroll_offset_y: int = 0, *, video_box_color: tuple[int, int, int] = (30, 30, 30)) -> bytes:
    """Create a 1280x720 synthetic webpage JPEG with distinct horizontal cards and an optional video box."""
    img = QImage(1280, 720, QImage.Format.Format_RGB32)
    img.fill(QColor(24, 24, 28))
    p = QPainter(img)
    # Fixed top browser chrome (y = 0..90)
    p.fillRect(0, 0, 1280, 90, QColor(42, 42, 48))
    # Scrollable content cards (each 120px tall with distinct colors/bars)
    palette = [
        (210, 60, 60), (60, 180, 90), (65, 115, 220), (225, 175, 45),
        (170, 75, 200), (50, 195, 195), (235, 115, 40), (120, 210, 60),
        (200, 80, 145), (90, 140, 235), (215, 215, 75), (85, 175, 140),
    ]
    for idx, rgb in enumerate(palette):
        y = 100 + idx * 120 - scroll_offset_y
        if y + 100 < 90 or y > 720:
            continue
        p.fillRect(100, y, 1080, 96, QColor(*rgb))
        # High-contrast thumbnail stripe inside each card
        p.fillRect(120, y + 14, 220, 68, QColor(255 - rgb[0], 255 - rgb[1], 255 - rgb[2]))
    # Optional localized video box at top-left content area (doesn't scroll when testing animation immunity)
    if video_box_color != (30, 30, 30):
        p.fillRect(130, 130, 320, 180, QColor(*video_box_color))
    p.end()
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "JPG", 85)
    return bytes(buf.data())


class FullDuplexFakeAudio(QObject):
    """Test double implementing full-duplex AudioProcess contract."""

    supports_full_duplex = True
    devices = Signal(list, list)
    inputActive = Signal(bool)
    outputActive = Signal(bool)
    level = Signal(float)
    outputLevel = Signal(float)
    pcm = Signal(bytes)
    utterance = Signal(bytes)
    bargeIn = Signal(float)
    playbackDone = Signal()
    failed = Signal(str)
    diagnostic = Signal(str, dict)

    def __init__(self):
        super().__init__()
        self.input_running = False
        self.output_running = False
        self.barge_in_enabled = False
        self.play_calls: list[dict] = []
        self.stop_input_calls = 0
        self.stop_output_calls = 0

    def refresh(self):
        self.devices.emit([{"id": "mic1", "name": "USB Mic"}], [{"id": "spk1", "name": "USB Speaker"}])

    def set_vad(self, *args, **kwargs):
        pass

    def start_input(self, device_id=""):
        self.input_running = True
        self.inputActive.emit(True)

    def finish_input(self):
        self.input_running = False
        self.inputActive.emit(False)

    def stop_input(self):
        self.stop_input_calls += 1
        self.input_running = False
        self.barge_in_enabled = False
        self.inputActive.emit(False)

    def set_barge_in(self, enabled: bool):
        self.barge_in_enabled = bool(enabled)

    def play(self, pcm, rate, device_id="", volume=1.0, *, keep_input=False):
        self.play_calls.append({"len": len(pcm), "rate": rate, "device_id": device_id, "volume": volume, "keep_input": keep_input})
        if not keep_input:
            self.stop_input()
        self.output_running = True
        self.outputActive.emit(True)

    def stop_output(self):
        self.stop_output_calls += 1
        if self.output_running:
            self.output_running = False
            self.outputActive.emit(False)

    def stop(self):
        self.stop_input()
        self.stop_output()

    def close(self):
        self.stop()


class FakeWorker(QObject):
    result = Signal(dict)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.requests = []
        self.cancelled = 0

    def submit(self, payload):
        self.requests.append(payload)
        return True

    def cancel(self):
        self.cancelled += 1

    def close(self):
        self.cancel()


class FullDuplexVoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _ensure_qapp()

    def test_vad_barge_in_rejects_echo_and_noise_triggers_fast_with_preroll(self):
        det = VoiceDetector(threshold=0.018, silence_ms=1200, automatic=True)
        det.set_barge_in_monitoring(True)

        # 1. Speaker playback RMS = 0.25, acoustic echo bleed into mic = 0.12 -> MUST NOT false-trigger!
        echo_bleed = _pcm_tone(0.60, amp=0.12)
        self.assertFalse(det.feed_barge_in(echo_bleed, playback_rms=0.25, output_volume=1.0))
        self.assertTrue(det.monitoring_barge_in)

        # 2. Single 20ms impulsive click/noise at amp=0.50 -> MUST NOT false-trigger!
        click = _pcm_tone(0.02, amp=0.50) + _pcm_silence(0.20)
        self.assertFalse(det.feed_barge_in(click, playback_rms=0.25, output_volume=1.0))

        # 3. Genuine sustained user speech (amp=0.35) over active TTS -> triggers within <= 160ms!
        det.set_barge_in_monitoring(True)
        # Seed 200ms soft onset before strong syllables
        self.assertFalse(det.feed_barge_in(_pcm_tone(0.20, amp=0.05), playback_rms=0.20, output_volume=1.0))
        triggered_ms = None
        for step in range(1, 15):
            if det.feed_barge_in(_pcm_tone(0.02, amp=0.38), playback_rms=0.20, output_volume=1.0):
                triggered_ms = step * 20
                break
        self.assertIsNotNone(triggered_ms)
        self.assertLessEqual(triggered_ms, 180)
        self.assertFalse(det.monitoring_barge_in)
        # 500ms pre-roll promoted: onset frames were preserved!
        self.assertGreaterEqual(len(det.frames), 10)

    def test_audio_devices_barge_in_cuts_sink_immediately_and_keeps_mic_open(self):
        dev = AudioDevices()
        dev._full_duplex = True
        dev.detector.set_barge_in_monitoring(True)
        dev.normalizer = SimpleNamespace(convert=lambda b: b, flush=lambda: b"")

        # Fake active QAudioSink & QAudioSource
        fake_sink = Mock()
        fake_sink.processedUSecs.return_value = 100_000
        dev.sink = fake_sink
        dev.playback_pcm = _pcm_tone(1.0, amp=0.15, rate=22050)
        dev.playback_rate = 22050
        dev.playback_channels = 1
        dev.output_volume = 0.8

        fake_source = Mock()
        fake_io = Mock()
        dev.source = fake_source
        dev.input_io = fake_io

        barge_events: list[float] = []
        utterances: list[bytes] = []
        dev.bargeIn.connect(barge_events.append)
        dev.utterance.connect(utterances.append)

        # Feed strong user speech over TTS -> immediate sink.reset() & bargeIn signal
        fake_io.readAll.return_value = _pcm_tone(0.20, amp=0.45)
        dev._read()
        self.assertEqual(len(barge_events), 1)
        self.assertLess(barge_events[0], 50.0)
        fake_sink.reset.assert_called_once()
        self.assertIsNone(dev.sink)
        # Microphone MUST still be open!
        self.assertIs(dev.source, fake_source)
        self.assertFalse(dev.detector.monitoring_barge_in)

        # Continued user speech + trailing silence emits complete utterance without button press!
        fake_io.readAll.return_value = _pcm_tone(0.30, amp=0.40) + _pcm_silence(1.30)
        dev._read()
        self.assertEqual(len(utterances), 1)
        self.assertGreater(len(utterances[0]), 6400)
        # Still in full-duplex: mic stays open and re-enters barge-in monitoring
        self.assertIs(dev.source, fake_source)
        self.assertTrue(dev.detector.monitoring_barge_in)

    def test_voice_conversation_full_duplex_barge_in_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            prefs = Preferences(tmpdir)
            prefs.set(sttModel="fixture-stt", ttsModel="fixture-tts")
            audio = FullDuplexFakeAudio()
            stt = FakeWorker()
            tts = FakeWorker()
            voice = VoiceConversation(prefs, audio=audio, stt=stt, tts=tts)
            with patch.object(voice, "_preflight"):
                barge_signals: list[float] = []
                messages: list[str] = []
                voice.bargeInDetected.connect(barge_signals.append)
                voice.message.connect(messages.append)

                voice.start(True)
                self.assertTrue(voice.microphoneActive)
                self.assertEqual(voice.state, "listening")

                # User speaks first query
                audio.utterance.emit(_pcm_tone(0.5))
                self.assertEqual(voice.state, "transcribing")
                self.assertTrue(voice.microphoneActive)
                self.assertTrue(audio.barge_in_enabled)

                stt.result.emit({"text": "teknik bir konu anlat"})
                self.assertEqual(messages, ["teknik bir konu anlat"])
                self.assertEqual(voice.state, "thinking")
                self.assertTrue(voice.microphoneActive)

                # Yaver starts speaking reply with keep_input=True
                voice.reply("Bu uzun bir teknik açıklama...", True)
                tts.result.emit({"pcm": base64.b64encode(_pcm_tone(2.0)).decode(), "sampleRate": 22050})
                self.assertEqual(voice.state, "speaking")
                self.assertTrue(voice.microphoneActive)
                self.assertEqual(audio.play_calls[-1]["keep_input"], True)

                # User interrupts mid-sentence!
                audio.bargeIn.emit(4.2)
                self.assertEqual(barge_signals, [4.2])
                self.assertEqual(voice.state, "listening")
                self.assertTrue(voice.microphoneActive)
                self.assertGreaterEqual(audio.stop_output_calls, 1)
                self.assertFalse(voice.resume_timer.isActive())

                # User finishes interrupting command -> transcribed and delivered seamlessly
                audio.utterance.emit(_pcm_tone(0.5))
                stt.result.emit({"text": "dur onu boşver hesap makinesini aç"})
                self.assertEqual(messages[-1], "dur onu boşver hesap makinesini aç")

                # Ending voice conversation closes microphone cleanly
                voice.stop()
                self.assertFalse(voice.active)
                self.assertFalse(voice.microphoneActive)
                self.assertGreaterEqual(audio.stop_input_calls, 1)
                voice.close()


class RootModeAutonomyAndSafetyTests(unittest.TestCase):
    def setUp(self):
        self.reg = CapabilityRegistry()
        DesktopControlService().register_capabilities(self.reg)
        FileOperationService().register_capabilities(self.reg)
        SystemOpsService().register_capabilities(self.reg)
        self.gate = PermissionGate(self.reg, desktop_control_authorized_fn=lambda: False)

    def _plan(self, cap_id: str, params: dict, *, mode: Mode = Mode.ROOT) -> ExecutionPlan:
        spec = self.reg.get(cap_id)
        return ExecutionPlan(
            plan_id="p1",
            title_tr=spec.title_tr,
            objective="durumu incele",
            mode=mode.value,
            steps=(ActionPlanStep(step_id="s1", capability=cap_id, title_tr=spec.title_tr, params=params),),
            max_risk=spec.risk,
            created_monotonic=time.monotonic(),
            origin=TrustBoundary.USER,
            affected_paths=tuple(str(v) for k, v in params.items() if k in ("path", "target", "destination") and v),
        )

    def test_ordinary_desktop_ops_run_autonomously_in_root_without_approval_card(self):
        for cap_id, params in [
            ("desktop.launch_app", {"app_id": "kcalc"}),
            ("desktop.close_app", {"app_id": "kcalc"}),
            ("desktop.focus_app", {"app_id": "brave"}),
            ("desktop.open_url", {"url": "https://www.youtube.com"}),
            ("files.write_text", {"path": "/tmp/yeni_not.txt", "content": "merhaba", "overwrite": False}),
        ]:
            dec = self.gate.evaluate(self._plan(cap_id, params, mode=Mode.ROOT), Mode.ROOT)
            self.assertTrue(dec.allowed, f"{cap_id} should be allowed directly in Root mode: {dec.reason_tr}")
            self.assertFalse(dec.requires_approval, f"{cap_id} should NOT require approval in Root mode")

    def test_advice_mode_still_blocks_state_changing_actions(self):
        for cap_id, params in [
            ("desktop.close_app", {"app_id": "kcalc"}),
            ("desktop.launch_app", {"app_id": "kcalc"}),
            ("files.write_text", {"path": "/tmp/yeni_not.txt", "content": "merhaba"}),
        ]:
            dec = self.gate.evaluate(self._plan(cap_id, params, mode=Mode.ADVICE), Mode.ADVICE)
            self.assertFalse(dec.allowed)

    def test_sensitive_and_destructive_actions_still_require_explicit_root_approval(self):
        for cap_id, params in [
            ("files.trash", {"path": "/tmp/sil.txt"}),
            ("files.trash_batch", {"paths": ["/tmp/a.txt", "/tmp/b.txt"]}),
        ]:
            dec = self.gate.evaluate(self._plan(cap_id, params, mode=Mode.ROOT), Mode.ROOT)
            self.assertTrue(dec.requires_approval, f"{cap_id} must require explicit approval in Root mode: {dec.reason_tr}")
            # Clear Turkish approval description should explain the operation/risk
            self.assertTrue(len(dec.reason_tr) > 20)

    def test_close_app_refuses_unsaved_work_window_without_silent_discard(self):
        self.assertTrue(DesktopControlService._title_suggests_unsaved("*rapor.md — Kate"))
        self.assertTrue(DesktopControlService._title_suggests_unsaved("not.txt [modified]"))
        self.assertTrue(DesktopControlService._title_suggests_unsaved("taslak (kaydedilmemiş)"))
        self.assertFalse(DesktopControlService._title_suggests_unsaved("KCalc"))
        unsaved_win = {
            "app_id": "org.kde.kate",
            "wm_class": "kate",
            "title": "*rapor.md — Kate",
            "pid": 99999,
        }
        svc = DesktopControlService()
        with patch.object(svc.desktop_registry, "resolution", return_value={"target": '{"id":"org.kde.kate","name":"Kate","program":"/usr/bin/kate"}'}), \
             patch.object(svc, "_has_window_backend", return_value=True), \
             patch.object(svc, "_matching_windows", return_value=[unsaved_win]):
            res = svc.close_app("kate")
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("unsaved_work_detected"))
        self.assertIn("kaydedilmemiş", (res.get("error") or res.get("summary") or "").casefold())


class AdaptiveScrollingAndDisplacementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _ensure_qapp()

    def test_vertical_displacement_measures_real_scroll_and_ignores_in_place_video_animation(self):
        bounds = {"x": 0, "y": 0, "width": 1280, "height": 720}
        frame_0 = _make_striped_page_jpg(scroll_offset_y=0)
        frame_scrolled = _make_striped_page_jpg(scroll_offset_y=240)
        frame_video_only = _make_striped_page_jpg(scroll_offset_y=0, video_box_color=(240, 210, 40))

        t0 = time.monotonic()
        res_scroll = DesktopBackendAdapter._estimate_scroll_displacement(frame_0, frame_scrolled, bounds=bounds, screen_size=(1280, 720), direction="down")
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        self.assertTrue(res_scroll["verified"], f"Expected verified scroll: {res_scroll}")
        self.assertGreater(res_scroll["shift_px"], 160)
        self.assertLess(res_scroll["shift_px"], 320)
        self.assertLess(elapsed_ms, 80.0)

        # In-place video player frame update WITHOUT page scrolling MUST NOT register as scrolling!
        res_video = DesktopBackendAdapter._estimate_scroll_displacement(frame_0, frame_video_only, bounds=bounds, screen_size=(1280, 720), direction="down")
        self.assertFalse(res_video["verified"], f"In-place video animation falsely counted as scroll: {res_video}")
        self.assertLess(abs(res_video["shift_px"]), 20)

    def test_portal_scroll_intensity_scaling_local_adaptation_and_browse_cancel(self):
        portal = Mock()
        portal.active = True
        portal._shared_session = True
        portal._stream_size = (1280, 720)
        portal._stream_position = (0, 0)
        portal.scroll_pointer.side_effect = lambda steps, **kw: abs(int(steps))
        portal_session = SimpleNamespace(active=True, live_frame_seq=lambda: 1, latest_frame=lambda **kw: None)

        adapter = DesktopBackendAdapter(portal_session=portal_session, portal_input=portal, input_allowed=lambda: True)
        win = {"app_id": "brave-browser", "wm_class": "brave-browser", "title": "YouTube - Brave", "bounds": {"x": 0, "y": 0, "width": 1280, "height": 720}}

        # 1. Fast scroll with tiny initial shift triggers local adaptation burst in ONE tool call
        frames = [
            (1, _make_striped_page_jpg(scroll_offset_y=0)),
            (2, _make_striped_page_jpg(scroll_offset_y=45)),   # too small -> triggers local adaptation!
            (3, _make_striped_page_jpg(scroll_offset_y=420)),  # strong movement verified!
        ]

        def next_raw(*args, **kwargs):  # the page moves when a burst is sent, not when it is looked at
            return frames[min(portal.scroll_pointer.call_count, len(frames) - 1)]

        def scroll(raw, **kw):
            with patch.object(adapter, "_ensure_target_focused", return_value=win), \
                 patch.object(adapter, "_guard_input_target", return_value=None), \
                 patch.object(adapter, "focused_target", return_value=win), \
                 patch.object(adapter, "focused_window", return_value={"ok": True, "window": win}), \
                 patch.object(adapter, "validate_coordinates_fresh", return_value=(True, "")), \
                 patch.object(adapter, "_grab_live_frame_raw", side_effect=raw), \
                 patch("yaver_linux.agent.desktop_backend.time.sleep", return_value=None):
                return adapter.portal_scroll(direction="down", app_id="brave", capture_after=False, **kw)

        # 0. The page starts to move only after the first look (smooth scrolling): it still counts as moved
        looks = {"n": 0}

        def late_raw(*args, **kwargs):
            looks["n"] += 1
            return frames[0] if looks["n"] < 5 else (9, frames[2][1])

        late = scroll(late_raw, steps=14)
        self.assertTrue(late["displacement_verified"], late["summary"])
        portal.scroll_pointer.reset_mock()
        res = scroll(next_raw, intensity="fast")

        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        self.assertGreaterEqual(res["adaptations"], 1)
        self.assertGreater(res["ticks_sent"], 45)
        self.assertEqual(adapter._last_scroll_app, "brave")

        # 2. Browse mode cancels immediately when cancel_event is set!
        cancel = threading.Event()
        threading.Timer(0.12, cancel.set).start()
        t_start = time.monotonic()
        with patch.object(adapter, "_ensure_target_focused", return_value=win), \
             patch.object(adapter, "_guard_input_target", return_value=None), \
             patch.object(adapter, "focused_target", return_value=win), \
             patch.object(adapter, "focused_window", return_value={"ok": True, "window": win}), \
             patch.object(adapter, "validate_coordinates_fresh", return_value=(True, "")), \
             patch.object(adapter, "_grab_live_frame_raw", return_value=frames[0]):
            res_browse = adapter.portal_scroll(
                direction="down",
                intensity="browse",
                browse_seconds=6.0,
                capture_after=False,
                cancel_event=cancel,
            )
        elapsed_browse = time.monotonic() - t_start
        self.assertTrue(res_browse.get("cancelled"))
        self.assertLess(elapsed_browse, 0.8)


class LivePipeWireStreamAndFocusCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _ensure_qapp()

    def test_live_pipewire_stream_mjpeg_buffer_and_wipe_on_stop(self):
        jpg1 = _make_striped_page_jpg(scroll_offset_y=0)
        jpg2 = _make_striped_page_jpg(scroll_offset_y=180)
        payload = b"noise" + jpg1 + jpg2

        class FakeProc:
            def __init__(self, data: bytes):
                self.stdout = io.BytesIO(data)
                self._terminated = False

            def poll(self):
                return 0 if self._terminated else None

            def terminate(self):
                self._terminated = True

            def wait(self, timeout=None):
                return 0

            def kill(self):
                self._terminated = True

        stream = LivePipeWireStream(
            fd=3,
            node=42,
            fps=4,
            process_factory=lambda fd, node, fps: FakeProc(payload),
        )
        # Wait briefly for reader thread to parse both frames
        deadline = time.monotonic() + 1.5
        while stream.seq < 2 and time.monotonic() < deadline:
            time.sleep(0.01)

        self.assertEqual(stream.seq, 2)
        latest = stream.latest_frame(max_age_s=2.0, wait_timeout_s=0.1)
        self.assertIsNotNone(latest)
        seq, ts, raw = latest
        self.assertEqual(seq, 2)
        self.assertEqual(raw, jpg2)

        # prepare_vision_png accepts JPEG frames cleanly and returns sanitized PNG
        vision = prepare_vision_png(raw)
        self.assertTrue(vision["data_url"].startswith("data:image/png;base64,"))
        self.assertGreater(vision["width"], 0)

        # stop() wipes RAM buffer immediately
        stream.stop()
        self.assertFalse(stream.running)
        self.assertEqual(stream.seq, 0)
        self.assertEqual(stream._frame, b"")
        self.assertIsNone(stream.latest_frame(max_age_s=5.0, wait_timeout_s=0.02))

    def test_focused_window_cache_hits_within_ttl_and_invalidates_on_mutation(self):
        adapter = DesktopBackendAdapter()
        sample = {"focused_window": {"app_id": "brave-browser", "title": "YouTube - Brave", "pid": 123}}
        with patch.object(adapter, "_call_mcp_json", return_value=(True, sample)) as mock_mcp:
            w1 = adapter.focused_window()
            w2 = adapter.focused_window()
            self.assertEqual(w1["window"]["app_id"], "brave-browser")
            self.assertEqual(w2["window"]["app_id"], "brave-browser")
            self.assertEqual(mock_mcp.call_count, 1)

            adapter._notify_desktop_mutation("test")
            adapter.focused_window()
            self.assertEqual(mock_mcp.call_count, 2)


if __name__ == "__main__":
    unittest.main()

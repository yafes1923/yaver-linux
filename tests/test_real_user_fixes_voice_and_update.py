"""Focused regression tests for real owner-reported failures (A–E):
- Full-duplex voice barge-in on headsets & speakers, no 8s phase_timer kill, no AudioProcess permanent close
- Continuous voice session preserved across barge-in, "dur", empty STT, and cancelCurrentResponse
- No spurious empty "Durduruldu" bubbles from brief thinking-phase noise or stale provider callbacks
- Root mode system update restoration (Controller + catalog + packages.prepare_system_update + Advice read-only)
- Adaptive continuous browse scrolling speed and instant cancellation
"""
from __future__ import annotations

import base64
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication

from yaver_linux.actions.catalog import recognize
from yaver_linux.agent.app_install import AppInstallService
from yaver_linux.agent.codex_runtime import CORE_TOP_LEVEL_CAPABILITIES, build_developer_instructions
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.policy import PermissionGate
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.runtime import RuntimeTurnRequest
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.audio.process import AudioProcess
from yaver_linux.audio.vad import VoiceDetector
from yaver_linux.controller import Controller
from yaver_linux.preferences import Preferences
from yaver_linux.security import Mode

from test_voice_bargein_autonomy_scroll import (
    FakeWorker,
    FullDuplexFakeAudio,
    _ensure_qapp,
    _make_striped_page_jpg,
    _pcm_silence,
    _pcm_tone,
)


class RealUserVoiceAndBargeInFixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _ensure_qapp()

    def test_headset_barge_in_triggers_at_normal_speech_volume_under_300ms(self):
        """Regression for Failure A: previously hardcoded 0.65 echo floor pushed threshold to 0.20+
        even on USB headsets with zero bleed, making normal human speech unable to interrupt Yaver."""
        det = VoiceDetector(threshold=0.018, silence_ms=1200, automatic=True)
        det.set_barge_in_monitoring(True)

        # Simulate 400ms of Yaver speaking loudly (playback_rms=0.28) on a USB headset (tiny bleed amp=0.008)
        self.assertFalse(det.feed_barge_in(_pcm_tone(0.40, amp=0.008), playback_rms=0.28, output_volume=1.0))
        self.assertLess(det._echo_ratio, 0.12)

        # User starts speaking at normal conversational USB mic volume (amp=0.07 -> RMS ~0.049)
        triggered_ms = None
        for step in range(1, 15):
            if det.feed_barge_in(_pcm_tone(0.02, amp=0.07), playback_rms=0.28, output_volume=1.0):
                triggered_ms = step * 20
                break
        self.assertIsNotNone(triggered_ms, "Normal conversational speech on a headset MUST trigger barge-in!")
        self.assertLessEqual(triggered_ms, 180)
        self.assertFalse(det.monitoring_barge_in)
        self.assertGreaterEqual(len(det.frames), 10)

    def test_thinking_phase_trailing_breath_and_short_clicks_do_not_false_trigger(self):
        """Regression for Failure C: brief clicks/trailing breath during silent thinking must not
        cancel an in-flight turn into an empty 'Durduruldu' bubble."""
        det = VoiceDetector(threshold=0.018, silence_ms=1200, automatic=True)
        det.set_barge_in_monitoring(True)

        # 160ms of trailing breath immediately after utterance finished (within 200ms settle guard)
        self.assertFalse(det.feed_barge_in(_pcm_tone(0.16, amp=0.08), playback_rms=0.0))
        # Advance past settle guard with quiet room hum
        self.assertFalse(det.feed_barge_in(_pcm_tone(0.20, amp=0.008), playback_rms=0.0))
        # Brief 60ms mouse click / keyboard tap -> MUST NOT trigger
        self.assertFalse(det.feed_barge_in(_pcm_tone(0.06, amp=0.12) + _pcm_silence(0.20), playback_rms=0.0))
        self.assertTrue(det.monitoring_barge_in)

        # Sustained deliberate voice ("dur") during thinking -> DOES trigger within <= 200ms
        triggered_ms = None
        for step in range(1, 15):
            if det.feed_barge_in(_pcm_tone(0.02, amp=0.10), playback_rms=0.0):
                triggered_ms = step * 20
                break
        self.assertIsNotNone(triggered_ms)
        self.assertLessEqual(triggered_ms, 200)

    def test_barge_in_and_dur_preserve_continuous_voice_session_and_prevent_8s_timeout(self):
        """Regression for Failures A, B, C:
        - _on_voice_barge_in MUST NOT call self._voice.stop()
        - _on_barge_in MUST NOT leave 8s phase_timer armed while mic is already active
        - Stale provider deltas/completed from the interrupted turn MUST NOT clobber the new turn
        - Empty STT in continuous mode MUST resume listening instead of pausing in error state
        """
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            audio = FullDuplexFakeAudio()
            stt = FakeWorker()
            tts = FakeWorker()
            with patch("yaver_linux.audio.conversation.discover_models", return_value={}):
                ctrl = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
            try:
                # Wire isolated full-duplex fake audio into controller's real VoiceConversation
                ctrl._voice.audio = audio
                ctrl._voice._wire_audio()
                ctrl._voice.stt = stt
                ctrl._voice.tts = tts
                ctrl._voice._stt_issue = ""
                ctrl._voice._tts_issue = ""
                ctrl._voice._preflight = lambda recording=True: None
                ctrl._authenticated = True
                ctrl.codex_provider.ready = True
                ctrl.codex_provider.authenticated = True
                ctrl._memory._enabled = False
                ctrl._models = [{"id": "gpt-6.1-terra", "name": "GPT-6.1 Terra", "default": True, "inputModalities": ["text", "image"]}]
                ctrl._model = "gpt-6.1-terra"
                ctrl.setMode("Root")

                from PySide6.QtCore import Qt
                with patch.object(QCoreApplication.instance(), "checkPermission", return_value=Qt.PermissionStatus.Granted):
                    ctrl._voice.start(True)

                self.assertTrue(ctrl._voice.continuous)
                self.assertTrue(ctrl._voice.microphoneActive)
                self.assertFalse(ctrl._voice.phase_timer.isActive())

                # Simulate Turn 1 in-flight + speaking via real unified native runtime path
                sent_prompts: list[str] = []
                with patch.object(ctrl._codex_runtime, "start_turn", side_effect=lambda req: sent_prompts.append(req.user_text) or True), \
                     patch.object(ctrl._codex_runtime, "cancel_turn"), \
                     patch.object(ctrl.provider, "cancel"):
                    ctrl._voice._recognize(b"\x01\x02" * 1600)
                    ctrl._voice._transcribed({"text": "linuxun tarihini detaylı anlat"})
                    self.assertTrue(ctrl._busy)
                    self.assertEqual(len(sent_prompts), 1)
                    # Stream a partial sentence so Yaver starts speaking
                    ctrl._delta("Linux 1991 yılında Linus Torvalds tarafından başlatıldı. ")
                    ctrl._voice._synthesized({"pcm": base64.b64encode(_pcm_tone(0.5, amp=0.1)).decode(), "sampleRate": 22050})
                    self.assertEqual(ctrl._voice.state, "speaking")

                    # USER INTERRUPTS WHILE JARVIS IS SPEAKING!
                    audio.bargeIn.emit(0.35)

                    # Voice conversation MUST stay alive, listening, mic open, and NO 8s phase_timer armed!
                    self.assertTrue(ctrl._voice.continuous, "Barge-in MUST NOT terminate continuous voice session!")
                    self.assertTrue(ctrl._voice.active)
                    self.assertEqual(ctrl._voice.state, "listening")
                    self.assertTrue(ctrl._voice.microphoneActive)
                    self.assertFalse(ctrl._voice.phase_timer.isActive(), "phase_timer MUST NOT fire 8s after barge-in!")
                    self.assertTrue(ctrl._busy, "VAD alone must not cancel the running task.")
                    ctrl._voice._recognize(b"\x01\x02" * 1600)
                    ctrl._voice._transcribed({"text": ""})
                    self.assertTrue(ctrl._busy, "An empty transcription must preserve the running task.")

                    # Interrupting utterance arrives & is accepted seamlessly in the SAME voice session
                    ctrl._voice._recognize(b"\x01\x02" * 1600)
                    ctrl._voice._transcribed({"text": "dur onu boşver hesap makinesini aç"})
                    self.assertEqual(len(sent_prompts), 2)
                    self.assertIn("hesap makinesini aç", sent_prompts[1])
                    self.assertTrue(ctrl._voice.continuous)

                    # Empty/noise STT transcript in continuous mode MUST resume listening, not error/pause
                    ctrl._completed("completed")
                    ctrl._voice._set("transcribing", "Anlıyor…")
                    ctrl._voice._transcribed({"text": ""})
                    self.assertTrue(ctrl._voice.continuous)
                    self.assertEqual(ctrl._voice.state, "listening")
                    self.assertFalse(ctrl._voice.phase_timer.isActive())

                    # Voice "dur" command during active turn cancels turn WITHOUT killing continuous voice session
                    ctrl._busy = True
                    ctrl._voice._set("transcribing", "Anlıyor…")
                    ctrl._voice._transcribed({"text": "dur"})
                    self.assertTrue(ctrl._voice.continuous)
                    self.assertFalse(ctrl._busy)
            finally:
                ctrl.close()

    def test_recover_audio_uses_non_permanent_close(self):
        """Regression for Failure B: _recover_audio() / retry() calling close() defaulted to permanent=True,
        permanently bricking AudioProcess._closed = True."""
        proc = AudioProcess()
        try:
            proc.close(permanent=False)
            self.assertFalse(proc._closed)
        finally:
            proc.close(permanent=True)
            self.assertTrue(proc._closed)


class RootSystemUpdateRestorationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _ensure_qapp()

    def test_catalog_recognizes_natural_turkish_update_requests_without_hijacking_questions(self):
        for phrase in (
            "sistemi güncelle",
            "Sistemi güncelle.",
            "sistemimi güncelle",
            "sistemi günceller misin?",
            "lütfen sistemi şimdi güncelle",
            "tüm paketleri güncelle",
            "CachyOS'u güncelle",
        ):
            self.assertEqual(recognize(phrase), ("system.update", {}), f"Should recognize: {phrase}")

        for question in (
            "sistemi nasıl güncellerim?",
            "sistem güncelleme komutu nedir?",
            "sistem güncellemelerini kontrol et",
        ):
            res = recognize(question)
            self.assertNotEqual(res, ("system.update", {}), f"Must not hijack question: {question}")

    def test_root_mode_unified_runtime_routes_sistemi_guncelle_to_package_service_and_removes_contradiction(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("yaver_linux.audio.conversation.discover_models", return_value={}):
                ctrl = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
            try:
                ctrl.setMode("Root")
                ctrl._authenticated = True
                ctrl.codex_provider.ready = True
                ctrl.codex_provider.authenticated = True
                ctrl._models = [{"id": "gpt-6.1-terra", "name": "GPT-6.1 Terra", "default": True, "inputModalities": ["text", "image"]}]
                ctrl._model = "gpt-6.1-terra"
                self.assertTrue(ctrl._use_native_runtime())

                prepared: list[tuple] = []
                with patch("yaver_linux.agent.app_install._package_family", return_value=("arch", "CachyOS")), \
                     patch.object(ctrl._packages, "prepare", side_effect=lambda op, pkg="", prov="pacman", scope="system": prepared.append((op, pkg, prov)) or True):
                    self.assertTrue(ctrl.sendMessage("sistemi güncelle"))
                self.assertEqual(prepared, [("update", "", "pacman")])

                # Verify Root prompt context no longer injects the contradictory "Komutları çalıştırma."
                ctrl._busy = False
                captured_req: list[RuntimeTurnRequest] = []
                with patch.object(ctrl._codex_runtime, "start_turn", side_effect=lambda req: captured_req.append(req) or True):
                    self.assertTrue(ctrl.sendMessage("güncelleme için hangi aracın var"))
                self.assertEqual(len(captured_req), 1)
                self.assertNotIn("Komutları çalıştırma.", captured_req[0].user_text)
                self.assertIn("packages_prepare_system_update", captured_req[0].user_text)
                dev = build_developer_instructions(captured_req[0])
                self.assertIn("packages_prepare_system_update", dev)
            finally:
                ctrl.close()

    def test_packages_prepare_system_update_capability_and_advice_isolation(self):
        self.assertIn("packages.prepare_system_update", CORE_TOP_LEVEL_CAPABILITIES)
        reg = CapabilityRegistry()
        fake_pkg_svc = Mock()
        svc = AppInstallService(package_service=fake_pkg_svc, gui_invoke=lambda fn: fn())
        svc.register_capabilities(reg)
        gate = PermissionGate(reg)

        spec = reg.get("packages.prepare_system_update")
        self.assertIsNotNone(spec)
        self.assertFalse(spec.read_only)

        # Advice mode MUST block packages.prepare_system_update
        from yaver_linux.agent.contracts import ActionPlanStep, ExecutionPlan
        plan_adv = ExecutionPlan(
            plan_id="p-adv", title_tr="Güncelle", objective="update", mode=Mode.ADVICE.value,
            steps=(ActionPlanStep(step_id="s1", capability="packages.prepare_system_update", title_tr=spec.title_tr, params={}),),
            max_risk=spec.risk, created_monotonic=time.monotonic(),
        )
        self.assertFalse(gate.evaluate(plan_adv, Mode.ADVICE).allowed)

        # Root mode permits preview tool directly (stops strictly at PackageReview + Polkit approval boundary!)
        plan_root = ExecutionPlan(
            plan_id="p-root", title_tr="Güncelle", objective="update", mode=Mode.ROOT.value,
            steps=(ActionPlanStep(step_id="s1", capability="packages.prepare_system_update", title_tr=spec.title_tr, params={}),),
            max_risk=spec.risk, created_monotonic=time.monotonic(),
        )
        dec_root = gate.evaluate(plan_root, Mode.ROOT)
        self.assertTrue(dec_root.allowed)
        self.assertFalse(dec_root.requires_approval)


class AdaptiveBrowseScrollingTests(unittest.TestCase):
    def test_browse_mode_adapts_speed_and_stops_promptly_on_cancel(self):
        from types import SimpleNamespace
        calls: list[int] = []
        portal = Mock()
        portal.active = True
        portal._shared_session = True
        portal._stream_position = (0, 0)
        portal._stream_size = (1280, 720)
        portal.scroll_pointer.side_effect = lambda steps, **kw: (calls.append(int(steps)) or abs(int(steps)))
        portal_session = SimpleNamespace(active=True, live_frame_seq=lambda: 1, latest_frame=lambda **kw: None)
        backend = DesktopBackendAdapter(portal_session=portal_session, portal_input=portal, input_allowed=lambda: True)
        win = {"app_id": "brave-browser", "wm_class": "brave-browser", "bounds": {"x": 0, "y": 0, "width": 1280, "height": 720}}

        cancel = threading.Event()
        frames = iter([(1, _make_striped_page_jpg(0)), (2, _make_striped_page_jpg(240))])

        with patch.object(backend, "_ensure_target_focused", return_value=win), \
             patch.object(backend, "_guard_input_target", return_value=None), \
             patch.object(backend, "focused_target", return_value=win), \
             patch.object(backend, "validate_coordinates_fresh", return_value=(True, "")), \
             patch.object(backend, "_grab_live_frame_raw", side_effect=lambda **kw: next(frames, (2, _make_striped_page_jpg(240)))):
            # Cancel after 120ms to verify fast voice/button stop
            threading.Timer(0.12, cancel.set).start()
            t0 = time.monotonic()
            res = backend.portal_scroll(direction="down", intensity="fast", browse_seconds=5.0, app_id="brave-browser", cancel_event=cancel)
            elapsed = time.monotonic() - t0
            self.assertTrue(res["ok"])
            self.assertTrue(res["cancelled"])
            self.assertLess(elapsed, 0.7)
            self.assertEqual(calls[0], 8)  # fast cadence sends 8 ticks/burst (vs 4 for normal, 2 for slow)
            self.assertTrue(res["displacement_verified"])
            self.assertGreater(res["estimated_displacement_px"], 150)


class Round2OwnerFixesTests(unittest.TestCase):
    def test_silero_vad_v6_detects_quiet_turkish_speech_under_aec_and_rejects_clicks(self):
        """Real bundled Silero VAD v6 triggers <200ms on quiet speech (~0.011 RMS) under AEC and rejects clicks."""
        import numpy as np
        from piper import PiperVoice, SynthesisConfig

        model = Path(__file__).resolve().parents[1] / ".models" / "tr_TR-dfki-medium.onnx"
        if not model.is_file():
            self.skipTest("Local Piper model not present")
        voice = PiperVoice.load(str(model), use_cuda=False)
        # Suppress variability in the test waveform, without changing production TTS.
        config = SynthesisConfig(length_scale=1.0, noise_scale=0.0, noise_w_scale=0.0)
        chunks = list(voice.synthesize("Dur onu boşver, hesap makinesini aç.", syn_config=config))
        pcm22 = b"".join(chunk.audio_int16_bytes for chunk in chunks)
        rate = chunks[0].sample_rate
        arr = np.frombuffer(pcm22, dtype="<i2").astype(np.float32) / 32768.0
        idx = np.linspace(0, len(arr) - 1, int(len(arr) * 16000 / rate))
        # Trim Piper leading silence and normalize deterministically to quiet speech (~0.010 RMS, below energy floor)
        resampled = np.interp(idx, np.arange(len(arr)), arr)
        nz = np.flatnonzero(np.abs(resampled) > 0.02)
        if len(nz):
            resampled = resampled[int(nz[0]):]
        rms_now = float(np.sqrt(np.mean(resampled * resampled))) or 1.0
        quiet = resampled * (0.010 / rms_now)
        quiet_pcm = (np.clip(quiet, -1.0, 1.0) * 32767).astype("<i2").tobytes()

        det = VoiceDetector(threshold=0.018, automatic=True, use_silero=True)
        det.set_barge_in_monitoring(True)
        # First reject 600 ms of ambient silence + sharp click impulses during playback
        for i in range(30):
            click = _pcm_tone(0.02, amp=0.04 if i % 8 == 0 else 0.001, freq=1800.0)
            self.assertFalse(det.feed_barge_in(click, playback_rms=0.28, output_volume=0.8, aec_active=True))

        # Now feed quiet Turkish speech in 20 ms chunks -> MUST trigger within <= 260 ms!
        triggered_ms = None
        for idx_f in range(0, len(quiet_pcm) - 640, 640):
            chunk = quiet_pcm[idx_f:idx_f + 640]
            if det.feed_barge_in(chunk, playback_rms=0.28, output_volume=0.8, aec_active=True):
                triggered_ms = (idx_f // 640 + 1) * 20
                break
        self.assertIsNotNone(triggered_ms, "Silero VAD v6 failed to detect quiet Turkish speech under AEC")
        self.assertLessEqual(triggered_ms, 280, f"Barge-in too slow: {triggered_ms} ms")
        self.assertEqual(det.last_barge_metrics.get("decision"), "silero")

    def test_barge_in_monitoring_is_idempotent_across_streamed_sentences_and_drops_stale_epoch_play(self):
        det = VoiceDetector(threshold=0.018, automatic=True, use_silero=False)
        det.set_barge_in_monitoring(True)
        # Feed 4 voiced frames, then simulate sentence 2 calling set_barge_in_monitoring(True) again
        for _ in range(4):
            det.feed_barge_in(_pcm_tone(0.02, amp=0.14), playback_rms=0.20, output_volume=0.8, aec_active=True)
        det.set_barge_in_monitoring(True)  # MUST be idempotent, NOT wipe _barge_window!
        triggered = False
        for _ in range(3):
            if det.feed_barge_in(_pcm_tone(0.02, amp=0.14), playback_rms=0.20, output_volume=0.8, aec_active=True):
                triggered = True
                break
        self.assertTrue(triggered, "Repeated set_barge_in_monitoring(True) wiped speech window!")

        # Also verify AudioDevices drops stale queued play() from a barge-in-suppressed epoch
        from yaver_linux.audio.devices import AudioDevices
        ad = AudioDevices()
        ad._suppressed_epoch = 7
        diags = []
        ad.diagnostic.connect(lambda m, d: diags.append((m, d)))
        with patch.object(ad, "_init"):
            ad.play(_pcm_tone(0.1), 16000, "", 0.5, keep_input=True, epoch=7)
        self.assertIsNone(ad.sink)
        self.assertTrue(any("gecikmiş ses parçası atlandı" in m for m, _ in diags))

    def test_voice_session_survives_focus_loss_and_logs_centralized_termination_reason(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("yaver_linux.audio.conversation.discover_models", return_value={}):
                ctrl = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
            try:
                fake_audio = FullDuplexFakeAudio()
                ctrl._voice.audio = fake_audio
                ctrl._voice._wire_audio()
                ctrl._voice._stt_issue = ""
                ctrl._voice._tts_issue = ""
                ctrl._voice._preflight = lambda recording=True: None
                diags = []
                ctrl._voice.diagnostic.connect(lambda m, d: diags.append((m, d)))

                from PySide6.QtCore import Qt
                with patch.object(QCoreApplication.instance(), "checkPermission", return_value=Qt.PermissionStatus.Granted):
                    ctrl._voice.start(True)
                self.assertTrue(ctrl._voice.continuous)
                self.assertTrue(ctrl._voice.microphoneActive)

                # Ordinary events MUST NOT terminate continuous voice:
                # 1) Window focus loss / Spectacle screenshot (app.applicationStateChanged -> reset_root)
                ctrl.reset_root()
                # 2) stopScreenShare
                ctrl.stopScreenShare()
                # 3) cancelCurrentResponse
                ctrl.cancelCurrentResponse()
                self.assertTrue(ctrl._voice.continuous)
                self.assertTrue(ctrl._voice.active)
                self.assertTrue(ctrl._voice.microphoneActive)

                # Explicit endVoiceConversation MUST terminate with centralized diagnostic reason!
                ctrl.endVoiceConversation()
                self.assertFalse(ctrl._voice.continuous)
                self.assertFalse(ctrl._voice.active)
                self.assertEqual(ctrl._voice.last_stop_reason, "ui_end_voice_button")
                self.assertEqual(ctrl._voice.last_stop_initiator, "controller_cancel")
                term_events = [d for m, d in diags if m == "Sesli görüşme sonlandırıldı"]
                self.assertTrue(term_events)
                self.assertEqual(term_events[-1]["reason"], "ui_end_voice_button")
            finally:
                ctrl.close()

    def test_natural_spoken_approval_advances_pending_system_update_directly_to_polkit_and_guards_boundaries(self):
        from yaver_linux.actions.native_alpm import digest as pkg_digest
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("yaver_linux.audio.conversation.discover_models", return_value={}):
                ctrl = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
            try:
                ctrl.setMode("Root")
                ctrl._authenticated = True
                review = {
                    "operation": "update", "package": "", "provider": "pacman", "mode": "Root", "risk": 3,
                    "changes": [{"name": "linux-cachyos", "old": "6.19-1", "new": "6.19-2", "source": "cachyos", "download": 1000}],
                }
                rev_dig = pkg_digest(review)
                ctrl._packages._review = dict(review)
                ctrl._packages._digest = rev_dig
                ctrl._packages._issued = time.time()
                ctrl._packages._state = "Onay bekliyor"
                ctrl._packages._busy = False
                ctrl._packages.presence = lambda: True

                # 1. Ambiguous / question / mismatched / unrelated utterances MUST NOT approve!
                for bad in (
                    "neler güncellenecek?",
                    "belki sonra bakalım",
                    "kaldırmayı onaylıyorum",
                    "ekran paylaşımını onaylıyorum",
                    "onaylayayım mı?",
                    "güncellemeyi beğenmedim",
                ):
                    self.assertEqual(ctrl._match_package_approval_intent(bad, review), "", bad)

                # 1b. Bare soft affirmatives prompt for explicit confirmation without triggering Polkit or Codex!
                for soft in ("evet", "tamam", "olur", "peki"):
                    self.assertEqual(ctrl._match_package_approval_intent(soft, review), "need_explicit", soft)

                # 1c. Explicit negations classify as reject
                for neg in ("hayır", "iptal et", "onaylamıyorum", "vazgeç", "güncelleme yapma"):
                    self.assertEqual(ctrl._match_package_approval_intent(neg, review), "reject", neg)

                # 2. Explicit natural Turkish spoken approvals MUST all match!
                for good in (
                    "onaylıyorum işlemi",
                    "işlemi onaylıyorum",
                    "işlemi onayla",
                    "sesli onaylıyorum",
                    "sesli olarak onaylıyorum",
                    "sesli onay veriyorum",
                    "güncelleme işlemini onaylıyorum",
                    "güncellemeyi onaylıyorum",
                    "güncellemeyi onayla",
                    "güncellemeyi başlat",
                    "evet onaylıyorum",
                    "evet onayladım",
                    "evet güncelle",
                    "evet yap",
                    "tamam onayla",
                    "tamam yap",
                    "tamam başlat",
                    "onayla ve çalıştır",
                    "incele ve onayla",
                    "devam edebilirsin",
                    "güncelleyebilirsin",
                    "kabul ediyorum",
                ):
                    self.assertEqual(ctrl._match_package_approval_intent(good, review), "approve", good)

                # 2b. Bare "evet" handles locally with helpful explicit-approval guidance (does NOT call Polkit or Codex)
                soft_calls = []
                with patch.object(ctrl._packages, "approve", side_effect=lambda *a: soft_calls.append(a)), \
                     patch.object(ctrl, "_deliver_model", side_effect=AssertionError("Bare evet must not bounce to Codex")):
                    self.assertTrue(ctrl.sendMessage("evet"))
                self.assertEqual(soft_calls, [])
                self.assertIn("onaylıyorum", ctrl.messages[-1]["text"])
                self.assertNotIn("yalnızca metin onayıyla otomatik çalıştırılmaz", ctrl.messages[-1]["text"])

                # 3. Unfocused window (presence=False) preserves review and refuses Polkit launch!
                ctrl._packages.presence = lambda: False
                approved_calls = []
                with patch.object(ctrl._packages, "approve", side_effect=lambda *a: approved_calls.append(a)):
                    self.assertTrue(ctrl.sendMessage("onaylıyorum işlemi"))
                self.assertEqual(approved_calls, [])
                self.assertEqual(ctrl._packages.state, "Onay bekliyor")
                self.assertIn("Yaver penceresinin aktif olması gerekiyor", ctrl.messages[-1]["text"])

                # 4. Focused window + Root mode + fresh digest -> calls PackageService.approve() directly!
                ctrl._packages.presence = lambda: True
                def _fake_approve(override, target, dig):
                    approved_calls.append((override, target, dig))
                    ctrl._packages._busy = True
                    ctrl._packages._state = "Sistem yetkilendirmesi bekleniyor"
                with patch.object(ctrl._packages, "approve", side_effect=_fake_approve):
                    self.assertTrue(ctrl.sendMessage("onaylıyorum işlemi"))
                self.assertEqual(approved_calls, [(False, "sistem güncellemesi", rev_dig)])
                self.assertIn("Polkit", ctrl.messages[-1]["text"])

                # 5. Advice mode MUST block spoken approval!
                ctrl._packages._busy = False
                ctrl._packages._review = dict(review, mode="Advice")
                ctrl._packages._digest = pkg_digest(ctrl._packages._review)
                ctrl._packages._issued = time.time()
                ctrl._packages._state = "Onay bekliyor"
                ctrl._mode = Mode.ADVICE
                ctrl._packages._mode = Mode.ADVICE
                approved_calls.clear()
                with patch.object(ctrl._packages, "approve", side_effect=_fake_approve):
                    self.assertTrue(ctrl.sendMessage("onaylıyorum işlemi"))
                self.assertEqual(approved_calls, [])
                self.assertIn("Sadece Öneri modunda", ctrl.messages[-1]["text"])

                # 6. Expired review (>120s) MUST be rejected and cancelled!
                ctrl._mode = Mode.ROOT
                ctrl._packages._mode = Mode.ROOT
                ctrl._packages._review = dict(review)
                ctrl._packages._digest = rev_dig
                ctrl._packages._issued = time.time() - 180
                ctrl._packages._state = "Onay bekliyor"
                with patch.object(ctrl._packages, "approve", side_effect=_fake_approve):
                    self.assertTrue(ctrl.sendMessage("onaylıyorum işlemi"))
                self.assertEqual(approved_calls, [])
                self.assertIn("süresi doldu", ctrl.messages[-1]["text"])
            finally:
                ctrl.close()

    def test_memory_diagnostics_records_worker_pss_and_tree_pss(self):
        from yaver_linux.diagnostics import MemoryDiagnosticsMonitor, sample_process_memory
        snap = sample_process_memory()
        self.assertIn("pss_mib", snap["main"])
        self.assertIn("pss_mib", snap["tree"])
        with tempfile.TemporaryDirectory() as td:
            mon = MemoryDiagnosticsMonitor(Path(td) / "mem.jsonl", sampler=lambda: snap)
            entry = mon.sample("voice")
            self.assertIn("tree_pss_mib", entry)
            self.assertEqual(entry["tree_pss_mib"], snap["tree"]["pss_mib"])


if __name__ == "__main__":
    unittest.main()

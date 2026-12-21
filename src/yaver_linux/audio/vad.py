"""Bounded energy + bundled Silero VAD v6 neural detector for 16 kHz mono int16 PCM.

Uses the `silero_vad_v6.onnx` model already bundled with `faster-whisper` (1.24 MB,
~0.07 ms/32ms frame on CPU via `onnxruntime`, zero downloads / zero extra packages)
for real speech vs noise/click discrimination, paired with PipeWire WebRTC AEC when
available and an online adaptive acoustic-echo estimator as fallback.
"""
from array import array
from collections import deque
from importlib.util import find_spec
import math
import os
from pathlib import Path
import sys

try:
    import numpy as _np
except ImportError:
    _np = None


def samples(pcm):
    values = array('h', pcm[:len(pcm) // 2 * 2])
    if sys.byteorder != 'little':
        values.byteswap()
    return values


def rms(pcm):
    n_bytes = len(pcm) // 2 * 2
    if not n_bytes:
        return 0.0
    if _np is not None:
        arr = _np.frombuffer(pcm, dtype='<i2', count=n_bytes // 2).astype(_np.float64)
        return float(_np.sqrt(_np.mean(arr * arr))) / 32768.0
    values = samples(pcm)
    return math.sqrt(sum(v * v for v in values) / max(1, len(values))) / 32768


class SileroSpeechDetector:
    """Lightweight streaming Silero VAD v6 ONNX wrapper (512 samples = 32 ms @ 16 kHz)."""

    chunk_samples = 512
    context_samples = 64
    chunk_bytes = chunk_samples * 2  # 1024 bytes = 32 ms @ 16 kHz int16

    def __init__(self):
        self._sess = None
        self._np = None
        self._init_attempted = False
        self.available = False
        self._h = None
        self._c = None
        self._ctx = None
        self._pending = b''
        self.last_prob = 0.0

    def _ensure_loaded(self) -> bool:
        if self._init_attempted:
            return self.available
        self._init_attempted = True
        if os.environ.get('YAVER_DISABLE_SILERO_VAD', '').strip().lower() in ('1', 'true', 'yes'):
            return False
        try:
            import numpy as np
            import onnxruntime as ort

            spec = find_spec('faster_whisper')
            if spec is None or not spec.origin:
                return False
            model_path = Path(spec.origin).parent / 'assets' / 'silero_vad_v6.onnx'
            if not model_path.is_file():
                return False
            opts = ort.SessionOptions()
            opts.inter_op_num_threads = 1
            opts.intra_op_num_threads = 1
            opts.enable_cpu_mem_arena = False
            opts.enable_mem_pattern = False
            opts.log_severity_level = 3
            self._sess = ort.InferenceSession(
                str(model_path),
                providers=['CPUExecutionProvider'],
                sess_options=opts,
            )
            self._np = np
            self.available = True
            self.reset()
        except Exception:
            self._sess = None
            self.available = False
        return self.available

    def reset(self) -> None:
        self._pending = b''
        self.last_prob = 0.0
        if self.available and self._np is not None:
            np = self._np
            self._h = np.zeros((1, 1, 128), dtype=np.float32)
            self._c = np.zeros((1, 1, 128), dtype=np.float32)
            self._ctx = np.zeros((1, self.context_samples), dtype=np.float32)

    def feed_pcm(self, pcm: bytes) -> list[tuple[float, float]]:
        """Return list of `(speech_prob, chunk_rms)` for each complete 32 ms chunk."""
        if not pcm or not self._ensure_loaded():
            return []
        np = self._np
        self._pending += pcm
        out: list[tuple[float, float]] = []
        while len(self._pending) >= self.chunk_bytes:
            raw = self._pending[:self.chunk_bytes]
            self._pending = self._pending[self.chunk_bytes:]
            chunk = (np.frombuffer(raw, dtype='<i2').astype(np.float32) / 32768.0).reshape(1, self.chunk_samples)
            c_rms = float(np.sqrt(np.mean(chunk * chunk)))
            inp = np.concatenate([self._ctx, chunk], axis=1)
            self._ctx = chunk[:, -self.context_samples:]
            try:
                probs, self._h, self._c = self._sess.run(None, {'input': inp, 'h': self._h, 'c': self._c})
                prob = float(probs.ravel()[0])
            except Exception:
                prob = 0.0
            self.last_prob = prob
            out.append((prob, c_rms))
        return out


class VoiceDetector:
    frame_bytes = 640  # 20 ms @ 16 kHz mono int16
    # After 400 ms of quiet the recording is offered for transcription while the rest of the silence is counted
    # (idea: Freefall, MIT, audio/early.py). finish() trims to 300 ms of quiet, so both are the same bytes.
    early_frames = 20

    def __init__(self, threshold=0.018, silence_ms=1200, max_seconds=20, automatic=True, *, use_silero=True):
        self.threshold = threshold
        self.silence_frames = silence_ms // 20
        self.max_frames = max_seconds * 50
        self.automatic = automatic
        self.monitoring_barge_in = False
        self._silero = SileroSpeechDetector() if use_silero else None
        self.last_barge_metrics = {}
        self.last_utterance_ms = 0.0
        self.reset()

    def reset(self):
        self.pending = b''
        # Keep 500 ms rolling pre-roll (25 x 20ms) so barge-in & speech onsets never clip the first word.
        self.preroll = deque(maxlen=25)
        self.frames = []
        self.voiced = 0
        self.silent = 0
        self._onset_hits = 0
        self._last_silero_active = False
        self._silero_speech_frames = 0
        self._silero_peak_prob = 0.0
        self._energy_peak_rms = 0.0
        self.limit_reached = False
        self.early = None  # bytes: transcribe now; b'': speech went on, forget it
        self._early_offered = False
        self._barge_window = deque(maxlen=9)
        self._silero_window = deque(maxlen=5)
        self._barge_pending = b''
        self._echo_ratio = 0.30
        self._aec_echo_ratio = 0.08
        self._noise_floor = max(0.0015, min(0.0035, self.threshold * 0.20))
        self._settle_frames = 0
        self._post_tts_guard_frames = 0
        self._last_aec_active = False
        self._last_barge_thresh = round(self.threshold * 2.1, 5)
        if self._silero is not None and self._silero.available:
            self._silero.reset()

    def set_barge_in_monitoring(self, enabled: bool, *, aec_active: bool | None = None):
        target = bool(enabled)
        if target and self.monitoring_barge_in:
            # Idempotent while already monitoring: NEVER wipe accumulated speech frames/window
            # when streaming TTS transitions from sentence N to sentence N+1!
            return
        was_monitoring = self.monitoring_barge_in
        self.monitoring_barge_in = target
        self._barge_window.clear()
        self._silero_window.clear()
        self._barge_pending = b''
        if aec_active is not None:
            self._last_aec_active = bool(aec_active)
        if self._silero is not None and self._silero.available:
            self._silero.reset()
        if target:
            self.frames = []
            self.voiced = 0
            self.silent = 0
            self.limit_reached = False
            self.pending = b''
            self._post_tts_guard_frames = 0
            # Ignore 200ms of trailing breath/release noise right after an utterance ends
            # (bypassed immediately once TTS playback is active).
            self._settle_frames = 10
        elif was_monitoring:
            # Short post-TTS acoustic decay guard so speaker tail after playback finishes
            # cannot false-trigger capture or create a "Tam anlayamadım" loop.
            self.frames = []
            self.preroll.clear()
            self.voiced = 0
            self.silent = 0
            self._onset_hits = 0
            self._last_silero_active = False
            self._silero_speech_frames = 0
            self._silero_peak_prob = 0.0
            self._energy_peak_rms = 0.0
            self.limit_reached = False
            self.pending = b''
            self._post_tts_guard_frames = 4 if self._last_aec_active else 9

    def _promote_barge_in(self) -> bool:
        """Promote rolling 500 ms pre-roll into active utterance capture so the first word is preserved."""
        silero_hits = sum(self._silero_window)
        barge_hits = sum(self._barge_window)
        metrics = self.last_barge_metrics or {}
        vad_prob = float(metrics.get('vad_prob', 0.0) or 0.0)
        in_rms = float(metrics.get('in_rms', 0.0) or 0.0)
        self.frames = list(self.preroll)
        self.preroll.clear()
        self.voiced = max(7, barge_hits, silero_hits * 2)
        self._silero_speech_frames = max(self._silero_speech_frames, 6, silero_hits * 2)
        self._silero_peak_prob = max(self._silero_peak_prob, vad_prob, 0.55)
        if in_rms > self._energy_peak_rms:
            self._energy_peak_rms = in_rms
        self._last_silero_active = bool(silero_hits > 0 or vad_prob >= 0.50)
        self.silent = 0
        self.limit_reached = False
        self._post_tts_guard_frames = 0
        self.pending = self._barge_pending
        self._barge_pending = b''
        self._barge_window.clear()
        self._silero_window.clear()
        self.monitoring_barge_in = False
        return True

    def feed_barge_in(
        self,
        pcm: bytes,
        *,
        playback_rms: float = 0.0,
        output_volume: float = 1.0,
        aec_active: bool = False,
    ) -> bool:
        """Monitor mic frames during TTS or tool execution; return True when sustained user speech is detected.

        Two cooperating layers:
        1. Bundled Silero VAD v6 neural speech detector (32 ms frames, 0.07 ms CPU):
           - With PipeWire WebRTC AEC (`aec_active=True`), Yaver's playback is already
             cancelled before capture, so even quiet natural speech (`RMS ~0.010+`) triggers
             within ~128–160 ms (4/5 frames) while clicks/taps/fans are rejected.
           - Without AEC (`aec_active=False`), Silero confirms human speech over low headset
             bleed (`_echo_ratio <= 0.14`) and during silent thinking.
        2. Online adaptive energy + echo-coupling gate:
           - Rejects open-speaker bleed (`_echo_ratio` adapts up to 0.48) and preserves
             fast deterministic interruption even if Silero is unavailable.
        """
        if not pcm:
            return False
        self._last_aec_active = bool(aec_active)
        self._barge_pending += pcm
        eff_play = playback_rms * max(0.25, float(output_volume)) if playback_rms > 0.002 else 0.0

        # Feed neural Silero VAD (32 ms frames) when enabled
        silero_triggered = False
        silero_peak_prob = 0.0
        if self._silero is not None and not (eff_play == 0.0 and self._settle_frames > 0):
            for prob, c_rms in self._silero.feed_pcm(pcm):
                if prob > silero_peak_prob:
                    silero_peak_prob = prob
                if aec_active:
                    residual_floor = eff_play * self._aec_echo_ratio if eff_play > 0.0 else 0.0
                    min_speech_rms = max(0.007, self._noise_floor * 2.4, residual_floor + 0.005)
                    s_hit = (prob >= 0.60) and (c_rms >= min_speech_rms)
                elif eff_play > 0.0:
                    # Without AEC: allow neural speech trigger once headset bleed ratio is low
                    echo_floor = eff_play * self._echo_ratio
                    s_hit = (
                        prob >= 0.64
                        and self._echo_ratio <= 0.15
                        and c_rms >= max(0.011, echo_floor + 0.009)
                    )
                else:
                    # Silent thinking/tool phase: Silero separates real speech from clicks/keyboard taps
                    s_hit = (prob >= 0.68) and (c_rms >= max(0.009, self._noise_floor * 2.6))
                self._silero_window.append(1 if s_hit else 0)
                if len(self._silero_window) >= 4 and sum(self._silero_window) >= 4:
                    silero_triggered = True

        last_level = 0.0
        last_thresh = self._last_barge_thresh
        energy_triggered = False
        while len(self._barge_pending) >= self.frame_bytes:
            frame = self._barge_pending[:self.frame_bytes]
            self._barge_pending = self._barge_pending[self.frame_bytes:]
            self.preroll.append(frame)
            level = rms(frame)
            last_level = level
            if eff_play > 0.0:
                self._settle_frames = 0
                if aec_active:
                    echo_floor = eff_play * self._aec_echo_ratio
                    barge_thresh = max(self.threshold * 1.4, echo_floor + 0.012)
                    hit = level >= barge_thresh
                    if not hit:
                        obs = min(0.25, max(0.01, level / max(0.01, eff_play)))
                        self._aec_echo_ratio = max(0.01, self._aec_echo_ratio * 0.85 + obs * 0.15)
                else:
                    echo_floor = eff_play * self._echo_ratio
                    barge_thresh = max(self.threshold * 2.1, echo_floor + max(self.threshold * 1.15, 0.018))
                    hit = level >= barge_thresh
                    if not hit:
                        obs_ratio = min(0.48, max(0.025, level / max(0.01, eff_play)))
                        if obs_ratio < self._echo_ratio:
                            self._echo_ratio = max(0.025, self._echo_ratio * 0.82 + obs_ratio * 0.18)
                        else:
                            self._echo_ratio = min(0.48, self._echo_ratio * 0.92 + obs_ratio * 0.08)
                last_thresh = barge_thresh
                self._barge_window.append(1 if hit else 0)
                recent_8 = list(self._barge_window)[-8:]
                if len(recent_8) >= 6 and sum(recent_8) >= 6:
                    energy_triggered = True
                    break
            else:
                if self._settle_frames > 0:
                    self._settle_frames -= 1
                    continue
                barge_thresh = max(self.threshold * 2.1, self._noise_floor * 2.6 + 0.016)
                last_thresh = barge_thresh
                hit = level >= barge_thresh
                if not hit:
                    self._noise_floor = min(0.025, max(0.001, self._noise_floor * 0.90 + level * 0.10))
                self._barge_window.append(1 if hit else 0)
                if len(self._barge_window) >= 7 and sum(self._barge_window) >= 7:
                    energy_triggered = True
                    break

        self._last_barge_thresh = last_thresh
        # Reject keyboard/desk knocks when Silero is active and confidently reports non-speech (<0.15)
        if energy_triggered and not silero_triggered and self._silero is not None and getattr(self._silero, 'available', False):
            if silero_peak_prob < 0.15 and last_level < (last_thresh * 1.8):
                energy_triggered = False
        triggered = bool(silero_triggered or energy_triggered)
        self.last_barge_metrics = {
            'in_rms': round(last_level, 5),
            'out_rms': round(eff_play, 5),
            'barge_thresh': round(last_thresh, 5),
            'echo_ratio': round(self._aec_echo_ratio if aec_active else self._echo_ratio, 4),
            'noise_floor': round(self._noise_floor, 5),
            'vad_prob': round(silero_peak_prob, 4),
            'aec_active': bool(aec_active),
            'decision': 'silero' if silero_triggered else ('energy' if energy_triggered else 'none'),
            'energy_hits': sum(self._barge_window),
            'silero_hits': sum(self._silero_window),
        }
        if triggered:
            return self._promote_barge_in()
        return False

    def feed(self, pcm):
        if self.limit_reached:
            return None
        self.pending += pcm
        while len(self.pending) >= self.frame_bytes:
            frame, self.pending = self.pending[:self.frame_bytes], self.pending[self.frame_bytes:]
            if self._post_tts_guard_frames > 0:
                self._post_tts_guard_frames -= 1
                continue
            level = rms(frame)
            if level > self._energy_peak_rms:
                self._energy_peak_rms = level
            silero_available = False
            if self._silero is not None:
                in_speech = bool(self.frames and self.voiced >= 5)
                min_quiet_rms = (
                    max(0.0028, self._noise_floor * 1.40)
                    if in_speech
                    else max(0.0040, self._noise_floor * 1.60)
                )
                min_prob = 0.42 if in_speech else 0.55
                chunks = self._silero.feed_pcm(frame)
                silero_available = bool(self._silero.available)
                if chunks:
                    chunk_max_prob = max(prob for prob, _ in chunks)
                    if chunk_max_prob > self._silero_peak_prob:
                        self._silero_peak_prob = chunk_max_prob
                    self._last_silero_active = any(prob >= min_prob and c_rms >= min_quiet_rms for prob, c_rms in chunks)
                elif level < min_quiet_rms:
                    self._last_silero_active = False
            silero_active = bool(self._last_silero_active) if silero_available else False
            if silero_active:
                self._silero_speech_frames += 1

            # When Silero neural VAD is available, require neural speech confirmation instead of
            # letting room noise / mic hiss / breath trigger energy-only OR bypasses.
            # Keep an extreme high-SNR fallback (>=0.085 RMS & >=8x noise floor) for synthetic tones
            # or when Silero is unavailable.
            high_snr_fallback = level >= max(0.085, self.threshold * 4.5, self._noise_floor * 8.0)
            if silero_available:
                active = silero_active or high_snr_fallback
            elif self.frames and self.voiced >= 5:
                cont_thresh = max(0.0042, self.threshold * 0.55)
                active = level >= cont_thresh
            else:
                active = level >= self.threshold

            onset_bonus = 0
            if not self.frames:
                self.preroll.append(frame)
                if not active:
                    self._onset_hits = 0
                    self._noise_floor = min(0.040, max(0.0008, self._noise_floor * 0.94 + level * 0.06))
                    continue
                if not high_snr_fallback:
                    self._onset_hits += 1
                    if self._onset_hits < 2:
                        continue
                    onset_bonus = self._onset_hits - 1
                self._onset_hits = 0
                self.frames = list(self.preroll)
                self.preroll.clear()
            else:
                self.frames.append(frame)
            self.voiced += int(active) + onset_bonus
            self.silent = 0 if active else self.silent + 1
            if self.automatic:
                if self.silent == self.early_frames and self.silent < self.silence_frames:
                    self.early = self._recording()
                    self._early_offered = self.early is not None
                elif active and self._early_offered:
                    self.early, self._early_offered = b'', False
            if not self.automatic and len(self.frames) >= self.max_frames:
                # Keep the bounded recording until release; holding PTT never
                # submits a question, even when the 20-second buffer is full.
                self.limit_reached = True
                self.pending = b''
                return None
            if (self.automatic and self.silent >= self.silence_frames) or len(self.frames) >= self.max_frames:
                return self.finish()
        return None

    def _recording(self):
        silero_loaded = bool(self._silero is not None and self._silero.available)
        high_snr = self._energy_peak_rms >= max(0.085, self.threshold * 4.5)
        has_real_speech = self.voiced >= 7
        if has_real_speech and silero_loaded and not high_snr:
            # Require at least ~100 ms (5 frames) of neural speech and peak prob >= 0.50
            if self._silero_speech_frames < 5 or self._silero_peak_prob < 0.50:
                has_real_speech = False
        frames = list(self.frames)
        if has_real_speech and self.silent > 15 and len(frames) > self.silent:
            # Trim excessive trailing silence (keep 300 ms = 15 frames) so Whisper does not hallucinate on dead air
            trim_count = self.silent - 15
            frames = frames[:-trim_count]
        return b''.join(frames) if has_real_speech else None

    def finish(self):
        result = self._recording()
        self.last_utterance_ms = round(len(result) / 32.0, 1) if result else 0.0
        self.reset()
        return result

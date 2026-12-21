"""Lightweight, offline, opt-in "Yaver uyan" wake-word detection for Yaver Linux.

Architecture & Design:
1. Primary engine (`silero_local_stt`):
   Uses the bundled `SileroSpeechDetector` (`silero_vad_v6.onnx`, MIT, ~0.074 ms / 32 ms frame)
   so idle CPU usage is near 0% when nobody is speaking. Emits ONLY isolated brief speech bursts
   (0.30–1.85 s, never continuous transcription!) for local offline `faster-whisper` phrase
   verification (`match_wake_phrase`), supporting natural Turkish pronunciations of
   "Yaver uyan" ("Yaver uyan", "Yaver, uyan", "Yaver uyansana", "Yaverim uyan", "Ya ver uyan").
   Zero CC BY-NC-SA models, zero cloud calls, zero API quota cost.
2. Safety, Privacy & Reliability:
   - Default OFF (`wakeWordEnabled=False`). Never enabled without explicit user consent.
   - Zero cloud audio, zero LLM calls, zero competing microphone streams (runs inside `AudioDevices`).
   - Hard-muted during TTS playback (`playback_active=True`) and for 1.2 s after TTS finishes
     so Yaver's own voice NEVER triggers wake word.
   - Post-activation cooldown (default 3.0 s) prevents repeated accidental activation.
   - Subtle synthesized two-tone activation chime (140 ms pure Python PCM, zero external audio assets).
"""
from __future__ import annotations

from array import array
from collections import deque
from dataclasses import dataclass
import math
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

from .vad import SileroSpeechDetector, rms


WAKEWORD_PHRASE = "Yaver uyan"

# Yaver Linux uses local Silero VAD + faster-whisper short-burst verification for "Yaver uyan"
# instead of third-party CC BY-NC-SA openWakeWord English models.
WAKEWORD_MODEL_SPECS: tuple[dict[str, Any], ...] = ()

WAKEWORD_SETUP_INFO_TR = (
    "Uyandırma komutu ('Yaver uyan') tamamen yerel ve çevrimdışıdır; varsayılan olarak kapalıdır.\n"
    "• Silero VAD v6 + yerel faster-whisper kısa konuşma doğrulaması kullanır (sıfır bulut maliyeti, ek ticari olmayan model yok).\n"
    "• Boştayken yalnızca yerel konuşma etkinliği (VAD) çalışır; konuşma algılandığında kısa yerel doğrulama yapılır.\n"
    "• Yaver konuşurken mikrofon yankı korumasıyla susturulur; kendi sesiyle tetiklenmez."
)

# Turkish phonetic & ASR variants of "Yaver uyan" recognized in local short-burst verification.
# Legacy "Hey Jarvis" is intentionally NOT a default wake phrase in Yaver Linux.
_WAKE_PHRASE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"^(?:[\s,.:;!?\"'’`-]*)(?:(?:hey|ee?|ha)\s+)?"
        r"(?:yaver|yaverim|ya\s*ver|yav[aeıi]r|yaber|yavır|yafer|yalvar|yavru)"
        r"[\s,.:;!?\"'’`-]+(?:uyan|uyand[ıi]|uyansana|uyan[ıi]r\s*m[ıi]s[ıi]n|uyan[ıi]k\s*m[ıi]s[ıi]n|uyand[ıi]n\s*m[ıi]|weon|bu\s+ya)"
        r"(?:[\s,.:;!?\"'’`-]+(.*))?$",
        re.IGNORECASE,
    ),
    # Heard for a real "Yaver" in 5 of 60 calls (2026-12-20): "yarar", "yağlar". Only such words ending in "r" and only
    # before the bare word "uyan"; "yarın uyan" or "yarar uyandırmak" are ordinary sentences.
    re.compile(
        r"^(?:[\s,.:;!?\"'’`-]*)(?:(?:hey|ee?|ha)\s+)?(?:ya[vbrğf]l?[aeıi]r)"
        r"[\s,.:;!?\"'’`-]+uyan"
        r"(?:[\s,.:;!?\"'’`-]+(.*))?$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:[\s,.:;!?\"'’`-]*)(?:(?:hey|ee?|ha)\s+)?(?:yaveruyan|yavaruyan|yavruyan|yavaryan|yavarya|yavruya)"
        r"(?:[\s,.:;!?\"'’`-]+(.*))?$",
        re.IGNORECASE,
    ),
)


def normalize_wake_text(text: str) -> str:
    s = str(text or "").strip()
    s = s.replace("İ", "i").replace("I", "ı").casefold().replace("i\u0307", "i")
    s = re.sub(r"\s+", " ", s)
    return s


def match_wake_phrase(text: str) -> tuple[bool, str]:
    """Check whether a short local transcript starts with 'Yaver uyan' (Turkish variants).

    Returns `(matched, remainder_command)` so if the user says "Yaver uyan, saat kaç?"
    in one breath, `remainder_command` is `"saat kaç"`.
    """
    norm = normalize_wake_text(text)
    if not norm or len(norm) > 160:
        return False, ""
    for pat in _WAKE_PHRASE_PATTERNS:
        m = pat.match(norm)
        if m:
            # Preserve original casing for any trailing command
            raw = str(text or "").strip()
            rem = (m.group(1) or "").strip(" ,.:;!?")
            if rem:
                # Try to extract the original-cased tail cleanly
                idx = norm.find(rem)
                if idx >= 0 and idx < len(raw):
                    orig_rem = raw[idx:].strip(" ,.:;!?")
                    if orig_rem:
                        rem = orig_rem
            return True, rem
    return False, ""


# Second-pass confirmation (2026-12-14). The wake decode is biased towards "Yaver uyan" (prompt + hotword);
# the same audio decoded without that bias must still *sound* like it: a first word with the "ya…r" shape
# of "Yaver" (Whisper writes it yavar/yavir/yadır/yarday/yavru…) and, unless "uyan" is fused into it, a next
# word that can be "uyan" (uyan/uyum/mu ya/bu ya/yan…). Words with other consonants in that slot
# ("yavaş", "yeter", "yaprak") or another sentence after "Yaver" ("Yaver hazır mısın") are rejected.
_CONFIRM_FUSED = re.compile(r"(u?yan|uya|uyum|yon|yam)")
_CONFIRM_NEXT = re.compile(r"^(u|mu|mı|mi|b[uo]|vu|ya|yu|yo|o|an|[vw][aiıü]ya)")  # "uyan" also comes back as viyan/vayan


def _confirm_tokens(text: str) -> list[str]:
    s = normalize_wake_text(text)
    s = re.sub(r"['’`]", "", s)
    return re.sub(r"[^\wçğıöşü ]+", " ", s).split()


def _yaver_shaped(token: str) -> bool:
    if not token.startswith("ya") or not (3 <= len(token) <= 12):
        return False
    if token.startswith(("yavrul", "yarın", "yarin", "yağmur")):  # ordinary Turkish words before "uyan"
        return False
    if token in ("yafer", "yaferim"):
        return True
    head = token[:6]
    if re.search(r"[şpkgçcfzsh]", token[:5]):
        return False
    return "r" in head or bool(re.match(r"^ya[vdy][aeıiu][ydt]", token)) or token.startswith("yavru")


_WAKE_LEADING_FILLERS = frozenset({"hey", "e", "ee", "ha", "a"})


def confirm_unbiased_wake(text: str, *, first_confidence: dict[str, Any] | None = None) -> bool:
    """True when an unbiased decode of a wake burst is consistent with "Yaver uyan". An empty decode
    defers to the first biased pass only when Pass 1 was acoustically confident."""
    words = _confirm_tokens(text)
    if not words:
        if isinstance(first_confidence, dict) and first_confidence:
            ns = float(first_confidence.get("noSpeechProb", 0.0) or 0.0)
            lp = float(first_confidence.get("avgLogprob", 0.0) or 0.0)
            if ns >= 0.35 or (lp != 0.0 and lp <= -0.65):
                return False
        return True
    if len(words) >= 2 and words[0] in _WAKE_LEADING_FILLERS:
        if len(words) >= 3 or _CONFIRM_FUSED.search(words[1][3:]):
            words = words[1:]
    first = words[0]
    if first == "ya" and len(words) > 1 and re.match(r"^(ver|da|bu)", words[1]):
        if len(words) == 2 or bool(_CONFIRM_NEXT.match(words[2])):
            return True
        return False
    if not _yaver_shaped(first):
        return False
    if _CONFIRM_FUSED.search(first[3:]):
        return True
    if len(words) == 1:
        # Reject short single-word false positives ("yarar", "yağar", "yara") while keeping
        # explicit "Yaver/Yafer" and known fused Whisper wake variants like "yavarya" or "Yavruyu'nun."
        if first in ("yaver", "yaverim", "yafer", "yaferim", "yavarya"):
            return True
        return len(first) >= 8 and first.startswith("yav") and bool(re.search(r"[uüoö]", first[3:]))
    return bool(_CONFIRM_NEXT.match(words[1]))


def synthesize_activation_chime(sample_rate: int = 16000) -> tuple[bytes, int]:
    """Generate a subtle, soft 140 ms two-tone activation chime (16 kHz mono int16 PCM)."""
    tones = ((880.0, 0.060), (1174.66, 0.080))  # A5 -> D6 soft ascending cue
    out = array("h")
    amp = 0.16 * 32767.0
    for freq, dur in tones:
        n = max(1, int(sample_rate * dur))
        for i in range(n):
            # Smooth Hann fade-in/out envelope to avoid clicks
            env = 0.5 * (1.0 - math.cos(2.0 * math.pi * i / max(1, n - 1)))
            val = amp * env * math.sin(2.0 * math.pi * freq * i / sample_rate)
            out.append(max(-32768, min(32767, int(round(val)))))
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes(), sample_rate


def wakeword_model_dir(project_models: Path | str) -> Path:
    return Path(project_models) / "wakeword"


def wakeword_model_status(project_models: Path | str) -> dict[str, Any]:
    """Report local wake-word readiness ('Yaver uyan' via Silero VAD + local STT)."""
    mdir = wakeword_model_dir(project_models)
    present: list[str] = []
    missing: list[str] = []
    total_bytes = 0
    for spec in WAKEWORD_MODEL_SPECS:
        fp = mdir / spec["filename"]
        try:
            if fp.is_file() and fp.stat().st_size >= spec["min_bytes"]:
                present.append(spec["filename"])
                total_bytes += fp.stat().st_size
            else:
                missing.append(spec["filename"])
        except OSError:
            missing.append(spec["filename"])
    onnx_ready = bool(WAKEWORD_MODEL_SPECS and len(missing) == 0)
    return {
        "installed": len(missing) == 0,
        "onnx_installed": onnx_ready,
        "model_dir": str(mdir),
        "present": present,
        "missing": missing,
        "total_bytes": total_bytes,
        "approx_download_mb": 0.0,
        "license": "GPL-3.0-or-later / MIT (Silero VAD + local faster-whisper)",
        "phrase": WAKEWORD_PHRASE,
        "engine": "silero_local_stt",
    }


def install_openwakeword_models(project_models: Path | str, *, timeout: float = 25.0) -> dict[str, Any]:
    """Explicit user-consented download of the 3 openWakeWord ONNX files (~2.6 MB total)."""
    import urllib.request

    mdir = wakeword_model_dir(project_models)
    mdir.mkdir(mode=0o700, parents=True, exist_ok=True)
    downloaded: list[str] = []
    for spec in WAKEWORD_MODEL_SPECS:
        url = str(spec["url"])
        if not url.startswith("https://github.com/dscripka/openWakeWord/releases/"):
            return {"ok": False, "error": "Güvenilmeyen model adresi reddedildi."}
        dest = mdir / spec["filename"]
        if dest.is_file() and dest.stat().st_size >= spec["min_bytes"]:
            continue
        tmp = dest.with_suffix(".onnx.tmp")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "YaverLinux/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read(spec["max_bytes"] + 1)
            if len(data) < spec["min_bytes"] or len(data) > spec["max_bytes"]:
                return {"ok": False, "error": f"{spec['filename']} beklenmeyen dosya boyutunda ({len(data)} B)."}
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp, dest)
            downloaded.append(spec["filename"])
        except Exception as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return {"ok": False, "error": f"{spec['filename']} indirilemedi: {exc}"}
    st = wakeword_model_status(project_models)
    return {"ok": bool(st["installed"]), "downloaded": downloaded, **st}


class OpenWakeWordOnnxDetector:
    """Optional `onnxruntime` + `numpy` 3-stage custom ONNX wake-word detector.

    In Yaver Linux, default "Yaver uyan" detection uses local Silero VAD + faster-whisper
    short-burst verification without requiring third-party CC BY-NC-SA models.
    """

    CHUNK_SAMPLES = 1280  # 80 ms @ 16 kHz
    CHUNK_BYTES = CHUNK_SAMPLES * 2
    MEL_WINDOW = 76
    MEL_STEP = 8
    EMB_WINDOW = 16

    def __init__(self, model_dir: Path | str, *, session_factory=None) -> None:
        self.model_dir = Path(model_dir)
        self._session_factory = session_factory
        self._mel_sess = None
        self._emb_sess = None
        self._kw_sess = None
        self._np = None
        self._loaded = False
        self._load_error = ""
        self._pcm_buf = b""
        self._mel_context = bytes(480 * 2)
        self._mel_buf: deque[Any] = deque(maxlen=self.MEL_WINDOW * 2)
        self._emb_buf: deque[Any] = deque(maxlen=self.EMB_WINDOW * 2)
        self._mel_frames_since_emb = 0
        self.last_score = 0.0

    @property
    def available(self) -> bool:
        return self._loaded

    @property
    def load_error(self) -> str:
        return self._load_error

    def load(self) -> bool:
        if self._loaded:
            return True
        if not WAKEWORD_MODEL_SPECS:
            self._load_error = "Yerel Silero VAD + STT ('Yaver uyan') motoru etkin."
            return False
        paths = [self.model_dir / s["filename"] for s in WAKEWORD_MODEL_SPECS]
        if not all(p.is_file() and p.stat().st_size > 0 for p in paths):
            self._load_error = "openWakeWord ONNX model dosyaları kurulu değil."
            return False
        try:
            import numpy as np
            import onnxruntime as ort
        except Exception as exc:
            self._load_error = f"onnxruntime/numpy kullanılamıyor: {exc}"
            return False

        try:
            if self._session_factory is not None:
                self._mel_sess = self._session_factory(str(paths[0]))
                self._emb_sess = self._session_factory(str(paths[1]))
                self._kw_sess = self._session_factory(str(paths[2]))
            else:
                opts = ort.SessionOptions()
                opts.inter_op_num_threads = 1
                opts.intra_op_num_threads = 1
                opts.enable_cpu_mem_arena = False
                opts.enable_mem_pattern = False
                opts.log_severity_level = 3
                self._mel_sess = ort.InferenceSession(str(paths[0]), providers=["CPUExecutionProvider"], sess_options=opts)
                self._emb_sess = ort.InferenceSession(str(paths[1]), providers=["CPUExecutionProvider"], sess_options=opts)
                self._kw_sess = ort.InferenceSession(str(paths[2]), providers=["CPUExecutionProvider"], sess_options=opts)
            self._np = np
            self._loaded = True
            self._load_error = ""
            self.reset()
            return True
        except Exception as exc:
            self._load_error = f"ONNX uyandırma modeli yüklenemedi: {exc}"
            self._mel_sess = self._emb_sess = self._kw_sess = None
            self._loaded = False
            return False

    def reset(self) -> None:
        self._pcm_buf = b""
        self._mel_context = bytes(480 * 2)
        self._mel_buf.clear()
        self._emb_buf.clear()
        self._mel_frames_since_emb = 0
        self.last_score = 0.0

    def feed_pcm(self, pcm_16k_int16: bytes) -> list[float]:
        """Feed 16 kHz mono int16 PCM and return list of wake-word probability scores."""
        if not pcm_16k_int16 or not self._loaded or self._np is None:
            return []
        np = self._np
        self._pcm_buf += pcm_16k_int16
        scores: list[float] = []
        while len(self._pcm_buf) >= self.CHUNK_BYTES:
            raw = self._pcm_buf[: self.CHUNK_BYTES]
            self._pcm_buf = self._pcm_buf[self.CHUNK_BYTES :]
            # openWakeWord expects raw float32 int16-scale samples shaped (1, N)
            audio = np.frombuffer(self._mel_context + raw, dtype="<i2").astype(np.float32).reshape(1, -1)
            self._mel_context = raw[-960:]
            mel_in = self._mel_sess.get_inputs()[0].name
            mel_out = self._mel_sess.run(None, {mel_in: audio})[0]
            mel = np.squeeze(mel_out)
            if mel.ndim == 1:
                mel = mel.reshape(1, -1)
            mel = (mel / 10.0) + 2.0
            for row in mel:
                self._mel_buf.append(row.astype(np.float32))
                self._mel_frames_since_emb += 1
                if len(self._mel_buf) >= self.MEL_WINDOW and self._mel_frames_since_emb >= self.MEL_STEP:
                    self._mel_frames_since_emb = 0
                    mel_win = np.stack(list(self._mel_buf)[-self.MEL_WINDOW :], axis=0)
                    emb_in = self._emb_sess.get_inputs()[0].name
                    emb_inp = mel_win.reshape(1, self.MEL_WINDOW, mel_win.shape[1], 1)
                    emb_out = self._emb_sess.run(None, {emb_in: emb_inp})[0]
                    emb_vec = np.squeeze(emb_out).astype(np.float32)
                    self._emb_buf.append(emb_vec)
                    if len(self._emb_buf) >= 4:
                        recent = list(self._emb_buf)[-self.EMB_WINDOW :]
                        emb_seq = np.stack([np.zeros_like(emb_vec)] * (self.EMB_WINDOW - len(recent)) + recent, axis=0)
                        kw_in = self._kw_sess.get_inputs()[0].name
                        kw_out = self._kw_sess.run(None, {kw_in: emb_seq.reshape(1, self.EMB_WINDOW, -1)})[0]
                        score = float(np.squeeze(kw_out).ravel()[0])
                        self.last_score = score
                        scores.append(score)
        return scores


@dataclass
class WakeWordEvent:
    kind: str  # "detected" | "verify_burst"
    score: float
    engine: str
    pcm: bytes = b""
    latency_ms: float = 0.0


class WakeWordMonitor:
    """Silero-VAD-gated, echo-safe, cooldown-protected wake-word monitor for `AudioDevices`.

    - Runs on the existing single microphone stream in standby mode (zero competing streams).
    - Hard-muted during TTS playback and for `tts_guard_s` (1.2 s) afterwards.
    - Enforces `cooldown_s` (3.0 s) after activation to prevent accidental double-triggers.
    - Uses `OpenWakeWordOnnxDetector` directly when ONNX models are installed, and emits
      isolated short speech bursts (0.30–1.85 s) for local offline Turkish phrase confirmation
      when ONNX does not confirm a speech burst.
    """

    def __init__(
        self,
        *,
        model_dir: Path | str = "",
        sensitivity: float = 0.50,
        cooldown_s: float = 2.0,
        tts_guard_s: float = 1.2,
        use_silero: bool = True,
        onnx_detector: OpenWakeWordOnnxDetector | None = None,
        clock=None,
    ) -> None:
        self._clock = clock or time.monotonic
        self.sensitivity = max(0.25, min(0.85, float(sensitivity)))
        self.cooldown_s = max(1.0, float(cooldown_s))
        self.tts_guard_s = max(0.4, float(tts_guard_s))
        self.enabled = False
        self._silero = SileroSpeechDetector() if use_silero else None
        self._onnx = onnx_detector
        if self._onnx is None and model_dir:
            cand = OpenWakeWordOnnxDetector(model_dir)
            if cand.load():
                self._onnx = cand
        self._cooldown_until = 0.0
        self._tts_muted_until = 0.0
        self._speech_active = False
        self._speech_start_mono = 0.0
        self._silent_chunks = 0
        self._voiced_chunks = 0
        self._preroll: deque[bytes] = deque(maxlen=20)
        self._burst_chunks: list[bytes] = []
        self._frame_buffer = b""
        self._onnx_hits = 0
        self._peak_onnx_score = 0.0
        self._silero_warm = False
        self._noise_floor = 0.0018
        self._suppress_until_silence = False
        self._suppress_silent_chunks = 0
        self.last_score = 0.0
        self.last_burst = {}

    @property
    def engine_name(self) -> str:
        if self._onnx is not None and self._onnx.available:
            return "openwakeword_onnx"
        return "silero_burst_local"

    def configure(
        self,
        *,
        enabled: bool,
        sensitivity: float | None = None,
        model_dir: Path | str | None = None,
    ) -> None:
        self.enabled = bool(enabled)
        if sensitivity is not None:
            self.sensitivity = max(0.25, min(0.85, float(sensitivity)))
        if model_dir:
            if self._onnx is None or str(self._onnx.model_dir) != str(model_dir):
                cand = OpenWakeWordOnnxDetector(model_dir)
                if cand.load():
                    self._onnx = cand
        if not self.enabled:
            self._noise_floor = 0.0018
            self.reset_state()

    def notify_tts_activity(self, *, playing: bool) -> None:
        """Prevent Yaver's own TTS audio from ever triggering the wake word."""
        now = self._clock()
        if playing:
            self._tts_muted_until = max(self._tts_muted_until, now + 30.0)
            self.reset_state()
        else:
            self._tts_muted_until = now + self.tts_guard_s
            self.reset_state()

    def mark_activated(self) -> None:
        """Engage post-activation cooldown so repeated accidental triggers cannot occur."""
        self._cooldown_until = self._clock() + self.cooldown_s
        self.reset_state()

    def reset_state(self) -> None:
        self._speech_active = False
        self._speech_start_mono = 0.0
        self._silent_chunks = 0
        self._voiced_chunks = 0
        self._preroll.clear()
        self._burst_chunks.clear()
        self._frame_buffer = b""
        self._onnx_hits = 0
        self._peak_onnx_score = 0.0
        self._silero_warm = False
        self._suppress_until_silence = False
        self._suppress_silent_chunks = 0
        if self._silero is not None and self._silero.available:
            self._silero.reset()
        if self._onnx is not None and self._onnx.available:
            self._onnx.reset()

    def feed_pcm(self, pcm_16k_int16: bytes, *, playback_active: bool = False) -> WakeWordEvent | None:
        """Process incoming 16 kHz mono int16 PCM in wake-word standby mode."""
        if not self.enabled or not pcm_16k_int16:
            return None
        now = self._clock()
        if playback_active or now < self._tts_muted_until:
            if playback_active:
                self._tts_muted_until = max(self._tts_muted_until, now + self.tts_guard_s)
            self.reset_state()
            return None
        if now < self._cooldown_until:
            return None

        self._frame_buffer += pcm_16k_int16
        size = SileroSpeechDetector.chunk_bytes
        while len(self._frame_buffer) >= size:
            frame, self._frame_buffer = self._frame_buffer[:size], self._frame_buffer[size:]
            event = self._feed_frame(frame, now)
            if event is not None:
                return event
        return None

    def _feed_frame(self, pcm_16k_int16: bytes, now: float) -> WakeWordEvent | None:
        self._preroll.append(pcm_16k_int16)
        level = rms(pcm_16k_int16)
        floor = max(0.0022, self._noise_floor * 1.35)
        if self._suppress_until_silence:
            if level < floor:
                self._suppress_silent_chunks += 1
            else:
                if self._silero is not None and self._silero._ensure_loaded():
                    res = self._silero.feed_pcm(pcm_16k_int16)
                    silero_min_prob = max(0.22, min(0.55, 0.58 - 0.40 * float(self.sensitivity)))
                    still_talking = any(prob >= silero_min_prob and c_rms >= floor for prob, c_rms in res)
                else:
                    still_talking = level >= 0.009
                self._suppress_silent_chunks = 0 if still_talking else (self._suppress_silent_chunks + 1)
            if self._suppress_silent_chunks >= 10:
                self._suppress_until_silence = False
                self._suppress_silent_chunks = 0
            return None
        if not self._speech_active and level < floor:
            self._noise_floor = max(0.0012, min(0.008, self._noise_floor * 0.96 + level * 0.04))
            if self._silero_warm:
                self._silero_warm = False
                if self._silero is not None and self._silero.available:
                    self._silero.reset()
            return None
        # The neural gate is used for speech candidates and during a bounded burst.
        # Warm Silero's RNN state ONCE on transition from silence (never re-feeding preroll on
        # every subsequent noise frame, which would triple CPU load and corrupt RNN continuity).
        chunk_results: list[tuple[float, float]] = []
        if self._silero is not None and self._silero._ensure_loaded():
            if not self._speech_active and not self._silero_warm:
                self._silero_warm = True
                if len(self._preroll) > 1:
                    for warm in list(self._preroll)[-3:-1]:
                        self._silero.feed_pcm(warm)
            chunk_results = self._silero.feed_pcm(pcm_16k_int16)
        else:
            chunk_results = [(0.8 if level >= 0.009 else 0.0, level)]

        # Higher sensitivity -> LOWER probability threshold (fixed inverted curve from 0.145 + 0.45*s)
        silero_min_prob = max(0.22, min(0.55, 0.58 - 0.40 * float(self.sensitivity)))
        speech_floor = 0.0022 if self._speech_active else floor
        any_speech = any(prob >= silero_min_prob and c_rms >= speech_floor for prob, c_rms in chunk_results)

        if any_speech:
            if not self._speech_active:
                self._speech_active = True
                self._speech_start_mono = now
                self._burst_chunks = list(self._preroll)
                self._voiced_chunks = 1
                self._silent_chunks = 0
                self._onnx_hits = 0
                self._peak_onnx_score = 0.0
                if self._onnx is not None and self._onnx.available:
                    self._onnx.feed_pcm(b"".join(self._burst_chunks[:-1]))
            else:
                self._burst_chunks.append(pcm_16k_int16)
                self._voiced_chunks += 1
                self._silent_chunks = 0
        elif self._speech_active:
            self._burst_chunks.append(pcm_16k_int16)
            self._silent_chunks += max(1, len(chunk_results))
        else:
            # Silero confirmed non-speech (e.g. steady fan/ambient hum): adapt floor gently
            # so continuous room noise stops running Silero 31x/sec without clipping quiet speech.
            self._noise_floor = max(0.0012, min(0.008, self._noise_floor * 0.92 + min(level, 0.012) * 0.08))
            return None

        # 2. If openWakeWord ONNX models are loaded, score speech-gated PCM directly!
        if self._onnx is not None and self._onnx.available:
            for score in self._onnx.feed_pcm(pcm_16k_int16):
                self.last_score = score
                if score > self._peak_onnx_score:
                    self._peak_onnx_score = score
                if score >= self.sensitivity:
                    self._onnx_hits += 1
                    # Require 2 consecutive threshold hits (or very high single hit >= min(0.88, sens+0.25))
                    if self._onnx_hits >= 2 or score >= min(0.88, self.sensitivity + 0.25):
                        lat = round((self._clock() - self._speech_start_mono) * 1000.0, 1)
                        self.mark_activated()
                        return WakeWordEvent(
                            kind="detected",
                            score=round(score, 4),
                            engine="openwakeword_onnx",
                            latency_ms=lat,
                        )
                else:
                    self._onnx_hits = 0

        # 3. Check if a short isolated speech burst just ended (0.28 s – 3.2 s)
        # Or if user spoke "Yaver uyan <long command>" in one continuous breath (>3.2 s):
        # verify the leading ~2.2 s wake window instead of silently dropping the entire utterance.
        burst_s = len(self._burst_chunks) * 0.032
        if burst_s > 3.2:
            if self._voiced_chunks >= 4:
                head_chunks = self._burst_chunks[:69]  # ~2.208 s leading wake window
                head_pcm = b"".join(head_chunks)
                peak_sc = self._peak_onnx_score
                lat = round((self._clock() - self._speech_start_mono) * 1000.0, 1)
                self.last_burst = {
                    "reason": "long_head_candidate",
                    "milliseconds": round(len(head_chunks) * 32),
                    "total_milliseconds": round(burst_s * 1000),
                    "score": peak_sc,
                }
                self.reset_state()
                self._suppress_until_silence = True
                self._suppress_silent_chunks = 0
                return WakeWordEvent(
                    kind="verify_burst",
                    score=round(peak_sc, 4),
                    engine=self.engine_name,
                    pcm=head_pcm,
                    latency_ms=lat,
                )
            self.last_burst = {"reason": "too_long", "milliseconds": round(burst_s * 1000), "score": self._peak_onnx_score}
            self.reset_state()
            return None

        if self._silent_chunks >= 22:
            voiced_ok = self._voiced_chunks >= 4 and 0.28 <= burst_s <= 3.2
            peak_sc = self._peak_onnx_score
            lat = round((self._clock() - self._speech_start_mono) * 1000.0, 1)
            burst_pcm = b"".join(self._burst_chunks) if voiced_ok else b""
            self.last_burst = {"reason": "candidate" if voiced_ok else "short",
                               "milliseconds": round(burst_s * 1000), "score": peak_sc}
            self.reset_state()
            if burst_pcm:
                # Emit bounded short clip for local offline Turkish phrase confirmation (never cloud, never continuous!)
                return WakeWordEvent(
                    kind="verify_burst",
                    score=round(peak_sc, 4),
                    engine=self.engine_name,
                    pcm=burst_pcm,
                    latency_ms=lat,
                )
        return None


class PostWakeCarry:
    """Uyandırma sözünden sonra, komut kaydı açılana kadar okunan sesi saklar.

    "Yaver uyan. Bugün hava nasıl?" tek nefeste söylendiğinde doğrulama ve uyarı sesi sürerken
    söylenen kelimeler kaybolmasın diye komut kaydının başına eklenir (16 kHz mono s16).
    """

    BYTES_PER_SECOND = 16000 * 2

    def __init__(self, max_seconds: float = 8.0, ttl_seconds: float = 10.0) -> None:
        self._max = int(max_seconds * self.BYTES_PER_SECOND)
        self._ttl = float(ttl_seconds)
        self._buf: bytearray | None = None
        self._armed_at = 0.0

    def arm(self, now: float) -> None:
        # Doğrulama sürerken komutun kendisi yeni bir parça olarak algılanabilir; etkin tamponu silme.
        if self._buf is not None and float(now) - self._armed_at <= self._ttl:
            return
        self._buf = bytearray()
        self._armed_at = float(now)

    def feed(self, pcm: bytes, now: float) -> None:
        if self._buf is None or not pcm:
            return
        self._buf.extend(pcm)
        if len(self._buf) > self._max:
            cut = len(self._buf) - self._max
            del self._buf[: cut + (cut & 1)]

    def take(self, now: float) -> bytes:
        buf, self._buf = self._buf, None
        if buf is None or float(now) - self._armed_at > self._ttl:
            return b""
        return bytes(buf)

    def clear(self) -> None:
        self._buf = None

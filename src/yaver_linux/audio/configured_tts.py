"""Configured Yaver TTS synthesis and headless playback helper.

Reuses the exact configured Yaver TTS engine (`pocket` or `piper`), voice (`pocketVoice`),
model paths, `speechRate`, `volume`, and extensible multilingual pronunciation normalization
for:
  - Video Studio (`video.tts_export`)
  - Headless background spoken notifications (`yaver --run-due-jobs`)

Always shuts down temporary worker processes cleanly on exit so zero idle RAM remains.
"""
from __future__ import annotations
from ..workload_state import light_profile
from ..paths import project_root as _yaver_root

import base64
import gc
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import wave
from typing import Any

from .pocket import assets as pocket_assets
from .pronunciation import normalize_for_speech
from .providers import PiperTTS


def _load_preferences_dict(preferences_values: dict[str, Any] | None = None) -> dict[str, Any]:
    if isinstance(preferences_values, dict) and preferences_values:
        return dict(preferences_values)
    try:
        from ..preferences import Preferences
        return dict(Preferences().values)
    except Exception:
        return {}


def _resolve_piper_model_path(values: dict[str, Any]) -> Path:
    candidates: list[str] = []
    saved = str(values.get("ttsModel") or "").strip()
    if saved:
        candidates.append(saved)
    repo_models = _yaver_root() / ".models"
    candidates.append(str(repo_models / "tr_TR-dfki-medium.onnx"))
    for c in candidates:
        p = Path(c).expanduser()
        if p.is_file() and Path(str(p) + ".json").is_file():
            return p
    raise ValueError("Yerel Piper TTS modeli (.models/tr_TR-dfki-medium.onnx) bulunamadı.")


def _apply_atempo_pcm(pcm: bytes, sample_rate: int, speed: float) -> bytes:
    """Apply tempo adjustment to mono s16le PCM using FFmpeg atempo when speed != 1.0."""
    spd = max(0.7, min(1.4, float(speed)))
    if not pcm or abs(spd - 1.0) <= 0.03:
        return pcm
    ffmpeg = shutil.which("ffmpeg") or "/usr/bin/ffmpeg"
    if not Path(ffmpeg).is_file():
        return pcm
    try:
        r = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-loglevel", "error",
                "-f", "s16le", "-ar", str(int(sample_rate)), "-ac", "1", "-i", "pipe:0",
                "-af", f"atempo={spd:.3f}",
                "-f", "s16le", "-ar", str(int(sample_rate)), "-ac", "1", "pipe:1",
            ],
            input=pcm,
            capture_output=True,
            timeout=30.0,
            check=False,
        )
        if r.returncode == 0 and r.stdout:
            return r.stdout
    except Exception:
        pass
    return pcm


def _scale_pcm_volume(pcm: bytes, volume: float) -> bytes:
    vol = max(0.05, min(1.0, float(volume)))
    if not pcm or vol >= 0.99:
        return pcm
    try:
        import numpy as np
        arr = np.frombuffer(pcm, dtype="<i2").astype(np.float32) * vol
        return np.clip(arr, -32768, 32767).astype("<i2").tobytes()
    except Exception:
        return pcm


class ConfiguredTTSSynthesizer:
    """Context-managed TTS synthesizer matching Yaver's exact configured voice & settings."""

    def __init__(
        self,
        preferences_values: dict[str, Any] | None = None,
        *,
        language: str | None = None,
        speed: float | None = None,
        pronunciation_overrides: dict[str, str] | None = None,
        custom_dict_path: Path | str | None = None,
    ) -> None:
        self.values = _load_preferences_dict(preferences_values)
        self.language = str(language or self.values.get("defaultLanguage") or "tr").strip().lower() or "tr"
        self.preferred_engine = str(self.values.get("ttsEngine") or "pocket").strip().lower()
        self.pocket_voice = str(self.values.get("pocketVoice") or "male_1").strip() or "male_1"
        self.chirp3_voice = str(self.values.get("chirp3Voice") or "tr-TR-Chirp3-HD-Charon").strip()
        self.chirp3_monthly_limit = int(self.values.get("chirp3MonthlyLimit", 950000) or 950000)
        self.chirp3_allow_paid = bool(self.values.get("chirp3AllowPaidOverage", False))
        self._chirp3_failed: bool = False
        pref_rate = float(self.values.get("speechRate", 0.95) or 0.95)
        self.speed = max(0.7, min(1.4, float(speed if speed is not None else pref_rate)))
        self.volume = max(0.1, min(1.0, float(self.values.get("volume", 0.9) or 0.9)))
        self.pronunciation_overrides = dict(pronunciation_overrides or {})
        self.custom_dict_path = custom_dict_path

        self._pocket_proc: subprocess.Popen | None = None
        self._pocket_model_dir: str = ""
        self._pocket_failed: bool = False
        self._pocket_req_id: int = 0
        self._piper: PiperTTS | None = None
        self._piper_model: Path | None = None
        self.last_engine: str = ""
        self.last_voice: str = ""

    def __enter__(self) -> "ConfiguredTTSSynthesizer":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def close(self) -> None:
        if self._pocket_proc is not None:
            proc = self._pocket_proc
            self._pocket_proc = None
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        if self._piper is not None:
            if hasattr(self._piper, "unload"):
                try:
                    self._piper.unload()
                except Exception:
                    pass
            self._piper = None
        gc.collect()

    def _ensure_pocket(self) -> bool:
        if self._pocket_failed or self.preferred_engine != "pocket":
            return False
        if self._pocket_proc is not None and self._pocket_proc.poll() is None:
            return True
        try:
            python_exe, model_dir = pocket_assets(self.values)
            worker_script = str(Path(__file__).with_name("pocket_worker.py"))
            env = dict(os.environ)
            env.setdefault("HF_HUB_OFFLINE", "1")
            env.setdefault("TRANSFORMERS_OFFLINE", "1")
            env.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
            env.setdefault("MALLOC_ARENA_MAX", "2")
            self._pocket_proc = subprocess.Popen(
                [python_exe, worker_script],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                env=env,
            )
            self._pocket_model_dir = model_dir
            return True
        except Exception:
            self._pocket_failed = True
            self.close()
            return False

    def _synthesize_pocket(self, spoken: str, *, cancel_event=None) -> tuple[bytes, int]:
        if not self._ensure_pocket() or self._pocket_proc is None:
            raise RuntimeError("Pocket TTS başlatılamadı.")
        proc = self._pocket_proc
        if proc.stdin is None or proc.stdout is None:
            raise RuntimeError("Pocket TTS iletişim kanalı kapalı.")
        self._pocket_req_id += 1
        req_id = self._pocket_req_id
        payload = {
            "op": "tts",
            "id": req_id,
            "model": self._pocket_model_dir,
            "voice": self.pocket_voice,
            "text": spoken[:2900],
        }
        proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        proc.stdin.flush()

        deadline = time.monotonic() + 90.0
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                try:
                    proc.stdin.write(json.dumps({"op": "cancel", "id": req_id}) + "\n")
                    proc.stdin.flush()
                except Exception:
                    pass
                raise RuntimeError("TTS sentezi iptal edildi.")
            line = proc.stdout.readline()
            if not line:
                raise RuntimeError("Pocket TTS işçisi beklenmedik şekilde kapandı.")
            try:
                resp = json.loads(line)
            except ValueError:
                continue
            if resp.get("id") != req_id:
                continue
            if resp.get("error"):
                raise RuntimeError(str(resp["error"]))
            pcm = base64.b64decode(resp["pcm"], validate=True)
            sr = int(resp.get("sampleRate") or 24000)
            if abs(self.speed - 1.0) > 0.03:
                pcm = _apply_atempo_pcm(pcm, sr, self.speed)
            self.last_engine = "pocket"
            self.last_voice = self.pocket_voice
            return pcm, sr
        raise RuntimeError("Pocket TTS zaman aşımına uğradı.")

    def _synthesize_piper(self, spoken: str) -> tuple[bytes, int]:
        if self._piper_model is None:
            self._piper_model = _resolve_piper_model_path(self.values)
        if self._piper is None:
            self._piper = PiperTTS()
        pcm, sr = self._piper.synthesize(spoken, str(self._piper_model), speed=self.speed)
        self.last_engine = "piper"
        self.last_voice = self._piper_model.name
        return pcm, int(sr)

    def normalize(self, display_text: str) -> str:
        return normalize_for_speech(
            display_text,
            language=self.language,
            custom_dict_path=self.custom_dict_path,
            overrides=self.pronunciation_overrides,
        )

    def synthesize(self, display_text: str, *, cancel_event=None) -> tuple[bytes, int, str]:
        """Synthesize display_text using configured Yaver voice; returns (pcm, sample_rate, spoken_text)."""
        spoken = self.normalize(display_text)
        if not spoken:
            raise ValueError("Seslendirilecek metin boş.")
        if self.preferred_engine == "chirp3" and not self._chirp3_failed:
            try:
                from .chirp3 import Chirp3QuotaStore, GoogleChirp3TTSClient
                iso = os.environ.get("YAVER_ISOLATED_PROFILE", "").strip()
                qdb = Path(iso).resolve() / "chirp3-usage.sqlite3" if iso else (
                    _yaver_root() / ".runtime" / "chirp3-usage.sqlite3"
                )
                client = GoogleChirp3TTSClient(
                    Chirp3QuotaStore(qdb),
                    monthly_limit=self.chirp3_monthly_limit,
                    allow_paid_overage=self.chirp3_allow_paid,
                )
                pcm, sr = client.synthesize(
                    spoken,
                    voice_id=self.chirp3_voice,
                    speaking_rate=self.speed,
                    cancel_event=cancel_event,
                )
                self.last_engine = "chirp3"
                self.last_voice = self.chirp3_voice
                return pcm, sr, spoken
            except Exception:
                if cancel_event is not None and cancel_event.is_set():
                    raise
                self._chirp3_failed = True
        small = False
        if light_profile():
            try:
                small = bool(_resolve_piper_model_path(self.values))
            except ValueError:
                pass  # the small voice is not installed
        if self.preferred_engine in ("pocket", "chirp3") and not self._pocket_failed and not small:
            try:
                pcm, sr = self._synthesize_pocket(spoken, cancel_event=cancel_event)
                return pcm, sr, spoken
            except Exception:
                if cancel_event is not None and cancel_event.is_set():
                    raise
                self._pocket_failed = True
                if self._pocket_proc is not None:
                    try:
                        self._pocket_proc.terminate()
                    except Exception:
                        pass
                    self._pocket_proc = None
        pcm, sr = self._synthesize_piper(spoken)
        return pcm, sr, spoken


def play_pcm_headless(pcm: bytes, sample_rate: int, *, volume: float = 0.9) -> bool:
    """Play mono s16le PCM audio on PipeWire/Pulse/ALSA without requiring Qt GUI."""
    if not pcm or sample_rate <= 0:
        return False
    from ..desktop_notifications import desktop_side_effects_allowed
    if not desktop_side_effects_allowed():
        return False
    scaled = _scale_pcm_volume(pcm, volume)
    with tempfile.NamedTemporaryFile(prefix="jarvis-notify-", suffix=".wav", delete=False) as tf:
        wav_path = Path(tf.name)
    try:
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(int(sample_rate))
            wf.writeframes(scaled)
        for cmd in (
            ["pw-play", str(wav_path)],
            ["paplay", str(wav_path)],
            ["aplay", "-q", str(wav_path)],
        ):
            if shutil.which(cmd[0]):
                r = subprocess.run(cmd, capture_output=True, timeout=45.0, check=False)
                if r.returncode == 0:
                    return True
        return False
    finally:
        try:
            wav_path.unlink(missing_ok=True)
        except OSError:
            pass


def speak_notification_headless(
    text: str,
    preferences_values: dict[str, Any] | None = None,
    *,
    kind: str = "automation",
) -> dict[str, Any]:
    """Synthesize and play a spoken notification using configured Yaver voice in headless/background mode.

    ``kind`` ('automation' | 'security') selects the owner's independent speech preference."""
    clean = " ".join(str(text or "").split()).strip()[:360]
    if not clean:
        return {"ok": False, "played": False, "error": "Boş bildirim metni."}
    from ..desktop_notifications import desktop_side_effects_allowed
    if not desktop_side_effects_allowed():
        return {"ok": True, "played": False, "skipped": "test_run_no_desktop_side_effects"}
    from .speech_policy import background_speech_allowed
    prefs = _load_preferences_dict(preferences_values)
    if not prefs.get("voiceEnabled", True) or not background_speech_allowed(kind, prefs):
        return {"ok": True, "played": False, "skipped": "speech_preference_off"}
    try:
        with ConfiguredTTSSynthesizer(preferences_values) as synth:
            pcm, sr, spoken = synth.synthesize(clean)
            played = play_pcm_headless(pcm, sr, volume=synth.volume)
            return {
                "ok": played,
                "played": played,
                "engine": synth.last_engine,
                "voice": synth.last_voice,
                "spoken_text": spoken,
                "duration_s": round(len(pcm) / float(sr * 2), 2),
            }
    except Exception as exc:
        return {"ok": False, "played": False, "error": str(exc)}

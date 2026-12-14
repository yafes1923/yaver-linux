"""Yaver Linux — Google Chirp 3 HD doğal ses, kota sayacı ve yerel yedek geçiş testleri."""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import sys
import tempfile
import threading
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from yaver_linux.audio.chirp3 import (
    CHIRP3_BILLING_NOTICE_TR,
    CHIRP3_DEFAULT_MONTHLY_LIMIT_CHARS,
    CHIRP3_OFFICIAL_FREE_TIER_CHARS,
    Chirp3Credentials,
    Chirp3Error,
    Chirp3QuotaExceededError,
    Chirp3QuotaStore,
    GoogleChirp3TTSClient,
    clamp_speaking_rate,
    sanitize_chirp3_voice_id,
    split_streaming_clauses,
)


def _fake_wav_bytes(samples: int = 240) -> bytes:
    # Minimal 44-byte RIFF/WAVE header + PCM16 silence
    pcm = b"\x01\x00" * samples
    return b"RIFF" + b"\x00" * 32 + b"data" + (len(pcm)).to_bytes(4, "little") + pcm


class Chirp3TTSTests(unittest.TestCase):
    def test_defaults_and_billing_disclaimers(self) -> None:
        self.assertEqual(CHIRP3_OFFICIAL_FREE_TIER_CHARS, 1_000_000)
        self.assertEqual(CHIRP3_DEFAULT_MONTHLY_LIMIT_CHARS, 950_000)
        self.assertLess(CHIRP3_DEFAULT_MONTHLY_LIMIT_CHARS, CHIRP3_OFFICIAL_FREE_TIER_CHARS)
        self.assertIn("Google AI Pro", CHIRP3_BILLING_NOTICE_TR)
        self.assertIn("sıfır ücret garantisi vermez", CHIRP3_BILLING_NOTICE_TR)
        self.assertEqual(sanitize_chirp3_voice_id("Charon"), "tr-TR-Chirp3-HD-Charon")
        self.assertEqual(clamp_speaking_rate(1.15), 1.15)
        self.assertEqual(clamp_speaking_rate(5.0), 2.0)

    def test_voice_discovery_filters_turkish_male_chirp3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Chirp3QuotaStore(Path(td) / "usage.sqlite3")

            def _fake_http(url, **_kw):
                self.assertIn("voices?languageCode=tr-TR", url)
                return {
                    "voices": [
                        {"name": "tr-TR-Chirp3-HD-Fenrir", "ssmlGender": "MALE", "languageCodes": ["tr-TR"]},
                        {"name": "tr-TR-Chirp3-HD-Charon", "ssmlGender": "MALE", "languageCodes": ["tr-TR"]},
                        {"name": "tr-TR-Chirp3-HD-Kore", "ssmlGender": "FEMALE", "languageCodes": ["tr-TR"]},
                        {"name": "tr-TR-Standard-A", "ssmlGender": "MALE", "languageCodes": ["tr-TR"]},
                        {"name": "en-US-Chirp3-HD-Orus", "ssmlGender": "MALE", "languageCodes": ["en-US"]},
                    ]
                }

            client = GoogleChirp3TTSClient(
                store,
                credentials_provider=lambda: Chirp3Credentials(api_key="test-key-12345678", auth_mode="api_key"),
                http_requester=_fake_http,
            )
            voices = client.discover_turkish_male_voices()
            ids = [v["id"] for v in voices]
            self.assertEqual(ids, ["tr-TR-Chirp3-HD-Charon", "tr-TR-Chirp3-HD-Fenrir"])
            self.assertTrue(all(v["source"] == "api" for v in voices))

    def test_streaming_synthesis_sanitizes_json_and_supports_cancellation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Chirp3QuotaStore(Path(td) / "usage.sqlite3")
            seen_payloads: list[dict] = []

            def _fake_http(url, *, payload=None, **_kw):
                seen_payloads.append(payload or {})
                return {"audioContent": base64.b64encode(_fake_wav_bytes()).decode("ascii")}

            client = GoogleChirp3TTSClient(
                store,
                credentials_provider=lambda: Chirp3Credentials(api_key="test-key-12345678", auth_mode="api_key"),
                http_requester=_fake_http,
            )
            raw_with_json = (
                'Merhaba Enes. İşlem tamamlandı! {"tool_call":"files.write","secret":123} '
                '```json\n{"ignored": true}\n``` Bugün hava güzel.'
            )
            cancel = threading.Event()
            chunks = []
            for idx, (pcm, sr, clause) in enumerate(
                client.synthesize_stream(raw_with_json, voice_id="Algenib", speaking_rate=1.1, cancel_event=cancel)
            ):
                chunks.append((pcm, sr, clause))
                if idx == 0:
                    cancel.set()  # Cancel mid-stream (barge-in)

            self.assertEqual(len(chunks), 1)
            self.assertEqual(chunks[0][1], 24000)
            self.assertNotIn("tool_call", chunks[0][2])
            self.assertNotIn("ignored", chunks[0][2])
            self.assertEqual(seen_payloads[0]["voice"]["name"], "tr-TR-Chirp3-HD-Algenib")
            self.assertEqual(seen_payloads[0]["audioConfig"]["speakingRate"], 1.1)

    def test_quota_concurrency_retries_month_rollover_and_paid_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            now_box = [datetime(2026, 12, 31, 23, 55, tzinfo=timezone.utc).timestamp()]
            store = Chirp3QuotaStore(Path(td) / "usage.sqlite3", clock=lambda: now_box[0])

            # Concurrent reservations must never exceed monthly limit
            def _worker(_):
                try:
                    store.reserve_chars(300, voice="tr-TR-Chirp3-HD-Charon", monthly_limit=1000, allow_paid_overage=False)
                    return True
                except Chirp3QuotaExceededError:
                    return False

            with ThreadPoolExecutor(max_workers=6) as ex:
                outcomes = list(ex.map(_worker, range(6)))
            self.assertEqual(sum(outcomes), 3)  # 3 * 300 = 900 <= 1000; 4th rejected!
            u = store.get_usage(monthly_limit=1000)
            self.assertEqual(u["month"], "2026-12")
            self.assertEqual(u["chars_used"], 900)
            self.assertEqual(u["remaining_chars"], 100)

            # Explicit paid opt-in permits overage
            store.reserve_chars(200, voice="tr-TR-Chirp3-HD-Charon", monthly_limit=1000, allow_paid_overage=True, attempt=2)
            u2 = store.get_usage(monthly_limit=1000)
            self.assertEqual(u2["chars_used"], 1100)
            self.assertEqual(u2["retries_count"], 1)

            # Calendar month rollover resets cleanly to 0 for 2027-01
            now_box[0] = datetime(2027, 1, 1, 0, 5, tzinfo=timezone.utc).timestamp()
            u3 = store.get_usage(monthly_limit=1000)
            self.assertEqual(u3["month"], "2027-01")
            self.assertEqual(u3["chars_used"], 0)
            self.assertEqual(u3["remaining_chars"], 1000)

    def test_speech_synthesis_falls_back_to_local_when_chirp3_fails(self) -> None:
        from PySide6.QtCore import QObject, Signal
        from yaver_linux.audio.synthesis import SpeechSynthesis
        from yaver_linux.preferences import Preferences

        class _FakeWorker(QObject):
            result = Signal(dict)
            failed = Signal(str)
            busy = False

            def __init__(self, fail_msg: str = "", ok_payload: dict | None = None):
                super().__init__()
                self.fail_msg = fail_msg
                self.ok_payload = ok_payload
                self.submitted: list[dict] = []

            def submit(self, req, timeout=10000):
                self.submitted.append(dict(req))
                if self.fail_msg:
                    self.failed.emit(self.fail_msg)
                elif self.ok_payload is not None:
                    self.result.emit(dict(self.ok_payload))
                return True

            def cancel(self): pass
            def shutdown(self): pass
            def close(self): pass

        with tempfile.TemporaryDirectory() as td:
            prefs = Preferences(Path(td))
            prefs.set(ttsEngine="chirp3", chirp3Voice="tr-TR-Chirp3-HD-Orus")
            fake_chirp = _FakeWorker(fail_msg="Kota doldu")
            fake_pocket = _FakeWorker(fail_msg="Pocket yok")
            fake_piper = _FakeWorker(ok_payload={"pcm": base64.b64encode(b"\x00\x00" * 40).decode(), "sampleRate": 22050})
            synth = SpeechSynthesis(prefs, pocket=fake_pocket, piper=fake_piper, chirp3=fake_chirp)
            got = []
            diags = []
            synth.result.connect(got.append)
            synth.diagnostic.connect(lambda m, d: diags.append(m))

            self.assertTrue(synth.submit({"op": "tts", "text": "Merhaba dünya", "speed": 1.0, "model": ""}))
            self.assertEqual(len(fake_chirp.submitted), 1)
            self.assertEqual(len(fake_piper.submitted), 1)
            self.assertEqual(len(got), 1)
            self.assertEqual(got[0]["engine"], "piper")
            self.assertTrue(any("yerel sese geçildi" in m.lower() for m in diags))


if __name__ == "__main__":
    unittest.main()

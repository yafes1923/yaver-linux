"""Phase 4.5 Turkish Voice Normalization and Noise-Hallucination Regression Tests."""
from __future__ import annotations

from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from yaver_linux.audio.providers import FasterWhisperSTT, spoken_text
from yaver_linux.audio.text import normalize


class Phase45TurkishVoiceTests(unittest.TestCase):
    def test_turkish_thousands_currency_and_clock_dedup(self):
        out = spoken_text("27 Kasım 2026 tarihinde saat 14:30 için 12.500 TL bütçe ayırdım.")
        self.assertNotIn("saat saat", out)
        self.assertIn("saat on dört otuz", out)
        self.assertIn("on iki bin beş yüz lira", out)
        self.assertIn("yüzde on iki virgül beş", normalize("%12,5"))
        self.assertIn("bir milyon iki yüz elli bin", normalize("1.250.000"))

    def test_low_noise_whisper_turkish_hallucination_suppressed_while_quiet_speech_kept(self):
        # Quiet noise (~0.005 RMS) returning classic YouTube hallucination with Turkish capital İ
        low_noise = b"".join(struct.pack("<h", 120 if i % 2 == 0 else -120) for i in range(4000))
        engine = FasterWhisperSTT()
        engine.model = Mock()
        engine.model.transcribe.return_value = (
            [Mock(text="İzlediğiniz için teşekkür ederim.", no_speech_prob=0.2, avg_logprob=-0.3)],
            Mock(language="tr"),
        )
        with patch.object(engine, "load"):
            self.assertEqual(engine.transcribe(low_noise, "fixture"), "")

        # Quiet legitimate speech ("Palandöken") MUST still pass through untouched!
        engine.model.transcribe.return_value = (
            [Mock(text="Palandöken", no_speech_prob=0.1, avg_logprob=-0.2)],
            Mock(language="tr"),
        )
        with patch.object(engine, "load"):
            self.assertEqual(engine.transcribe(low_noise, "fixture"), "Palandöken")


if __name__ == "__main__":
    unittest.main()

"""Short recordings use a short recognition window; a doubtful result falls back to the full one."""
import sys
import types
import unittest
from unittest.mock import patch

import numpy as np

from test_voice import tone
from yaver_linux.audio.providers import FasterWhisperSTT


class Model:
    supported_languages = ["tr"]
    replies = []
    used = 200

    def __init__(self, *_, **__):
        self.widths = []

    def encode(self, features):
        self.widths.append(features.shape[-1])

    def transcribe(self, audio, **_):
        features = np.zeros((128, 3000), np.float32)
        features[:, :self.used] = 1
        self.encode(features)
        text, logprob = self.replies.pop(0)
        piece = types.SimpleNamespace(text=text, no_speech_prob=0.0, avg_logprob=logprob, compression_ratio=1.0)
        return iter([piece] if text else []), types.SimpleNamespace(language="tr", duration_after_vad=2.0)


class ShortWindow(unittest.TestCase):
    def run_stt(self, replies, used=200, **kwargs):
        stt = FasterWhisperSTT()
        module = types.SimpleNamespace(WhisperModel=type("M", (Model,), {"replies": list(replies), "used": used}))
        with patch.dict(sys.modules, {"faster_whisper": module}), patch("yaver_linux.audio.providers.stt_files", lambda p: p):
            text = stt.transcribe(tone() * 4, "fixture", **kwargs)
        return text, stt.model.widths

    def test_clear_text_needs_one_short_decode(self):
        self.assertEqual(self.run_stt([("Saat kaç", -0.2)]), ("Saat kaç", [1500]))

    def test_window_grows_with_the_recording(self):
        self.assertEqual(self.run_stt([("Saat kaç", -0.2)], used=900)[1], [1800])
        self.assertEqual(self.run_stt([("Saat kaç", -0.2)], used=1600)[1], [3000])

    def test_empty_or_doubtful_text_is_decoded_again_in_full(self):
        self.assertEqual(self.run_stt([("", 0), ("Saat kaç", -0.2)]), ("Saat kaç", [1500, 3000]))
        self.assertEqual(self.run_stt([("Sat kaş", -0.35), ("Saat kaç", -0.2)]), ("Saat kaç", [1500, 3000]))

    def test_wake_word_and_language_detection_keep_the_full_window(self):
        self.assertEqual(self.run_stt([("Yaver uyan", -0.2)], wake=True)[1], [3000])
        self.assertEqual(self.run_stt([("Saat kaç", -0.2)], language="auto")[1], [3000])


class LibraryWithoutEncode(unittest.TestCase):
    def test_recognition_still_works_with_the_full_window(self):
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        from yaver_linux.audio.providers import FasterWhisperSTT

        model = SimpleNamespace(supported_languages=["tr"])
        with patch("yaver_linux.audio.providers.stt_files", return_value=Path("/yok")), \
             patch("faster_whisper.WhisperModel", return_value=model):
            self.assertIs(FasterWhisperSTT().load("/yok"), model)
        self.assertFalse(hasattr(model, "encode"))


if __name__ == "__main__":
    unittest.main()

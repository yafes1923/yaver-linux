"""The profile for a computer with about 3 GB of memory."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_pocket import Job
from yaver_linux.agent.ocr import _IsolatedRapidOcrClient
from yaver_linux.audio.synthesis import SpeechSynthesis
from yaver_linux.workload_state import light_profile


class LightProfileTest(unittest.TestCase):
    def test_it_follows_the_memory_unless_the_user_decides(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ"):
            import os
            os.environ.pop("YAVER_LIGHT", None)
            for kb, light in ((3_050_000, True), (4_000_000, True), (7_900_000, False), (16_200_000, False)):
                Path(folder, "meminfo").write_text(f"MemTotal: {kb} kB\nMemAvailable: 1000000 kB\n")
                self.assertEqual(light_profile(Path(folder)), light, kb)
                for said in ("0", "1"):
                    with patch.dict("os.environ", {"YAVER_LIGHT": said}):
                        self.assertEqual(light_profile(Path(folder)), said == "1")
            self.assertFalse(light_profile(Path(folder, "yok")))

    def engine(self, light, model):
        from types import SimpleNamespace
        with patch.dict("os.environ", {"YAVER_LIGHT": light}):
            tts = SpeechSynthesis(SimpleNamespace(values={"ttsEngine": "pocket"}), pocket=Job(), piper=Job())
            with patch.object(tts, "_submit_pocket", lambda: setattr(tts, "engine", "pocket")), patch.object(tts, "_submit_piper"):
                tts.submit({"text": "Merhaba", "model": model})
            return tts.engine

    def test_the_small_voice_speaks_only_there_and_only_if_installed(self):
        self.assertEqual(self.engine("1", __file__), "piper")
        self.assertEqual(self.engine("1", "/yok/model.onnx"), "pocket")
        self.assertEqual(self.engine("0", __file__), "pocket")

    def test_the_reader_leaves_sooner(self):
        client = _IsolatedRapidOcrClient()
        with patch.dict("os.environ", {"YAVER_LIGHT": "1"}):
            self.assertEqual(client._idle_after(), 15.0)


if __name__ == "__main__":
    unittest.main()

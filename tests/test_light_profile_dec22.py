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


class PiperMemoryTests(unittest.TestCase):
    """The voice keeps no memory pool in the light profile (synthetic voice, no model is loaded)."""

    def opened(self, light):
        import json, os, sys, tempfile, types
        from pathlib import Path
        from unittest import mock
        from yaver_linux.audio import providers
        seen = []
        chunk = types.SimpleNamespace(sample_rate=22050, audio_int16_bytes=b"ab")

        class Voice:
            def __init__(self, config=None, session=None):
                self.config, self.session = config, session

            def synthesize(self, _text, syn_config=None):
                return [chunk]

            @staticmethod
            def load(path, use_cuda=False):
                seen.append("load")
                return Voice()
        piper = types.SimpleNamespace(PiperVoice=Voice, PiperConfig=types.SimpleNamespace(from_dict=dict), SynthesisConfig=lambda **_k: None)
        ort = types.SimpleNamespace(SessionOptions=types.SimpleNamespace,
                                    InferenceSession=lambda path, sess_options, providers: seen.append(sess_options.enable_cpu_mem_arena))
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "ses.onnx"
            Path(f"{model}.json").write_text(json.dumps({"a": 1}))
            with mock.patch.dict(sys.modules, {"piper_tts": piper, "onnxruntime": ort}), \
                    mock.patch.dict(os.environ, {"YAVER_LIGHT": light}), mock.patch.object(providers, "tts_files", Path):
                self.assertEqual(providers.PiperTTS().synthesize("merhaba", str(model)), (b"ab", 22050))
        return seen

    def test_only_the_light_profile_gives_the_pool_up(self):
        self.assertEqual(self.opened("1"), [False])
        self.assertEqual(self.opened("0"), ["load"])


if __name__ == "__main__":
    unittest.main()

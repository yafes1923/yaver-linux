"""Enerji Küresi / Holografik Yüz: sakin hareket ve yalnız gerçek sesle konuşma animasyonu (2026-12-14)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "src" / "yaver_linux" / "ui"

_FACE_PROBE = r"""
import json, sys
from PySide6.QtGui import QGuiApplication
app = QGuiApplication(sys.argv)
from yaver_linux.ui.holographic_face import HolographicFaceItem, _HEAD_MESH
import numpy as np

def frame(spk, lst, en, t=4.0):
    it = HolographicFaceItem()
    it._time, it._speaking, it._listening, it._energy = t, spk, lst, en
    it._compute_frame(800.0, 800.0)
    return np.stack([it._pt_buf["x"].copy(), it._pt_buf["y"].copy()])

idle = frame(0.0, 0.0, 0.0)
silent_speaking = frame(1.0, 0.0, 0.0)
listen_quiet = frame(0.0, 1.0, 0.0)
listen_loud = frame(0.0, 1.0, 0.7)
speak_loud = frame(1.0, 0.0, 0.8)
lips = np.where(_HEAD_MESH["jaw"] > 0.5)[0]
pts = len(_HEAD_MESH["verts"])
def lip_shift(a, b):
    ya = a[1].reshape(-1, 12)[:pts][lips, 6]
    yb = b[1].reshape(-1, 12)[:pts][lips, 6]
    return float(np.max(np.abs(ya - yb)))
print(json.dumps({
    "silent_vs_idle": lip_shift(idle, silent_speaking),
    "listen_loud_vs_quiet": lip_shift(listen_quiet, listen_loud),
    "speak_loud_vs_silent": lip_shift(silent_speaking, speak_loud),
    "n_lips": int(len(lips)),
}))
"""


class HolographicFaceSpeechTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(ROOT / "src"))
        out = subprocess.run(
            [sys.executable, "-c", _FACE_PROBE], capture_output=True, text=True, env=env, timeout=120
        )
        if out.returncode != 0:
            raise AssertionError(out.stderr[-2000:])
        cls.r = json.loads(out.stdout.strip().splitlines()[-1])

    def test_no_mouth_motion_without_audio(self) -> None:
        self.assertGreater(self.r["n_lips"], 20)
        self.assertLess(self.r["silent_vs_idle"], 1e-3)

    def test_user_voice_while_listening_does_not_move_mouth(self) -> None:
        self.assertLess(self.r["listen_loud_vs_quiet"], 1e-3)

    def test_real_output_audio_opens_mouth(self) -> None:
        self.assertGreater(self.r["speak_loud_vs_silent"], 2.0)


class CalmMotionTests(unittest.TestCase):
    def test_orb_speed_not_driven_by_audio_level(self) -> None:
        src = (UI / "shaders" / "yaver_orb.frag").read_text(encoding="utf-8")
        line = next(l for l in src.splitlines() if "float speedMul" in l)
        self.assertNotIn("energy", line)

    def test_phase_steps_are_calm_and_close_together(self) -> None:
        qml = (UI / "YaverPage.qml").read_text(encoding="utf-8")
        block = qml[qml.index("id: orbTimer"):]
        block = block[: block.index("orbStage.phase += step")]
        steps = [float(v) for v in re.findall(r"\?\s*(0\.\d+)|:\s*(0\.\d+)\s*$", block, re.M) for v in v if v]
        self.assertTrue(steps)
        self.assertLessEqual(max(steps), 0.012)
        self.assertNotIn("smoothAudio", block)

    def test_compiled_shader_is_newer_than_source(self) -> None:
        frag = UI / "shaders" / "yaver_orb.frag"
        qsb = UI / "shaders" / "yaver_orb.frag.qsb"
        self.assertGreaterEqual(qsb.stat().st_mtime, frag.stat().st_mtime)



class ReferenceFaceTests(unittest.TestCase):
    def test_reference_url_only_when_local_file_exists(self) -> None:
        import tempfile
        probe = (
            "import sys;from yaver_linux.ui.holographic_face import face_reference_url as f;"
            "print(repr(f(sys.argv[1])))"
        )
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        with tempfile.TemporaryDirectory() as tmp:
            out = subprocess.run([sys.executable, "-c", probe, tmp], capture_output=True, text=True, env=env)
            self.assertEqual(out.stdout.strip(), "''")
            (Path(tmp) / "appearance").mkdir()
            (Path(tmp) / "appearance" / "holographic-face.png").write_bytes(b"x")
            out = subprocess.run([sys.executable, "-c", probe, tmp], capture_output=True, text=True, env=env)
            self.assertIn("holographic-face.png", out.stdout)
            self.assertTrue(out.stdout.strip().startswith("'file://"))

    def test_mouth_opens_only_with_real_speaking_audio(self) -> None:
        src = (UI / "shaders" / "yaver_face.frag").read_text(encoding="utf-8")
        line = next(l for l in src.splitlines() if "float open" in l)
        self.assertIn("energy", line)
        self.assertIn("speaking", line)
        self.assertNotIn("listening", line)

    def test_face_view_falls_back_to_procedural_face(self) -> None:
        qml = (UI / "HolographicFaceView.qml").read_text(encoding="utf-8")
        self.assertIn("HolographicFace {", qml)
        self.assertIn("yaver_face.frag.qsb", qml)
        qsb = UI / "shaders" / "yaver_face.frag.qsb"
        self.assertGreaterEqual(qsb.stat().st_mtime, (UI / "shaders" / "yaver_face.frag").stat().st_mtime)

    def test_reference_image_is_not_in_repository(self) -> None:
        tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout
        self.assertNotIn("holographic-face.", tracked)
        self.assertFalse(list((ROOT / "src").rglob("holographic-face.*")))

    def test_bundled_original_face_asset_available_for_fresh_installs(self) -> None:
        probe = (
            "from yaver_linux.ui.holographic_face import bundled_face_source_url, BUNDLED_FACE_ASSET;"
            "print(bundled_face_source_url())"
        )
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        url = out.stdout.strip()
        self.assertTrue(url.startswith("file://"))
        self.assertIn("yaver-face-constellation.png", url)
        # QML prefers local owner reference first, then falls back to bundled original GPL-3.0 asset
        qml = (UI / "HolographicFaceView.qml").read_text(encoding="utf-8")
        self.assertIn("referenceSource !== \"\" ? referenceSource : defaultSource", qml)


if __name__ == "__main__":
    unittest.main()

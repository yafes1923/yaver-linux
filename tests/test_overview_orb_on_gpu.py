"""2026-12-24: the overview orb paints its still parts once and leaves the dots to the GPU (it took 66 % of a core at 30 frames)."""
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "src/yaver_linux/ui"
QSB = shutil.which("pyside6-qsb") or str(Path(sys.executable).with_name("pyside6-qsb"))


class OverviewOrbTest(unittest.TestCase):
    @unittest.skipUnless(Path(QSB).exists(), "pyside6-qsb yok")
    def test_compiled_shaders_match_their_source(self):
        for name, extra in (("overview_orb.vert", ["-b"]), ("overview_orb.frag", [])):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                out = Path(folder) / "o.qsb"
                subprocess.run([QSB, *extra, "--glsl", "100es,120,150", "--hlsl", "50", "--msl", "12", "-o", str(out),
                                str(UI / "shaders" / name)], check=True, capture_output=True, timeout=60)
                self.assertEqual(out.read_bytes(), (UI / "shaders" / f"{name}.qsb").read_bytes())

    def test_a_frame_paints_nothing_unless_there_is_no_gpu(self):
        orb = (UI / "Orb.qml").read_text(encoding="utf-8")
        tick = orb[orb.index("onTriggered: { orb.phase"):]
        self.assertEqual(re.findall(r"(\S+ \S+) canvas\.requestPaint", tick), ["if (orb.painted)"])
        self.assertIn("GraphicsInfo.api === GraphicsInfo.Software || sphere.status === ShaderEffect.Error", orb)

    def test_sixty_frames_only_while_something_happens(self):
        for page in ("Orb.qml", "YaverPage.qml"):
            self.assertRegex((UI / page).read_text(encoding="utf-8"), r"=== 2 && lively \? 16 : 33")


if __name__ == "__main__":
    unittest.main()

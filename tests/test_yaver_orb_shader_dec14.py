"""2026-12-14: Enerji küresi CPU Canvas yerine GPU gölgelendiricisiyle çizilir (boşta %14 CPU'nun kök nedeni
her karede JS ile 320 parçacık + gradyanın CPU'da rasterleştirilmesiydi). Derlenmiş .qsb kaynakla eşleşmeli ve
QML gölgelendiriciyi, Canvas'ı yalnız yedek olarak kullanmalı."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui"
QSB = shutil.which("pyside6-qsb") or str(Path(sys.executable).with_name("pyside6-qsb"))


class OrbShaderTests(unittest.TestCase):
    def test_compiled_shader_matches_source(self):
        src = UI / "shaders" / "yaver_orb.frag"
        built = UI / "shaders" / "yaver_orb.frag.qsb"
        self.assertTrue(src.is_file() and built.is_file())
        if not Path(QSB).exists():
            self.skipTest("pyside6-qsb yok")
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "o.qsb"
            subprocess.run([QSB, "--glsl", "100es,120,150", "--hlsl", "50", "--msl", "12", "-o", str(out), str(src)],
                           check=True, capture_output=True, timeout=60)
            self.assertEqual(out.read_bytes(), built.read_bytes(), "yaver_orb.frag.qsb yeniden derlenmeli")

    def test_page_uses_shader_and_canvas_only_as_fallback(self):
        qml = (UI / "YaverPage.qml").read_text(encoding="utf-8")
        self.assertIn('fragmentShader: "shaders/yaver_orb.frag.qsb"', qml)
        self.assertIn("visible: orbShader.status === ShaderEffect.Error", qml)
        import re
        calls = re.findall(r"(.{0,30})orbCanvas\.requestPaint\(\)", qml)
        self.assertTrue(calls)
        for prefix in calls:
            self.assertIn("if (orbCanvas.visible)", prefix)


    def test_fullscreen_toggle_is_an_accessible_button(self):
        page = (UI / "YaverPage.qml").read_text(encoding="utf-8")
        block = page[page.index('objectName: "yaverFullscreenButton"'):][:600]
        self.assertIn("Accessible.role: Accessible.Button", block)
        self.assertIn("Accessible.onPressAction: yaverPage.toggleFullscreenRequested()", block)


    def test_every_dock_control_is_an_accessible_button(self):
        page = (UI / "YaverPage.qml").read_text(encoding="utf-8")
        for obj in ("yaverMicButton", "yaverMuteButton", "yaverStopButton", "yaverSubtitlesButton", "yaverSettingsButton"):
            block = page[page.index(f'objectName: "{obj}"'):][:400]
            self.assertIn("Accessible.role: Accessible.Button", block, obj)
            self.assertIn("Accessible.onPressAction: activate()", block, obj)


if __name__ == "__main__":
    unittest.main()

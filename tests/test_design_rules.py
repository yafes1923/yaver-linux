"""The rules of the interface's look: a few text sizes, and places that do not look like buttons."""
from pathlib import Path
import re
import unittest

UI = Path(__file__).resolve().parents[1] / "src/yaver_linux/ui"
STAGE = {"YaverPage.qml", "StatusOrbVisual.qml", "StatusOrb.qml", "HolographicFaceView.qml"}  # drawn scenes with their own scale


class DesignRulesTest(unittest.TestCase):
    def test_text_has_five_sizes(self):
        used = {(f.name, n) for f in UI.glob("*.qml") if f.name not in STAGE for n in re.findall(r"font\.pixelSize: (\d+)\b", f.read_text(encoding="utf-8"))}
        self.assertEqual({(name, n) for name, n in used if n not in ("12", "13", "15", "18", "22")}, set())

    def test_tabs_and_filters_do_not_look_the_same(self):
        self.assertIn("tab: !chip", (UI / "TabAction.qml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

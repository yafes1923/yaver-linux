"""Kumtaşı (2026-12-12): an original light theme next to the preserved Obsidian Black."""
import re
import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QCoreApplication

ROOT = Path(__file__).resolve().parents[1] / "src" / "yaver_linux"


def _lum(hex_color):
    h = hex_color.lstrip("#")[-6:]
    rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def theme_palette(index):
    """Read Theme.qml `pick(obsidian, blue, sandstone)` colours."""
    src = (ROOT / "ui" / "Theme.qml").read_text(encoding="utf-8")
    out = {}
    for name, a, b, c in re.findall(r'property color (\w+): pick\("(#[0-9A-Fa-f]{6,8})", "(#[0-9A-Fa-f]{6,8})", "(#[0-9A-Fa-f]{6,8})"\)', src):
        out[name] = (a, b, c)[index]
    return out


class SandstoneThemeTests(unittest.TestCase):
    def test_obsidian_black_keeps_its_calm_dark_surfaces(self):
        obs = theme_palette(0)
        for key, value in {"background": "#1B2023", "surface": "#21272A", "accent": "#22D3EE", "text": "#E7EBE8",
                           "border": "#30383C", "danger": "#F59C90", "success": "#34D399"}.items():
            self.assertEqual(obs[key].upper(), value.upper(), key)

    def test_sandstone_text_contrast_meets_wcag_aa(self):
        s = theme_palette(2)
        self.assertGreaterEqual(len(s), 40)
        for fg in ("text", "textSecondary", "muted", "subtle", "danger", "warning", "success"):
            for bg in ("background", "surface", "surfaceAlt", "raised", "inputBg"):
                self.assertGreaterEqual(contrast(s[fg], s[bg]), 4.5, f"{fg} on {bg}")
        self.assertGreaterEqual(contrast(s["accent"], s["surface"]), 4.5)
        self.assertGreaterEqual(contrast(s["accentTextOn"], s["accent"]), 4.5)

    def test_preferences_and_controller_accept_sandstone_and_persist(self):
        QCoreApplication.instance() or QCoreApplication([])
        from yaver_linux.controller import Controller
        with tempfile.TemporaryDirectory() as td:
            c = Controller(Path(td), auto_connect=False)
            c.setThemeName("sandstone")
            self.assertEqual(c.themeName, "sandstone")
            c.close()
            c2 = Controller(Path(td), auto_connect=False)
            self.assertEqual(c2.themeName, "sandstone")
            c2.setThemeName("obsidian")
            self.assertEqual(c2.themeName, "obsidian")
            c2.close()

    def test_rich_text_uses_dark_ink_on_sandstone(self):
        from yaver_linux.presentation import message_html
        from yaver_linux.rich_content import highlight_code_html
        html = message_html("## Başlık\n\n> alıntı\n\n`kod`", theme="sandstone")
        self.assertNotIn("#F2F5F8", html)
        self.assertNotIn("#B8C7D1", html)
        code = highlight_code_html("x = 'a'  # not", "python", theme="sandstone")
        self.assertNotIn("#e6edf3", code.lower())
        # The black theme still renders exactly as before.
        self.assertIn("#F2F5F8", message_html("## Başlık", theme="obsidian"))


if __name__ == "__main__":
    unittest.main()

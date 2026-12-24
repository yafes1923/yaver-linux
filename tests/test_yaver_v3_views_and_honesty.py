"""Targeted tests for Enerji Küresi V3, Holografik Yüz, view switcher persistence,
and post-click side-effect detection (GPL-3.0-or-later).
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from PySide6.QtGui import QColor
from PySide6.QtQuick import QSGGeometry

from yaver_linux.preferences import Preferences
from yaver_linux.ui.holographic_face import (
    HolographicFaceItem,
    _HEAD_MESH,
    _VERTEX_DTYPE,
)


class YaverV3ViewsAndHonestyTests(unittest.TestCase):
    def test_holographic_face_geometry_and_vertex_layout(self) -> None:
        self.assertGreaterEqual(len(_HEAD_MESH["verts"]), 900)
        self.assertGreaterEqual(len(_HEAD_MESH["edges"]), 1200)
        self.assertGreaterEqual(len(_HEAD_MESH["amb_ang"]), 80)
        self.assertEqual(_VERTEX_DTYPE.itemsize, 12)
        attr = QSGGeometry.defaultAttributes_ColoredPoint2D()
        self.assertEqual(attr.stride, 12)

    def test_holographic_face_speech_articulation_moves_jaw(self) -> None:
        item = HolographicFaceItem()
        item._c1 = QColor("#2563eb")
        item._c2 = QColor("#38bdf8")
        item._time = 1.0
        item._speaking = 0.0
        item._energy = 0.0
        item._compute_frame(800.0, 600.0)
        idle_pts = item._pt_buf["y"].copy()

        item._speaking = 1.0
        item._energy = 0.9
        item._compute_frame(800.0, 600.0)
        speaking_pts = item._pt_buf["y"].copy()
        # Jaw/lip vertices must visibly articulate downward when speaking with real energy
        self.assertGreater(float(abs(speaking_pts - idle_pts).max()), 4.0)

    def test_yaver_view_mode_preference_persists_and_validates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td)
            prefs = Preferences(rt)
            self.assertEqual(prefs.values["yaverViewMode"], "face")
            # A file written before the choice was recorded holds 'orb' only as the old default
            prefs.set(yaverViewMode="orb")
            self.assertEqual(Preferences(rt).values["yaverViewMode"], "face")
            prefs.set(yaverViewMode="orb", yaverViewChosen=True)
            self.assertEqual(Preferences(rt).values["yaverViewMode"], "orb")
            prefs.set(yaverViewMode="invalid-mode")
            self.assertEqual(Preferences(rt).values["yaverViewMode"], "face")

    def test_orb_v3_shader_and_qsb_present_and_volumetric(self) -> None:
        root = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui" / "shaders"
        frag = root / "yaver_orb.frag"
        qsb = root / "yaver_orb.frag.qsb"
        self.assertTrue(frag.is_file())
        self.assertTrue(qsb.is_file())
        self.assertGreaterEqual(qsb.stat().st_mtime, frag.stat().st_mtime - 1.0)
        src = frag.read_text(encoding="utf-8")
        self.assertIn("ridgedFbm", src)
        self.assertIn("korona", src.lower())

    def test_yaver_page_has_both_views_and_switcher(self) -> None:
        qml = (Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui" / "YaverPage.qml").read_text(encoding="utf-8")
        self.assertIn("yaverViewOrbBtn", qml)
        self.assertIn("yaverViewFaceBtn", qml)
        self.assertIn("HolographicFaceView.qml", qml)
        self.assertIn("orbViewContainer", qml)
        self.assertIn("backend.setYaverViewMode", qml)

    def test_post_click_side_effect_guard_flags_unexpected_browser_focus(self) -> None:
        src = (Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "agent" / "desktop_backend.py").read_text(encoding="utf-8")
        self.assertIn("unexpected_focus_change", src)
        self.assertIn("side_effect_app", src)
        self.assertIn("side_effect_warning", src)

    def test_original_svg_logo_and_integrated_dark_wayland_titlebar(self) -> None:
        root = Path(__file__).resolve().parents[1]
        logo = (root / "assets" / "yaver-linux.svg").read_text(encoding="utf-8")
        png_logo = root / "assets" / "yaver-linux.png"
        tray = (root / "src" / "yaver_linux" / "assets" / "yaver-tray-active.svg").read_text(encoding="utf-8")
        main_qml = (root / "src" / "yaver_linux" / "ui" / "Main.qml").read_text(encoding="utf-8")
        self.assertIn("<svg", logo)
        self.assertTrue(png_logo.is_file())
        self.assertIn("<svg", tray)
        self.assertIn("FramelessWindowHint", main_qml)
        self.assertIn("customTitleBar", main_qml)
        self.assertIn("startSystemMove", main_qml)
        self.assertIn("startSystemResize", main_qml)
        self.assertIn("winMinimizeBtn", main_qml)
        self.assertIn("winMaximizeBtn", main_qml)
        self.assertIn("winCloseBtn", main_qml)
        self.assertIn("#dc2626", main_qml)
        # Theme-integrated titlebar: no hardcoded navy gradient or blue outer window border
        self.assertIn("theme.titleBarBg", main_qml)
        self.assertIn("theme.titleBarText", main_qml)
        self.assertIn("theme.titleBarIcon", main_qml)
        self.assertNotIn("#070d1c", main_qml)
        self.assertNotIn("#040812", main_qml)
        self.assertNotIn("#1e293b", main_qml)
        theme_qml = (root / "src" / "yaver_linux" / "ui" / "Theme.qml").read_text(encoding="utf-8")
        self.assertIn("titleBarBg", theme_qml)
        self.assertIn("#13171A", theme_qml)
        self.assertIn("#E7DFD0", theme_qml)


if __name__ == "__main__":
    unittest.main()

"""Maksimize pencere sağ üst köşe piksel hizalaması ve tepsi/tam-ekran durum koruması testleri."""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import MagicMock

from PySide6.QtCore import Qt
from PySide6.QtGui import QWindow

from yaver_linux.controller import Controller
from yaver_linux.tray_indicator import YaverPrivacyTrayIndicator


class _FakeWindow:
    def __init__(self, vis=QWindow.Windowed, states=Qt.WindowState.WindowNoState, visible=True):
        self._vis = vis
        self._states = states
        self._visible = visible
        self._active = False
        self.calls: list[str] = []

    def visibility(self):
        return self._vis

    def windowStates(self):
        return self._states

    def isVisible(self):
        return self._visible

    def isActive(self):
        return self._active

    def hide(self):
        self.calls.append("hide")
        self._visible = False
        self._vis = QWindow.Hidden

    def showNormal(self):
        self.calls.append("showNormal")
        self._visible = True
        self._vis = QWindow.Windowed
        self._states = Qt.WindowState.WindowNoState

    def showMaximized(self):
        self.calls.append("showMaximized")
        self._visible = True
        self._vis = QWindow.Maximized
        self._states = Qt.WindowState.WindowMaximized

    def showFullScreen(self):
        self.calls.append("showFullScreen")
        self._visible = True
        self._vis = QWindow.FullScreen
        self._states = Qt.WindowState.WindowFullScreen

    def setVisible(self, flag: bool):
        self._visible = bool(flag)

    def raise_(self):
        self.calls.append("raise_")

    def requestActivate(self):
        self.calls.append("requestActivate")
        self._active = True


class WindowMaximizeCornerTests(unittest.TestCase):
    def test_main_qml_anchors_window_controls_directly_to_titlebar_right_edge(self):
        qml = (Path(__file__).resolve().parents[1] / "src/yaver_linux/ui/Main.qml").read_text(encoding="utf-8")
        # windowControlsRow must be anchored directly to customTitleBar's top-right edge,
        # never pushed indirectly by fractional-width items inside RowLayout.
        self.assertIn('objectName: "windowControlsRow"', qml)
        self.assertIn("anchors.right: parent.right", qml)
        self.assertIn("anchors.rightMargin: window.isMaximized ? 0 : 4", qml)
        self.assertIn("readonly property bool isMaximized:", qml)
        self.assertIn("Qt.WindowMaximized", qml)
        self.assertIn("antialiasing: !window.isMaximized", qml)
        self.assertIn("visible: !window.yaverFullscreen && !window.isMaximized && window.visibility === Window.Windowed", qml)
        # No hacky +1px padding/margin workarounds.
        self.assertNotIn("rightMargin: -1", qml)
        self.assertNotIn("topMargin: -1", qml)

    def test_controller_preserves_maximized_state_across_tray_hide_and_reopen(self):
        ctrl = Controller.__new__(Controller)
        ctrl._closed = False
        ctrl._provider_deferred = False
        ctrl._auto_connect_enabled = False
        ctrl._waiting_for_explicit_open = False
        ctrl._last_visible_window_state = None
        ctrl._voice = MagicMock()
        ctrl._schedule_visible_opening = MagicMock()
        ctrl.tray_indicator = MagicMock()
        ctrl.tray_indicator.native_available = True

        win = _FakeWindow(vis=QWindow.Maximized, states=Qt.WindowState.WindowMaximized, visible=True)
        ctrl._desktop_window = win

        self.assertTrue(ctrl.hideWindowToTray())
        self.assertEqual(ctrl._last_visible_window_state, "maximized")
        self.assertEqual(win.calls, ["hide"])

        # Reopening from tray/launcher MUST call showMaximized, never showNormal.
        ctrl.presentMainWindow()
        self.assertIn("showMaximized", win.calls)
        self.assertNotIn("showNormal", win.calls)
        self.assertEqual(win.visibility(), QWindow.Maximized)

    def test_controller_preserves_maximized_state_across_minimize_and_wayland_activate(self):
        ctrl = Controller.__new__(Controller)
        ctrl._closed = False
        ctrl._provider_deferred = False
        ctrl._auto_connect_enabled = False
        ctrl._waiting_for_explicit_open = False
        ctrl._last_visible_window_state = "maximized"
        ctrl._window_bridge = None

        win = _FakeWindow(vis=QWindow.Minimized, states=Qt.WindowState.WindowMinimized, visible=True)
        ctrl._desktop_window = win

        ctrl._activate_main_window_wayland(0)
        self.assertIn("showMaximized", win.calls)
        self.assertNotIn("showNormal", win.calls)

    def test_controller_restores_windowed_state_when_hidden_from_normal(self):
        ctrl = Controller.__new__(Controller)
        ctrl._closed = False
        ctrl._provider_deferred = False
        ctrl._auto_connect_enabled = False
        ctrl._waiting_for_explicit_open = False
        ctrl._last_visible_window_state = None
        ctrl._voice = MagicMock()
        ctrl._schedule_visible_opening = MagicMock()
        ctrl.tray_indicator = MagicMock()
        ctrl.tray_indicator.native_available = True

        win = _FakeWindow(vis=QWindow.Windowed, states=Qt.WindowState.WindowNoState, visible=True)
        ctrl._desktop_window = win

        self.assertTrue(ctrl.hideWindowToTray())
        self.assertEqual(ctrl._last_visible_window_state, "windowed")

        ctrl.presentMainWindow()
        self.assertIn("showNormal", win.calls)
        self.assertNotIn("showMaximized", win.calls)

    def test_tray_indicator_fallback_preserves_maximized_and_fullscreen(self):
        ind = YaverPrivacyTrayIndicator.__new__(YaverPrivacyTrayIndicator)
        ind._closed = False
        ind._controller = None

        win_max = _FakeWindow(vis=QWindow.Hidden, states=Qt.WindowState.WindowMaximized, visible=False)
        ind._window = win_max
        ind.show_window()
        self.assertEqual(win_max.calls[0], "showMaximized")

        win_fs = _FakeWindow(vis=QWindow.Hidden, states=Qt.WindowState.WindowFullScreen, visible=False)
        ind._window = win_fs
        ind.show_window()
        self.assertEqual(win_fs.calls[0], "showFullScreen")

        win_norm = _FakeWindow(vis=QWindow.Hidden, states=Qt.WindowState.WindowNoState, visible=False)
        ind._window = win_norm
        ind.show_window()
        self.assertEqual(win_norm.calls[0], "showNormal")


if __name__ == "__main__":
    unittest.main()

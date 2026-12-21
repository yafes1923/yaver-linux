"""Persistent, solid-red KDE/Qt system tray privacy & activity indicator for Yaver Linux.

Requirements & invariants:
- Single dedicated Yaver privacy/activity icon in the KDE system tray (StatusNotifierItem via Qt).
- Solid, steady red monitor/screen-sharing SVG icon — NO blinking, NO pulsing, NO animation,
  NO secondary orange/mouse/keyboard icons.
- Hidden when privacy activities are inactive and the main window is visible.
- Visible whenever screen sharing OR physical input control (or both) is active, driven exclusively
  by real Controller / portal session state signals (ZERO polling timers, ZERO background threads).
- Exact Turkish state-dependent tooltip:
  * Screen ON, Control OFF  -> "Yaver ekran paylaşımı aktif"
  * Screen ON, Control ON   -> "Yaver ekran paylaşımı ve fare/klavye kontrolü aktif"
  * Screen OFF, Control ON  -> "Yaver fare/klavye kontrolü aktif"
- Context menu shows ONLY relevant actions:
  * "Kontrolü durdur" (stops physical input only; preserves observation-only screen share)
  * "Ekran paylaşımını kapat" (stops screen sharing AND associated physical input control)
- Never suppresses, modifies, or bypasses KDE's own mandatory privacy indicators, and never
  mutates the owner's Plasma panel configuration.
"""
from __future__ import annotations
from .paths import project_root as _yaver_root

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal, Slot


TOOLTIP_SCREEN_ONLY = "Yaver ekran paylaşımı aktif"
TOOLTIP_SCREEN_AND_CONTROL = "Yaver ekran paylaşımı ve fare/klavye kontrolü aktif"
TOOLTIP_CONTROL_ONLY = "Yaver fare/klavye kontrolü aktif"

ICON_ASSET_PATH = Path(__file__).resolve().parent / "assets" / "yaver-tray-active.svg"


@dataclass(frozen=True)
class TrayIndicatorState:
    visible: bool
    screen_active: bool
    control_active: bool
    tooltip: str
    show_stop_control: bool
    show_stop_screen: bool


def compute_tray_state(screen_active: bool, control_active: bool) -> TrayIndicatorState:
    """Pure state machine for the single persistent red Yaver privacy indicator."""
    scr = bool(screen_active)
    ctl = bool(control_active)
    if scr and ctl:
        return TrayIndicatorState(
            visible=True,
            screen_active=True,
            control_active=True,
            tooltip=TOOLTIP_SCREEN_AND_CONTROL,
            show_stop_control=True,
            show_stop_screen=True,
        )
    if scr and not ctl:
        return TrayIndicatorState(
            visible=True,
            screen_active=True,
            control_active=False,
            tooltip=TOOLTIP_SCREEN_ONLY,
            show_stop_control=False,
            show_stop_screen=True,
        )
    if not scr and ctl:
        return TrayIndicatorState(
            visible=True,
            screen_active=False,
            control_active=True,
            tooltip=TOOLTIP_CONTROL_ONLY,
            show_stop_control=True,
            show_stop_screen=False,
        )
    return TrayIndicatorState(
        visible=False,
        screen_active=False,
        control_active=False,
        tooltip="",
        show_stop_control=False,
        show_stop_screen=False,
    )


class YaverPrivacyTrayIndicator(QObject):
    """Signal-driven native Qt/KDE StatusNotifier system tray indicator (zero polling)."""

    stateUpdated = Signal(object)

    def __init__(
        self,
        controller,
        *,
        icon_path: Path | None = None,
        parent=None,
        tray_factory: Callable[..., object] | None = None,
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        self._icon_path = Path(icon_path) if icon_path else ICON_ASSET_PATH
        self._closed = False
        self._state = compute_tray_state(False, False)
        self._tray = None
        self._menu = None
        self._act_stop_control = None
        self._act_stop_screen = None
        self._native_available = False
        self._window = None

        self._init_native_tray(tray_factory=tray_factory)

        # Subscribe directly to real session/authorization lifecycle signals (ZERO polling!)
        if hasattr(controller, "stateChanged"):
            controller.stateChanged.connect(self.sync_from_controller)
        portal = getattr(getattr(controller, "_desktop_tasks", None), "portal", None)
        if portal is not None and hasattr(portal, "changed"):
            portal.changed.connect(self.sync_from_controller)
        portal_input = getattr(getattr(controller, "_agent", None), "portal_input", None)
        if portal_input is not None and hasattr(portal_input, "changed"):
            portal_input.changed.connect(self.sync_from_controller)

        self.sync_from_controller()

    def _init_native_tray(self, *, tray_factory: Callable[..., object] | None = None) -> None:
        if tray_factory is not None:
            self._tray = tray_factory(self._icon_path, self)
            self._native_available = self._tray is not None
            return
        try:
            from PySide6.QtGui import QIcon
            from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

            app = QApplication.instance()
            if not isinstance(app, QApplication):
                self._native_available = False
                return
            if not QSystemTrayIcon.isSystemTrayAvailable():
                self._native_available = False
                return

            icon = QIcon(str(self._icon_path)) if self._icon_path.is_file() else QIcon()
            tray = QSystemTrayIcon(icon, self)
            menu = QMenu()
            self._activity_icon = icon
            self._background_icon = app.windowIcon()
            if self._background_icon.isNull() or not self._background_icon.availableSizes():
                try:
                    from .app import load_app_icon
                    crisp = load_app_icon(_yaver_root())
                    if not crisp.isNull():
                        self._background_icon = crisp
                except Exception:
                    pass
            if self._background_icon.isNull():
                self._background_icon = QIcon.fromTheme("yaver-linux", QIcon.fromTheme("system-run", icon))
            self._act_open = menu.addAction("Yaver'i aç")
            self._act_open.triggered.connect(self.show_window)
            act_stop_control = menu.addAction("Kontrolü durdur")
            act_stop_control.triggered.connect(self._on_stop_control)
            act_stop_screen = menu.addAction("Ekran paylaşımını kapat")
            act_stop_screen.triggered.connect(self._on_stop_screen)
            self._act_quit = menu.addAction("Yaver'den çık")
            self._act_quit.triggered.connect(app.quit)
            tray.setContextMenu(menu)
            tray.activated.connect(self._on_activated)
            tray.setVisible(False)

            self._tray = tray
            self._menu = menu
            self._act_stop_control = act_stop_control
            self._act_stop_screen = act_stop_screen
            self._native_available = True
        except Exception:
            self._tray = None
            self._menu = None
            self._native_available = False

    @property
    def state(self) -> TrayIndicatorState:
        return self._state

    @property
    def native_available(self) -> bool:
        return self._native_available

    def attach_window(self, window):
        self._window = window
        window.visibleChanged.connect(self.sync_from_controller)
        self.sync_from_controller()

    @Slot()
    def show_window(self):
        if self._closed:
            return
        if self._controller is not None and hasattr(self._controller, "presentMainWindow"):
            self._controller.presentMainWindow()
            return
        if self._window is not None:
            from PySide6.QtCore import Qt
            states = self._window.windowStates() if hasattr(self._window, "windowStates") else Qt.WindowState.WindowNoState
            if bool(states & Qt.WindowState.WindowFullScreen):
                self._window.showFullScreen()
            elif bool(states & Qt.WindowState.WindowMaximized):
                self._window.showMaximized()
            else:
                self._window.showNormal()
            self._window.raise_()
            self._window.requestActivate()

    def _on_activated(self, reason):
        from PySide6.QtWidgets import QSystemTrayIcon
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_window()

    @Slot()
    def _on_stop_control(self) -> None:
        if not self._closed and hasattr(self._controller, "stopDesktopControl"):
            self._controller.stopDesktopControl()
            self.sync_from_controller()

    @Slot()
    def _on_stop_screen(self) -> None:
        if not self._closed and hasattr(self._controller, "stopScreenShare"):
            self._controller.stopScreenShare()
            self.sync_from_controller()

    @Slot()
    def sync_from_controller(self) -> TrayIndicatorState:
        """Recompute indicator state directly from authoritative live portal/controller session state."""
        if self._closed:
            return self._state
        screen_active = bool(getattr(self._controller, "screenActive", False))
        control_active = bool(getattr(self._controller, "desktopControlActive", False))
        new_state = compute_tray_state(screen_active, control_active)
        self._state = new_state
        self._apply_to_native(new_state)
        self.stateUpdated.emit(new_state)
        return new_state

    def _apply_to_native(self, st: TrayIndicatorState) -> None:
        if self._tray is None:
            return
        try:
            hidden = self._window is not None and not self._window.isVisible()
            if self._menu is not None:
                self._act_open.setVisible(hidden)
                self._act_quit.setVisible(hidden)
                self._tray.setIcon(self._activity_icon if st.visible else self._background_icon)
            if self._act_stop_control is not None:
                self._act_stop_control.setVisible(st.show_stop_control)
                self._act_stop_control.setEnabled(st.show_stop_control)
            if self._act_stop_screen is not None:
                self._act_stop_screen.setVisible(st.show_stop_screen)
                self._act_stop_screen.setEnabled(st.show_stop_screen)
            if hasattr(self._tray, "setToolTip"):
                self._tray.setToolTip(st.tooltip if st.visible else "Yaver Linux arka planda")
            if hasattr(self._tray, "setVisible"):
                self._tray.setVisible(st.visible or hidden)
        except Exception:
            pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._state = compute_tray_state(False, False)
        if self._tray is not None:
            try:
                self._tray.setVisible(False)
            except Exception:
                pass
            self._tray = None
        if self._menu is not None:
            try:
                self._menu.deleteLater()
            except Exception:
                pass
            self._menu = None

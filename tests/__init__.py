"""Test package bootstrap: ensure one shared QGuiApplication so QCoreApplication and GUI/QFont tests coexist cleanly."""
import os

try:
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtGui import QGuiApplication

    if QCoreApplication.instance() is None:
        if not os.environ.get("QT_QPA_PLATFORM") and not (
            os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")
        ):
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
        _SHARED_QT_APP = QGuiApplication([])
except Exception:
    _SHARED_QT_APP = None

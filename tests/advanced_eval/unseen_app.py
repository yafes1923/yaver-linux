"""Previously unseen Qt/PySide6 desktop utility window with an unexpected modal dialog.

Used to evaluate unfamiliar desktop application observation and unexpected dialog recovery
on real KDE Plasma Wayland without any app-specific hardcoding inside Yaver.
"""
from __future__ import annotations

import sys
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QMessageBox, QVBoxLayout, QWidget


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("UnseenSensorConsole")
    win = QMainWindow()
    win.setWindowTitle("Unseen Sensor Console — Test Utility")
    win.resize(460, 240)
    central = QWidget()
    lay = QVBoxLayout(central)
    lbl = QLabel("Durum: Sensör Kalibrasyonu Hazır (Kod: USC-314)")
    lbl.setObjectName("statusLabel")
    lay.addWidget(lbl)
    win.setCentralWidget(central)
    win.show()

    def _popup():
        box = QMessageBox(win)
        box.setWindowTitle("Beklenmedik Uyarı")
        box.setText("Kalibrasyon hatırlatıcısı: Devam etmek için Tamam'a basın.")
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.exec()

    QTimer.singleShot(400, _popup)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

"""Compiles the interface once after an install or update, so the first opening of a page does not have to.

Qt compiles a page when it is first opened and keeps the result in its cache. This fills the same cache beforehand.
Only Qt's own cache files are written; a file that changed since is compiled again by Qt itself.

    python -m yaver_linux.qml_ready CACHE_FOLDER      (kur.sh: .runtime/qml-cache, the folder app.py uses)
"""
from __future__ import annotations

import os
from pathlib import Path
import sys


def prepare(cache: Path) -> tuple[int, list[str]]:
    """Must run in a process of its own: Qt reads the cache folder and the platform once."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["QML_DISK_CACHE_PATH"] = str(cache)
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlComponent, QQmlEngine, qmlRegisterType
    from PySide6.QtQuickControls2 import QQuickStyle

    from .ui.holographic_face import HolographicFaceItem

    QQuickStyle.setStyle("Basic")  # as in app.py: a file compiled for another style is thrown away by Qt
    app = QGuiApplication.instance() or QGuiApplication([])
    qmlRegisterType(HolographicFaceItem, "YaverUi", 1, 0, "HolographicFace")
    engine = QQmlEngine()
    engine.setOutputWarningsToStandardError(False)
    failed = []
    files = sorted((Path(__file__).parent / "ui").glob("[A-Z]*.qml"))
    for file in files:
        # Nothing is created: no window, no timer, no request.
        if QQmlComponent(engine, QUrl.fromLocalFile(str(file))).isError():
            failed.append(file.name)
    del engine, app
    return len(files) - len(failed), failed


def main() -> int:
    if len(sys.argv) != 2:
        print("Kullanım: python -m yaver_linux.qml_ready ÖNBELLEK_KLASÖRÜ", file=sys.stderr)
        return 2
    done, failed = prepare(Path(sys.argv[1]))
    print(f"Arayüz hazırlandı: {done} dosya" + (f"; hazırlanamayan: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

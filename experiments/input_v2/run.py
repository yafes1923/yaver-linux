"""Explicit benchmark launcher for a temporary, disconnected Yaver GUI profile."""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import tempfile
import time
import threading
from concurrent.futures import ThreadPoolExecutor

os.environ.setdefault("YAVER_SKIP_SETUP_WIZARD", "1")
os.environ.setdefault("YAVER_REAL_UI", "1")

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QEventLoop, QPointF, Qt, QTimer
from PySide6.QtTest import QTest
from shiboken6 import isValid


def qt_wait_ms(ms: int) -> None:
    """Wait using a real Qt QEventLoop + QTimer (matching real app.exec()) without QTest GIL spin."""
    loop = QEventLoop()
    QTimer.singleShot(max(1, int(ms)), loop.quit)
    loop.exec()


def walk(node):
    if not isValid(node):
        return
    yield node
    for ch in node.childItems():
        yield from walk(ch)


def find_item(content, name: str):
    nodes = [x for x in walk(content) if isValid(x) and x.objectName() == name and x.isVisible()]
    if not nodes:
        raise RuntimeError(f"QML item not found or not visible: {name}")
    return nodes[0]


def click_item(window, content, name: str):
    node = find_item(content, name)
    center = QPointF(node.width() / 2, node.height() / 2)
    pt = node.mapToScene(center).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, pt)


def main(tmp_dir, out_dir, physical, rounds):
    out_dir.mkdir(parents=True, exist_ok=True)

    os.environ["XDG_DATA_HOME"] = str(tmp_dir / "xdg_data")
    os.environ["YAVER_RUNTIME_DIR"] = str(tmp_dir / "runtime")
    (tmp_dir / "runtime").mkdir(parents=True, exist_ok=True)
    os.environ["GNUPGHOME"] = str(tmp_dir / "gnupg")
    (tmp_dir / "gnupg").mkdir(mode=0o700)
    (tmp_dir / "workspace").mkdir(parents=True, exist_ok=True)

    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QFont
    from PySide6.QtQml import QQmlApplicationEngine, qmlRegisterType
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtWidgets import QApplication
    from yaver_linux.controller import Controller
    from yaver_linux.setup_wizard import SetupWizardBridge
    from yaver_linux.ui.holographic_face import (
        BUNDLED_FACE_ANCHORS,
        HolographicFaceItem,
        bundled_face_source_url,
    )

    runtime_dir = tmp_dir / "runtime"
    preferences = dict(
        chatProvider="codex", rememberSession=False, autoConnect=False, acpAutoConnect=False,
        openaiApiAutoConnect=False, autoFallbackEnabled=False, autoFallbackAllowPaidApi=False,
        selectedMode="Root", setupCompleted=True, ttsEnabled=False,
    )
    (runtime_dir / "preferences.json").write_text(json.dumps(preferences))
    QQuickStyle.setStyle("Basic")
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Yaver Linux")
    app.setDesktopFileName("yaver-linux")
    app.setFont(QFont("Noto Sans", 10))

    controller = Controller(
        runtime_dir,
        auto_connect=False,
        memory_directory=runtime_dir / "personal",
        background_launch=False,
        alternate_profile=runtime_dir,
        startup_greeting_allowed=False,
        automatic_startup=False,
    )
    qmlRegisterType(HolographicFaceItem, "YaverUi", 1, 0, "HolographicFace")
    engine = QQmlApplicationEngine()
    engine.addImageProvider("screen-preview", controller.visionImages)
    engine.addImageProvider("attachment-preview", controller.attachmentImages)
    engine.rootContext().setContextProperty("backend", controller)
    engine.rootContext().setContextProperty("learning", controller.learning)
    engine.rootContext().setContextProperty("yaverFaceReference", "")
    engine.rootContext().setContextProperty("yaverFaceDefaultSource", bundled_face_source_url())
    engine.rootContext().setContextProperty("yaverFaceAnchors", list(BUNDLED_FACE_ANCHORS))
    setup_wizard = SetupWizardBridge(
        controller.preferences, fresh_profile=False, isolated_profile=True, parent=controller
    )
    engine.rootContext().setContextProperty("setupWizard", setup_wizard)
    engine.load(QUrl.fromLocalFile(str(ROOT / "src/yaver_linux/ui/Main.qml")))
    assert engine.rootObjects(), "Main.qml failed to load!"
    window = engine.rootObjects()[0]
    controller.attachWindow(window)
    window.show()
    qt_wait_ms(900)
    assert window is not None and window.isVisible(), "Yaver window did not appear on Wayland!"
    content = window.contentItem()

    from .bench import run, require
    from .trace import Trace
    cancel = threading.Event()
    window.visibleChanged.connect(lambda visible: None if visible else cancel.set())
    host = controller._agent.desktop.desktop_backend
    try:
        require(app.platformName() == "wayland" and host._input_allowed(), "Wayland and Root required")
        if physical:
            click_item(window, content, "startScreenShare")
            qt_wait_ms(900)
            deadline = time.monotonic() + 240
            while controller.screenPending and not cancel.is_set() and time.monotonic() < deadline:
                qt_wait_ms(100)
            require(host.portal_input.active and controller.screenActive, "Portal consent missing")
        print("ready", app.platformName(), host.binary_version, "physical", physical, flush=True)
        with ThreadPoolExecutor(1) as pool:
            for label, order, trace in (("trace", [1, 2, 2, 1], Trace()), ("samples", [1, 2, 2, 1] * rounds, None)):
                with (out_dir / (label + ".jsonl")).open("x") as out:
                    task = pool.submit(run, host, out, order, cancel, trace, physical=physical)
                    while not task.done():
                        qt_wait_ms(15)
                    task.result()
    finally:
        cancel.set()
        window.close()
        controller.close()
        qt_wait_ms(350)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--physical", action="store_true", help="Request interactive KDE portal consent")
    parser.add_argument("--rounds", type=int, default=10, choices=range(1, 26))
    args = parser.parse_args()
    folder = ROOT / ".dev" / "input-v2" / str(time.time_ns())
    print(folder.relative_to(ROOT), flush=True)
    with tempfile.TemporaryDirectory(prefix="input-v2-") as temp:
        main(pathlib.Path(temp), folder, args.physical, args.rounds)

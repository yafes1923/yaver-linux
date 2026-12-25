"""The real window, closed by the owner's press, the deletion in its place, and the window that opens afterwards. argv[1]: a throwaway profile."""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
os.environ["PYTHONPATH"] = str(ROOT / "src")
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software", YAVER_SKIP_SETUP_WIZARD="1")

from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest
from yaver_linux import app, controller

profile = Path(sys.argv[1])
again = profile.with_name("ikinci")
real = list(sys.argv)
picture = next((a for a in real[2:] if a.endswith(".png")), "")
made = []
start = controller.Controller.__init__


def init(self, *args, **more):
    start(self, *args, **{**more, "auto_connect": False})
    made.append(self)
    QTimer.singleShot(2500, work)


controller.Controller.__init__ = init


def find(window, name):
    def walk(node):
        for child in node.childItems():
            if child.objectName() == name and child.isVisible():
                return child
            if found := walk(child):
                return found
    return walk(window.contentItem()) or window.findChild(QQuickItem, name)


def press(window, name):
    item = find(window, name)
    at = item.mapToScene(QPointF(min(item.width() / 2, 40), item.height() / 2))
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(at.x()), int(at.y())))
    QTest.qWait(150)


def work():
    b = made[-1]
    try:
        window = b._desktop_window
        if again.exists():
            QTest.qWait(500)
            page = find(window, "settingsPage")
            if picture:
                window.resize(1100, 900)
                QTest.qWait(300)
                flick = find(window, "wipeCard").parentItem()
                while flick.property("contentY") is None:
                    flick = flick.parentItem()
                flick.setProperty("contentY", flick.property("contentHeight") - flick.height())
                QTest.qWait(300)
                window.grabWindow().save(picture.replace(".png", "-sonuc.png"))
            print("ACILDI", json.dumps({"pid": os.getpid(), "status": b.privacyRollback.wipeStatus, "ok": b.privacyRollback.wipeOk, "argv": sys.argv[2:],
                                        "category": page.property("currentCategory") if page else None, "chats": b.memory.historyCount,
                                        "bans": [x.text for x in b._agent.auth_engine.owner.standing()], "memory_on": b.memory.enabled}, ensure_ascii=False), flush=True)
            b.wipe_order = None
            app_quit()
            return
        again.write_text("")
        print("ILK", os.getpid(), flush=True)
        window.resize(1100, 900)
        window.setProperty("page", window.property("settingsIndex"))
        QTest.qWait(400)
        find(window, "settingsPage").setProperty("currentCategory", 5)
        QTest.qWait(1200)
        card = find(window, "wipeCard")
        b.privacyRollback.confirmWipe(True)
        assert b.wipe_order is None, "nothing was shown yet"
        b.privacyRollback.loadWipePlan()
        QTest.qWait(300)
        flick = card.parentItem()
        while flick.property("contentY") is None:
            flick = flick.parentItem()
        flick.setProperty("contentY", flick.property("contentHeight") - flick.height())
        QTest.qWait(300)
        if picture:
            window.grabWindow().save(picture)
        press(window, "wipeBtn")
        press(window, "confirmWipeBtn")
        assert b.wipe_order is None, "the box must be ticked first"
        press(window, "wipeUnderstood")
        if picture:
            window.grabWindow().save(picture.replace(".png", "-onay.png"))
        press(window, "confirmWipeBtn")
        assert b.wipe_order == {"files_too": False}, b.wipe_order
    except BaseException as exc:
        print("HATA", repr(exc), flush=True)
        os._exit(3)


def app_quit():
    from PySide6.QtCore import QCoreApplication
    QCoreApplication.quit()


sys.argv = [real[0], "--profile", real[1], *(a for a in real[2:] if not a.endswith(".png"))]
code = app.main()
sys.exit(code)

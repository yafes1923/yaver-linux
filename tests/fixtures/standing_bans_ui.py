"""The list of lasting bans on a real engine and database in a temporary folder, worked with a real mouse press."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")

from PySide6.QtCore import QObject, QPoint, QPointF, Property, Qt, QUrl, QtMsgType, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickItem, QQuickView
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from yaver_linux.agent.authorization import AuthorizationEngine
from yaver_linux.feature_bridges import StandingBansBridge

warnings = []
qInstallMessageHandler(lambda mode, _c, text: warnings.append(text) if mode != QtMsgType.QtDebugMsg and "ont" not in text else None)
QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
theme = sys.argv[1] if len(sys.argv) > 1 else "obsidian"
folder = tempfile.TemporaryDirectory(prefix="yaver-yasak-listesi-")
engine = AuthorizationEngine(db_path=Path(folder.name) / "tasks.sqlite3")
for n, words in enumerate(("Bluetooth servisine asla dokunma.", "Hiçbir paketi asla kaldırma.", "Yazıcı servisine dokunma, yalnız anlat.", *(f"Örnek{i} servisine bir daha dokunma." for i in range(14)))):
    engine.owner_said(f"s{n}", words)


class Backend(QObject):
    working = False

    def __init__(self):
        super().__init__()
        self.bridge = StandingBansBridge(lambda: engine, chats=lambda: [{"id": "s0", "title": "Kulaklık sorunu"}], at_work=lambda: self.working, parent=self)

    themeName = Property(str, lambda self: theme, constant=True)
    reducedMotion = Property(bool, lambda self: True, constant=True)
    standingBans = Property(QObject, lambda self: self.bridge, constant=True)


backend = Backend()
view = QQuickView()
view.rootContext().setContextProperty("backend", backend)
page = Path(folder.name) / "Page.qml"
page.write_text(f'''import QtQuick
import "{QUrl.fromLocalFile(str(ROOT / 'src/yaver_linux/ui')).toString()}"
Rectangle {{ width: 760; height: 1500; color: "#808080"
  StandingBansCard {{ width: 740; height: implicitHeight; x: 10; y: 10; bridge: backend.standingBans }} }}''')
view.setSource(QUrl.fromLocalFile(str(page)))
assert view.status() == QQuickView.Status.Ready, view.errors()
view.show()
QTest.qWait(150)


def item(name):
    def walk(node):
        for child in node.childItems():
            if child.objectName() == name:
                return child
            if found := walk(child):
                return found
    found = walk(view.contentItem())
    assert found is not None, name
    return found


def press(name):
    button = item(name)
    at = button.mapToScene(QPointF(button.width() / 2, button.height() / 2))
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(at.x()), int(at.y())))
    QTest.qWait(80)


def texts():
    return [b.text for b in engine.owner.standing()]


assert len(backend.bridge.bans) == 17 and "Kulaklık sorunu" in backend.bridge.bans[0]["detail"], backend.bridge.bans[0]
assert item("standingBanText_0").property("text") == "“Bluetooth servisine asla dokunma.”"
if len(sys.argv) > 2:
    view.grabWindow().save(sys.argv[2])
press("liftBanBtn_0")
for name in ("liftBanBtn_0", "confirmLiftBanBtn"):
    assert item(name).property("physicalPressOnly") is True, name
if len(sys.argv) > 3:
    view.grabWindow().save(sys.argv[3])
press("keepBanBtn")
assert len(texts()) == 17, "Vazgeç must keep it"
backend.working = True
press("liftBanBtn_0"); press("confirmLiftBanBtn")
assert len(texts()) == 17 and backend.bridge.failed, "not while a task runs"
backend.working = False
press("liftBanBtn_0"); press("confirmLiftBanBtn")
assert len(texts()) == 16 and "Bluetooth servisine asla dokunma." not in texts(), texts()
assert item("standingBansStatus").property("text") == "Yasak kaldırıldı."
press("showAllBansBtn")
item("standingBan_15")
assert not warnings, warnings
print("YASAK_LISTESI_OK")

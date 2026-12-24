"""Run by test_automation_archive_dec25: the real AutomationPage over 231 made-up runs, in its own process."""
import os
from pathlib import Path
import shutil
import sys
import tempfile

from PySide6.QtCore import Property, QObject, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow  # noqa: F401  (gives the window its contentItem)

from test_automation_archive_dec25 import Archive
from yaver_linux.agent.automation import AutomationService
from yaver_linux.agent.guardian import GuardianService
from yaver_linux.automation_bridge import AutomationBridge

app = QGuiApplication(sys.argv)
tmp = Path(tempfile.mkdtemp(prefix="yaver-arsiv-"))
service = AutomationService(tmp / "actions")
helper = Archive()
helper.store, helper.db = service.store, service.store.db_path
helper.task = helper.make_task("Haber")
helper.past(230)
helper.finish_one()
service.store.update_task(helper.task, {"enabled": False})
bridge = AutomationBridge(service, GuardianService(tmp / "actions"), mode_getter=lambda: "advice")


class Backend(QObject):
    automation = Property(QObject, lambda self: bridge, constant=True)
    themeName = Property(str, lambda self: "obsidian", constant=True)
    reducedMotion = Property(bool, lambda self: True, constant=True)


backend, ui = Backend(), Path(__file__).resolve().parents[1] / "src/yaver_linux/ui"
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("backend", backend)
engine.loadData(b"""import QtQuick
import QtQuick.Window
Window { width: 1100; height: 800; visible: true; AutomationPage { objectName: "sayfa"; anchors.fill: parent; activeTab: 1 } }""",
                QUrl.fromLocalFile(str(ui / "Deneme.qml")))
window = engine.rootObjects()[0]
app.processEvents()


def item(name, root=None):
    for child in (root or window.contentItem()).childItems():
        if child.objectName() == name:
            return child
        if found := item(name, child):
            return found


older, newer = item("automationRunsOlder"), item("automationRunsNewer")
assert item("automationRunPager").isVisible() and older.isEnabled() and not newer.isEnabled()
for _ in range(7):
    older.clicked.emit()
    app.processEvents()
assert bridge.runPage == {"first": 211, "last": 231, "total": 231, "newer": True, "older": False}, bridge.runPage
assert bridge.runGroups[-1]["summary"] == "özet 0" and bridge.runGroups[-1]["archived"]
assert len(bridge.runs) == 30 and not bridge.runs[0].get("archived")  # the task cards still use the newest runs
assert not older.isEnabled() and newer.isEnabled()
if len(sys.argv) > 1:
    app.processEvents()
    window.grabWindow().save(sys.argv[1])
for _ in range(7):
    newer.clicked.emit()
    app.processEvents()
assert bridge.runPage["first"] == 1
bridge.close()
shutil.rmtree(tmp)
os._exit(0)  # without the noise of a page that outlives its backend

"""Read-only KWin probe for the isolated GTK fixture. No resident KWin extension."""
import json
import os
import tempfile
import uuid
from pathlib import Path

from PySide6.QtCore import ClassInfo, QObject, Slot, QTimer, QEventLoop
from PySide6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage

KWIN = "org.kde.KWin"
INTERFACE = "org.yaverlinux.Benchmark"
APP = "girdi-olcum"
TITLE = "Girdi Ölçüm"

# Only the test process can generate a positive observation. Never transmit
# the title, coordinates or process ID of another application.
_BODY = """
(() => {
 const w = workspace.activeWindow;
 let result = null;
 if (w && w.pid === req.pid && w.managed && !w.specialWindow &&
     !w.deleted && !w.lockScreenOverlay && !w.minimized && !w.hidden &&
     w.caption === req.title && String(w.resourceClass) === req.app &&
     workspace.windowList().filter(x => x.pid === req.pid && x.managed).length === 1) {
   const g = w.frameGeometry;
   result = [String(w.internalId), g.x, g.y, g.width, g.height];
 }
 callDBus(req.bus, req.path, req.iface, "receive", JSON.stringify([req.token, result]));
})();
"""


@ClassInfo(**{"D-Bus Interface": INTERFACE})
class Receipt(QObject):
    def __init__(self, token, owner):
        super().__init__()
        self.token = token
        self.owner = owner
        self.loop = QEventLoop()
        self.done = False
        self.result = None

    @Slot(str, QDBusMessage)
    def receive(self, payload, message):
        if self.done or message.service() != self.owner:
            return
        token, self.result = json.loads(payload)
        if token != self.token:
            self.result = None
        self.done = True
        self.loop.quit()


class Probe:
    def __init__(self, pid):
        if type(pid) is not int or pid <= 1 or pid == os.getpid():
            raise ValueError("invalid test pid")
        self.pid = pid
        self.name = "inputlab" + uuid.uuid4().hex
        self.bus = QDBusConnection.connectToBus(QDBusConnection.BusType.SessionBus, self.name)
        self.scripting = QDBusInterface(KWIN, "/Scripting", "org.kde.kwin.Scripting", self.bus)
        self.lock = QDBusInterface("org.freedesktop.ScreenSaver", "/ScreenSaver",
                                   "org.freedesktop.ScreenSaver", self.bus)
        for iface in (self.lock, self.scripting):
            iface.setTimeout(700)

    def close(self):
        QDBusConnection.disconnectFromBus(self.name)

    def read(self):
        if self.lock.call("GetActive").arguments() != [False]:
            return None
        token = uuid.uuid4().hex
        path = "/Receipt" + token
        owner = self.bus.interface().serviceOwner(KWIN).value()
        receiver = Receipt(token, owner)
        if not owner or not self.bus.registerObject(path, receiver, QDBusConnection.RegisterOption.ExportAllSlots):
            raise RuntimeError("KWin receipt unavailable")
        script_name = self.name + token
        try:
            data = dict(pid=self.pid, app=APP, title=TITLE, token=token,
                        bus=self.bus.baseService(), path=path, iface=INTERFACE)
            with tempfile.TemporaryDirectory(prefix="input-lab-") as tmp:
                script = Path(tmp) / "read.js"
                script.write_text("const req = " + json.dumps(data) + ";\n" + _BODY)
                result = self.scripting.call("loadScript", str(script), script_name).arguments()
                if not result or type(result[0]) is not int or result[0] < 0:
                    raise RuntimeError("KWin script unavailable")
                try:
                    iface = QDBusInterface(KWIN, f"/Scripting/Script{result[0]}", "org.kde.kwin.Script", self.bus)
                    iface.setTimeout(700)
                    iface.call("run")
                    if not receiver.done:
                        timer = QTimer(receiver)
                        timer.setSingleShot(True)
                        timer.timeout.connect(receiver.loop.quit)
                        timer.start(400)
                        receiver.loop.exec()
                    if not receiver.done:
                        raise TimeoutError("KWin receipt missing")
                    return receiver.result
                finally:
                    self.scripting.call("unloadScript", script_name)
        finally:
            self.bus.unregisterObject(path)

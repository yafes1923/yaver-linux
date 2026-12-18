"""Per-input KWin focus witnesses. V1 supplies the authoritative window metadata."""
import json
import os
import tempfile
import uuid
from pathlib import Path

from PySide6.QtCore import ClassInfo, QObject, Slot, QTimer, QEventLoop
from PySide6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage

KWIN = "org.kde.KWin"
INTERFACE = "org.yaverlinux.InputFocus"
# Never interpolate a caption, class or any tool argument into executable code.
_BODY = """
(() => {
 const w = workspace.activeWindow;
 let result = null;
 if (w && w.pid > 1 && w.managed && !w.specialWindow &&
     !w.deleted && !w.lockScreenOverlay && !w.minimized && !w.hidden) {
   const g = w.frameGeometry;
   const same = workspace.windowList().filter(x =>
     x.managed && x.pid === w.pid && x.caption === w.caption &&
     String(x.resourceClass) === String(w.resourceClass));
   if (same.length === 1)
     result = [String(w.internalId), w.pid, String(w.resourceClass), w.caption,
               g.x, g.y, g.width, g.height];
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
        try:
            token, result = json.loads(payload)
            if token == self.token:
                self.result = result
        except (ValueError, TypeError):
            pass
        self.done = True
        self.loop.quit()


class LockedSession(Exception):
    pass


class Probe:
    def __init__(self):
        self.name = "yaverfocus" + uuid.uuid4().hex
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
            raise LockedSession
        token = uuid.uuid4().hex
        path = "/Receipt" + token
        owner = self.bus.interface().serviceOwner(KWIN).value()
        receiver = Receipt(token, owner)
        if not owner or not self.bus.registerObject(path, receiver, QDBusConnection.RegisterOption.ExportAllSlots):
            raise RuntimeError("KWin receipt unavailable")
        script_name = self.name + token
        try:
            data = dict(token=token,
                        bus=self.bus.baseService(), path=path, iface=INTERFACE)
            with tempfile.TemporaryDirectory(prefix="yaver-focus-") as tmp:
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
                    return (owner, receiver.result) if receiver.result else None
                finally:
                    self.scripting.call("unloadScript", script_name)
        finally:
            self.bus.unregisterObject(path)


def matches(receipt, window):
    if not receipt or not window:
        return False
    try:
        owner, (identity, pid, resource, title, *geometry) = receipt
        if not owner or not uuid.UUID(identity).int or len(geometry) != 4:
            return False
        if any(type(v) not in (float, int) or not (-1e8 < v < 1e8) for v in geometry):
            return False
    except (ValueError, AttributeError, TypeError):
        return False
    bounds = window.get("bounds") or {}
    return bool(
        type(pid) is int and pid > 1 and pid != os.getpid()
        and window.get("pid") == pid and resource and resource == window.get("wm_class")
        and window.get("title") == title and window.get("focused") is True
        and window.get("hidden") is False and not window.get("minimized")
        and type(window.get("window_id")) is int and window["window_id"] > 0
        and [round(v) for v in geometry] == [bounds.get(k) for k in ("x", "y", "width", "height")]
    )


class FocusScope:
    """Only reuse MCP metadata between identical live KWin observations in one lease."""

    def __init__(self, backend, cancel, app_id, window_id):
        self.app_id = app_id
        self.window_id = window_id
        self.backend = backend
        self.cancel = cancel
        self.probe = None
        self.bound = None
        self.disabled = False
        self.stopped = False

    def close(self):
        if self.probe:
            self.probe.close()

    def _allowed(self):
        from ..safety_constitution import assess_step_constitution
        from ..security import Mode
        host = self.backend
        config = host.build_mcp_config(enabled=host.enable_mcp)
        return (host._input_allowed and host._input_allowed() and config.enabled
                and config.is_tool_permitted("focused_window")
                and assess_step_constitution(f"mcp.{config.name}.focused_window", {}, mode=Mode.ROOT).decision == "allow")

    def unchanged_after_input(self):
        """Return the bound window only if KWin confirms it again after input."""
        if not self.bound:
            return {}
        result = self.observe(lambda: {})
        return result.get("window", {}) if result.get("backend") == "kwin_v2" else {}

    def observe(self, read_mcp):
        refused = {"ok": False, "verified": False, "window": {}, "summary": "Güncel KWin odağı doğrulanamadı."}
        if self.stopped or (self.cancel and self.cancel.is_set()):
            return refused
        try:
            authorized = self._allowed()
        except Exception:
            authorized = False
        if not authorized:
            self.stopped = True
            return refused
        if self.disabled:
            return read_mcp()
        try:
            if self.probe is None:
                self.probe = Probe()
            receipt = self.probe.read()
        except LockedSession:
            self.stopped = True
            return refused
        except (OSError, RuntimeError):
            # Missing KWin scripting may use V1 only before a binding is established.
            if self.bound or (self.cancel and self.cancel.is_set()):
                self.stopped = True
                return refused
            self.disabled = True
            return read_mcp()
        if self.cancel and self.cancel.is_set():
            return refused
        if self.bound:
            original, result = self.bound
            if not receipt or receipt != original:
                self.stopped = True
                return refused
            return dict(result, backend="kwin_v2", window=dict(result["window"]))

        result = read_mcp()
        if (result.get("ok") and matches(receipt, result.get("window"))
                and self.backend._match_focused_target(result, self.app_id, self.window_id)):
            self.bound = receipt, result
        else:
            self.disabled = True
        return result

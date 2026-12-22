"""Native KWin window model for the V3 input engine.

One private session-bus connection per thread is reused for the life of the
process. Each read loads a short-lived KWin script that reports the complete
managed window list (and the active window) back to this connection, so every
read is a fresh compositor observation; nothing is cached between reads.

The window ids match computer-use-linux (FNV-1a 64 over the normalized KWin
UUID), so ids from either path name the same window. No caption, class or tool
argument is ever interpolated into script code: only JSON-encoded transport
fields and a validated UUID.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

KWIN = "org.kde.KWin"
INTERFACE = "org.yaverlinux.NativeWindows"
_TIMEOUT_MS = 400
_COLLISION_MS = 60  # a healthy receipt arrives ~1 ms after run()
_MAX_PAD = 4
_PAD_TTL_S = 5.0
_shifted = False

_SNAPSHOT_BODY = """
(() => {
 const out = [];
 let active = null;
 let order = [];
 let cur = null;
 try { active = workspace.activeWindow; order = Array.from(workspace.stackingOrder); } catch (e) {}
 try {
   const cp = workspace.cursorPos;
   if (cp && typeof cp.x === "number" && typeof cp.y === "number") cur = [cp.x, cp.y];
 } catch (e) {}
 for (const w of workspace.windowList()) {
   try {
     if (w && w.pid < 0 && String(w.caption) === "yaver-kontrol") continue;  // Yaver's own pointer marker
     if (!w || w.deleted || !w.managed || w.specialWindow || !w.normalWindow && !w.dialog) continue;
     const g = w.frameGeometry;
     out.push([String(w.internalId), w.pid, String(w.resourceClass || ""), String(w.resourceName || ""),
               String(w.desktopFileName || ""), String(w.caption || ""), g.x, g.y, g.width, g.height,
               w === active, !!w.minimized, !!w.hidden, !!w.waylandClient, !!w.dialog,
               !!w.skipTaskbar, !!w.fullScreen, !!w.keepAbove, order.indexOf(w),
               !w.desktops || !w.desktops.length || w.desktops.indexOf(workspace.currentDesktop) >= 0]);
   } catch (e) {}
 }
 callDBus(req.bus, req.path, req.iface, "receive", JSON.stringify([req.token, {windows: out, cursor: cur}]));
})();
"""

_ACTIVATE_BODY = """
(() => {
 let ok = false;
 for (const w of workspace.windowList()) {
   if (String(w.internalId).toLowerCase().replace(/[{}]/g, "") === req.uuid && w.managed && !w.deleted) {
     if (w.minimized) w.minimized = false;
     workspace.activeWindow = w;
     ok = workspace.activeWindow === w;
     break;
   }
 }
 callDBus(req.bus, req.path, req.iface, "receive", JSON.stringify([req.token, ok]));
})();
"""


# KWin numbers scripts by how many are loaded. A long-lived script loaded while a snapshot script is
# still present takes the number the next snapshot gets, and every later read times out. Hold this
# around any load so that Yaver's own scripts never overlap (measured 2026-12-19).
script_slot = threading.RLock()


def window_id_from_uuid(raw: str) -> int:
    """computer-use-linux window id: FNV-1a 64 over the normalized UUID, 53-bit."""
    value = str(raw or "").strip().strip("{}").strip().lower()
    h = 0xCBF29CE484222325
    for b in value.encode():
        h ^= b
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    # computer-use-linux exposes ids as JSON-safe integers (53 bits).
    return h & ((1 << 53) - 1)


def _normalize_uuid(raw: str) -> str:
    value = str(raw or "").strip().strip("{}").strip().lower()
    return str(uuid.UUID(value)) if value else ""


class NativeUnavailable(RuntimeError):
    pass


class LockedSession(RuntimeError):
    pass


def _make_receiver_class():
    from PySide6.QtCore import ClassInfo, QEventLoop, QObject, Slot
    from PySide6.QtDBus import QDBusMessage

    @ClassInfo(**{"D-Bus Interface": INTERFACE})
    class Receiver(QObject):
        def __init__(self):
            super().__init__()
            self.loop = QEventLoop()
            self.expect = None
            self.owner = ""
            self.result = None
            self.done = False

        @Slot(str, QDBusMessage)
        def receive(self, payload, message):
            if self.done or not self.expect or message.service() != self.owner:
                return
            try:
                token, result = json.loads(payload)
            except (ValueError, TypeError):
                return
            if token != self.expect:
                return
            self.result = result
            self.done = True
            self.loop.quit()

    return Receiver


_RECEIVER_CLS = None


class _Channel:
    """Thread-owned persistent connection, exported receiver and private script dir."""

    def __init__(self):
        global _RECEIVER_CLS
        from PySide6.QtDBus import QDBusConnection, QDBusInterface
        if _RECEIVER_CLS is None:
            _RECEIVER_CLS = _make_receiver_class()
        self.name = "yavernative" + uuid.uuid4().hex
        self.bus = QDBusConnection.connectToBus(QDBusConnection.BusType.SessionBus, self.name)
        if not self.bus.isConnected():
            raise NativeUnavailable("session bus unavailable")
        self.scripting = QDBusInterface(KWIN, "/Scripting", "org.kde.kwin.Scripting", self.bus)
        self.lock = QDBusInterface("org.freedesktop.ScreenSaver", "/ScreenSaver",
                                   "org.freedesktop.ScreenSaver", self.bus)
        for iface in (self.scripting, self.lock):
            iface.setTimeout(700)
        self.path = "/YaverNative" + uuid.uuid4().hex
        self.receiver = _RECEIVER_CLS()
        if not self.bus.registerObject(self.path, self.receiver,
                                       QDBusConnection.RegisterOption.ExportAllSlots):
            raise NativeUnavailable("receiver unavailable")
        self.dir = tempfile.mkdtemp(prefix="yaver-kwin-")
        os.chmod(self.dir, 0o700)
        self.base = self.bus.baseService()
        self.pad, self.pad_at = 0, 0.0  # placeholder scripts needed to reach an unused KWin script number

    def close(self):
        from PySide6.QtDBus import QDBusConnection
        try:
            self.bus.unregisterObject(self.path)
        finally:
            QDBusConnection.disconnectFromBus(self.name)
            for p in Path(self.dir).glob("*"):
                p.unlink(missing_ok=True)
            os.rmdir(self.dir)

    def run(self, body: str, extra: dict[str, Any]) -> Any:
        global _shifted
        from PySide6.QtCore import QTimer
        from PySide6.QtDBus import QDBus, QDBusMessage
        if self.lock.call("GetActive").arguments() != [False]:
            raise LockedSession("session locked")
        owner = self.bus.interface().serviceOwner(KWIN).value()
        if not owner:
            raise NativeUnavailable("KWin not on bus")
        token = uuid.uuid4().hex
        rec = self.receiver
        rec.expect, rec.owner, rec.result, rec.done = token, owner, None, False
        req = dict(extra, token=token, bus=self.base, path=self.path, iface=INTERFACE)
        script = Path(self.dir) / f"{token}.js"
        script.write_text("const req = " + json.dumps(req) + ";\n" + body)
        plugins: list[str] = []
        script_slot.acquire()

        def load() -> int:
            plugin = f"{self.name}{token}n{len(plugins)}"
            loaded = self.scripting.call("loadScript", str(script), plugin).arguments()
            if not loaded or type(loaded[0]) is not int or loaded[0] < 0:
                raise NativeUnavailable("KWin script unavailable")
            plugins.append(plugin)
            return loaded[0]

        def attempt(number: int, wait_ms: int) -> bool:
            # A QDBusInterface would introspect the new object first, under Qt's 25 s default timeout:
            # one late answer then blocked every later window read (2026-12-20).
            self.bus.call(QDBusMessage.createMethodCall(
                KWIN, f"/Scripting/Script{number}", "org.kde.kwin.Script", "run"), QDBus.CallMode.Block, 700)
            if not rec.done:
                timer = QTimer()
                timer.setSingleShot(True)
                timer.timeout.connect(rec.loop.quit)
                timer.start(wait_ms)
                rec.loop.exec()
                timer.stop()
            return rec.done

        try:
            if time.monotonic() - self.pad_at > _PAD_TTL_S:
                self.pad = 0  # the numbering may be free again
            for _ in range(self.pad):
                load()
            # Another process (an MCP server, a second Yaver) may have shifted the numbering, so that this script
            # shares its number with a long-lived one and run() reaches the wrong script. The loaded copy then stays
            # as a placeholder and the next copy gets the next number.
            while True:
                last = len(plugins) >= _MAX_PAD
                if attempt(load(), _TIMEOUT_MS if last else _COLLISION_MS):
                    if self.pad != len(plugins) - 1:
                        self.pad, self.pad_at = len(plugins) - 1, time.monotonic()
                    _shifted = self.pad > 0
                    return owner, rec.result
                if last:
                    self.pad = 0
                    raise TimeoutError("KWin receipt missing")
        finally:
            for plugin in plugins:
                self.scripting.call("unloadScript", plugin)
            script_slot.release()
            rec.expect = None
            script.unlink(missing_ok=True)


class WorkerStalled(TimeoutError):
    """The connection thread itself did not come back in time."""


class _Worker:
    """One long-lived thread owns the connection; callers block on a reply.

    Worker threads of the agent are short-lived, so per-thread connections would
    leak bus names. The hop costs microseconds against a ~1 ms KWin round trip.
    """

    def __init__(self):
        import queue
        self.q: "queue.Queue" = queue.Queue()
        self.thread = threading.Thread(target=self._loop, name="yaver-kwin-native", daemon=True)
        self.ready = threading.Event()
        self.error: BaseException | None = None
        self.thread.start()
        self.ready.wait(3.0)
        if self.error is not None or not self.ready.is_set():
            raise NativeUnavailable(str(self.error or "KWin worker did not start"))

    def _loop(self):
        try:
            ch = _Channel()
        except BaseException as exc:  # reported to the creating caller
            self.error = exc
            self.ready.set()
            return
        self.ready.set()
        while True:
            item = self.q.get()
            if item is None:
                break
            body, extra, box, done, abandoned = item
            if abandoned.is_set():
                continue  # its caller already gave up; running it would only delay the next one
            try:
                box.append((True, ch.run(body, extra)))
            except BaseException as exc:
                box.append((False, exc))
            done.set()
        try:
            ch.close()
        except Exception:
            pass

    def call(self, body, extra, timeout=2.0):
        if not self.thread.is_alive():
            raise NativeUnavailable("KWin worker stopped")
        box: list = []
        done, abandoned = threading.Event(), threading.Event()
        self.q.put((body, extra, box, done, abandoned))
        if not done.wait(timeout):
            abandoned.set()
            raise WorkerStalled("KWin worker timeout")
        ok, value = box[0]
        if not ok:
            raise value
        return value

    def stop(self):
        self.q.put(None)
        self.thread.join(2.0)


_worker: _Worker | None = None
_worker_lock = threading.Lock()


def _call(body, extra):
    global _worker
    with _worker_lock:
        if _worker is None or not _worker.thread.is_alive():
            _worker = _Worker()
        worker = _worker
    try:
        return worker.call(body, extra)
    except WorkerStalled:
        # Never queue behind a stuck connection: the next call starts on a fresh one, the old thread ends itself.
        with _worker_lock:
            if _worker is worker:
                _worker = None
        worker.q.put(None)
        raise


def numbering_shifted() -> bool:
    """Whether the last read met a long-lived script on its own number. Yaver steps over it, other programs cannot."""
    return _shifted


def shutdown() -> None:
    global _worker
    with _worker_lock:
        worker, _worker = _worker, None
    if worker is not None:
        worker.stop()


def available() -> bool:
    if os.environ.get("XDG_SESSION_TYPE") != "wayland":
        return False
    return "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper().split(":")


def _to_window(row: list) -> dict[str, Any] | None:
    try:
        (ident, pid, rclass, rname, desktop, caption, x, y, w, h,
         active, minimized, hidden, wayland, dialog, skip_taskbar, fullscreen, keep_above, *rest) = row
        norm = _normalize_uuid(ident)
    except (ValueError, TypeError):
        return None
    if not norm or any(type(v) not in (int, float) for v in (x, y, w, h)):
        return None
    return {
        "window_id": window_id_from_uuid(norm),
        "uuid": norm,
        "title": caption,
        "app_id": desktop or rclass or None,
        "wm_class": rclass or rname or None,
        "pid": pid if type(pid) is int and pid > 0 else None,
        "bounds": {"x": int(x), "y": int(y), "width": int(w), "height": int(h)},
        "frame_geometry": [x, y, w, h],
        "focused": bool(active),
        "hidden": bool(minimized),
        "kwin_hidden": bool(hidden),
        "minimized": bool(minimized),
        "client_type": "wayland" if wayland else "x11",
        "dialog": bool(dialog),
        "fullscreen": bool(fullscreen),
        "stacking": rest[0] if rest and type(rest[0]) is int else -1,  # higher is nearer to the user
        "on_this_desktop": rest[1] if len(rest) > 1 else True,
        "backend": "kwin_native",
    }


def _parse_cursor(raw: Any) -> dict[str, int] | None:
    if isinstance(raw, (list, tuple)) and len(raw) >= 2:
        x, y = raw[0], raw[1]
        if type(x) in (int, float) and type(y) in (int, float):
            return {"x": int(round(x)), "y": int(round(y))}
    if isinstance(raw, dict):
        x, y = raw.get("x"), raw.get("y")
        if type(x) in (int, float) and type(y) in (int, float):
            return {"x": int(round(x)), "y": int(round(y))}
    return None


def _window_under_point(windows: list[dict[str, Any]], x: float, y: float) -> dict[str, Any] | None:
    """Return topmost visible managed window containing (x, y) according to KWin stacking order."""
    hits: list[dict[str, Any]] = []
    for w in windows:
        if not isinstance(w, dict) or w.get("minimized") or w.get("hidden") or w.get("kwin_hidden"):
            continue
        b = w.get("bounds") or {}
        bx, by, bw, bh = b.get("x"), b.get("y"), b.get("width"), b.get("height")
        if not all(type(v) in (int, float) for v in (bx, by, bw, bh)):
            continue
        if bw > 0 and bh > 0 and bx <= x < bx + bw and by <= y < by + bh:
            hits.append(w)
    if not hits:
        return None
    top = max(hits, key=lambda w: (int(w.get("stacking", -1)), 1 if w.get("focused") else 0))
    tb = top["bounds"]
    return {
        "window_id": top["window_id"],
        "uuid": top["uuid"],
        "title": top["title"],
        "app_id": top["app_id"],
        "wm_class": top.get("wm_class"),
        "pid": top.get("pid"),
        "bounds": dict(tb),
        "relative_x": int(round(x - tb["x"])),
        "relative_y": int(round(y - tb["y"])),
        "focused": bool(top.get("focused")),
        "stacking": int(top.get("stacking", -1)),
    }


def snapshot() -> dict[str, Any]:
    """Fresh full window list (and physical cursor position) from KWin. Raises NativeUnavailable/LockedSession/TimeoutError."""
    t0 = time.perf_counter()
    owner, payload = _call(_SNAPSHOT_BODY, {})
    cursor = None
    if isinstance(payload, dict):
        rows = payload.get("windows")
        cursor = _parse_cursor(payload.get("cursor"))
    else:
        rows = payload
    if not isinstance(rows, list):
        raise NativeUnavailable("malformed KWin snapshot")
    windows = [w for w in (_to_window(r) for r in rows if isinstance(r, list)) if w]
    active = [w for w in windows if w["focused"]]
    res: dict[str, Any] = {
        "owner": owner,
        "windows": windows,
        "active": active[0] if len(active) == 1 else None,
        "duration_ms": round((time.perf_counter() - t0) * 1000, 3),
        "monotonic": time.monotonic(),
    }
    if cursor is not None:
        res["cursor"] = cursor
    return res


def cursor_position() -> dict[str, Any]:
    """Read physical Wayland pointer coordinates, topmost window under cursor, and active window in one KWin round-trip."""
    snap = snapshot()
    cursor = _parse_cursor(snap.get("cursor"))
    if cursor is None:
        raise NativeUnavailable("KWin cursor position unavailable")
    cx, cy = cursor["x"], cursor["y"]
    windows = snap.get("windows") or []
    return {
        "x": cx,
        "y": cy,
        "window_under_cursor": _window_under_point(windows, cx, cy),
        "active_window": snap.get("active"),
        "duration_ms": snap.get("duration_ms", 0.0),
        "monotonic": snap.get("monotonic", time.monotonic()),
        "backend": "kwin_native",
    }


def activate(window_uuid: str) -> bool:
    norm = _normalize_uuid(window_uuid)
    if not norm:
        return False
    _owner, ok = _call(_ACTIVATE_BODY, {"uuid": norm})
    return ok is True

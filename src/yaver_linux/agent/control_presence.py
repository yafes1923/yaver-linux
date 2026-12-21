"""Visible AI pointer and user takeover for physical control on KDE Plasma Wayland.

While Yaver sends physical input, a temporary KWin QML script draws a click-through marker at the real
pointer and reports pointer samples. Every point Yaver sends is registered before it is sent; sustained
motion that matches none of them comes from the user, so control is released until the next request.

KWin does not tell scripts which device moved the pointer and hides keystrokes. A key, click or wheel turn is
therefore recognised from how many reports the USB keyboards and mice sent (see DeviceReports). For keyboards and
mice connected another way only "some input happened" is known; while Yaver sends without a break nobody else could
be heard there, so it pauses for a moment about once a second to listen.

The idea of a visible AI pointer and "you moved the mouse, so I stopped" comes from OpenUltron's Pilot
(Apache-2.0); no code was taken from it.
"""
from __future__ import annotations

import json
import os
import struct
import tempfile
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Callable

from ..security import PolicyError
from . import kwin_native
from .input_activity import DeviceJudge, DeviceReports, ForeignInputJudge, InputActivity

KWIN = "org.kde.KWin"
INTERFACE = "org.yaverlinux.ControlPresence"
CAPTION = "yaver-kontrol"
LINGER_S = 12.0          # control lapses when Yaver sends nothing for this long
NEW_MESSAGE_TR = ("Bu girdi gönderilmedi: kullanıcı o sırada Yaver'e yazdı. Önce son mesajını uygula; "
                  "girdi hâlâ gerekiyorsa ekrana yeniden bakıp yinele.")
TALK_LIMIT_S = 40.0      # how long one input waits while the user writes to Yaver
FOCUS_GRACE_S = 0.5      # a click on Yaver's window is seen as input before the window has the focus
TAKEOVER_TTL_S = 600.0   # never keep an unattended automation blocked by an old takeover
MATCH_PX = 3
EXPECTED_S = 3.0
WINDOW_S = 0.6
TRAVEL_PX = 24.0
MIN_SAMPLES = 3
PRE_MOTION_S = 1.5
QUIET_S = 0.25
STILL_S = 0.6            # pointer motion is MotionJudge's decision, not a key or click
MOTION_REPORT_S = 0.12   # a pointer sample may arrive this long after the activity it caused
POLL_MS = 25
LISTEN_EVERY_S = 1.0     # longest stretch of own input without listening for the user
LISTEN_S = 0.06
LISTEN_LIMIT_S = 0.4

TAKEOVER_TR = ("Fareyi veya klavyeyi sen kullanmaya başladığın için kontrolü bıraktım. "
               "Sürdürmek için “Devam Et” düğmesini kullan.")


class UserTakeover(PolicyError):
    """The user used the mouse or keyboard; physical input stays blocked until the next request."""


class MotionJudge:
    """Pure decision: do these pointer samples belong to Yaver or to the user?"""

    def __init__(self, now: float, requested: float | None = None):
        self.began = now if requested is None else requested
        self.expected: deque[tuple[float, float, float]] = deque(maxlen=96)
        self.foreign: deque[tuple[float, float]] = deque(maxlen=256)
        self.last: tuple[float, float] | None = None
        self.last_foreign = now
        self.pre_motion = True
        self.foreign_at = float("-inf")  # any motion that is not Yaver's, even a bump of the table
        self.ignore_until = 0.0

    def expect(self, x: float, y: float, now: float) -> None:
        self.expected.append((float(x), float(y), now))

    def expect_relative(self, now: float) -> None:
        self.ignore_until = now + 0.15

    def sample(self, x: float, y: float, now: float) -> bool:
        prev, self.last = self.last, (x, y)
        if now < self.ignore_until:
            return False
        if any(now - t <= EXPECTED_S and abs(x - ex) <= MATCH_PX and abs(y - ey) <= MATCH_PX
               for ex, ey, t in self.expected):
            return False
        self.foreign_at = now
        if self.pre_motion:
            # The hand that just pressed "Gönder" may still be moving; wait for it to rest once.
            if now - self.began < PRE_MOTION_S and now - self.last_foreign < QUIET_S:
                self.last_foreign = now
                return False
            self.pre_motion = False
        self.last_foreign = now
        step = 0.0 if prev is None else ((x - prev[0]) ** 2 + (y - prev[1]) ** 2) ** 0.5
        self.foreign.append((now, step))
        while self.foreign and now - self.foreign[0][0] > WINDOW_S:
            self.foreign.popleft()
        return len(self.foreign) >= MIN_SAMPLES and sum(d for _, d in self.foreign) >= TRAVEL_PX


_QML = r"""
import QtQuick
import QtQuick.Window
import org.kde.kwin as KWin

QtObject {
    id: root
    readonly property var req: (__REQ__)
    property var samples: []
    property real lastPush: 0
    property string state: ""
    property bool dead: false

    function retire() { dead = true; tick.stop(); hide.stop(); marker.hide(); }
    function push() {
        const now = Date.now();
        if (dead || now - lastPush < 6) return;
        lastPush = now;
        samples.push([KWin.Workspace.cursorPos.x, KWin.Workspace.cursorPos.y]);
        if (!burst.running) burst.start();
    }
    function flush() {
        if (dead) return;
        const batch = samples; samples = [];
        link.arguments = [JSON.stringify([req.token, batch])];
        link.call();
    }

    property KWin.DBusCall call: KWin.DBusCall {
        id: link
        service: root.req.bus; path: root.req.path; dbusInterface: root.req.iface; method: "pointer"
        onFinished: (reply) => {
            const value = String(reply && reply.length !== undefined && typeof reply !== "string" ? reply[0] : reply);
            if (value === "bye") { root.retire(); return; }
            if (root.state !== "released") root.state = value;
            if (value === "released") hide.start();
        }
        onFailed: root.retire()
    }
    property Timer burstTimer: Timer { id: burst; interval: 24; onTriggered: root.flush() }
    property Timer tickTimer: Timer { id: tick; interval: 250; repeat: true; running: true; onTriggered: root.flush() }
    property Timer hideTimer: Timer { id: hide; interval: 1800; onTriggered: root.retire() }
    property Connections motion: Connections {
        target: KWin.Workspace
        function onCursorPosChanged() { root.push(); }
    }
    property Window view: Window {
        id: marker
        readonly property color accent: root.state === "released" ? "#ffb454" : "#25d7ff"
        title: root.req.caption
        transientParent: null
        flags: Qt.FramelessWindowHint | Qt.BypassWindowManagerHint | Qt.WindowTransparentForInput
               | Qt.WindowDoesNotAcceptFocus
        color: "transparent"
        width: 190; height: 62
        x: KWin.Workspace.cursorPos.x - 18
        y: KWin.Workspace.cursorPos.y - 18
        Rectangle {
            width: 36; height: 36; radius: 18
            color: "transparent"; border.width: 2; border.color: marker.accent; opacity: 0.9
        }
        Rectangle {
            x: 34; y: 34; height: 24; width: label.implicitWidth + 20; radius: 12
            color: "#e60b1220"; border.width: 1; border.color: marker.accent
            Text {
                id: label
                anchors.centerIn: parent
                color: "#f2f7fb"; font.pixelSize: 12
                text: root.state === "released" ? "Kontrol sende"
                      : root.state === "typing" ? "Yaver yazıyor"
                      : root.state === "dragging" ? "Yaver sürüklüyor" : "Yaver kontrol ediyor"
            }
        }
        Component.onCompleted: {
            show();
            const all = KWin.Workspace.stackingOrder;
            for (let i = 0; i < all.length; ++i) {
                if (all[i].caption === root.req.caption && all[i].pid < 0) {
                    all[i].excludeFromCapture = true;  // never enters Yaver's own frames
                    if (!all[i].excludeFromCapture) root.retire();
                }
            }
        }
    }
}
"""


class _Link:
    """One private bus connection and one KWin script, owned by the worker thread."""

    def __init__(self, on_samples: Callable[[list], str], *, qml: str = _QML, caption: str = CAPTION,
                 extra: dict[str, Any] | None = None):
        from PySide6.QtCore import ClassInfo, QObject, Slot
        from PySide6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage

        self.name = "yaverpresence" + uuid.uuid4().hex
        self.bus = QDBusConnection.connectToBus(QDBusConnection.BusType.SessionBus, self.name)
        if not self.bus.isConnected():
            raise RuntimeError("session bus unavailable")
        token = uuid.uuid4().hex
        owner = self.bus.interface().serviceOwner(KWIN).value()

        @ClassInfo(**{"D-Bus Interface": INTERFACE})
        class Receiver(QObject):
            @Slot(str, QDBusMessage, result=str)
            def pointer(self, payload, message):
                try:
                    got, samples = json.loads(payload)
                except (ValueError, TypeError):
                    return "bye"
                if got != token or message.service() != owner or not isinstance(samples, list):
                    return "bye"
                return on_samples(samples)

        self.receiver = Receiver()
        self.path = "/YaverPresence" + token
        self.scripting = QDBusInterface(KWIN, "/Scripting", "org.kde.kwin.Scripting", self.bus)
        self.scripting.setTimeout(1500)
        self.dir = ""
        self.plugin = self.name
        try:
            if not owner or not self.bus.registerObject(
                    self.path, self.receiver, QDBusConnection.RegisterOption.ExportAllSlots):
                raise RuntimeError("receiver unavailable")
            # KWin caches both QML files and directory listings: every load needs a new directory.
            self.dir = tempfile.mkdtemp(prefix="yaver-presence-", dir=os.environ.get("XDG_RUNTIME_DIR") or None)
            req = dict(token=token, bus=self.bus.baseService(), path=self.path, iface=INTERFACE, caption=caption,
                       **(extra or {}))
            script = Path(self.dir) / "presence.qml"
            script.write_text(qml.replace("__REQ__", json.dumps(req)), encoding="utf-8")
            for attempt in range(3):
                with kwin_native.script_slot:
                    loaded = self.scripting.call("loadDeclarativeScript", str(script), self.plugin).arguments()
                    if not loaded or type(loaded[0]) is not int or loaded[0] < 0:
                        raise RuntimeError("KWin script unavailable")
                    QDBusInterface(KWIN, f"/Scripting/Script{loaded[0]}", "org.kde.kwin.Script", self.bus).call("run")
                try:
                    kwin_native.snapshot()
                    # Another program's script may have shifted the numbering. Yaver reads on regardless, but other
                    # clients would time out, so move the marker; never drop it for that alone.
                    if attempt == 2 or not kwin_native.numbering_shifted():
                        break
                    self.scripting.call("unloadScript", self.plugin)
                except (TimeoutError, kwin_native.NativeUnavailable):
                    self.scripting.call("unloadScript", self.plugin)
            else:
                raise RuntimeError("KWin script numbering is busy")
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        from PySide6.QtDBus import QDBusConnection
        self.scripting.call("unloadScript", self.plugin)
        self.bus.unregisterObject(self.path)
        QDBusConnection.disconnectFromBus(self.name)
        if self.dir:
            (Path(self.dir) / "presence.qml").unlink(missing_ok=True)
            try:
                os.rmdir(self.dir)
            except OSError:
                pass


class ControlPresence:
    """Thread-safe facade used by the portal input primitives and the controller."""

    def __init__(self, *, available: Callable[[], bool] = lambda: False, link_factory=_Link,
                 clock: Callable[[], float] = time.monotonic, activity_factory=InputActivity,
                 reports_factory=DeviceReports):
        self._available = available
        self._link_factory = link_factory
        self._clock = clock
        self._activity_factory = activity_factory
        self._reports_factory = reports_factory
        self._reports: Any = None
        self._devices: DeviceJudge | None = None
        self._own_motion = float("-inf")
        self._lock = threading.RLock()
        self._polled = threading.Condition(self._lock)
        self._keys: ForeignInputJudge | None = None  # set while the desktop reports activity
        self._suspected: float | None = None
        self._last_clear = float("-inf")
        self._judge: MotionJudge | None = None
        self._last_input = 0.0
        self._requested = float("-inf")  # when the user last sent a request
        self._state = ""
        self._taken_at: float | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._workers: list[threading.Thread] = []
        self._failures = 0
        self._sacrificed_until = float("-inf")
        self.on_takeover: Callable[[str], None] | None = None
        self._messages = 0  # new instructions the user gave to the running task
        self.owner_is_talking: Callable[[], bool] = lambda: False  # writing to Yaver in Yaver's own window

    def let_owner_finish(self, cancel_event=None, *, limit_s: float = TALK_LIMIT_S) -> bool:
        """The user went to Yaver's window to say something: hold the next input instead of giving the task up.

        Sending the message calls end(), which gives control back. Without a message the takeover stands. Input sent
        meanwhile would also pull the focus away, and the rest of the sentence would land in another program.
        False: do not send this input. It was chosen before the user's new message, or they are still writing."""
        if threading.current_thread() is threading.main_thread():
            return True  # the window must stay responsive
        until, messages = self._clock() + limit_s, self._messages
        while not (cancel_event is not None and cancel_event.is_set()):
            with self._lock:
                just_taken = self._taken_at is not None and self._clock() - self._taken_at < FOCUS_GRACE_S
            if self._messages != messages:
                return False
            if not (just_taken or self.owner_is_talking()):
                return True
            if self._clock() >= until:
                return False
            time.sleep(0.05)
        return True

    @property
    def taken_over(self) -> bool:
        with self._lock:
            if self._taken_at is not None and self._clock() - self._taken_at > TAKEOVER_TTL_S:
                self._taken_at = None
            return self._taken_at is not None

    @property
    def active(self) -> bool:
        with self._lock:
            return self._judge is not None

    def guard(self, state: str = "", point: tuple[float, float] | None = None, *, relative: bool = False) -> None:
        """Call before every press/motion Yaver sends. Never call it before a release."""
        if state != "dragging":
            self._listen()
        with self._lock:
            if self.taken_over:
                raise UserTakeover(TAKEOVER_TR)
            now = self._clock()
            self._last_input = now
            self._state = state
            if self._judge is None:
                from PySide6.QtCore import QCoreApplication
                if (self._failures >= 2 or now < self._sacrificed_until
                        or not self._available() or QCoreApplication.instance() is None):
                    return
                self._judge = MotionJudge(now, self._requested)
                self._stop = threading.Event()
                self._thread = threading.Thread(
                    target=self._run, args=(self._stop,), name="yaver-presence", daemon=True)
                self._workers = [w for w in self._workers if w.is_alive()] + [self._thread]
                self._thread.start()
            if point is not None or relative:
                self._own_motion = now
            if point is not None:
                self._judge.expect(*point, now)
            if relative:
                self._judge.expect_relative(now)
            if self._keys is not None:
                self._keys.begin_own(now)

    def _listen(self) -> None:
        """After a long run of own input, wait until the seat falls idle once: otherwise the user is unheard."""
        with self._polled:
            keys = self._keys
            if (keys is None or not keys.settled or self._taken_at is not None
                    or self._clock() - self._last_clear < LISTEN_EVERY_S):
                return
            devices = self._devices
            if devices is not None and devices.settled and devices.usable and self._reports.complete:
                return  # every keyboard and mouse is heard directly
            until = time.monotonic() + LISTEN_LIMIT_S
            while (self._keys is keys and self._taken_at is None and time.monotonic() < until
                   and (self._suspected is not None or keys.clear_at is None
                        or self._clock() - keys.clear_at < LISTEN_S)):
                self._polled.wait(0.05)
            self._last_clear = self._clock()

    def begin_input(self, longest_s: float = 30.0) -> None:
        """Yaver starts input on a path without `guard`; until `note_input` it must not be taken for the user's."""
        with self._lock:
            self._last_input = self._clock()
            if self._keys is not None:
                self._keys.begin_own(self._last_input, longest_s)

    def note_input(self) -> None:
        """Yaver's input (press or release) has been delivered."""
        with self._lock:
            self._last_input = self._clock()
            if self._keys is not None:
                self._keys.end_own(self._last_input)

    def _key_or_click(self, activity) -> None:
        """Release control when input arrived that is neither Yaver's nor pointer motion."""
        busy, resumed = activity.poll()
        with self._polled:
            now = self._clock()
            if self._keys is None or self._judge is None or self._taken_at is not None:
                return
            foreign = self._keys.observe(busy, resumed, now)
            by_hand = self._devices is not None and self._devices.observe(
                *self._reports.poll(), busy or resumed, now, foreign_motion_at=self._judge.foreign_at,
                own_motion_at=self._own_motion)
            if self._keys.clear_at is not None and now - self._keys.clear_at >= LISTEN_S:
                self._last_clear = now
            self._polled.notify_all()
            if not by_hand:
                if foreign and self._suspected is None:
                    self._suspected = now
                if self._suspected is None or now - self._suspected < MOTION_REPORT_S:
                    return
                moved = self._judge.foreign_at > self._suspected - STILL_S
                self._suspected = None
                if moved:
                    return
            self._taken_at = now
            callback = self.on_takeover
        if callback is not None:
            callback(TAKEOVER_TR)

    def _samples(self, samples: list) -> str:
        callback = None
        with self._lock:
            if self._taken_at is not None:
                return "released"
            if self._judge is None:
                return "bye"
            now = self._clock()
            for item in samples[:64]:
                try:
                    x, y = float(item[0]), float(item[1])
                except (TypeError, ValueError, IndexError):
                    continue
                if self._judge.sample(x, y, now):
                    self._taken_at = now
                    callback = self.on_takeover
                    break
            else:
                return self._state if now - self._last_input < 1.0 else ""
        if callback is not None:
            callback(TAKEOVER_TR)
        return "released"

    def _run(self, stop: threading.Event) -> None:
        from PySide6.QtCore import QEventLoop, QTimer
        link = reports = None
        watch: list[Any] = []
        try:
            link = self._link_factory(self._samples)
            with self._lock:
                self._failures = 0
            try:
                watch = [self._activity_factory()]
                with self._lock:
                    if self._stop is stop and self._judge is not None:
                        self._suspected, self._last_clear = None, self._clock()
                        self._keys = ForeignInputJudge(self._requested)
                        self._keys.end_own(self._last_input)
                        self._reports = reports = self._reports_factory()
                        self._devices = DeviceJudge(self._requested)
            except (OSError, ValueError):
                watch = []  # this desktop reports no activity: pointer motion still counts
            loop = QEventLoop()
            timer = QTimer()
            taken_seen: list[float] = []

            def check():
                if watch:
                    try:
                        self._key_or_click(watch[0])
                    except (OSError, ValueError, struct.error):
                        watch.pop().close()
                        with self._lock:
                            self._keys = None
                with self._lock:
                    now = self._clock()
                    if self._taken_at is not None:
                        taken_seen or taken_seen.append(now)
                        if now - taken_seen[0] > 2.2:  # let "Kontrol sende" stay readable
                            stop.set()
                    elif now - self._last_input > LINGER_S:
                        stop.set()
                if stop.is_set():
                    loop.quit()
            timer.timeout.connect(check)
            timer.start(POLL_MS if watch else 100)
            loop.exec()
            timer.stop()
        except Exception:
            self._failures += 1  # marker unavailable: input keeps its existing guards
        finally:
            with self._lock:
                if self._stop is stop:
                    self._judge = self._keys = self._devices = None
            if watch:
                watch.pop().close()
            if reports is not None:
                reports.close()
            if link is not None:
                try:
                    link.close()
                except Exception:
                    pass

    def end(self, *, new_instruction: bool = False) -> None:
        """The request is over (or a new one starts): hide the marker and forget a takeover."""
        with self._lock:
            self._messages += bool(new_instruction)
            self._requested = self._clock()
            self._taken_at = None
            self._failures = 0
            self._sacrificed_until = float("-inf")
            self._judge = self._keys = self._devices = None
            self._stop.set()

    def sacrifice(self) -> bool:
        """Window reads failed while the marker is shown: pause it briefly so the V3 path survives."""
        with self._lock:
            if self._judge is None:
                return False
            self._sacrificed_until = self._clock() + 30.0
            self._judge = self._keys = self._devices = None
            self._stop.set()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(1.0)
        return True

    def close(self) -> None:
        self.end()
        with self._lock:
            workers = list(self._workers)
        until = time.monotonic() + 2.0  # one worker still in its Qt loop crashes Qt's shutdown
        for worker in workers:
            if worker is not threading.current_thread():
                worker.join(max(0.0, until - time.monotonic()))

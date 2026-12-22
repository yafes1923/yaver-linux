"""Show the user where to act: a click-through frame with a short instruction on the real screen.

Yaver sends no input here. The frame lets every click through, so the step stays the user's own action. While it is
shown the compositor reports the pointer position and the active window's title; together with "some input happened"
(see input_activity) that tells whether the user has acted, without reading keys or the window's content.
"""
from __future__ import annotations

import time
from typing import Any, Callable

from .control_presence import _Link
from .input_activity import InputActivity

CAPTION = "yaver-rehber"
HIDE_FROM_CAPTURE = True   # Yaver's own frames must show the application, not the instruction
MAX_WAIT_S = 60.0
STILL_S = 0.15

_QML = r"""
import QtQuick
import QtQuick.Window
import org.kde.kwin as KWin

QtObject {
    id: root
    readonly property var req: (__REQ__)
    property bool dead: false
    function retire() { dead = true; tick.stop(); frame.hide(); }
    property KWin.DBusCall call: KWin.DBusCall {
        id: link
        service: root.req.bus; path: root.req.path; dbusInterface: root.req.iface; method: "pointer"
        onFinished: (reply) => {
            const value = String(reply && reply.length !== undefined && typeof reply !== "string" ? reply[0] : reply);
            if (value === "bye") root.retire();
        }
        onFailed: root.retire()
    }
    property Timer tickTimer: Timer {
        id: tick; interval: 60; repeat: true; running: true
        onTriggered: {
            const w = KWin.Workspace.activeWindow;
            link.arguments = [JSON.stringify([root.req.token, [[KWin.Workspace.cursorPos.x, KWin.Workspace.cursorPos.y,
                w ? String(w.internalId) + "|" + w.caption : "", frame.visible, frame.x, frame.y, frame.width, frame.height]]])];
            link.call();
        }
    }
    property Window view: Window {
        id: frame
        readonly property var r: root.req.rect
        readonly property size area: KWin.Workspace.virtualScreenSize
        readonly property bool above: r[1] + r[3] + 16 + bubble.height > area.height
        title: root.req.caption
        transientParent: null
        flags: Qt.FramelessWindowHint | Qt.BypassWindowManagerHint | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus
        color: "transparent"
        width: Math.max(r[2] + 16, bubble.width)
        height: r[3] + 24 + bubble.height
        x: Math.max(0, Math.min(r[0] - 8, area.width - width))
        y: Math.max(0, above ? r[1] - 16 - bubble.height : r[1] - 8)
        Rectangle {
            x: frame.r[0] - 8 - frame.x; y: frame.r[1] - 8 - frame.y
            width: frame.r[2] + 16; height: frame.r[3] + 16; radius: 10
            color: "transparent"; border.width: 3; border.color: "#25d7ff"
            SequentialAnimation on opacity {
                loops: Animation.Infinite
                NumberAnimation { to: 0.35; duration: 650 }
                NumberAnimation { to: 1.0; duration: 650 }
            }
        }
        Rectangle {
            id: bubble
            x: Math.max(0, Math.min(frame.r[0] - 8 - frame.x, frame.width - width))
            y: frame.above ? 0 : frame.height - height
            width: label.width + 24; height: label.height + 16; radius: 10
            color: "#f20b1220"; border.width: 1; border.color: "#25d7ff"
            Text {
                id: label
                anchors.centerIn: parent
                width: Math.min(implicitWidth, 360)
                wrapMode: Text.Wrap; textFormat: Text.PlainText
                color: "#f2f7fb"; font.pixelSize: 15; text: root.req.text
            }
        }
        Component.onCompleted: {
            show();
            const all = KWin.Workspace.stackingOrder;
            for (let i = 0; i < all.length; ++i)
                if (all[i].caption === root.req.caption && all[i].pid < 0) all[i].excludeFromCapture = root.req.hidden;
        }
    }
}
"""


ELSEWHERE_S = 2.5
ACTIVATION_GRACE_S = 0.45


class StepWatch:
    """Pure decision: has the user done the step that is being shown?"""

    def __init__(self, rect: list[int]):
        self.rect = rect
        self.window: str | None = None
        self.started_at: float | None = None
        self.position: tuple[float, float] | None = None
        self.action_position: tuple[float, float] | None = None
        self.moved_at = float("-inf")
        self.shown = False
        self.elsewhere_at: float | None = None

    def sample(self, x: float, y: float, window: str, visible: bool, now: float) -> str:
        self.shown = self.shown or bool(visible)
        if self.started_at is None:
            self.started_at = now
        if self.position != (x, y):
            self.position, self.moved_at = (x, y), now
        if window and window.endswith("|" + CAPTION):
            window = ""
        if self.window is None and window:
            self.window = window
        if window and window != self.window:
            # Wayland activate_window() may finish 50-300 ms after show_step starts; absorb that initial switch.
            if now - self.started_at <= ACTIVATION_GRACE_S:
                self.window = window
            else:
                self.action_position = self.position
                return "window_changed"
        # Something was done away from the shown place. A moment is left for the right step (a click may only focus the
        # window); then the wait ends, so a wrong step is noticed instead of being waited out.
        return "acted_elsewhere" if self.elsewhere_at is not None and now - self.elsewhere_at > ELSEWHERE_S else ""

    def key_or_click(self, resumed: bool, now: float) -> str:
        if not resumed or self.position is None or now - self.moved_at < STILL_S:
            return ""
        x, y, w, h = self.rect
        px, py = self.position
        if x <= px <= x + w and y <= py <= y + h:
            self.action_position = self.position
            return "acted_on_target"
        if self.elsewhere_at is None:
            self.elsewhere_at = now
            self.action_position = self.position
        return ""


def show_step(rect: list[int], text: str, *, wait_s: float, cancel_event=None, link_factory: Callable = _Link,
              activity_factory: Callable = InputActivity, spoken: Callable | None = None, broken: Callable = lambda: False) -> dict[str, Any]:
    """spoken: a live tour. The frame stays for its sentence and longer while the voice needs it; clicks of the user do not end it."""
    from PySide6.QtCore import QEventLoop, QTimer
    watch, loop, state = StepWatch(rect), QEventLoop(), {"action": "", "bounds": None}

    def on_samples(samples: list) -> str:
        for item in samples:
            found = watch.sample(float(item[0]), float(item[1]), str(item[2]), bool(item[3]), time.monotonic())
            if item[3]:
                state["bounds"] = item[4:8]
            state["action"] = state["action"] or (found if spoken is None or found == "window_changed" else "")
        return "bye" if state["action"] else ""

    activity = None
    try:
        activity = activity_factory() if spoken is None else None
    except (OSError, ValueError):
        pass  # the window title still shows progress
    link = link_factory(on_samples, qml=_QML, caption=CAPTION,
                        extra={"rect": rect, "text": text, "hidden": HIDE_FROM_CAPTURE})
    began = time.monotonic()
    try:
        def check():
            nonlocal activity
            if activity is not None:
                try:
                    _busy, resumed = activity.poll()
                    state["action"] = state["action"] or watch.key_or_click(resumed, time.monotonic())
                except (OSError, ValueError):
                    activity.close()
                    activity = None
            waited = time.monotonic() - began
            if (state["action"] or (waited > wait_s and not (spoken and spoken() and waited < wait_s + 25)) or broken()
                    or (cancel_event and cancel_event.is_set())):
                loop.quit()
        timer = QTimer()
        timer.timeout.connect(check)
        timer.start(30)
        loop.exec()
        timer.stop()
    finally:
        link.close()
        if activity is not None:
            activity.close()
    pos = watch.action_position or watch.position
    cursor_x = int(round(pos[0])) if pos is not None else None
    cursor_y = int(round(pos[1])) if pos is not None else None
    return {
        "shown": watch.shown,
        "user_action": state["action"] or "none",
        "bounds": state["bounds"],
        "cursor_x": cursor_x,
        "cursor_y": cursor_y,
        "cancelled": bool(cancel_event and cancel_event.is_set()),
        "waited_s": round(time.monotonic() - began, 1),
    }

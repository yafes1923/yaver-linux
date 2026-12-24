"""Minimal desktop status orb: a small transparent always-on-top sphere with a short Turkish state label.

The orb is only a visual indicator. It shows no conversation text, transcript, buttons or panels.

Layers (kept separate so they can be tested and merged independently):

* ``OrbStateMachine`` — pure state selection from real inputs (no Qt). Approval always wins.
* ``ControllerOrbSource`` — the integration contract: reads the existing Controller, voice and agent
  runtime signals; it creates no task system of its own. If the Controller later exposes the structured
  properties listed in ``CONTRACT`` they are preferred over the defensive fallbacks.
* ``KWinOrbPlacement`` — KDE Plasma Wayland placement through temporary KWin scripts (a Wayland client
  cannot position itself). Nothing in the user's KWin configuration is changed; every script is unloaded.
* ``StatusOrb`` — owns the QML window (shared QML engine, no new process), visibility rules, preferences.
"""
from __future__ import annotations

import json
import math
import os
import re
import secrets
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import ClassInfo, Property, QObject, QRect, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QFont, QFontMetrics, QGuiApplication, QRegion

# --- Visual specification (labels must match the owner's table verbatim) ---------------------------------
STATE_SPECS: dict[str, tuple[str, str]] = {
    "idle": ("Beklemede", "#94A3B8"),
    "listening": ("Dinliyor", "#22D3EE"),
    "thinking": ("Düşünüyor", "#A855F7"),
    "processing": ("İşlem yapıyor", "#3B82F6"),
    "approval": ("Onay bekliyor", "#F59E0B"),
    "speaking": ("Konuşuyor", "#06B6D4"),
    "completed": ("Tamamlandı", "#22C55E"),
    "error": ("Hata oluştu", "#EF4444"),
    "mic_off": ("Mikrofon kapalı", "#475569"),
}
SIZE_PX = {"small": 48, "normal": 64, "large": 80}
LABEL_PX = {"small": 10, "normal": 11, "large": 12}
WINDOW_TITLE = "Yaver durum küresi"
SPHERE_RADIUS = 0.70          # must match R in shaders/yaver_status_orb.frag


def sphere_item_px(size_key: str) -> int:
    """Shader item edge so the visible sphere diameter equals the chosen size (rest is the short glow)."""
    return int(round(SIZE_PX.get(size_key, 64) / SPHERE_RADIUS))

# Stored in the existing preferences.json (merge: ``DEFAULTS.update(PREFERENCE_DEFAULTS)``).
PREFERENCE_DEFAULTS: dict[str, Any] = {
    "statusOrbEnabled": True,
    "statusOrbSize": "normal",
    "statusOrbHideInGames": True,
    "statusOrbPosition": {},      # {"fx": 0..1, "fy": 0..1, "output": "DP-1"}; {} = bottom-right default
}

COMPLETED_FLASH_S = 1.6
ERROR_HOLD_S = 10.0
ERROR_ANIMATE_S = 4.0
GAME_POLL_S = 5.0
PLACE_MARGIN_PX = 10

# Structured Controller properties preferred over fallbacks once they exist (see docs/DURUM_KURESI.md).
CONTRACT = ("statusOrbApprovalPending", "statusOrbTurnPhase", "turnFinished")


@dataclass
class OrbInputs:
    approval_pending: bool = False
    busy: bool = False
    tool_active: bool = False
    voice_state: str = "idle"
    mic_active: bool = False
    voice_enabled: bool = True
    mic_available: bool = True


class OrbStateMachine:
    """Pick exactly one state from real inputs. Short flashes are timed, never invented."""

    THINKING_VOICE = ("transcribing", "thinking", "synthesizing", "stt_permission")

    def __init__(self) -> None:
        self._completed_at: float | None = None
        self._error_at: float | None = None

    def turn_finished(self, outcome: str, now: float) -> None:
        if outcome == "completed":
            self._completed_at, self._error_at = now, None
        elif outcome == "failed":
            self._error_at, self._completed_at = now, None
        else:                                   # interrupted / partial / unknown: no success or error claim
            self._completed_at = None

    def error(self, now: float) -> None:
        self._error_at, self._completed_at = now, None

    def activity_started(self) -> None:
        self._completed_at = self._error_at = None

    def error_settled(self, now: float) -> bool:
        return self._error_at is not None and now - self._error_at >= ERROR_ANIMATE_S

    def completed_elapsed(self, now: float) -> float:
        return 1.0 if self._completed_at is None else min(1.0, (now - self._completed_at) / COMPLETED_FLASH_S)

    def next_deadline(self, now: float) -> float | None:
        """Seconds until a timed flash ends (so the caller re-evaluates exactly then, not by polling)."""
        ends = []
        if self._completed_at is not None:
            ends.append(self._completed_at + COMPLETED_FLASH_S)
        if self._error_at is not None:
            ends += [self._error_at + ERROR_ANIMATE_S, self._error_at + ERROR_HOLD_S]
        ends = [e - now for e in ends if e > now]
        return min(ends) if ends else None

    def evaluate(self, i: OrbInputs, now: float) -> str:
        if self._completed_at is not None and now - self._completed_at >= COMPLETED_FLASH_S:
            self._completed_at = None
        if self._error_at is not None and now - self._error_at >= ERROR_HOLD_S:
            self._error_at = None
        if i.approval_pending:                  # never suppressed by listening/thinking/speaking
            return "approval"
        if i.voice_state == "speaking":
            return "speaking"
        if self._error_at is not None and not i.busy:
            return "error"
        if i.busy and i.tool_active:
            return "processing"
        if i.busy or i.voice_state in self.THINKING_VOICE:
            return "thinking"
        if i.mic_active and i.voice_state in ("listening", "relistening"):
            return "listening"
        if self._completed_at is not None:
            return "completed"
        if not i.voice_enabled or not i.mic_available:
            return "mic_off"
        return "idle"


# --- Integration contract with the existing Controller ---------------------------------------------------
def _call_bool(obj: Any, name: str) -> bool:
    try:
        value = getattr(obj, name, False)
        return bool(value() if callable(value) else value)
    except Exception:
        return False


class ControllerOrbSource(QObject):
    """Reads real Controller/voice/runtime state; emits ``changed`` and turn/error events."""

    changed = Signal()
    levelsChanged = Signal()
    turnFinished = Signal(str)      # completed | failed | interrupted
    errorRaised = Signal()
    activityStarted = Signal()

    def __init__(self, controller: Any, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._c = controller
        self._voice = getattr(controller, "voice", None)
        self._runtime = None
        self._tool_active = False
        self._was_busy = bool(getattr(controller, "busy", False))
        self._last_error = str(getattr(controller, "errorMessage", "") or "")
        self._last_voice_state = self.voice_state()
        controller.stateChanged.connect(self._on_controller_state)
        if hasattr(controller, "messagesChanged"):          # busy geçişi önce işlenir: ara "Beklemede" olmaz
            controller.messagesChanged.connect(self._on_controller_state)
        if self._voice is not None:
            self._voice.changed.connect(self._on_voice_changed)
            self._voice.levelsChanged.connect(self.levelsChanged)
        sig = getattr(controller, "turnFinished", None)
        self._structured_turns = sig is not None and hasattr(sig, "connect")
        if self._structured_turns:
            sig.connect(self.turnFinished)
        self._bind_runtime()

    # runtime events: tool start text and toolExecuted are emitted by both Codex and ACP runtimes
    def _bind_runtime(self) -> None:
        rt = getattr(self._c, "_runtime", None)
        if rt is self._runtime:
            return
        self._runtime, self._tool_active = rt, False
        events = getattr(rt, "events", None)
        if events is None:
            return
        try:
            events.statusChanged.connect(lambda text, r=rt: self._on_runtime_status(r, text))
            events.toolExecuted.connect(lambda _rec, r=rt: self._on_tool_done(r))
            events.approvalRequired.connect(lambda _a, r=rt: self.changed.emit() if r is self._runtime else None)
            events.approvalResolved.connect(lambda *_a, r=rt: self.changed.emit() if r is self._runtime else None)
        except Exception:
            pass

    def _on_runtime_status(self, rt: Any, text: str) -> None:
        if rt is not self._runtime:
            return
        t = str(text or "").strip()
        if not t or t.startswith("Onay bekleniyor"):
            return
        active = bool(getattr(self._c, "busy", False)) and not t.startswith("Yanıt hazırlanıyor")
        if active != self._tool_active:
            self._tool_active = active
            self.changed.emit()

    def _on_tool_done(self, rt: Any) -> None:
        if rt is self._runtime and self._tool_active:
            self._tool_active = False
            self.changed.emit()

    def _on_controller_state(self) -> None:
        self._bind_runtime()
        busy = bool(getattr(self._c, "busy", False))
        if busy and not self._was_busy:
            self.activityStarted.emit()
        if self._was_busy and not busy:
            self._tool_active = False
            if not self._structured_turns:
                self.turnFinished.emit(self._last_turn_outcome())
        self._was_busy = busy
        err = str(getattr(self._c, "errorMessage", "") or "")
        if err and err != self._last_error:
            self.errorRaised.emit()
        self._last_error = err
        self.changed.emit()

    def _on_voice_changed(self) -> None:
        state = self.voice_state()
        if state == "error" and self._last_voice_state != "error":
            self.errorRaised.emit()
        self._last_voice_state = state
        self.changed.emit()

    def _last_turn_outcome(self) -> str:
        msgs = getattr(self._c, "_messages", None) or []
        for msg in reversed(msgs[-4:]):
            if isinstance(msg, dict) and msg.get("role") == "assistant":
                status = str(msg.get("status") or "")
                if status == "":
                    return "completed" if str(msg.get("text") or "").strip() else "interrupted"
                if status == "Tamamlanamadı":
                    return "failed"
                return "interrupted"
        return "interrupted"

    def voice_state(self) -> str:
        return str(getattr(self._voice, "state", "idle") or "idle") if self._voice is not None else "idle"

    def approval_pending(self) -> bool:
        c = self._c
        if hasattr(c, "statusOrbApprovalPending"):
            return bool(getattr(c, "statusOrbApprovalPending"))
        rt = getattr(c, "_runtime", None)
        try:
            if rt is not None and list(getattr(rt, "pending_approvals", None) or []):
                return True
        except Exception:
            pass
        agent = getattr(c, "_agent", None)
        plan = getattr(agent, "plan", None)
        if isinstance(plan, dict) and plan.get("awaitingApproval"):
            return True
        if getattr(agent, "_awaiting_approval", False):
            return True
        if getattr(getattr(c, "_packages", None), "review", None):
            return True
        return any(_call_bool(c, n) for n in ("visionPending", "visionOfferPending", "screenPending",
                                              "screenNeedsMonitorChoice"))

    def package_review_pending(self) -> bool:
        return bool(getattr(getattr(self._c, "_packages", None), "review", None))

    def inputs(self) -> OrbInputs:
        v = self._voice
        phase = str(getattr(self._c, "statusOrbTurnPhase", "") or "")
        tool = phase == "tool" if phase else self._tool_active
        availability = str(getattr(v, "_availability", "") or "")
        return OrbInputs(
            approval_pending=self.approval_pending(),
            busy=bool(getattr(self._c, "busy", False)),
            tool_active=tool,
            voice_state=self.voice_state(),
            mic_active=_call_bool(v, "microphoneActive"),
            voice_enabled=_call_bool(v, "enabled") if v is not None else False,
            mic_available=availability not in ("missing", "denied", "error"),
        )

    def input_level(self) -> float:
        return float(getattr(self._voice, "inputLevel", 0.0) or 0.0)

    def output_level(self) -> float:
        return float(getattr(self._voice, "outputLevel", 0.0) or 0.0)


# --- KDE Plasma Wayland placement --------------------------------------------------------------------------
_KWIN_SCRIPT_NAMES: dict[str, str] = {
    "place": "yaver_status_orb_place",
    "guard": "yaver_status_orb_guard",
}                                    # prefixes: each instance appends _<pid>_<token> so two Yavers never collide
_SCRIPT_FILE_RE = re.compile(r"^yaver_status_orb_(?:place|guard)_(\d+)_[0-9a-f]+$")
GUARD_RETRY_MS = (500, 1000, 2000, 4000, 8000)      # only while KWin has not confirmed the guard; then stops
_OUTPUT_NAME_SAFE_RE = re.compile(r"[^A-Za-z0-9._:-]+")

_KWIN_SCRIPT = r"""
(() => {
    // Aynı başlıklı ikinci pencerede KWin başlığa " <2>" ekler; bu yüzden başlık önekle eşlenir.
    function mine(w) { return !!w && !w.deleted && w.pid === req.pid && w.caption.indexOf(req.caption) === 0; }
    function areaOf(out) { return workspace.clientArea(KWin.MaximizeArea, out, workspace.currentDesktop); }
    function dress(w) {
        w.keepAbove = true; w.skipTaskbar = true; w.skipPager = true; w.skipSwitcher = true; w.onAllDesktops = true;
    }
    function position(w) {
        let out = null;
        for (const o of workspace.screens) { if (o.name === req.output) out = o; }
        if (out === null) out = workspace.activeScreen;
        const a = areaOf(out), g = w.frameGeometry, m = req.margin;
        const sx = Math.max(0, a.width - g.width - 2 * m), sy = Math.max(0, a.height - g.height - 2 * m);
        const x = Math.round(a.x + m + Math.min(1, Math.max(0, req.fx)) * sx);
        const y = Math.round(a.y + m + Math.min(1, Math.max(0, req.fy)) * sy);
        w.frameGeometry = {x: x, y: y, width: g.width, height: g.height};
        return out;
    }
    function clampInto(w, a) {
        const g = w.frameGeometry, m = req.margin;
        const x = Math.min(Math.max(g.x, a.x + m), a.x + a.width - g.width - m);
        const y = Math.min(Math.max(g.y, a.y + m), a.y + a.height - g.height - m);
        if (x !== g.x || y !== g.y) w.frameGeometry = {x: x, y: y, width: g.width, height: g.height};
    }
    const found = workspace.windowList().filter(mine);
    if (req.action === 'place') {
        if (found.length !== 1) { send({kind: 'place', ok: false, matches: found.length, nonce: req.nonce}); return; }
        const w = found[0];
        dress(w);
        if (w.move) { send({kind: 'place', ok: false, matches: 1, moving: true, nonce: req.nonce}); return; }
        const out = position(w);
        send({kind: 'place', ok: true, x: w.frameGeometry.x, y: w.frameGeometry.y, keepAbove: w.keepAbove,
              output: out ? out.name : '', nonce: req.nonce});
    } else if (req.action === 'guard') {
        // Kalıcı koruma. Pencere henüz eşlenmemişse beklenir ve eşlendiği anda kayıtlı yerine konur; böylece
        // yavaş açılışta KWin'in ortadaki ilk yerleşimi kalmaz. Küre klavye odağını tutmaz; basıldığında odak
        // önceki pencereye verilir. Yalnız kullanıcının bitirdiği sürükleme bildirilir.
        let w = null, last = mine(workspace.activeWindow) ? null : workspace.activeWindow;
        function topOther() {
            const order = workspace.stackingOrder;
            for (let i = order.length - 1; i >= 0; i--) {
                const o = order[i];
                if (o !== w && !o.deleted && !o.minimized && o.normalWindow && !o.skipSwitcher
                        && (o.onAllDesktops || o.desktops.indexOf(workspace.currentDesktop) >= 0)) return o;
            }
            return null;
        }
        function handBack() {
            if (w === null || w.deleted) return;
            const target = (last !== null && !last.deleted && !last.minimized) ? last : topOther();
            if (target !== null) workspace.activeWindow = target;
        }
        function attach(win) {
            if (w !== null || !mine(win)) return;
            w = win;
            dress(w);
            if (!w.move) position(w);
            let from = null;
            w.closed.connect(() => { if (w === win) w = null; });
            w.interactiveMoveResizeStarted.connect(() => { from = {x: win.frameGeometry.x, y: win.frameGeometry.y}; });
            w.interactiveMoveResizeFinished.connect(() => {
                if (w !== win || win.deleted) return;
                const start = from;
                from = null;
                // Vazgeçilen (Esc) veya yer değiştirmeyen sürükleme kayıtlı konumu ezmez.
                if (start !== null && start.x === win.frameGeometry.x && start.y === win.frameGeometry.y) return;
                const out = win.output, a = areaOf(out), m = req.margin;
                clampInto(win, a);
                const g = win.frameGeometry;
                const sx = Math.max(1, a.width - g.width - 2 * m), sy = Math.max(1, a.height - g.height - 2 * m);
                req.fx = Math.min(1, Math.max(0, (g.x - a.x - m) / sx));
                req.fy = Math.min(1, Math.max(0, (g.y - a.y - m) / sy));
                req.output = out ? out.name : '';
                send({kind: 'moved', ok: true, fx: req.fx, fy: req.fy, output: req.output, nonce: req.nonce});
            });
            if (workspace.activeWindow === w) handBack();   // pencere eşlenirken odağı almışsa geri ver
            send({kind: 'guard', ok: true, attached: true, nonce: req.nonce});
        }
        workspace.windowActivated.connect(a => {
            if (!a || a.deleted) return;
            if (a === w) handBack(); else if (!mine(a)) last = a;
        });
        workspace.windowAdded.connect(attach);
        if (found.length > 0) attach(found[0]);
        else send({kind: 'guard', ok: true, attached: false, nonce: req.nonce});
    }
})();
"""


@ClassInfo(**{"D-Bus Interface": "org.yaverlinux.StatusOrbReceipt"})
class _Receipt(QObject):
    received = Signal(dict)

    def __init__(self, expected_nonce: str = "", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._nonce = str(expected_nonce or "")

    @Slot(str)
    def receive(self, payload: str) -> None:
        try:
            data = json.loads(payload)
        except (TypeError, ValueError):
            return
        if not isinstance(data, dict):
            return
        if self._nonce and str(data.get("nonce") or "") != self._nonce:
            return
        self.received.emit(data)


def _create_script_dir() -> tuple[Path, tempfile.TemporaryDirectory | None]:
    """Use $XDG_RUNTIME_DIR/yaver-linux/status-orb (0o700) when available, else a private tempdir."""
    xdg_rt = str(os.environ.get("XDG_RUNTIME_DIR") or "").strip()
    if xdg_rt:
        base = Path(xdg_rt) / "yaver-linux" / "status-orb"
        try:
            base.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(base, 0o700)
            return base, None
        except OSError:
            pass
    tmp = tempfile.TemporaryDirectory(prefix="yaver-status-orb-")
    try:
        os.chmod(tmp.name, 0o700)
    except OSError:
        pass
    return Path(tmp.name), tmp


def _write_private_script(path: Path, text: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(str(path), flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        raise


class KWinOrbPlacement(QObject):
    """Temporary KWin scripts for the orb's own window.

    ``guard`` is loaded before the window is shown: it positions the window the moment KWin maps it, hands
    keyboard focus back and reports finished drags. ``place`` is a one-shot re-position (screen/size changes).
    """

    placed = Signal(dict)
    moved = Signal(dict)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.available = (os.environ.get("XDG_SESSION_TYPE") == "wayland"
                          and "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
                          and QGuiApplication.platformName() == "wayland")
        self._bus = None
        self._iface = None
        self._nonce = secrets.token_hex(16)
        self._receipt = _Receipt(self._nonce)
        self._receipt.received.connect(self._on_receipt)
        self._scripts: dict[str, str] = {}          # kind -> loaded script name
        self._script_dir, self._tmp_dir = _create_script_dir()
        self._script_paths: dict[str, Path] = {}
        self._instance = f"{os.getpid()}_{secrets.token_hex(4)}"
        self._service = ""
        self._guard_request: dict | None = None
        self._guard_tries = 0
        self._spares: list[tuple[str, Path | None]] = []  # unanswered guard copies that keep their KWin number taken
        self._guard_timer = QTimer(self)
        self._guard_timer.setSingleShot(True)
        self._guard_timer.timeout.connect(self._retry_guard)
        self._missed_place: dict | None = None      # place asked before KWin had mapped the window
        self._last_place: dict | None = None
        if self.available:
            self._connect()

    def _connect(self) -> None:
        from PySide6.QtDBus import QDBusConnection, QDBusInterface
        name = "yaverstatusorb" + uuid.uuid4().hex[:12]
        bus = QDBusConnection.connectToBus(QDBusConnection.BusType.SessionBus, name)
        if not bus.isConnected() or not bus.registerObject(
                "/YaverStatusOrb", self._receipt, QDBusConnection.RegisterOption.ExportAllSlots):
            self.available = False
            return
        self._bus_name = name
        self._bus = bus
        self._service = bus.baseService()
        self._iface = QDBusInterface("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", bus)
        self._iface.setTimeout(900)
        self._remove_orphans()

    def _remove_orphans(self) -> None:
        """Unload scripts left behind by a killed Yaver; scripts of any living process are left alone."""
        for path in self._script_dir.glob("yaver_status_orb_*.js"):
            match = _SCRIPT_FILE_RE.match(path.stem)
            if match is None or Path(f"/proc/{match.group(1)}").exists():
                continue
            try:
                self._iface.call("unloadScript", path.stem)
                path.unlink(missing_ok=True)
            except Exception:
                pass

    def _start_script(self, script_id: int) -> None:
        from PySide6.QtDBus import QDBusInterface
        script = QDBusInterface("org.kde.KWin", f"/Scripting/Script{script_id}", "org.kde.kwin.Script", self._bus)
        script.setTimeout(900)
        script.call("run")

    def _run(self, kind: str, request: dict) -> bool:
        if not self.available or self._iface is None:
            return False
        self._unload(kind)
        name = f"{_KWIN_SCRIPT_NAMES[kind]}_{self._instance}" + (f"{len(self._spares):x}" if self._spares else "")
        try:
            self._iface.call("unloadScript", name)
        except Exception:
            pass
        req_payload = dict(request)
        req_payload["nonce"] = self._nonce
        header = ("const req = " + json.dumps(req_payload, ensure_ascii=True) + ";\n"
                  "function send(v) { callDBus(" + ",".join(json.dumps(x) for x in (
                      self._service, "/YaverStatusOrb", "org.yaverlinux.StatusOrbReceipt", "receive"))
                  + ", JSON.stringify(v)); }\n")
        path = self._script_dir / f"{name}.js"
        try:
            _write_private_script(path, header + _KWIN_SCRIPT)
        except OSError:
            return False
        from .agent.kwin_native import script_slot
        held = script_slot.acquire(timeout=0.3)  # an overlapping read would shift KWin's script numbers
        try:
            result = self._iface.call("loadScript", str(path), name).arguments()
        finally:
            if held:
                script_slot.release()
        if not result or not isinstance(result[0], int) or result[0] < 0:
            path.unlink(missing_ok=True)
            return False
        self._scripts[kind] = name
        self._script_paths[kind] = path
        self._start_script(result[0])
        if kind == "place":           # one-shot: unloaded as soon as it reports (or after 1,5 s)
            QTimer.singleShot(1500, lambda k=kind, n=name: self._unload(k, n))
        else:                         # KWin has read the source; the empty file only marks the loaded script
            try:
                _write_private_script(path, "")
            except OSError:
                pass
        return True

    def _unload(self, kind: str, expected: str | None = None) -> None:
        name = self._scripts.get(kind)
        if not name or (expected is not None and name != expected):
            return
        self._scripts.pop(kind, None)
        path = self._script_paths.pop(kind, None)
        try:
            if self._iface is not None:
                self._iface.call("unloadScript", name)
        except Exception:
            pass
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def _on_receipt(self, data: dict) -> None:
        kind = data.get("kind")
        if kind == "place":
            self._unload("place")
            self._missed_place = self._last_place if data.get("matches") == 0 else None
            self.placed.emit(data)
        elif kind == "guard" and data.get("ok"):
            self._guard_timer.stop()
            self._drop_spares()
            if data.get("attached") and self._missed_place is not None:
                request, self._missed_place = self._missed_place, None
                self._run("place", request)
        elif kind == "moved":
            self.moved.emit(data)

    def _request(self, action: str, fx: float, fy: float, output: str) -> dict:
        return {"action": action, "pid": os.getpid(), "caption": WINDOW_TITLE, "fx": float(fx), "fy": float(fy),
                "output": str(output or ""), "margin": PLACE_MARGIN_PX}

    def place(self, fx: float, fy: float, output: str = "") -> bool:
        self._last_place = self._request("place", fx, fy, output)
        return self._run("place", self._last_place)

    def guard(self, fx: float, fy: float, output: str = "") -> bool:
        """Load before showing the window; resident until ``stop_guard``."""
        if not self.available:
            return False
        self._guard_request, self._guard_tries = self._request("guard", fx, fy, output), 0
        return self._load_guard()

    def _load_guard(self) -> bool:
        # The receipt arrives through the event loop, so arming the timer first cannot miss it.
        if self._guard_tries < len(GUARD_RETRY_MS):
            self._guard_timer.start(GUARD_RETRY_MS[self._guard_tries])
        return self._run("guard", self._guard_request)

    def _retry_guard(self) -> None:
        self._guard_timer.stop()
        if self._guard_request is not None:
            self._guard_tries += 1
            # KWin numbers a script by how many are loaded: unloading the unanswered copy first would give the next
            # one the same number, possibly another program's. It stays loaded until a copy answers.
            name = self._scripts.pop("guard", None)
            if name:
                self._spares.append((name, self._script_paths.pop("guard", None)))
            self._load_guard()
            if self._guard_tries >= len(GUARD_RETRY_MS):  # last copy: at least put the window in its place
                self.place(*(self._guard_request[k] for k in ("fx", "fy", "output")))
                self._drop_spares()

    def _drop_spares(self) -> None:
        spares, self._spares = self._spares, []
        for name, path in spares:
            try:
                if self._iface is not None:
                    self._iface.call("unloadScript", name)
                if path is not None:
                    path.unlink(missing_ok=True)
            except Exception:
                pass

    def stop_guard(self) -> None:
        self._guard_timer.stop()
        self._drop_spares()
        self._guard_request = self._missed_place = None
        self._unload("guard")

    def close(self) -> None:
        self.stop_guard()
        for kind in list(self._scripts):
            self._unload(kind)
        for path in list(self._script_paths.values()):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        self._script_paths.clear()
        if self._bus is not None:
            from PySide6.QtDBus import QDBusConnection
            self._bus.unregisterObject("/YaverStatusOrb")
            QDBusConnection.disconnectFromBus(self._bus_name)
            self._bus = None
        if self._tmp_dir is not None:
            self._tmp_dir.cleanup()
            self._tmp_dir = None


# --- QML bridge --------------------------------------------------------------------------------------------
class StatusOrbBridge(QObject):
    changed = Signal()
    levelsChanged = Signal()
    activated = Signal()
    dragBegan = Signal()

    def __init__(self, machine: OrbStateMachine, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._machine = machine
        self._state = "idle"
        self._size = "normal"
        self._shown = False
        self._soft_hidden = False
        self._reduced_motion = False
        self._error_settled = False
        self._in = 0.0
        self._out = 0.0

    def update(self, **values: Any) -> None:
        dirty = False
        for key, value in values.items():
            attr = "_" + key
            if getattr(self, attr) != value:
                setattr(self, attr, value)
                dirty = True
        if dirty:
            self.changed.emit()

    def set_levels(self, inp: float, out: float) -> None:
        if abs(inp - self._in) > 0.005 or abs(out - self._out) > 0.005:
            self._in, self._out = inp, out
            self.levelsChanged.emit()

    @Property(str, notify=changed)
    def stateKey(self) -> str: return self._state
    @Property(str, notify=changed)
    def label(self) -> str: return STATE_SPECS[self._state][0]
    @Property(str, notify=changed)
    def color(self) -> str: return STATE_SPECS[self._state][1]
    @Property(int, notify=changed)
    def sizePx(self) -> int: return SIZE_PX[self._size]
    @Property(int, notify=changed)
    def sphereItemPx(self) -> int: return sphere_item_px(self._size)
    @Property(int, notify=changed)
    def labelPixelSize(self) -> int: return LABEL_PX[self._size]
    @Property(int, notify=changed)
    def windowWidth(self) -> int: return max(sphere_item_px(self._size), 120)
    @Property(int, notify=changed)
    def windowHeight(self) -> int: return sphere_item_px(self._size) + LABEL_PX[self._size] + 4
    @Property(str, constant=True)
    def windowTitle(self) -> str: return WINDOW_TITLE
    @Property(bool, notify=changed)
    def shown(self) -> bool: return self._shown
    @Property(bool, notify=changed)
    def softHidden(self) -> bool: return self._soft_hidden
    @Property(bool, notify=changed)
    def reducedMotion(self) -> bool: return self._reduced_motion
    @Property(bool, notify=changed)
    def errorSettled(self) -> bool: return self._error_settled
    @Property(float, notify=levelsChanged)
    def inputLevel(self) -> float: return self._in
    @Property(float, notify=levelsChanged)
    def outputLevel(self) -> float: return self._out

    @Slot(result=float)
    def completedElapsed(self) -> float:
        return self._machine.completed_elapsed(time.monotonic())

    @Slot()
    def activate(self) -> None: self.activated.emit()
    @Slot()
    def dragStarted(self) -> None: self.dragBegan.emit()


# --- Orb owner ---------------------------------------------------------------------------------------------
class _GameWatcher(QObject):
    """Polls the existing workload detector (process list, cached) on a worker thread every few seconds."""

    gamingChanged = Signal(bool)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.gaming = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="yaver-status-orb-game", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        self._thread = None
        if self.gaming:
            self.gaming = False
            self.gamingChanged.emit(False)

    def _loop(self) -> None:
        from .workload_state import detect_workload
        while not self._stop.is_set():
            try:
                gaming = bool(detect_workload().get("gaming"))
            except Exception:
                gaming = False
            if gaming != self.gaming:
                self.gaming = gaming
                self.gamingChanged.emit(gaming)
            self._stop.wait(GAME_POLL_S)


class StatusOrb(QObject):
    """Creates the orb window lazily from the shared QML engine and keeps it in sync with real state.

    Exposed to the Settings page (context property ``statusOrb``) through the properties and slots below;
    values live in the existing preferences.json.
    """

    settingsChanged = Signal()

    def __init__(self, engine: Any, controller: Any, main_window: Any = None, *, source: Any = None,
                 placement: KWinOrbPlacement | None = None) -> None:
        super().__init__()
        self._engine = engine
        self._c = controller
        self._main = main_window
        self._machine = OrbStateMachine()
        self.bridge = StatusOrbBridge(self._machine, self)
        self._source = source or ControllerOrbSource(controller, self)
        self._placement = placement if placement is not None else KWinOrbPlacement(self)
        self._window = None
        self._games = _GameWatcher(self)
        self._closed = False
        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.timeout.connect(self._evaluate)
        self._screen_timer = QTimer(self)
        self._screen_timer.setSingleShot(True)
        self._screen_timer.setInterval(600)
        self._screen_timer.timeout.connect(self._place)
        self._source.changed.connect(self._evaluate)
        self._source.levelsChanged.connect(self._forward_levels)
        self._source.turnFinished.connect(self._on_turn_finished)
        self._source.errorRaised.connect(lambda: (self._machine.error(time.monotonic()), self._evaluate()))
        self._source.activityStarted.connect(lambda: (self._machine.activity_started(), self._evaluate()))
        self.bridge.activated.connect(self.activate)
        self._placement.moved.connect(self._remember_position)
        self._placement.placed.connect(self._on_placed)
        if hasattr(controller, "preferencesChanged"):
            controller.preferencesChanged.connect(self._apply_preferences)
        if main_window is not None and hasattr(main_window, "activeChanged"):
            main_window.activeChanged.connect(self._evaluate_visibility)
        app = QGuiApplication.instance()
        if app is not None:
            app.screenAdded.connect(self._watch_screen)
            app.screenRemoved.connect(lambda *_: self._screen_timer.start())
            for screen in app.screens():
                self._watch_screen(screen)
        self._games.gamingChanged.connect(lambda _g: self._evaluate_visibility())
        self._apply_preferences()

    # preferences --------------------------------------------------------------------------------------
    def _pref(self, key: str) -> Any:
        values = getattr(getattr(self._c, "preferences", None), "values", {}) or {}
        value = values.get(key, PREFERENCE_DEFAULTS[key])
        return value if type(value) is type(PREFERENCE_DEFAULTS[key]) else PREFERENCE_DEFAULTS[key]

    def _set_pref(self, **values: Any) -> None:
        prefs = getattr(self._c, "preferences", None)
        if prefs is None:
            return
        prefs.set(**values)
        if hasattr(self._c, "preferencesChanged"):
            self._c.preferencesChanged.emit()

    @Slot(bool)
    def set_enabled(self, on: bool) -> None: self._set_pref(statusOrbEnabled=bool(on))
    @Slot(str)
    def set_size(self, key: str) -> None:
        if key in SIZE_PX:
            self._set_pref(statusOrbSize=key)
    @Slot(bool)
    def set_hide_in_games(self, on: bool) -> None: self._set_pref(statusOrbHideInGames=bool(on))
    @Slot()
    def reset_position(self) -> None:
        self._set_pref(statusOrbPosition={})
        self._place()

    @Property(bool, notify=settingsChanged)
    def enabled(self) -> bool: return bool(self._pref("statusOrbEnabled"))
    @Property(str, notify=settingsChanged)
    def sizeKey(self) -> str: return self._pref("statusOrbSize")
    @Property(bool, notify=settingsChanged)
    def hideInGames(self) -> bool: return bool(self._pref("statusOrbHideInGames"))
    @Property(bool, notify=settingsChanged)
    def positionCustom(self) -> bool: return bool(self._pref("statusOrbPosition"))
    @Property(bool, constant=True)
    def placementSupported(self) -> bool: return bool(getattr(self._placement, "available", False))

    def _apply_preferences(self) -> None:
        if self._closed:
            return
        self.settingsChanged.emit()
        size = self._pref("statusOrbSize")
        resized = size in SIZE_PX and size != self.bridge._size
        values = getattr(getattr(self._c, "preferences", None), "values", {}) or {}
        self.bridge.update(size=size if size in SIZE_PX else "normal",
                           reduced_motion=bool(values.get("reducedMotion", False)))
        if self._pref("statusOrbEnabled") and self._pref("statusOrbHideInGames"):
            self._games.start()
        else:
            self._games.stop()
        self._evaluate_visibility()
        if resized:
            self._update_mask()
            self._screen_timer.start()

    # state ----------------------------------------------------------------------------------------------
    def _on_turn_finished(self, outcome: str) -> None:
        self._machine.turn_finished(str(outcome or ""), time.monotonic())
        self._evaluate()

    def _evaluate(self) -> None:
        if self._closed:
            return
        now = time.monotonic()
        state = self._machine.evaluate(self._source.inputs(), now)
        old_label = self.bridge.label
        self.bridge.update(state=state, error_settled=self._machine.error_settled(now))
        self._forward_levels()
        wait = self._machine.next_deadline(now)
        if wait is not None:
            self._flash_timer.start(max(50, int(wait * 1000) + 30))
        if self.bridge.label != old_label:
            self._update_mask()

    def _forward_levels(self) -> None:
        if self.bridge._state in ("listening", "speaking") and self.bridge._shown and not self.bridge._soft_hidden:
            self.bridge.set_levels(self._source.input_level(), self._source.output_level())
        else:
            self.bridge.set_levels(0.0, 0.0)

    # visibility -----------------------------------------------------------------------------------------
    def _main_window_in_front(self) -> bool:
        w = self._main
        try:
            return bool(w is not None and w.isVisible() and w.isActive())
        except Exception:
            return False

    def _evaluate_visibility(self) -> None:
        if self._closed:
            return
        want = bool(self._pref("statusOrbEnabled")) and not (self._pref("statusOrbHideInGames") and self._games.gaming)
        if want and self._window is None:
            self._create_window()
        if not want and self._window is not None:
            self._destroy_window()
        self.bridge.update(soft_hidden=self._main_window_in_front())
        self._update_mask()
        self._forward_levels()

    def _create_window(self) -> None:
        from PySide6.QtQml import QQmlComponent
        from PySide6.QtQuick import QQuickWindow  # noqa: F401  (QML Window'u QQuickWindow olarak sarar)
        comp = QQmlComponent(self._engine, QUrl.fromLocalFile(str(Path(__file__).parent / "ui/StatusOrb.qml")))
        if comp.isError():
            print("Durum küresi yüklenemedi:", "; ".join(e.toString() for e in comp.errors()))
            return
        win = comp.createWithInitialProperties({"orb": self.bridge})
        if win is None:
            return
        self._component = comp
        self._window = win
        self.bridge.update(shown=True)
        self._evaluate()
        self._update_mask()
        if not self._placement.guard(*self._saved_position()):     # KWin puts it in place as soon as it is mapped
            QTimer.singleShot(60, self._place)
        win.show()

    def _destroy_window(self) -> None:
        win, self._window = self._window, None
        self.bridge.update(shown=False)
        self._placement.stop_guard()
        import shiboken6
        if win is not None and shiboken6.isValid(win):   # motor önce silinmişse pencere de gitmiştir
            win.hide()
            shiboken6.delete(win)          # eşzamanlı: sahne grafiği ve GPU kaynakları hemen bırakılır
        self._component = None

    def _update_mask(self) -> None:
        """Clicks pass through everything except the sphere and the label (and everything when soft-hidden)."""
        win = self._window
        if win is None:
            return
        if self.bridge._soft_hidden:
            win.setMask(QRegion(QRect(0, 0, 1, 1)))
            return
        w = self.bridge.windowWidth
        item = self.bridge.sphereItemPx
        size = self.bridge.sizePx
        left = (w - size) // 2
        region = QRegion(QRect(left, (item - size) // 2, size, size), QRegion.RegionType.Ellipse)
        font = QFont()
        font.setPixelSize(self.bridge.labelPixelSize)
        font.setWeight(QFont.Weight.DemiBold)
        text_w = QFontMetrics(font).horizontalAdvance(self.bridge.label) + 8 + self.bridge.labelPixelSize
        label_top = item - round(item * 0.06)
        region = region.united(QRegion(QRect(max(0, (w - text_w) // 2), label_top, min(w, text_w),
                                             self.bridge.labelPixelSize + 8)))
        win.setMask(region)

    # placement ------------------------------------------------------------------------------------------
    def _watch_screen(self, screen: Any) -> None:
        for sig in ("geometryChanged", "availableGeometryChanged", "logicalDotsPerInchChanged"):
            getattr(screen, sig).connect(lambda *_: self._screen_timer.start())
        self._screen_timer.start()

    def _saved_position(self) -> tuple[float, float, str]:
        pos = self._pref("statusOrbPosition")
        fx = float(pos.get("fx", 1.0)) if isinstance(pos.get("fx", 1.0), (int, float)) else 1.0
        fy = float(pos.get("fy", 1.0)) if isinstance(pos.get("fy", 1.0), (int, float)) else 1.0
        return fx, fy, str(pos.get("output", "") or "")

    def _place(self) -> None:
        if self._window is None:
            return
        fx, fy, output = self._saved_position()
        if self._placement.place(fx, fy, output):
            return
        if QGuiApplication.platformName() == "xcb":         # X11 lets a client position itself
            screen = self._window.screen() or QGuiApplication.primaryScreen()
            area = screen.availableGeometry()
            w, h = self._window.width(), self._window.height()
            m = PLACE_MARGIN_PX
            self._window.setPosition(int(area.x() + m + fx * max(0, area.width() - w - 2 * m)),
                                     int(area.y() + m + fy * max(0, area.height() - h - 2 * m)))

    def _on_placed(self, data: dict) -> None:
        self.last_placement = dict(data)

    def _remember_position(self, data: dict) -> None:
        if not isinstance(data, dict) or not data.get("ok"):
            return
        try:
            fx = float(data.get("fx", 1.0))
            fy = float(data.get("fy", 1.0))
        except (TypeError, ValueError):
            return
        if not (math.isfinite(fx) and math.isfinite(fy)):
            return
        fx = round(min(1.0, max(0.0, fx)), 4)
        fy = round(min(1.0, max(0.0, fy)), 4)
        raw_out = str(data.get("output") or "")
        safe_out = _OUTPUT_NAME_SAFE_RE.sub("", raw_out)[:64]
        self._set_pref(statusOrbPosition={"fx": fx, "fy": fy, "output": safe_out})

    # actions --------------------------------------------------------------------------------------------
    def activate(self) -> None:
        """Click: open Yaver; when an approval waits, go to where it can be answered. Never approves."""
        c = self._c
        tray = getattr(c, "tray_indicator", None)
        if self._source.approval_pending() and hasattr(c, "openNotificationRoute"):
            if tray is not None and hasattr(tray, "show_window"):
                tray.show_window()
            elif hasattr(c, "presentMainWindow"):
                c.presentMainWindow()
            c.openNotificationRoute("software" if self._source.package_review_pending() else "overview", "")
            return
        if tray is not None and hasattr(tray, "show_window"):
            tray.show_window()
        elif hasattr(c, "presentMainWindow"):
            c.presentMainWindow()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._flash_timer.stop()
        self._screen_timer.stop()
        self._games.stop()
        self._destroy_window()
        self._placement.close()


_ACTIVE_ORB: list[StatusOrb | None] = [None]


def install_status_orb(engine: Any, controller: Any, main_window: Any = None) -> StatusOrb | None:
    """Integration entry point for app.py (after ``controller.attachWindow(window)``)."""
    if os.environ.get("QT_QPA_PLATFORM") in ("offscreen", "minimal"):
        return None
    if _ACTIVE_ORB[0] is not None:
        try:
            _ACTIVE_ORB[0].close()
        except Exception:
            pass
        _ACTIVE_ORB[0] = None
    try:
        activity = getattr(controller, "activity", None)  # one reader of the controller for the orb and the application
        orb = StatusOrb(engine, controller, main_window, source=getattr(activity, "source", None))
        _ACTIVE_ORB[0] = orb
        return orb
    except Exception as exc:                    # the orb must never break the main application
        print("Durum küresi başlatılamadı:", exc)
        return None

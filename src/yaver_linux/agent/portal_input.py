"""Permission-aware XDG RemoteDesktop Portal & libei physical input controller for KDE Wayland.

Security invariants:
- Never bypasses KDE XDG RemoteDesktop Portal user consent.
- Never sends input when session is locked, focus target is unverified, a sensitive auth dialog
  is active, or a fullscreen game/user task is occupying the desktop unless explicitly targeted.
- Supports capability detection, session creation, user consent handshake, pointer motion/click,
  keyboard keycode/keysym input, ConnectToEIS fd probing, permission revocation (`Session.Closed`),
  and deterministic cleanup.
"""
from __future__ import annotations

import hashlib
from collections import deque
import ctypes
import math
import os
import re
from pathlib import Path
import threading
import time
import uuid
from typing import Any

import psutil
from PySide6.QtCore import QObject, Property, Signal, Slot, QTimer, SLOT

from .. import dbus_wait
from ..actions.portal import portal_options, unpack_dbus
from ..security import Mode, PolicyError, require_normal_user
from .interaction import BLOCKED_AUTH_APPS, BLOCKED_AUTH_TEXT_RE, probe_desktop_interaction_capabilities

ACTIVE_GAME_BINARIES = frozenset({
    "cs2", "dota2", "hl2_linux", "eldenring.exe", "cyberpunk2077.exe", "gamescope",
})

# Standard Linux evdev keycodes (BTN_LEFT=0x110, BTN_RIGHT=0x111, BTN_MIDDLE=0x112)
MOUSE_BUTTONS = {"left": 0x110, "right": 0x111, "middle": 0x112}

# XKB keysyms for common safe modifiers & control keys
XKB_KEYSYMS = {
    "ctrl": 0xFFE3, "control": 0xFFE3, "control_l": 0xFFE3,
    "shift": 0xFFE1, "shift_l": 0xFFE1,
    "alt": 0xFFE9, "alt_l": 0xFFE9,
    "super": 0xFFEB, "meta": 0xFFEB,
    "enter": 0xFF0D, "return": 0xFF0D,
    "tab": 0xFF09, "escape": 0xFF1B, "esc": 0xFF1B,
    "backspace": 0xFF08, "delete": 0xFFFF, "space": 0x0020, "plus": 0x002B,
    "up": 0xFF52, "down": 0xFF54, "left": 0xFF51, "right": 0xFF53,
    "home": 0xFF50, "end": 0xFF57, "page_up": 0xFF55, "page_down": 0xFF56,
    "pageup": 0xFF55, "pgup": 0xFF55, "prior": 0xFF55,
    "pagedown": 0xFF56, "pgdown": 0xFF56, "pgdn": 0xFF56, "next": 0xFF56,
    "insert": 0xFF63, "ins": 0xFF63, "menu": 0xFF67, "del": 0xFFFF,
    "minus": 0x002D, "equal": 0x003D, "comma": 0x002C, "period": 0x002E, "slash": 0x002F,
    "arrowup": 0xFF52, "arrowdown": 0xFF54, "arrowleft": 0xFF51, "arrowright": 0xFF53,
    **{f"f{n}": 0xFFBE + n - 1 for n in range(1, 13)},
}


def _dbus_uint32(value: int):
    """Box a Python int as a true D-Bus uint32 ('u') for Qt6 QDBusMessage arguments."""
    from PySide6.QtDBus import QDBusArgument
    import shiboken6
    val = int(value)
    if not 0 <= val <= 0xFFFFFFFF:
        raise PolicyError("Geçersiz D-Bus uint32 değeri.")
    libdbus = ctypes.CDLL("libQt6DBus.so.6")
    fn = libdbus._ZN13QDBusArgumentlsEj
    fn.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    fn.restype = ctypes.c_void_p
    arg = QDBusArgument()
    fn(shiboken6.getCppPointer(arg)[0], ctypes.c_uint32(val))
    return arg


_SUM_RE = re.compile(r"[\d.,+\-*/×÷=()%^ ]*\d[\d.,+\-*/×÷=()%^ ]*")
_SAME_KEY_S = 0.14


def char_to_xkb_keysym(ch: str) -> int:
    """Convert a single Unicode character into its standard XKB keysym (including Turkish ığüşöçİ)."""
    if ch == "\n":
        return 0xFF0D
    if ch == "\t":
        return 0xFF09
    cp = ord(ch)
    if 0x20 <= cp <= 0xFF:
        return cp
    if 0x100 <= cp <= 0x10FFFF:
        return 0x01000000 | cp
    raise PolicyError("Desteklenmeyen karakter kodu.")


def detect_active_fullscreen_game() -> str:
    """Detect whether a known fullscreen game process is running so intrusive input tests defer cleanly."""
    uid = os.getuid()
    # The owner matters only for candidate game executables. Read process names
    # on every guard, and check the UID of any match before returning it.
    for proc in psutil.process_iter():
        try:
            name = proc.name().casefold()
            if name in ACTIVE_GAME_BINARIES and proc.uids().real == uid:
                return name
        except (psutil.Error, OSError):
            continue
    return ""


# What a transient paste keeps of the owner's clipboard. wl-copy serves one MIME type, so the most
# useful single representation is restored: an image, then a file list, then plain text.
_CLIP_TEXT_TYPES = ("text/plain;charset=utf-8", "text/plain", "UTF8_STRING", "STRING", "TEXT")
_CLIP_MAX_BYTES = 16 * 1024 * 1024
_CLIP_SECRET_HINTS = ("x-kde-passwordManagerHint", "application/x-kde-passwordManagerHint")


# Digests of what Yaver itself put on the clipboard. Its transient pastes carry the password-manager hint to stay out
# of the history; a leftover of them must not be taken for the owner's secret.
_OWN_PAYLOADS: deque[bytes] = deque(maxlen=64)


def _payload_digest(data: bytes) -> bytes:
    return hashlib.sha256(data.rstrip(b"\n")).digest()


def _snapshot_clipboard(wl_paste: str, *, run=None) -> dict[str, Any] | None:
    """Save the owner's current clipboard (one representation) before a transient paste."""
    import subprocess
    run = run or subprocess.run
    try:
        listed = run([wl_paste, "--list-types"], capture_output=True, timeout=0.6, check=False)
    except Exception:
        return None
    if listed.returncode != 0:
        return None
    offered = [t.strip() for t in listed.stdout.decode("utf-8", "replace").splitlines() if t.strip()]
    if not offered:
        return None
    chosen = (next((t for t in offered if t == "image/png"), "")
              or next((t for t in offered if t.startswith("image/")), "")
              or ("text/uri-list" if "text/uri-list" in offered else "")
              or next((t for t in _CLIP_TEXT_TYPES if t in offered), ""))
    if not chosen:
        return None
    try:
        got = run([wl_paste, "--no-newline", "--type", chosen], capture_output=True, timeout=1.5, check=False)
    except Exception:
        return None
    if got.returncode != 0 or not got.stdout or len(got.stdout) > _CLIP_MAX_BYTES:
        return None
    restore_type = "text/plain;charset=utf-8" if chosen in _CLIP_TEXT_TYPES else chosen
    # Every other representation too (rich text, HTML, image + URI, KDE hints), within one size budget, so the
    # multi-MIME owner can give the clipboard back exactly as it was.
    items: list[tuple[str, bytes]] = [(chosen, got.stdout)]
    budget = _CLIP_MAX_BYTES - len(got.stdout)
    for t in offered:
        if t == chosen or t in ("TARGETS", "MULTIPLE", "TIMESTAMP", "SAVE_TARGETS", "DELETE",
                                "application/x-kde-onlyReplaceEmpty") or budget <= 0:
            continue
        try:
            extra = run([wl_paste, "--no-newline", "--type", t], capture_output=True, timeout=1.5, check=False)
        except Exception:
            continue
        if extra.returncode == 0 and len(extra.stdout) <= budget:
            items.append((t, extra.stdout))
            budget -= len(extra.stdout)
    return {"type": restore_type, "data": got.stdout, "items": items,
            "sensitive": any(h in offered for h in _CLIP_SECRET_HINTS),
            "own": _payload_digest(got.stdout) in _OWN_PAYLOADS}


def _restore_clipboard(wl_copy: str, wl_paste: str, snapshot: dict[str, Any] | None, ours: bytes, our_type: str,
                       *, run=None) -> bool:
    """Put the owner's clipboard back, only while it still holds our own paste payload: a newer copy
    the owner made meanwhile is never overwritten. Password-manager content stays out of history."""
    import subprocess
    run = run or subprocess.run
    try:
        current = run([wl_paste, "--no-newline", "--type", our_type], capture_output=True, timeout=0.6, check=False)
        if current.returncode != 0 or current.stdout.rstrip(b"\n") != ours.rstrip(b"\n"):
            return False
        if not snapshot or snapshot.get("own"):
            # Nothing of the owner's to give back: do not leave our own hinted payload behind.
            run([wl_copy, "--clear"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.5, check=False)
            return False
        items = list(snapshot.get("items") or [])
        if len(items) > 1:
            try:
                import sys
                from .clipboard_owner import encode_payload
                owner = run([sys.executable, "-I", str(Path(__file__).with_name("clipboard_owner.py"))],
                            input=encode_payload(items), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            timeout=2.0, check=False)
                if owner.returncode == 0:
                    return True
            except Exception:
                pass  # Fall back to the single most useful representation below.
        argv = [wl_copy] + (["--sensitive"] if snapshot.get("sensitive") else []) + ["--type", snapshot["type"]]
        done = run(argv, input=snapshot["data"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=1.5, check=False)
        return done.returncode == 0
    except Exception:
        return False


# How long a paste may take before it counts as unanswered, and how long a busy window may still come for it.
PASTE_READ_S = 1.5
PASTE_LATE_READ_S = 20.0
PASTE_UNREAD_TR = ("Pencere yapıştırılan içeriği almadı: yazı alanı odakta değil veya uygulama şu an yanıt vermiyor. "
                   "Alanı ekrandan oku; boşsa tıklayıp yeniden yaz.")


class _PasteOffer:
    """Yaver's own clipboard content for one paste, and whether the target has read it.

    A fixed wait gave the owner's previous clipboard to a window that was busy when Ctrl+V arrived (2026-12-22: private
    text ended up in a chat). The previous content may return only after the paste was read."""

    def __init__(self, read_fd: int):
        self._fd = read_fd
        self.gone = False  # another program owns the clipboard now

    @classmethod
    def put(cls, items: list[tuple[str, bytes]]) -> "_PasteOffer | None":
        import subprocess
        import sys
        from .clipboard_owner import encode_payload
        read_fd, write_fd = os.pipe()
        try:
            done = subprocess.run(
                [sys.executable, "-I", "-S", str(Path(__file__).with_name("clipboard_owner.py")), "--reads-fd", str(write_fd)],
                input=encode_payload(items), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=1.5, check=False, pass_fds=(write_fd,))
            ok = done.returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        finally:
            os.close(write_fd)
        if not ok:
            os.close(read_fd)
            return None
        os.set_blocking(read_fd, False)
        return cls(read_fd)

    def forget_reads(self) -> None:
        """Yaver's own check and clipboard managers read before the paste; only later reads count."""
        self._wait(0.0)

    def _wait(self, seconds: float) -> bool:
        import select
        if self.gone or not select.select([self._fd], [], [], max(0.0, seconds))[0]:
            return False
        if not os.read(self._fd, 4096):
            self.gone = True
            return False
        return True

    def was_read(self, seconds: float, cancel_event=None) -> bool:
        until = time.monotonic() + seconds
        while not self.gone and time.monotonic() < until and not (cancel_event and cancel_event.is_set()):
            if self._wait(min(0.1, until - time.monotonic())):
                while self._wait(0.04):  # an editor reads several representations one after another
                    pass
                return True
        return False

    def close(self) -> None:
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1
            self.gone = True


class WaylandPortalInputController(QObject):
    """Full lifecycle manager for authorized XDG RemoteDesktop Portal + libei input on KDE Wayland."""

    changed = Signal()
    revoked = Signal(str)

    SERVICE = "org.freedesktop.portal.Desktop"
    PATH = "/org/freedesktop/portal/desktop"
    REMOTE = "org.freedesktop.portal.RemoteDesktop"

    def __init__(self, parent=None, *, window_bridge=None, presence=None, focused_target=None, restore_store=None) -> None:
        super().__init__(parent)
        self.window_bridge = window_bridge
        self.focused_target = focused_target
        # Returns a reason while a Yaver approval card is pending; input to Yaver itself is then refused.
        self.self_input_block_reason = None
        self.presence = presence or (lambda: True)
        self.restore_store = restore_store
        self._active = False
        self._pending = False
        self._locked = False
        self._session_handle = ""
        self._devices = 0
        self._eis_fd = -1
        self._eis_client_sender_ready = False
        self._shared_session = False
        self._backend_owner = ""
        self._stream_node = None
        self._stream_size = self._stream_position = None
        self._status = "Fiziksel fare/klavye portal oturumu kapalı. Kullanıcı izni olmadan girdi gönderilmez."
        self._bus = None
        self._epoch = 0
        self._requests: list[Any] = []
        self._watchers: list[Any] = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.stop)
        self._button_held = False
        self._late_paste: dict[str, Any] | None = None  # a paste its window has not read yet, with the owner's clipboard
        self.presence_marker = None  # ControlPresence, set by AgentService (production only)

    def _claim(self, state: str = "", point: tuple[float, float] | None = None, *, relative: bool = False) -> None:
        """Register input Yaver is about to send; raises when the user has taken the mouse."""
        if self.presence_marker is not None:
            if point is not None:
                pos = self._stream_position or (0, 0)
                point = (point[0] + pos[0], point[1] + pos[1])
            self.presence_marker.guard(state, point, relative=relative)

    def _send(self, msg):
        """Deliver one input event and tell the takeover guard that it was Yaver's."""
        try:
            return dbus_wait.call(self._bus, msg, 2000)
        finally:
            if self.presence_marker is not None:
                self.presence_marker.note_input()

    @Property(bool, notify=changed)
    def active(self) -> bool:
        return self._active and not self._locked

    @Property(bool, notify=changed)
    def pending(self) -> bool:
        return self._pending

    @Property(str, notify=changed)
    def status(self) -> str:
        return self._status

    def status_note(self, message: str) -> None:
        self._status = message
        self.changed.emit()

    def capabilities(self) -> dict[str, Any]:
        caps = probe_desktop_interaction_capabilities()
        game = detect_active_fullscreen_game()
        caps["active_game_detected"] = game
        caps["portal_input_active"] = self.active
        caps["portal_input_pending"] = self._pending
        caps["eis_fd_connected"] = self._eis_fd >= 0
        caps["eis_client_sender_ready"] = bool(getattr(self, "_eis_client_sender_ready", False))
        caps["notify_input_preserved"] = self._eis_fd < 0
        return caps

    def request_session(self, mode: Mode, *, explicit_gesture: bool = False) -> None:
        """Start the official KDE XDG RemoteDesktop Portal consent dialog (requires explicit user action)."""
        require_normal_user()
        if mode is Mode.ADVICE or not explicit_gesture or not self.presence():
            raise PolicyError("Fiziksel girdi portal oturumu yalnızca Root modunda ve açık kullanıcı isteğiyle başlatılabilir.")
        if self.active or self.pending:
            return
        self.stop()
        from PySide6.QtDBus import QDBusConnection, QDBusMessage, QDBusObjectPath, QDBusPendingCallWatcher
        from ..actions.portal import Response
        from ..actions.screen_restore import ensure_portal_app_registered, portal_app_registered, remote_device_options

        self._bus = QDBusConnection.sessionBus()
        if not self._bus.isConnected():
            raise PolicyError("Oturum D-Bus bağlantısı kurulamadı.")
        if self.restore_store and not self.restore_store.acquire_lease():
            raise PolicyError("Bu profilin KDE izin kayıtları başka bir Yaver sürecinde kullanımda.")
        lock = QDBusMessage.createMethodCall("org.freedesktop.ScreenSaver", "/ScreenSaver",
                                            "org.freedesktop.ScreenSaver", "GetActive")
        reply = dbus_wait.call(self._bus, lock, 1000)
        if reply.type() != QDBusMessage.MessageType.ReplyMessage or reply.arguments() != [False]:
            raise PolicyError("Kilit durumu doğrulanamadı; KDE girdi izni istenmedi.")
        self._locked = False
        self._pending = True
        self._epoch += 1
        epoch = self._epoch
        self._status = "KDE RemoteDesktop Portal izin penceresi bekleniyor… Kullanıcı fiziksel olarak onaylamalıdır."
        self.changed.emit()

        # Subscribe to screen lock events
        self._bus.connect("org.freedesktop.ScreenSaver", "/ScreenSaver", "org.freedesktop.ScreenSaver", "ActiveChanged", self, SLOT("on_lock_changed(bool)"))
        self._bus.connect("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameOwnerChanged", self, SLOT("on_portal_owner_changed(QString,QString,QString)"))
        store = None

        def _portal_call(method: str, args: list[Any], options: dict[str, Any], cb):
            token = "jarvis_in_" + uuid.uuid4().hex
            sender = self._bus.baseService().lstrip(":").replace(".", "_")
            req_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
            recv = Response(self, req_path, cb)
            self._requests.append(recv)
            if not self._bus.connect(self.SERVICE, req_path, "org.freedesktop.portal.Request", "Response", recv, SLOT("response(uint,QVariantMap)")):
                cb({"error": True})
                return
            vals = portal_options(self._bus, dict(options, handle_token=token))
            msg = QDBusMessage.createMethodCall(self.SERVICE, self.PATH, self.REMOTE, method)
            msg.setArguments(args + [vals])
            w = QDBusPendingCallWatcher(self._bus.asyncCall(msg, 10000), self)
            self._watchers.append(w)

            def _done(*_):
                rep = w.reply()
                if w in self._watchers:
                    self._watchers.remove(w)
                w.deleteLater()
                if epoch == self._epoch and rep.type() == QDBusMessage.MessageType.ErrorMessage:
                    recv.response(2, {})

            w.finished.connect(_done)

        def _on_created(data):
            nonlocal store
            if epoch != self._epoch or not self._pending:
                return
            if data.get("error"):
                self._fail_pending("Portal oturumu oluşturulamadı veya reddedildi.")
                return
            handle = data.get("session_handle")
            self._session_handle = handle.path() if hasattr(handle, "path") else str(handle or "")
            if not self._session_handle.startswith("/org/freedesktop/portal/desktop/session/"):
                self._fail_pending("Portal oturum yolu doğrulanamadı.")
                return
            self._bus.connect(self.SERVICE, self._session_handle, "org.freedesktop.portal.Session", "Closed", self, SLOT("on_session_closed()"))
            version_call = QDBusMessage.createMethodCall(self.SERVICE, self.PATH, "org.freedesktop.DBus.Properties", "Get")
            version_call.setArguments([self.REMOTE, "version"])
            values = dbus_wait.call(self._bus, version_call, 1000).arguments()
            version = unpack_dbus(values[0]) if values else None
            if type(version) == int and version >= 2 and (portal_app_registered(self._bus) or ensure_portal_app_registered(self._bus)):
                store = self.restore_store
            options = remote_device_options(version if store else 0, store, input_only=True, consume=False)
            _portal_call("SelectDevices", [QDBusObjectPath(self._session_handle)], options, _on_devices)

        def _on_devices(data):
            if epoch != self._epoch or not self._pending:
                return
            if data.get("error"):
                self._fail_pending("Klavye/fare cihaz seçimi reddedildi.")
                return
            _portal_call("Start", [QDBusObjectPath(self._session_handle), ""], {}, _on_started)

        def _on_started(data):
            if epoch != self._epoch or not self._pending:
                return
            if data.get("error"):
                self._fail_pending("Kullanıcı KDE RemoteDesktop Portal iznini onaylamadı.")
                return
            devices = unpack_dbus(data.get("devices", 0))
            if type(devices) is not int or not (devices & 3) or devices & ~3 or data.get("streams"):
                self._fail_pending("Portal hiçbir giriş cihazına izin vermedi.")
                return
            self._devices = devices
            self._pending = False
            self._active = True
            self._shared_session = False
            # No unnecessary 2-minute application-imposed expiration: stays valid while explicitly
            # active in Root mode until stopped, mode-switched, locked, or revoked by the compositor.
            self._timer.stop()
            self._status = f"KDE RemoteDesktop Portal girdi izni etkin (cihaz maskesi: {devices})."
            if store and devices == 3:
                saved = store.remote_desktop(input_only=True).save(unpack_dbus(data.get("restore_token", "")))
                if saved:
                    from ..actions.screen_restore import portal_backend_owner
                    self._backend_owner = portal_backend_owner(self._bus) or ""
                    self._status += " Kalıcı izin kaydedildi."
            # NOTE: Do NOT call ConnectToEIS here when using D-Bus Notify* methods:
            # per XDG RemoteDesktop v2 spec, ConnectToEIS permanently disables NotifyPointer*/NotifyKeyboard*.
            self.changed.emit()

        _portal_call("CreateSession", [], {"session_handle_token": "jarvis_in_" + uuid.uuid4().hex}, _on_created)

    def attach_shared_session(self, bus, session_handle: str, devices: int, *, stream_node=None, stream_size=None, stream_position=None) -> None:
        """Reuse an already user-authorized unified KDE RemoteDesktop + ScreenCast session handle."""
        require_normal_user()
        if not session_handle or not session_handle.startswith("/org/freedesktop/portal/desktop/session/"):
            raise PolicyError("Birleşik portal oturum yolu doğrulanamadı.")
        if not isinstance(devices, int) or (devices & 3) == 0:
            raise PolicyError("Birleşik portal oturumunda fare/klavye cihaz yetkisi yok.")
        self.stop()
        self._epoch += 1
        self._bus = bus
        if self._bus is None:
            from PySide6.QtDBus import QDBusConnection
            self._bus = QDBusConnection.sessionBus()
        self._session_handle = session_handle
        self._devices = devices
        self._pending = False
        self._locked = False
        self._active = True
        self._stream_node = stream_node
        self._stream_size = stream_size
        self._stream_position = stream_position
        self._shared_session = True
        self._timer.stop()
        if self._bus is not None and hasattr(self._bus, "connect"):
            self._bus.connect("org.freedesktop.ScreenSaver", "/ScreenSaver", "org.freedesktop.ScreenSaver", "ActiveChanged", self, SLOT("on_lock_changed(bool)"))
            self._bus.connect(self.SERVICE, self._session_handle, "org.freedesktop.portal.Session", "Closed", self, SLOT("on_session_closed()"))
            self._bus.connect("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameOwnerChanged", self, SLOT("on_portal_owner_changed(QString,QString,QString)"))
        self._status = f"Birleşik KDE ekran paylaşımı + fiziksel masaüstü kontrolü etkin (cihaz maskesi: {devices})."
        self.changed.emit()

    def detach_shared_session(self, reason: str = "Fiziksel fare/klavye portal oturumu kapatıldı.") -> None:
        """Immediately revoke physical input authorization on a shared session without breaking observation."""
        self._epoch += 1
        self._timer.stop()
        self._active = False
        self._pending = False
        self._devices = 0
        if self._bus is not None and self._session_handle and hasattr(self._bus, "disconnect"):
            try:
                self._bus.disconnect(self.SERVICE, self._session_handle, "org.freedesktop.portal.Session", "Closed", self, SLOT("on_session_closed()"))
                self._bus.disconnect("org.freedesktop.ScreenSaver", "/ScreenSaver", "org.freedesktop.ScreenSaver", "ActiveChanged", self, SLOT("on_lock_changed(bool)"))
                self._bus.disconnect("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameOwnerChanged", self, SLOT("on_portal_owner_changed(QString,QString,QString)"))
            except Exception:
                pass
        self._session_handle = ""
        self._shared_session = False
        self._status = reason
        self.changed.emit()

    def disconnect_request(self, receiver) -> None:
        if self._bus is not None:
            self._bus.disconnect(self.SERVICE, receiver.path, "org.freedesktop.portal.Request", "Response", receiver, SLOT("response(uint,QVariantMap)"))
        if receiver in self._requests:
            self._requests.remove(receiver)

    def _try_connect_eis(self) -> None:
        """Probe ConnectToEIS fd ONLY when a functional libei client sender is verified.

        Per XDG RemoteDesktop v2 spec, ConnectToEIS permanently disables D-Bus
        NotifyPointer*/NotifyKeyboard* for the session. Never invoke ConnectToEIS
        without a verified working libei client sender.
        """
        if not getattr(self, "_eis_client_sender_ready", False):
            return
        caps = probe_desktop_interaction_capabilities()
        if not (caps.get("libei_library") and caps.get("eis_client_sender_ready")):
            return
        if not self._bus or not self._session_handle:
            return
        try:
            from PySide6.QtDBus import QDBusMessage, QDBusObjectPath
            msg = QDBusMessage.createMethodCall(self.SERVICE, self.PATH, self.REMOTE, "ConnectToEIS")
            msg.setArguments([QDBusObjectPath(self._session_handle), {}])
            rep = dbus_wait.call(self._bus, msg, 2000)
            if rep.type() == QDBusMessage.MessageType.ReplyMessage and rep.arguments():
                arg0 = rep.arguments()[0]
                if hasattr(arg0, "fileDescriptor") and arg0.fileDescriptor() >= 0:
                    self._eis_fd = os.dup(arg0.fileDescriptor())
        except Exception:
            pass

    def _fail_pending(self, reason: str) -> None:
        self.stop()
        self._status = reason
        self.changed.emit()

    @Slot(bool)
    def on_lock_changed(self, locked: bool) -> None:
        self._locked = bool(locked)
        if self._locked:
            self.stop()
            self._status = "Oturum kilitlendi; fiziksel girdi izni sonlandırıldı."
            self.revoked.emit(self._status)
            self.changed.emit()

    @Slot()
    def on_session_closed(self) -> None:
        if self._active or self._pending:
            from ..actions.screen_restore import closed_by_owner
            withdrawn = closed_by_owner(self._bus, self._backend_owner)
            if self._active and not self._shared_session and self.restore_store and withdrawn:
                self.restore_store.remote_desktop(input_only=True).forget()
            self.stop()
            self._status = ("Portal girdi oturumu masaüstü tarafından kapatıldı (izin iptal edildi)." if withdrawn else
                            "KDE portal hizmeti kapandığı için girdi oturumu sona erdi; kayıtlı izin korundu.")
            self.revoked.emit(self._status)
            self.changed.emit()

    @Slot(str, str, str)
    def on_portal_owner_changed(self, name: str, old_owner: str, new_owner: str) -> None:
        """Immediately revoke physical input authorization if xdg-desktop-portal crashes or restarts."""
        if name == self.SERVICE and old_owner and old_owner != new_owner and (self._active or self._pending):
            self.stop()
            self._status = "KDE masaüstü portal hizmeti beklenmedik biçimde sonlandı; fiziksel girdi yetkisi temizlendi."
            self.revoked.emit(self._status)
            self.changed.emit()

    def _guard_target(self, target_app: str = "") -> dict:
        if not self.active or not self._session_handle or not self._bus:
            raise PolicyError(
                "Aktif XDG RemoteDesktop Portal kullanıcı izni yok; fiziksel fare/klavye girdisi gönderilmedi."
            )
        reason = ""
        if callable(self.self_input_block_reason):
            try:
                reason = str(self.self_input_block_reason() or "")
            except Exception:
                reason = "onay durumu okunamadı"
        if reason:
            low = str(target_app or "").casefold()
            if not low or "jarvis" in low:
                # A model must never answer its own approval card with physical input (parallel tool calls).
                raise PolicyError(
                    "Yaver onay kartı yanıt beklerken Yaver penceresine veya hedefsiz fiziksel girdi gönderilemez; "
                    "onayı yalnız kullanıcı verir.")
        if target_app:
            from .portal_dialogs import input_block_reason, is_portal_app
            low = target_app.casefold()
            portal_target = is_portal_app(low)
            if portal_target and self.focused_target is None:
                raise PolicyError("KDE Portal penceresi doğrulanamadı; girdi gönderilmedi.")
            if not portal_target and (any(b in low for b in BLOCKED_AUTH_APPS) or BLOCKED_AUTH_TEXT_RE.search(target_app)):
                raise PolicyError("Güvenlik/kimlik doğrulama penceresine fiziksel girdi gönderilemez.")
            if self.focused_target is not None:
                target = self.focused_target(target_app)
                if not target:
                    raise PolicyError(f"Hedef pencere ({target_app}) doğrulanmadı veya odakta değil; girdi durduruldu.")
                if target.get("focused") is False or target.get("hidden") is True or target.get("minimized") is True:
                    raise PolicyError(f"Hedef pencere ({target_app}) görünür/odaklı değil; yanlış pencereye girdi engellendi.")
                if portal_target:
                    # Only a caller-titled file chooser; consent/selection dialogs are answered by the owner.
                    why = input_block_reason(str(target.get("app_id") or target_app), str(target.get("title") or ""))
                    if why:
                        raise PolicyError(why)
                if reason and target.get("pid") == os.getpid():
                    raise PolicyError("Yaver onay kartı yanıt beklerken Yaver penceresine fiziksel girdi gönderilemez.")
                return target
            if self.window_bridge is not None:
                rows = self.window_bridge._matches(target_app)
                if not rows or not any(r.get("active") for r in rows):
                    raise PolicyError(f"Hedef pencere ({target_app}) doğrulanmadı veya odakta değil; girdi durduruldu.")
        return {}

    def move_pointer_relative(self, dx: float, dy: float, *, target_app: str = "") -> None:
        self._guard_target(target_app)
        if not (math.isfinite(dx) and math.isfinite(dy) and abs(dx) <= 4096 and abs(dy) <= 4096):
            raise PolicyError("Fare hareket değerleri geçersiz.")
        self._claim(relative=True)
        from PySide6.QtDBus import QDBusMessage, QDBusObjectPath
        msg = QDBusMessage.createMethodCall(self.SERVICE, self.PATH, self.REMOTE, "NotifyPointerMotion")
        msg.setArguments([QDBusObjectPath(self._session_handle), {}, float(dx), float(dy)])
        rep = self._send(msg)
        if rep.type() == QDBusMessage.MessageType.ErrorMessage:
            self.stop()
            raise PolicyError(f"Portal fare hareketi reddedildi; oturum kapatıldı ({rep.errorName()}: {rep.errorMessage()}).")

    def _guard_absolute_point(self, x: int, y: int, window: dict) -> None:
        size = self._stream_size
        position = self._stream_position if self._stream_position is not None else (0, 0)
        if not self._shared_session or self._stream_node is None or size is None:
            raise PolicyError("Koordinat için yetkili ekran akışının mantıksal boyutu ve konumu doğrulanmalı.")
        bounds = window.get("geometry") or window.get("bounds") or window
        left, top, width, height = (bounds.get(key) for key in ("x", "y", "width", "height"))
        if not all(type(n) in (int, float) for n in (left, top, width, height)) or width <= 0 or height <= 0:
            raise PolicyError("Odaktaki hedef pencerenin sınırları (bounds) okunamadı.")
        if window.get("pid") == os.getpid() or str(window.get("app_id") or "").casefold() == "yaver-linux":
            raise PolicyError("Yaver'in kendi penceresine fiziksel fare girdisi gönderilemez.")
        if not (0 <= x < size[0] and 0 <= y < size[1]):
            raise PolicyError(
                f"Hedef koordinat ({x}, {y}) ekran boyutunun ({size[0]}×{size[1]}) dışında."
            )
        if not (left <= x + position[0] < left + width and top <= y + position[1] < top + height):
            raise PolicyError(
                f"Koordinat ({x}, {y}) odaktaki hedef pencerenin sınırları "
                f"(x={left}..{left + width}, y={top}..{top + height}) dışında olduğu için engellendi."
            )

    def move_pointer_absolute(self, x: int, y: int, *, target_app: str, verified_window: dict | None = None,
                              settle: bool = True) -> None:
        win = verified_window if (isinstance(verified_window, dict) and verified_window) else self._guard_target(target_app)
        self._guard_absolute_point(x, y, win)
        self._claim("dragging" if self._button_held else "", (x, y))
        from PySide6.QtDBus import QDBusMessage, QDBusObjectPath
        msg = QDBusMessage.createMethodCall(self.SERVICE, self.PATH, self.REMOTE, "NotifyPointerMotionAbsolute")
        msg.setArguments([QDBusObjectPath(self._session_handle), {}, _dbus_uint32(self._stream_node), float(x), float(y)])
        reply = self._send(msg)
        if reply.type() == QDBusMessage.MessageType.ErrorMessage:
            self.stop()
            raise PolicyError(f"Portal fare konumunu reddetti; girdi oturumu kapatıldı ({reply.errorName()}).")
        # The reply is synchronous and the compositor keeps motion before the following button event
        # on the same device, so callers that press next may skip the settle delay.
        if settle:
            time.sleep(0.01)

    def set_pointer_button(
        self, button: str, pressed: bool, *, target_app: str = "",
        window_id: int | None = None, point: tuple[int, int] | None = None,
        verified_window: dict | None = None,
    ) -> None:
        if pressed:
            window = verified_window if (isinstance(verified_window, dict) and verified_window) else self._guard_target(target_app)
            if window_id is not None and str(window.get("window_id")) != str(window_id):
                raise PolicyError("Fare düğmesine basılmadan önce hedef pencere odağını kaybetti.")
            if point is not None:
                self._guard_absolute_point(*point, window)
        code = MOUSE_BUTTONS.get(button.casefold())
        if code is None or not (self._devices & 2):
            raise PolicyError("Geçersiz fare düğmesi veya KDE fare izni yok.")
        if pressed:  # a release is never refused, or the button would stay down
            self._claim()
        self._button_held = bool(pressed)
        from PySide6.QtDBus import QDBusMessage, QDBusObjectPath
        msg = QDBusMessage.createMethodCall(self.SERVICE, self.PATH, self.REMOTE, "NotifyPointerButton")
        msg.setArguments([QDBusObjectPath(self._session_handle), {}, int(code), _dbus_uint32(int(pressed))])
        rep = self._send(msg)
        if rep.type() == QDBusMessage.MessageType.ErrorMessage:
            self.stop()
            raise PolicyError(f"Portal fare tıklaması reddedildi; oturum kapatıldı ({rep.errorMessage()}).")

    def click_pointer(
        self, button: str = "left", *, target_app: str = "",
        window_id: int | None = None, point: tuple[int, int] | None = None,
        verified_window: dict | None = None, settle: bool = True,
    ) -> None:
        self.set_pointer_button(
            button, True, target_app=target_app, window_id=window_id, point=point, verified_window=verified_window
        )
        time.sleep(0.016)
        self.set_pointer_button(button, False, target_app=target_app)
        if settle:
            time.sleep(0.01)

    def scroll_pointer(self, steps: int = 1, *, axis: int = 0, target_app: str = "", cancel_event=None) -> int:
        """Scroll efficiently via XDG RemoteDesktop Portal NotifyPointerAxisDiscrete (axis=0 vertical, 1 horizontal).

        Uses bounded 12-tick bursts with crisp 10ms pacing and checks `cancel_event` before every burst
        so scrolling is both genuinely fast and immediately cancellable (<15ms).
        Returns the actual number of discrete ticks delivered before completion or cancellation.
        """
        self._guard_target(target_app)
        if not isinstance(steps, int) or steps == 0 or abs(steps) > 120 or axis not in (0, 1):
            raise PolicyError("Kaydırma adımı geçersiz.")
        from PySide6.QtDBus import QDBusMessage, QDBusObjectPath
        sign = 1 if steps > 0 else -1
        remaining = abs(steps)
        delivered = 0
        while remaining > 0:
            if cancel_event is not None and cancel_event.is_set():
                break
            self._claim()
            chunk = min(12, remaining) * sign
            remaining -= abs(chunk)
            msg = QDBusMessage.createMethodCall(self.SERVICE, self.PATH, self.REMOTE, "NotifyPointerAxisDiscrete")
            msg.setArguments([QDBusObjectPath(self._session_handle), {}, _dbus_uint32(axis), int(chunk)])
            rep = self._send(msg)
            if rep.type() == QDBusMessage.MessageType.ErrorMessage:
                dx = float(chunk * 45.0) if axis == 1 else 0.0
                dy = float(chunk * 45.0) if axis == 0 else 0.0
                msg2 = QDBusMessage.createMethodCall(self.SERVICE, self.PATH, self.REMOTE, "NotifyPointerAxis")
                msg2.setArguments([QDBusObjectPath(self._session_handle), {}, dx, dy])
                rep2 = self._send(msg2)
                if rep2.type() == QDBusMessage.MessageType.ErrorMessage:
                    self.stop()
                    raise PolicyError(f"Portal kaydırma olayı reddedildi; oturum kapatıldı ({rep2.errorMessage()}).")
            delivered += abs(chunk)
            if remaining > 0:
                if cancel_event is not None:
                    if cancel_event.wait(0.004):
                        break
                else:
                    time.sleep(0.004)
        return delivered

    def send_keysym(self, keysym: int, *, target_app: str = "") -> None:
        self._guard_target(target_app)
        valid_std = isinstance(keysym, int) and (1 <= keysym <= 0x10FFFF or 0x01000100 <= keysym <= 0x0110FFFF)
        if not valid_std:
            raise PolicyError("Geçersiz klavye keysym değeri.")
        self._claim("typing")
        from PySide6.QtDBus import QDBusMessage, QDBusObjectPath
        for state in (1, 0):
            msg = QDBusMessage.createMethodCall(self.SERVICE, self.PATH, self.REMOTE, "NotifyKeyboardKeysym")
            msg.setArguments([QDBusObjectPath(self._session_handle), {}, int(keysym), _dbus_uint32(state)])
            rep = self._send(msg)
            if rep.type() == QDBusMessage.MessageType.ErrorMessage:
                self.stop()
                raise PolicyError(f"Portal klavye olayı reddedildi; oturum kapatıldı ({rep.errorMessage()}).")

    def send_shortcut(self, combo: str, *, target_app: str = "", pace_single_key: bool = True) -> None:
        """Send a safe modifier+key shortcut (e.g. 'ctrl+a', 'ctrl+s', 'ctrl+z') via RemoteDesktop Portal."""
        from ..safety_constitution import is_dangerous_shortcut
        shortcut = str(combo or "").strip().casefold()
        if shortcut == "+" or shortcut.endswith("++"):
            shortcut = shortcut[:-1] + "plus"
        parts = [part.strip() for part in shortcut.split("+")]
        if not all(parts) or len(parts) > 3:
            raise PolicyError("Geçersiz klavye kısayolu.")
        if is_dangerous_shortcut("+".join(parts)):
            raise PolicyError(f"Kalıcı Güvenlik Anayasası: Tehlikeli sistem kısayolu ({combo}) gönderilemez.")
        self._guard_target(target_app)
        syms: list[int] = []
        for p in parts:
            if p == "plus" and len(parts) > 1:
                syms.append(0xFFAB)  # keypad plus: on layouts such as Turkish Q a plain "+" needs Shift, and Ctrl++ did nothing
            elif p in XKB_KEYSYMS:
                syms.append(XKB_KEYSYMS[p])
            elif len(p) == 1:
                syms.append(char_to_xkb_keysym(p))
            else:
                raise PolicyError(f"Desteklenmeyen kısayol tuşu: {p}")
        self._claim("typing")
        from PySide6.QtDBus import QDBusMessage, QDBusObjectPath
        pressed: list[int] = []
        try:
            for sym in syms:
                msg = QDBusMessage.createMethodCall(self.SERVICE, self.PATH, self.REMOTE, "NotifyKeyboardKeysym")
                msg.setArguments([QDBusObjectPath(self._session_handle), {}, int(sym), _dbus_uint32(1)])
                rep = self._send(msg)
                if rep.type() == QDBusMessage.MessageType.ErrorMessage:
                    self.stop()
                    raise PolicyError(f"Portal kısayol olayı reddedildi; oturum kapatıldı ({rep.errorMessage()}).")
                pressed.append(sym)
                if pace_single_key or len(syms) > 1:
                    time.sleep(0.012)
        finally:
            for sym in reversed(pressed):
                try:
                    msg = QDBusMessage.createMethodCall(self.SERVICE, self.PATH, self.REMOTE, "NotifyKeyboardKeysym")
                    msg.setArguments([QDBusObjectPath(self._session_handle), {}, int(sym), _dbus_uint32(0)])
                    self._send(msg)
                except Exception:
                    pass

    def execute_action(self, kind: str, payload: dict[str, Any], *, cancel_event=None) -> dict[str, Any]:
        from ..computer_use import DesktopInputLease

        try:
            with DesktopInputLease():
                return self._execute_action(kind, payload, cancel_event=cancel_event)
        except OSError:
            return {"ok": False, "verified": False,
                    "error": "Masaüstü girdisi başka bir istemciye ait veya güvenli kilit açılamadı."}

    def _execute_action(self, kind: str, payload: dict[str, Any], *, cancel_event=None) -> dict[str, Any]:
        if cancel_event and cancel_event.is_set():
            return {"ok": False, "error": "Fiziksel girdi işlemi iptal edildi."}
        from ..safety_constitution import is_actual_secret_payload
        if kind == "type_text" and is_actual_secret_payload(str(payload.get("text", ""))):
            raise PolicyError("Güvenlik nedeniyle gerçek parola, anahtar veya kimlik verisi otomatik yazılmaz.")
        game = detect_active_fullscreen_game()
        target_app = str(payload.get("target_app") or "")
        if game and not target_app:
            return {
                "ok": False,
                "verified": False,
                "deferred_due_to_active_game": True,
                "error": f"Masaüstünde aktif oyun ({game}) çalışıyor; müdahale etmemek için fiziksel girdi ertelendi.",
                "summary": f"Aktif oyun ({game}) tespit edildiği için fiziksel fare/klavye girdisi gönderilmedi.",
            }
        if not self.active:
            return {
                "ok": False,
                "verified": False,
                "requires_portal_consent": True,
                "error": (
                    "KDE Wayland üzerinde fiziksel fare/klavye girdisi için kullanıcının KDE RemoteDesktop "
                    "Portal izin penceresini onaylaması gerekir; izin atlanmadı."
                ),
                "summary": (
                    "Fiziksel girdi için KDE RemoteDesktop Portal kullanıcı onayı bekleniyor; "
                    "onay olmadan hiçbir fare veya klavye olayı gönderilmedi."
                ),
            }
        if kind == "pointer_move":
            self.move_pointer_relative(float(payload.get("dx", 0)), float(payload.get("dy", 0)), target_app=target_app)
            return {"ok": True, "verified": True, "summary": "İzinli portal oturumu üzerinden fare hareketi gönderildi."}
        if kind == "pointer_click":
            self.click_pointer(str(payload.get("button", "left")), target_app=target_app)
            return {"ok": True, "verified": True, "summary": "İzinli portal oturumu üzerinden fare tıklaması gönderildi."}
        if kind == "pointer_scroll":
            self.scroll_pointer(int(payload.get("steps", 1)), axis=int(payload.get("axis", 0)), target_app=target_app)
            return {"ok": True, "verified": True, "summary": "İzinli portal oturumu üzerinden fare kaydırması gönderildi."}
        if kind == "shortcut":
            self.send_shortcut(str(payload.get("combo", "")), target_app=target_app)
            return {"ok": True, "verified": True, "summary": f"İzinli portal oturumu üzerinden kısayol gönderildi ({payload.get('combo', '')})."}
        if kind == "type_text":
            raw_text = str(payload.get("text", "")).replace("\r\n", "\n").replace("\r", "\n")
            # Strip problematic control/zero-width/replacement characters that break rich-text editors
            text = "".join(
                ch for ch in raw_text
                if ch in ("\n", "\t") or (ord(ch) >= 0x20 and ch not in ("\ufffd", "\u200b", "\u200c", "\u200d", "\ufeff"))
            )
            html_payload = str(payload.get("html") or "").strip()
            sanitize_symbols = bool(payload.get("sanitize_symbols", False))
            if is_actual_secret_payload(text):
                raise PolicyError("Güvenlik nedeniyle gerçek parola, anahtar veya kimlik verisi otomatik yazılmaz.")
            if len(text) > 8000:
                raise PolicyError("Otomatik metin girişi en fazla 8.000 karakter olabilir.")
            if not text:
                return {"ok": False, "verified": False, "error": "Yazılacak metin boş."}

            def _strip_decorative_symbols(val: str) -> tuple[str, int]:
                """Remove unsupported decorative emojis/dingbats/variation selectors while preserving Turkish & punctuation."""
                out_chars: list[str] = []
                removed = 0
                for c in val:
                    cp = ord(c)
                    if (
                        cp in (0xFE0E, 0xFE0F, 0x20E3)
                        or 0x1F000 <= cp <= 0x1FAFF
                        or 0x2600 <= cp <= 0x27BF
                        or 0x2300 <= cp <= 0x23FF
                        or 0x2500 <= cp <= 0x259F
                    ):
                        removed += 1
                        continue
                    out_chars.append(c)
                return "".join(out_chars), removed

            symbols_stripped = 0
            if sanitize_symbols:
                text, symbols_stripped = _strip_decorative_symbols(text)
            # Prefer Wayland UTF-8 clipboard paste (Ctrl+V) whenever text contains ANY non-ASCII
            # Unicode character (Turkish ığüşöçİ, bullets, arrows, dashes, emojis), newlines,
            # rich-text formatting brackets, HTML, or >80 chars — prevents XKB keysym symbol
            # corruption in Chromium/Electron/Froala/TinyMCE rich-text editors.
            has_non_ascii = any(ord(ch) > 127 for ch in text)
            paste_only = bool(payload.get("paste_only"))
            use_paste = paste_only or bool(html_payload) or has_non_ascii or ("\n" in text) or ("\t" in text) or ("[" in text) or len(text) > 80
            if use_paste:
                pasted = self._try_clipboard_paste(text, target_app=target_app, html=html_payload)
                if pasted:
                    method = pasted if isinstance(pasted, str) else (
                        "clipboard_html_paste" if html_payload else "clipboard_paste")
                    result = {
                        "ok": True,
                        "verified": not bool(html_payload),
                        "method": method,
                        "chars": len(text),
                        "symbols_stripped": symbols_stripped,
                        "summary": f"İzinli portal oturumu üzerinden {len(text)} karakter (UTF-8 pano/Ctrl+V) yazıldı.",
                    }
                    if html_payload:
                        result["html_offered"] = method == "clipboard_html_paste"
                        result["html_applied"] = None if result["html_offered"] else False
                        if result["html_offered"]:
                            result["summary"] += " HTML panodan sunuldu; başlıkları ve görselleri düzenleyici önizlemesinde doğrula."
                        else:
                            result["summary"] += (
                                " Bu sistemde biçimli (HTML) pano yolu yok; düz metin yapıştırıldı. "
                                "Biçimi editörün araç çubuğu veya kısayollarıyla uygula ve ekrandan doğrula."
                            )
                    return result
            if paste_only:
                message = "Metin panodan yapıştırılamadı; Tab ile seçilen yer bir düğme olabileceği için tuş tuş yazılmadı. Önce alana tıkla."
                return {"ok": False, "verified": False, "error": message, "summary": message}
            from .boundaries import SENDING_APPS_RE
            if ("\n" in text or "\t" in text) and SENDING_APPS_RE.search(target_app or ""):
                return {  # as keys these are Enter and Tab: they press buttons instead of writing
                    "ok": False, "verified": False, "error": "Çok satırlı metin panodan yapıştırılamadı; web sayfasında tuş tuş yazılmadı."}
            if html_payload:
                return {
                    "ok": False, "verified": False, "html_offered": False, "html_applied": False,
                    "summary": "Zengin pano hazırlanamadı; düz metne düşülmedi. Düzenleyicinin biçim araçlarını ve dosya ekleyicisini kullan.",
                }
            # Direct XKB keysym fallback: strip unsupported decorative emojis/dingbats so XKB never emits garbage
            text, extra_stripped = _strip_decorative_symbols(text)
            symbols_stripped += extra_stripped
            delay_s = 0.012 if len(text) <= 240 else 0.005
            # A calculator shows each key as pressed for a moment and drops the same key meanwhile: "499,90" became "49,0".
            sums, pressed = len(text) <= 60 and bool(_SUM_RE.fullmatch(text)), {}
            for ch in text:
                if cancel_event and cancel_event.is_set():
                    return {"ok": False, "verified": False, "error": "Yazma iptal edildi."}
                if sums:
                    time.sleep(max(0.0, pressed.get(ch, 0.0) + _SAME_KEY_S - time.monotonic()))
                    pressed[ch] = time.monotonic()
                self.send_keysym(char_to_xkb_keysym(ch), target_app=target_app)
                time.sleep(delay_s)
            return {
                "ok": True,
                "verified": True,
                "method": "keysym",
                "fallback_used": use_paste,
                **({"html_applied": False} if html_payload else {}),
                "symbols_stripped": symbols_stripped,
                "chars": len(text),
                "summary": (
                    f"İzinli portal oturumu üzerinden {len(text)} karakter yazıldı"
                    + (f" ({symbols_stripped} desteklenmeyen süs sembolü temizlendi)." if symbols_stripped else ".")
                ),
            }
        return {"ok": False, "error": f"Desteklenmeyen portal girdi türü: {kind}"}

    def _klipper(self, method: str, *args):
        """Call Plasma's Klipper clipboard service on the session bus (plain text only)."""
        from PySide6.QtDBus import QDBusMessage
        msg = QDBusMessage.createMethodCall("org.kde.klipper", "/klipper", "org.kde.klipper.klipper", method)
        if args:
            msg.setArguments(list(args))
        rep = dbus_wait.call(self._bus, msg, 1500)
        if rep.type() == QDBusMessage.MessageType.ErrorMessage:
            raise RuntimeError(rep.errorMessage())
        values = rep.arguments()
        return values[0] if values else None

    def _owner_snapshot(self, wl_paste: str, *, fail_closed_on_empty: bool = False) -> dict[str, Any] | None:
        kept = self._owner_content(lambda: _snapshot_clipboard(wl_paste), fail_closed_on_empty=fail_closed_on_empty)
        if isinstance(kept, str):  # remembered by the Klipper way
            data = kept.encode("utf-8")
            kept = {"type": "text/plain;charset=utf-8", "data": data, "items": [("text/plain;charset=utf-8", data)], "sensitive": False, "own": False} if kept else None
        return kept

    def _owner_content(self, read, *, fail_closed_on_empty: bool = False) -> Any:
        """The owner's clipboard. While an earlier paste is still unread the clipboard holds Yaver's text, not theirs."""
        late, self._late_paste = self._late_paste, None
        if late is not None:
            late["taken_over"].set()
            late["thread"].join(1.0)
            if not late["restored"]:
                now = read()
                if now is None and fail_closed_on_empty:
                    return {"sensitive": True, "own": False}
                own = now.get("own") if isinstance(now, dict) else not isinstance(now, str) or _payload_digest(now.encode("utf-8")) in _OWN_PAYLOADS
                if now and not own:
                    return now
                return late["snapshot"]
        return read()

    def _return_clipboard_after_read(self, offer: _PasteOffer | None, restore, snapshot, *, mime: str = "") -> None:
        """The window did not come for the paste, or (no offer) nothing can tell. Its late read must not find the owner's content."""
        late: dict[str, Any] = {
            "taken_over": threading.Event(), "snapshot": snapshot, "restored": False,
            "tells": offer is not None, "offer": offer, "mime": mime,
        }

        def wait() -> None:
            if offer is None:
                late["taken_over"].wait(PASTE_LATE_READ_S)
            else:
                offer.was_read(PASTE_LATE_READ_S, late["taken_over"])
            if not late["taken_over"].is_set():
                restore()
                late["restored"] = True
            if offer is not None:
                offer.close()

        late["thread"] = threading.Thread(target=wait, name="yaver-gec-yapistirma", daemon=True)
        self._late_paste = late
        late["thread"].start()

    def _guard_clipboard_snapshot(self, wl_paste: str) -> tuple[bool, dict[str, Any] | None, str]:
        """Inspect clipboard MIME types before reading/writing; fail closed on errors, secrets, or unreadable payloads."""
        import subprocess
        try:
            types = subprocess.run([wl_paste, "--list-types"], capture_output=True, timeout=1.0, check=False)
        except (OSError, subprocess.SubprocessError):
            return True, None, "Pano türleri okunamadığı için güvenlik amacıyla pano işlemi reddedildi."
        # An empty clipboard, as after every login, also ends with an error; there is nothing of the owner's to lose then.
        empty = types.returncode == 1 and not types.stdout.strip() and (types.stderr or b"").strip() == b"Nothing is copied"
        if types.returncode != 0 and not empty:
            return True, None, "Pano türleri okunamadığı için güvenlik amacıyla pano işlemi reddedildi."
        late = self._late_paste
        unread = late is not None and not late["restored"]
        has_hint = b"passwordmanagerhint" in types.stdout.lower()
        type_lines = {ln.strip().lower() for ln in types.stdout.decode("utf-8", "replace").splitlines() if ln.strip()}
        offer_gone = False
        if unread and late.get("offer") is not None:
            try:
                late["offer"]._wait(0.0)
            except Exception:
                pass
            offer_gone = bool(getattr(late["offer"], "gone", False))
        late_mime = str(late.get("mime") or "").lower() if unread else ""
        mime_missing = bool(late_mime) and bool(type_lines) and (late_mime not in type_lines)
        if has_hint and (not unread or offer_gone or mime_missing):
            if unread:
                self._late_paste = None
                late["taken_over"].set()
                late["thread"].join(1.0)
            return True, None, "Parola yöneticisinin işaretlediği pano korunuyor."
        earlier = self._owner_snapshot(wl_paste, fail_closed_on_empty=has_hint) if unread else None
        if not unread and types.stdout.strip():
            snapshot = self._owner_snapshot(wl_paste, fail_closed_on_empty=True)
            if snapshot is None:
                return True, None, "Mevcut pano okunamadığı için güvenlik amacıyla üzerine yazılmadı."
        else:
            snapshot = earlier
        if snapshot and snapshot.get("sensitive"):
            return True, None, "Parola yöneticisinin işaretlediği pano korunuyor."
        return False, snapshot, ""

    def paste_png(self, payload: bytes, *, target_app: str, window_id: int, cancel_event=None) -> dict[str, Any]:
        import shutil
        import subprocess

        wl_copy, wl_paste = shutil.which("wl-copy"), shutil.which("wl-paste")
        if not os.environ.get("WAYLAND_DISPLAY") or not wl_copy or not wl_paste:
            return {"ok": False, "verified": False, "summary": "Wayland görsel panosu kullanılamıyor."}
        mime = "image/png"
        snapshot = offer = None
        blocked = False
        try:
            # Nothing was put on the clipboard yet: when refused, the restore step below must not touch or read it.
            blocked = True
            refuse, snapshot, reason = self._guard_clipboard_snapshot(wl_paste)
            if refuse:
                return {"ok": False, "verified": False, "blocked_by_policy": True, "summary": reason}
            blocked = False
            _OWN_PAYLOADS.append(_payload_digest(payload))
            offer = _PasteOffer.put([(mime, payload), ("x-kde-passwordManagerHint", b"secret")])
            if offer is None:
                copied = subprocess.run(
                    [wl_copy, "--sensitive", "--type", mime], input=payload,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.5, check=False,
                )
                if copied.returncode != 0:
                    return {"ok": False, "verified": False, "summary": "PNG panoya yazılamadı."}
            observed = subprocess.run(
                [wl_paste, "--no-newline", "--type", mime], capture_output=True, timeout=1.5, check=False,
            )
            if observed.returncode != 0 or observed.stdout != payload:
                return {"ok": False, "verified": False, "summary": "Panodaki PNG kaynakla eşleşmedi."}
            if cancel_event and cancel_event.is_set():
                return {"ok": False, "verified": False, "cancelled": True, "summary": "Görsel yapıştırma iptal edildi."}
            if not self.focused_target or not self.focused_target(target_app, fresh=True, window_id=window_id):
                return {"ok": False, "verified": False, "summary": "Görsel yapıştırılmadan önce hedef pencere odağı değişti."}
            if offer is None:
                self.send_shortcut("ctrl+v", target_app=target_app)
                time.sleep(0.3)
                self._return_clipboard_after_read(
                    None, lambda: _restore_clipboard(wl_copy, wl_paste, snapshot, payload, mime), snapshot, mime=mime)
                blocked = True
            else:
                offer.forget_reads()
                self.send_shortcut("ctrl+v", target_app=target_app)
                if not offer.was_read(PASTE_READ_S, cancel_event):
                    self._return_clipboard_after_read(
                        offer, lambda: _restore_clipboard(wl_copy, wl_paste, snapshot, payload, mime), snapshot, mime=mime)
                    offer, blocked = None, True
                    return {"ok": False, "verified": False, "image_offered": True, "summary": PASTE_UNREAD_TR}
            return {"ok": True, "verified": False, "image_offered": True,
                    "summary": "PNG panodan odaktaki editöre sunuldu. Eklendiğini gerçek önizlemeden doğrula."}
        except (OSError, subprocess.SubprocessError):
            return {"ok": False, "verified": False, "summary": "Görsel pano işlemi tamamlanamadı."}
        finally:
            if not blocked:
                _restore_clipboard(wl_copy, wl_paste, snapshot, payload, mime)
            if offer is not None:
                offer.close()

    def _try_clipboard_paste(self, text: str, *, target_app: str = "", html: str = "") -> str:
        """Put UTF-8 text (or rich HTML) on the Wayland clipboard and paste it with Ctrl+V.

        Returns the method used ("clipboard_html_paste", "clipboard_paste", "klipper_paste") or "".
        Rich data is offered alongside UTF-8 text when the compositor supports multi-MIME
        clipboard ownership. A rich paste never falls through to Klipper's plain-text path.
        """
        import shutil
        import subprocess
        if not os.environ.get("WAYLAND_DISPLAY"):
            return ""
        wl_copy = shutil.which("wl-copy")
        if wl_copy:
            wl_paste = shutil.which("wl-paste")
            if not wl_paste:
                return ""
            refuse, snapshot, _reason = self._guard_clipboard_snapshot(wl_paste)
            if refuse:
                return ""
            mime = "text/html" if html else "text/plain;charset=utf-8"
            payload = (html if html else text).encode("utf-8")
            _OWN_PAYLOADS.extend({_payload_digest(payload), _payload_digest(text.encode("utf-8"))})
            plain_type = "text/plain;charset=utf-8"
            offer, keep = None, False

            def clipboard_has(mime_type: str, expected: bytes) -> bool:
                observed = subprocess.run(
                    [wl_paste, "--no-newline", "--type", mime_type],
                    capture_output=True, timeout=0.6, check=False,
                )
                return observed.returncode == 0 and observed.stdout == expected

            try:
                if wl_paste:
                    items = [(mime, payload)] + ([(plain_type, text.encode("utf-8"))] if html else [])
                    offer = _PasteOffer.put(items + [("x-kde-passwordManagerHint", b"secret")])
                    if offer is not None and not all(clipboard_has(m, d) for m, d in items):
                        offer.close()
                        offer = None
                if offer is None:
                    proc = subprocess.run(
                        [wl_copy, "--sensitive", "--type", mime], input=payload,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.5, check=False,
                    )
                    if proc.returncode != 0:
                        if wl_paste:
                            _restore_clipboard(wl_copy, wl_paste, snapshot, payload, mime)
                        return ""
                    time.sleep(0.03)
                    if html and not clipboard_has(mime, payload):
                        _restore_clipboard(wl_copy, wl_paste, snapshot, payload, mime)
                        return ""
            except (OSError, subprocess.SubprocessError):
                if wl_paste:
                    _restore_clipboard(wl_copy, wl_paste, snapshot, payload, mime)
                return ""
            try:
                if offer is None:
                    # This desktop cannot tell when the text is read, so the owner's content returns much later.
                    self.send_shortcut("ctrl+v", target_app=target_app)
                    time.sleep(0.3)
                    if wl_paste:
                        self._return_clipboard_after_read(
                            None, lambda: _restore_clipboard(wl_copy, wl_paste, snapshot, payload, mime), snapshot, mime=mime)
                        keep = True
                else:
                    offer.forget_reads()
                    self.send_shortcut("ctrl+v", target_app=target_app)
                    if not offer.was_read(PASTE_READ_S):
                        self._return_clipboard_after_read(
                            offer, lambda: _restore_clipboard(wl_copy, wl_paste, snapshot, payload, mime), snapshot, mime=mime)
                        offer, keep = None, True
                        raise PolicyError(PASTE_UNREAD_TR)
                return "clipboard_html_paste" if html else "clipboard_paste"
            except PolicyError:
                raise
            except Exception as exc:
                raise PolicyError("Yapıştırma sonucu belirsiz; alanı yeniden okumadan tekrar yazma.") from exc
            finally:
                if wl_paste and not keep:
                    _restore_clipboard(wl_copy, wl_paste, snapshot, payload, mime)
                if offer is not None:
                    offer.close()
        if html:
            return ""
        try:
            previous = self._owner_content(lambda: self._klipper("getClipboardContents"))
            if isinstance(previous, dict):  # remembered by the wl-copy way; Klipper can give back text only
                previous = previous["data"].decode("utf-8", "replace") if str(previous.get("type")).startswith("text/plain") and not previous.get("sensitive") else None

            def restore() -> None:
                try:  # a newer copy the owner made meanwhile stays
                    if isinstance(previous, str) and previous and previous != text and self._klipper("getClipboardContents") == text:
                        self._klipper("setClipboardContents", previous)
                except Exception:
                    pass

            _OWN_PAYLOADS.append(_payload_digest(text.encode("utf-8")))
            self._klipper("setClipboardContents", text)
            if self._klipper("getClipboardContents") != text:
                return ""
        except Exception:
            return ""
        try:
            time.sleep(0.035)
            self.send_shortcut("ctrl+v", target_app=target_app)
        except Exception:
            restore()
            return ""
        time.sleep(0.18)
        self._return_clipboard_after_read(None, restore, previous)
        return "klipper_paste"

    @Slot()
    def stop(self) -> None:
        was_shared = getattr(self, "_shared_session", False)
        self._backend_owner = ""
        self._stream_node = None
        self._stream_size = self._stream_position = None
        self._epoch += 1
        self._timer.stop()
        self._active = False
        self._pending = False
        self._devices = 0
        self._shared_session = False
        if self._eis_fd >= 0:
            try:
                os.close(self._eis_fd)
            except OSError:
                pass
            self._eis_fd = -1
        if self._bus is not None:
            from PySide6.QtDBus import QDBusMessage
            for r in list(self._requests):
                self._bus.asyncCall(QDBusMessage.createMethodCall(self.SERVICE, r.path, "org.freedesktop.portal.Request", "Close"), 1000)
                r.done = True
                self.disconnect_request(r)
                r.deleteLater()
            if self._session_handle:
                self._bus.disconnect(self.SERVICE, self._session_handle, "org.freedesktop.portal.Session", "Closed", self, SLOT("on_session_closed()"))
                if not was_shared:
                    self._bus.asyncCall(QDBusMessage.createMethodCall(self.SERVICE, self._session_handle, "org.freedesktop.portal.Session", "Close"), 1000)
            self._bus.disconnect("org.freedesktop.ScreenSaver", "/ScreenSaver", "org.freedesktop.ScreenSaver", "ActiveChanged", self, SLOT("on_lock_changed(bool)"))
            self._bus.disconnect("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameOwnerChanged", self, SLOT("on_portal_owner_changed(QString,QString,QString)"))
        self._session_handle = ""
        self._status = "Fiziksel fare/klavye portal oturumu kapalı."
        self.changed.emit()

    def close(self) -> None:
        self.stop()

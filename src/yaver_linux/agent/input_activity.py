"""Ask the compositor whether any input happened, without learning what it was.

`ext_idle_notifier_v1` (version 2) reports only "idle" and "active again" for the whole seat. No key, button or
position is delivered, so this cannot become a key logger. The client speaks the few Wayland messages it needs
directly; no extra dependency is installed.
"""
from __future__ import annotations

import glob
import os
import socket
import struct
from collections import deque

QUIET_MS = 60
# The protocol requires new object numbers in the order they are first used.
_DISPLAY, _REGISTRY, _SYNC, _SEAT, _NOTIFIER, _NOTIFICATION = 1, 2, 3, 4, 5, 6


def _text(value: str) -> bytes:
    raw = value.encode() + b"\0"
    return struct.pack("=I", len(raw)) + raw + b"\0" * (-len(raw) % 4)


class ForeignInputJudge:
    """Pure decision: did someone other than Yaver use a key, button or wheel?

    Yaver records when each of its own inputs ended. The compositor says "idle" QUIET_MS after the last input of
    anybody. Input is foreign when the seat wakes up after falling idle behind Yaver's last input, or stays busy
    longer than that input explains. A late poll can only delay the answer, never invent one.
    """
    MARGIN_S = 0.15    # delivery of Yaver's own input
    REST_S = 0.3       # the key or click that sent the request is over after one such pause
    GRACE_S = 1.5      # ... or at the latest this long after the request

    def __init__(self, requested: float = float("-inf"), quiet_s: float = QUIET_MS / 1000):
        self.quiet_s = quiet_s
        self.requested = requested
        self.own_end = float("-inf")
        self.sending_until = float("-inf")
        self.idle_since: float | None = None   # start of the present idle stretch, as polled
        self.clear_at: float | None = None     # idle seen after Yaver's last input
        self.settled = False

    def begin_own(self, now: float, longest_s: float = 2.5) -> None:
        self.own_end, self.sending_until, self.clear_at = now, now + longest_s, None

    def end_own(self, now: float) -> None:
        self.own_end, self.sending_until, self.clear_at = now, float("-inf"), None

    def observe(self, active: bool, resumed: bool, now: float) -> bool:
        if now < self.sending_until:
            self.own_end, self.clear_at = now, None
        foreign = (resumed and self.clear_at is not None) or (
            active and now - self.quiet_s > self.own_end + self.MARGIN_S)
        if active or resumed:
            self.idle_since = None
        if not active:
            self.idle_since = now if self.idle_since is None else self.idle_since
            if self.clear_at is None and now > self.own_end + self.quiet_s:
                self.clear_at = now
        if not self.settled:
            self.settled = (now - self.requested > self.GRACE_S
                            or self.idle_since is not None
                            and now - max(self.idle_since, self.requested) >= self.REST_S)
            return False
        return foreign


class DeviceReports:
    """How many reports the physical keyboards and mice have sent, never what they said.

    The kernel counts finished USB transfers per device (`urbnum`, readable by every user). A keyboard or mouse
    answers only when something was pressed or moved, and input Yaver sends through the desktop never touches USB.
    So the count tells a hand from Yaver even while Yaver types without a pause. `complete` is False when a keyboard
    or mouse is connected another way (PS/2, Bluetooth) and still needs the activity judge.
    """

    def __init__(self, root: str = "/sys/class/input"):
        self.complete = True
        kinds: dict[str, str] = {}
        for entry in glob.glob(os.path.join(root, "input*")):
            real = os.path.realpath(entry)
            try:
                keys, axes = (self._bits(os.path.join(real, "capabilities", n)) for n in ("key", "rel"))
            except (OSError, ValueError):
                continue
            typing, pointing = keys >> 30 & 1 and keys >> 44 & 1, (axes & 3 == 3) or keys >> 0x14A & 1
            if "/virtual/" in real or not (typing or pointing):
                continue
            usb = real
            while usb != "/" and not os.path.exists(os.path.join(usb, "urbnum")):
                usb = os.path.dirname(usb)
            if usb == "/" or self._has_audio(usb):
                self.complete = False
                continue
            if pointing or usb not in kinds:
                kinds[usb] = "mouse" if pointing else "keys"
        self._files: dict[int, str] = {}
        self._last: dict[int, int] = {}
        for usb, kind in kinds.items():
            try:
                fd = os.open(os.path.join(usb, "urbnum"), os.O_RDONLY | os.O_CLOEXEC)
                self._last[fd] = int(os.pread(fd, 32, 0))
                self._files[fd] = kind
            except (OSError, ValueError):
                self.complete = False
        self.complete = self.complete and bool(self._files)

    @staticmethod
    def _bits(path: str) -> int:
        value = 0
        with open(path, encoding="ascii") as f:
            for word in f.read().split():
                value = value << 64 | int(word, 16)
        return value

    @staticmethod
    def _has_audio(usb: str) -> bool:
        for path in glob.glob(os.path.join(usb, "*:*", "bInterfaceClass")):
            try:
                with open(path, encoding="ascii") as f:
                    if f.read().strip() == "01":  # a headset counts its sound data too
                        return True
            except OSError:
                continue
        return False

    def poll(self) -> tuple[int, int]:
        """New reports since the last poll: (keyboards, mice)."""
        new = {"keys": 0, "mouse": 0}
        for fd, kind in list(self._files.items()):
            try:
                count = int(os.pread(fd, 32, 0))
            except (OSError, ValueError):  # unplugged
                self._files.pop(fd)
                os.close(fd)
                self.complete = False
                continue
            new[kind] += (count - self._last[fd]) & 0xFFFFFFFF
            self._last[fd] = count
        return new["keys"], new["mouse"]

    def close(self) -> None:
        while self._files:
            os.close(self._files.popitem()[0])


class DeviceJudge:
    """Pure decision from report counts: a key, click or wheel turn by hand, also while Yaver is sending input.

    Pointer motion is MotionJudge's decision. A device that reports without any input arriving at the desktop, or
    that never rests (some lighting and receiver firmware), says nothing about a hand and is ignored.
    """
    REST_S = 0.3        # the key or click that sent the request is over after one such pause
    GRACE_S = 1.5
    CONFIRM_S = 0.1     # the desktop notices the same input within this time
    GROUP_S = 0.12      # a pointer sample may arrive this long after the report it belongs to
    HAND_POLLS = 8      # this many polls with reports in HAND_S: the mouse is being moved, not bumped
    HAND_S = 0.35

    def __init__(self, requested: float = float("-inf")):
        self.requested = requested
        self.began: float | None = None
        self.last = self.busy_at = float("-inf")
        self.settled, self.usable = False, True
        self._pending: deque[tuple[float, int, int]] = deque()
        self._mouse: deque[tuple[float, int]] = deque(maxlen=64)
        self._group: list[tuple[float, int]] = []
        self._single = float("-inf")

    def observe(self, keys: int, mouse: int, busy: bool, now: float, *, foreign_motion_at: float = float("-inf"),
                own_motion_at: float = float("-inf")) -> bool:
        if not self.usable:
            return False
        if self.began is None:
            self.began = max(now, self.requested)
        if busy:
            self.busy_at = now
        if keys or mouse:
            self.last = now
        if not self.settled:
            self.settled = now - max(self.last, self.began) >= self.REST_S
            self.usable = self.settled or now - self.began <= self.GRACE_S
            return False
        if keys or mouse:
            self._pending.append((now, keys, mouse))
        while self._pending:
            at, n_keys, n_mouse = self._pending[0]
            if self.busy_at < at - self.CONFIRM_S:
                if now - at > self.CONFIRM_S:
                    self.usable = False
                return False
            self._pending.popleft()
            if n_keys:
                return True
            self._mouse.append((at, n_mouse))
            self._group.append((at, n_mouse))
        own_motion = now - own_motion_at < self.HAND_S
        if own_motion and sum(now - at < self.HAND_S for at, _n in self._mouse) >= self.HAND_POLLS:
            return True
        if not self._group or now - self._group[-1][0] < self.GROUP_S:
            return False
        first, count, self._group = self._group[0][0], sum(n for _at, n in self._group), []
        if foreign_motion_at > first - 0.05 or (own_motion and count > 3):
            return False
        if count > 1 or first - self._single < 1.0:
            return True
        self._single = first
        return False


class InputActivity:
    """One connection to the compositor that knows only "idle" and "active again"."""

    def __init__(self, *, path: str = "", quiet_ms: int = QUIET_MS):
        display = path or os.environ.get("WAYLAND_DISPLAY", "")
        if not display:
            raise OSError("Wayland oturumu yok.")
        if not display.startswith("/"):
            display = os.path.join(os.environ.get("XDG_RUNTIME_DIR", ""), display)
        self._buffer = b""
        self._globals: dict[str, tuple[int, int]] = {}
        self._ready = False
        self.active = True  # unknown until the first pause: "idle" follows within QUIET_MS if nobody types
        self.resumed = False  # input arrived after a pause since the last poll
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
        try:
            self._sock.settimeout(1.0)
            self._sock.connect(display)
            self._send(_DISPLAY, 1, struct.pack("=I", _REGISTRY))
            self._send(_DISPLAY, 0, struct.pack("=I", _SYNC))
            while not self._ready:
                self._read()
            seat, notifier = self._globals.get("wl_seat"), self._globals.get("ext_idle_notifier_v1")
            if not seat or not notifier or notifier[1] < 2:
                raise OSError("Girdi bildirimi bu oturumda yok.")
            self._bind("wl_seat", seat[0], 1, _SEAT)
            self._bind("ext_idle_notifier_v1", notifier[0], 2, _NOTIFIER)
            self._send(_NOTIFIER, 2, struct.pack("=III", _NOTIFICATION, quiet_ms, _SEAT))
            self._sock.setblocking(False)
        except BaseException:
            self._sock.close()
            raise

    def _send(self, obj: int, opcode: int, body: bytes = b"") -> None:
        self._sock.sendall(struct.pack("=II", obj, (8 + len(body)) << 16 | opcode) + body)

    def _bind(self, interface: str, name: int, version: int, new_id: int) -> None:
        self._send(_REGISTRY, 0, struct.pack("=I", name) + _text(interface) + struct.pack("=II", version, new_id))

    def _read(self) -> None:
        data = self._sock.recv(65536)
        if not data:
            raise OSError("Wayland bağlantısı kapandı.")
        self._buffer += data
        while len(self._buffer) >= 8:
            obj, word = struct.unpack_from("=II", self._buffer)
            size = word >> 16
            if size < 8:
                raise OSError("Geçersiz Wayland iletisi.")
            if len(self._buffer) < size:
                return
            body, self._buffer = self._buffer[8:size], self._buffer[size:]
            self._event(obj, word & 0xFFFF, body)

    def _event(self, obj: int, opcode: int, body: bytes) -> None:
        if obj == _DISPLAY and opcode == 0:
            raise OSError("Wayland isteği reddedildi: " + body[12:].split(b"\0")[0].decode("utf-8", "replace")[:120])
        if obj == _REGISTRY and opcode == 0:
            name, length = struct.unpack_from("=II", body)
            interface = body[8:8 + length - 1].decode("ascii", "replace")
            version = struct.unpack_from("=I", body, 8 + (length + 3 & ~3))[0]
            self._globals.setdefault(interface, (name, version))
        elif obj == _SYNC:
            self._ready = True
        elif obj == _NOTIFICATION:
            self.active = opcode == 1
            self.resumed = self.resumed or opcode == 1

    def poll(self) -> tuple[bool, bool]:
        """(input arrived within the last QUIET_MS, input arrived after a pause since the last poll)"""
        self.resumed = False
        try:
            while True:
                self._read()
        except (BlockingIOError, InterruptedError):
            pass
        return self.active, self.resumed

    def close(self) -> None:
        self._sock.close()

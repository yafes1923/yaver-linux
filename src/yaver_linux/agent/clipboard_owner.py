"""Multi-MIME Wayland clipboard owner (ext-data-control-v1, or wlr-data-control-v1 on older KWin), pure standard library.

wl-copy serves one MIME type per selection, so restoring the owner's clipboard after a transient paste lost
rich representations (text/html next to text/plain, an image next to its file URI, KDE password-manager hints).
This tiny client offers every saved representation at once and serves them until another client takes the
selection (`cancelled`), exactly like a normal copy. It never reads anything beyond what was handed to it.

Run detached: `python -m yaver_linux.agent.clipboard_owner` with a payload on stdin:
  4-byte big-endian JSON length, JSON {"types": [[mime, length], ...]}, then the concatenated bytes.
With `--reads-fd N` one byte is written to that pipe for every representation another program finished reading, so
the caller knows when a paste really happened. Secret hints are not counted: clipboard managers read those.
"""
from __future__ import annotations

import array
import json
import os
from pathlib import Path
import socket
import struct
import sys

_DISPLAY_ID = 1
# Same requests and events in both; KWin before 6.4 only has the older name.
_MANAGERS = ("ext_data_control_manager_v1", "zwlr_data_control_manager_v1")
# X11 meta targets, plus KDE's "only fill an empty clipboard" hint (Spectacle): offered back verbatim it makes
# Plasma cancel the restored selection at once, so it is never re-offered.
_SKIP_TYPES = frozenset({"TARGETS", "MULTIPLE", "TIMESTAMP", "SAVE_TARGETS", "DELETE",
                         "application/x-kde-onlyReplaceEmpty"})
MAX_TOTAL = 16 * 1024 * 1024


def _str(s: str) -> bytes:
    raw = s.encode() + b"\0"
    return struct.pack("=I", len(raw)) + raw + b"\0" * ((-len(raw)) % 4)


class _Wire:
    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.next_id = 2
        self.buf = b""
        self.fds: list[int] = []

    def new_id(self) -> int:
        i = self.next_id
        self.next_id += 1
        return i

    def send(self, obj: int, opcode: int, payload: bytes = b"") -> None:
        size = 8 + len(payload)
        self.sock.sendall(struct.pack("=IHH", obj, opcode, size) + payload)

    def read_events(self):
        data, ancdata, _flags, _addr = self.sock.recvmsg(65536, socket.CMSG_LEN(16 * 4))
        if not data:
            raise ConnectionError("Wayland bağlantısı kapandı.")
        for level, ctype, cdata in ancdata:
            if level == socket.SOL_SOCKET and ctype == socket.SCM_RIGHTS:
                fds = array.array("i")
                fds.frombytes(cdata[: len(cdata) - (len(cdata) % fds.itemsize)])
                self.fds.extend(fds)
        self.buf += data
        out = []
        while len(self.buf) >= 8:
            obj, opcode, size = struct.unpack_from("=IHH", self.buf, 0)
            if len(self.buf) < size:
                break
            out.append((obj, opcode, self.buf[8:size]))
            self.buf = self.buf[size:]
        return out


def _parse_str(payload: bytes, off: int = 0) -> tuple[str, int]:
    (n,) = struct.unpack_from("=I", payload, off)
    s = payload[off + 4: off + 4 + n - 1].decode("utf-8", "replace")
    return s, off + 4 + n + ((-n) % 4)


def serve(items: list[tuple[str, bytes]], reads_fd: int = -1, on_ready=lambda: None) -> int:
    items = [(m, d) for m, d in items if m and m not in _SKIP_TYPES]
    if not items:
        return 2
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    disp = os.environ.get("WAYLAND_DISPLAY", "wayland-0")
    path = disp if disp.startswith("/") else str(Path(runtime) / disp)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
    sock.connect(path)
    w = _Wire(sock)
    registry = w.new_id()
    w.send(_DISPLAY_ID, 1, struct.pack("=I", registry))  # wl_display.get_registry
    sync_cb = w.new_id()
    w.send(_DISPLAY_ID, 0, struct.pack("=I", sync_cb))  # wl_display.sync
    globals_: dict[str, tuple[int, int]] = {}
    done = False
    while not done:
        for obj, op, payload in w.read_events():
            if obj == registry and op == 0:
                (name,) = struct.unpack_from("=I", payload, 0)
                iface, off = _parse_str(payload, 4)
                (ver,) = struct.unpack_from("=I", payload, off)
                globals_.setdefault(iface, (name, ver))
            elif obj == sync_cb and op == 0:
                done = True
            elif obj == _DISPLAY_ID and op == 0:
                raise RuntimeError("Wayland protokol hatası.")
    manager_name = next((m for m in _MANAGERS if m in globals_), "")
    if not manager_name or "wl_seat" not in globals_:
        return 3

    def bind(iface: str, version: int) -> int:
        name, _ver = globals_[iface]
        oid = w.new_id()
        w.send(registry, 0, struct.pack("=I", name) + _str(iface) + struct.pack("=II", version, oid))
        return oid

    manager = bind(manager_name, 1)
    seat = bind("wl_seat", 1)
    source = w.new_id()
    w.send(manager, 0, struct.pack("=I", source))  # create_data_source
    by_type = {}
    for mime, data in items:
        if mime not in by_type:
            by_type[mime] = data
            w.send(source, 0, _str(mime))  # offer
    device = w.new_id()
    w.send(manager, 1, struct.pack("=II", device, seat))  # get_data_device
    w.send(device, 0, struct.pack("=I", source))  # set_selection
    ready_cb = w.new_id()
    w.send(_DISPLAY_ID, 0, struct.pack("=I", ready_cb))  # wl_display.sync: the selection is in place once this answers
    while True:
        for obj, op, payload in w.read_events():
            if obj == ready_cb and op == 0:
                on_ready()
            elif obj == source and op == 0:  # send(mime_type, fd)
                mime, _ = _parse_str(payload, 0)
                fd = w.fds.pop(0) if w.fds else -1
                if fd >= 0:
                    try:
                        data = by_type.get(mime, b"")
                        view = memoryview(data)
                        while view:
                            n = os.write(fd, view)
                            view = view[n:]
                    except OSError:
                        pass
                    finally:
                        os.close(fd)
                    if reads_fd >= 0 and "passwordmanagerhint" not in mime.casefold():
                        try:
                            os.write(reads_fd, b".")
                        except OSError:
                            reads_fd = -1  # nobody is waiting any more
            elif obj == source and op == 1:  # cancelled: someone else owns the clipboard now
                return 0
            elif obj == device and op == 0:
                # data_offer(new_id): another client's offer; we never read it, just let it be.
                pass
            elif obj == _DISPLAY_ID and op == 0:
                return 4
        for fd in w.fds:  # fds from events we do not handle (offers) must not leak
            try:
                os.close(fd)
            except OSError:
                pass
        w.fds.clear()


def encode_payload(items: list[tuple[str, bytes]]) -> bytes:
    head = json.dumps({"types": [[m, len(d)] for m, d in items]}).encode()
    return struct.pack(">I", len(head)) + head + b"".join(d for _m, d in items)


def decode_payload(raw: bytes) -> list[tuple[str, bytes]]:
    (n,) = struct.unpack_from(">I", raw, 0)
    head = json.loads(raw[4:4 + n])
    off = 4 + n
    out = []
    for mime, length in head["types"]:
        out.append((str(mime), raw[off: off + int(length)]))
        off += int(length)
    return out


def main() -> int:
    raw = sys.stdin.buffer.read(MAX_TOTAL + 65536)
    try:
        items = decode_payload(raw)
    except (ValueError, KeyError, struct.error):
        return 2
    if not any(mime and mime not in _SKIP_TYPES for mime, _data in items):
        return 2
    reads_fd = int(sys.argv[2]) if len(sys.argv) == 3 and sys.argv[1] == "--reads-fd" else -1
    ready_read, ready_write = os.pipe()
    if os.fork() != 0:  # The parent returns once the child really owns the clipboard; the child keeps the selection.
        os.close(ready_write)
        return 0 if os.read(ready_read, 1) else 1
    os.close(ready_read)
    os.setsid()

    def on_ready() -> None:
        os.write(ready_write, b".")
        os.close(ready_write)

    try:
        return serve(items, reads_fd, on_ready)
    except (OSError, RuntimeError, ConnectionError):
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

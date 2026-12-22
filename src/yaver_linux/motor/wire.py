"""One open line to the model for a whole task: a small WebSocket client (RFC 6455, text only) on the standard library."""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import ssl
import struct
import threading

_LIMIT = 16 * 1024 * 1024


class WireClosed(ConnectionError):
    pass


class Waiting:
    """The line of the last task, held a moment for the next one: opening another takes about half a second. Nothing is sent on it
    meanwhile, and it only serves the same key again."""

    def __init__(self, hold_s: float = 40.0):
        self.hold_s = hold_s
        self._lock = threading.Lock()
        self._held: tuple[Wire, str] | None = None

    def keep(self, wire: Wire, key: str) -> None:
        with self._lock:
            old, self._held = self._held, (wire, key)
        if old is not None:
            old[0].close()
        timer = threading.Timer(self.hold_s, self._drop, (wire,))
        timer.daemon = True
        timer.start()

    def _drop(self, wire: Wire) -> None:
        with self._lock:
            if self._held is None or self._held[0] is not wire:
                return
            self._held = None
        wire.close()

    def take(self, key: str) -> Wire | None:
        with self._lock:
            held, self._held = self._held, None
        if held is None or held[1] == key:
            return held and held[0]
        held[0].close()
        return None


class Wire:
    """Same life as an HTTP connection: `sock` and close() let another thread end it."""

    def __init__(self, host: str, path: str, headers: dict[str, str], *, timeout: float = 60, factory=http.client.HTTPSConnection):
        self._http = factory(host, timeout=timeout, context=ssl.create_default_context())
        key = base64.b64encode(os.urandom(16)).decode()
        self._http.request("GET", path, headers={**headers, "Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Key": key,
                                                 "Sec-WebSocket-Version": "13"})
        # http.client gives the socket to the answer; both ends are kept so that nothing read ahead is lost.
        self.sock = self._http.sock
        self.answer = self._http.getresponse()
        self.status = self.answer.status
        if self.status != 101:
            return
        want = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        if self.answer.getheader("Sec-WebSocket-Accept") != want:
            self.close()
            raise WireClosed("sunucu WebSocket el sıkışmasını tamamlamadı")
        self._in = self.answer.fp

    def _frame(self, kind: int, data: bytes) -> None:
        n, mask = len(data), os.urandom(4)
        size = bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack("!H", n) if n < 65536 else bytes([0x80 | 127]) + struct.pack("!Q", n)
        whole = int.from_bytes(data, "big") ^ int.from_bytes((mask * (n // 4 + 1))[:n], "big") if n else 0
        self.sock.sendall(bytes([0x80 | kind]) + size + mask + whole.to_bytes(n, "big"))

    def send(self, message: dict) -> None:
        self._frame(1, json.dumps(message, ensure_ascii=False).encode())

    def _exactly(self, n: int) -> bytes:
        data = self._in.read(n) if n else b""
        if len(data) != n:
            raise WireClosed("bağlantı kapandı")
        return data

    def receive(self) -> dict:
        """The next message. Raises when the line is closed."""
        whole = b""
        while True:
            head = self._exactly(2)
            last, kind, n = head[0] & 0x80, head[0] & 15, head[1] & 127
            if n >= 126:
                n = struct.unpack("!H" if n == 126 else "!Q", self._exactly(2 if n == 126 else 8))[0]
            if head[1] & 0x80 or n + len(whole) > _LIMIT:
                raise WireClosed("geçersiz WebSocket çerçevesi")
            data = self._exactly(n)
            if kind == 8:
                raise WireClosed("sunucu bağlantıyı kapattı")
            if kind == 9:
                self._frame(10, data)
            elif kind in (0, 1, 2):
                whole += data
                if last:
                    return json.loads(whole)

    def close(self) -> None:
        for end in (self.answer if hasattr(self, "answer") else None, self._http):
            try:
                if end is not None:
                    end.close()
            except OSError:
                pass
        try:
            if self.sock is not None:
                self.sock.close()
        except OSError:
            pass

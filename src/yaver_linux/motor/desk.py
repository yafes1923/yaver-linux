"""The real desktop behind the engine: reading is local, everything that acts goes through Yaver's tool gate."""
from __future__ import annotations

import threading
import time
from typing import Any

from .world import Reading

_CELL, _CELL_DELTA, _CELLS = 8, 6.0, 3  # of the 480x270 change channel; a blinking caret touches at most two cells
_QUIET_S, _SETTLE_S = .06, .45


def moved_cells(a: bytes, b: bytes, size: tuple[int, int]) -> int:
    import numpy as np
    w, h = size
    cw, ch = w // _CELL, h // _CELL
    diff = np.abs(np.frombuffer(a, np.uint8).reshape(h, w).astype(np.int16) - np.frombuffer(b, np.uint8).reshape(h, w))
    return int((diff[:ch * _CELL, :cw * _CELL].reshape(ch, _CELL, cw, _CELL).mean(axis=(1, 3)) >= _CELL_DELTA).sum())


class GateDesk:
    def __init__(self, backend, mcp, turn_token: int, cancel: threading.Event | None = None):
        self.backend, self.mcp, self.token = backend, mcp, turn_token
        self.cancel = cancel or threading.Event()
        self._words = backend._user_words
        self.spent: dict[str, float] = {"read": 0.0, "act": 0.0, "wait": 0.0}

    def _timed(self, kind: str, started: float) -> None:
        self.spent[kind] += time.monotonic() - started

    def read(self) -> Reading:
        """Empty lines when this window may not be read: a password window, or a tab that does not belong to the task."""
        started = time.monotonic()
        try:
            window = (self.backend.focused_window(fresh=True) or {}).get("window") or {}
            app, number = str(window.get("app_id") or window.get("wm_class") or ""), int(window.get("window_id") or 0)
            if not number:
                return Reading()
            lines = []
            for raw in self.backend.visible_text(app_id=app, window_id=number, limit=20_000, cancel_event=self.cancel):
                place, _, text = raw.partition(" ")
                x, comma, y = place.partition(",")
                if comma and text:
                    lines.append((int(x), int(y), text))
            title = str(window.get("title") or "") if lines else ""
            self._check("\n".join([title, *(text for _x, _y, text in lines)]))
            return Reading(number, app, title, tuple(lines))
        finally:
            self._timed("read", started)

    def _check(self, text: str) -> None:
        # The engine reads the screen without a tool call, so it reports orders found in outside text itself.
        from ..agent.contracts import detect_runtime_prompt_injection
        if text and detect_runtime_prompt_injection(text):
            self.mcp._note_injection("motor.read")

    def _call(self, capability: str, params: dict[str, Any]) -> dict[str, Any]:
        started = time.monotonic()
        try:
            if capability == "desktop.capture_screen":
                return self.mcp.call_tool(capability, params, turn_token=self.token)
            with self.backend.without_after_image():
                return self.mcp.call_tool(capability, params, turn_token=self.token)
        finally:
            self._timed("act", started)

    def act(self, capability: str, params: dict[str, Any]) -> tuple[bool, str]:
        result = self._call(capability, params)
        text = "\n".join(str(c.get("text") or "") for c in result.get("content") or [] if c.get("type") == "text")
        return not (result.get("isError") or result.get("ok") is False), text or str(result.get("error") or "")

    def picture(self) -> tuple[str, str] | None:
        result = self._call("desktop.capture_screen", {})
        return next(((c["mimeType"], c["data"]) for c in result.get("content") or [] if c.get("type") == "image"), None)

    def _stream(self):
        return self.backend._change_stream()

    def mark(self) -> tuple[int, bytes] | None:
        stream = self._stream()
        frame = stream.latest_change(wait_timeout_s=.3) if stream is not None else None
        return (frame[0], frame[2]) if frame else None

    def changed(self, mark, timeout_s: float) -> bool:
        """Something visible differs from the mark; returns once it is quiet again. Unknown counts as changed."""
        started = time.monotonic()
        try:
            stream = self._stream()
            if stream is None or mark is None:
                self.cancel.wait(min(.3, timeout_s))
                return True
            seq, base = mark
            size, end = stream.change_size, started + timeout_s
            while (left := end - time.monotonic()) > 0 and not self.cancel.is_set():
                frame = stream.latest_change(wait_after_seq=seq, wait_timeout_s=left, cancel=self.cancel)
                if frame is None:
                    return False
                seq = frame[0]
                if moved_cells(base, frame[2], size) < _CELLS:
                    continue
                latest, quiet_from, limit = frame[2], time.monotonic(), time.monotonic() + _SETTLE_S
                while (now := time.monotonic()) < min(limit, quiet_from + _QUIET_S):
                    nxt = stream.latest_change(wait_after_seq=seq, wait_timeout_s=min(limit, quiet_from + _QUIET_S) - now,
                                               cancel=self.cancel)
                    if nxt is None:
                        break
                    seq = nxt[0]
                    if moved_cells(latest, nxt[2], size) >= _CELLS:
                        quiet_from = time.monotonic()
                    latest = nxt[2]
                return True
            return False
        finally:
            self._timed("wait", started)

    def stopped(self) -> str:
        if self.cancel.is_set():
            return "Görev durduruldu."
        marker = getattr(self.backend.portal_input, "presence_marker", None)
        if getattr(marker, "taken_over", False) is True:
            return "Kullanıcı fareyi veya klavyeyi devraldı."
        if self.backend._user_words != self._words:
            return "Kullanıcı yeni bir şey yazdı."
        return ""

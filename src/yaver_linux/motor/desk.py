"""The real desktop behind the engine: reading is local, everything that acts goes through Yaver's tool gate."""
from __future__ import annotations

from difflib import SequenceMatcher
import json
import re
import threading
import time
from typing import Any

from ..agent.tab_ownership import BROWSER_RE
from .controls import frame_named, merged, named, tree_of
from .fields import FIELD_TR, empty_boxes, label_of
from .world import Reading, fold

_CELL, _CELL_DELTA, _CELLS = 8, 6.0, 3  # of the 480x270 change channel; a blinking caret touches at most two cells
_QUIET_S, _SETTLE_S = .06, .45
_PASSING_RE = re.compile(r"(?i)yaz[ıi]yor|typing|[çc]evrim\s*i[çc]i|online|\d{1,2}[:.]\d{2}")


def cells_of(window: dict | None, own: list[dict], screen: tuple[int, int, int, int], size: tuple[int, int]):
    """The cells that belong to the window worked in, without what Yaver itself shows above it: its orb never stands still."""
    import numpy as np
    left, top, width, height = screen
    kx, ky = size[0] / _CELL / max(1, width), size[1] / _CELL / max(1, height)

    def part(bounds, outward: bool):
        x0, y0 = (bounds["x"] - left) * kx, (bounds["y"] - top) * ky
        x1, y1 = x0 + bounds["width"] * kx, y0 + bounds["height"] * ky
        grow = .99 if outward else 0
        return np.s_[max(0, int(y0)):max(0, int(y1 + grow)), max(0, int(x0)):max(0, int(x1 + grow))]

    cells = np.zeros((size[1] // _CELL, size[0] // _CELL), bool)
    cells[part(window["bounds"], True) if window and window.get("bounds") else np.s_[:]] = True
    for other in own:
        cells[part(other["bounds"], True)] = False
    return cells


def moved_cells(a: bytes, b: bytes, size: tuple[int, int], cells=None) -> int:
    import numpy as np
    w, h = size
    cw, ch = w // _CELL, h // _CELL
    diff = np.abs(np.frombuffer(a, np.uint8).reshape(h, w).astype(np.int16) - np.frombuffer(b, np.uint8).reshape(h, w))
    moved = diff[:ch * _CELL, :cw * _CELL].reshape(ch, _CELL, cw, _CELL).mean(axis=(1, 3)) >= _CELL_DELTA
    return int((moved if cells is None else moved & cells).sum())


def _is_yaver(app: str) -> bool:
    return app.casefold().replace("-", "").replace("_", "") in ("yaver", "yaverlinux")


def hint_in(before: list[str], after: list[tuple[int, str]], y: int) -> str:
    """The one short new line close to the pointer. A clock, "yazıyor…" or a line read a little differently is no hint, and two new
    lines do not say which of them it is."""
    new = [text for at, text in after if abs(at - y) <= 75 and len(text) <= 60 and not _PASSING_RE.search(text)
           and not any(SequenceMatcher(None, fold(text), fold(old)).ratio() > .7 for old in before)]
    return new[0] if len(new) == 1 else ""


SHARE_STOPPED = "Ekran paylaşımını veya kontrolü sen durdurdun, burada bıraktım. Sürdürmemi istersen yaz."


def _closed_by_user(answer: dict[str, Any]) -> bool:
    """KDE asked for the screen and got a no: the window is gone and nothing is shared."""
    for part in answer.get("content") or []:
        try:
            told = json.loads(part.get("text") or "")
        except ValueError:
            continue
        if isinstance(told, dict) and told.get("requires_portal_consent") and not told.get("pending"):
            return True
    return False


class GateDesk:
    def __init__(self, backend, mcp, turn_token: int, cancel: threading.Event | None = None):
        self.backend, self.mcp, self.token = backend, mcp, turn_token
        self.cancel = cancel or threading.Event()
        self._words = backend._user_words
        self._front, self._cells = 0, None
        self._share_denied = False
        self._share_refused = ""
        self._shared = False  # the screen was shared for this task: a read may open a lost session again
        self.spent: dict[str, float] = {"read": 0.0, "act": 0.0, "wait": 0.0}

    def _timed(self, kind: str, started: float) -> None:
        self.spent[kind] += time.monotonic() - started

    def read(self) -> Reading:
        """Empty lines when this window may not be read: a password window, or a tab that does not belong to the task."""
        if not self.mcp.turn_open(self.token):
            return Reading()
        started = time.monotonic()
        try:
            if self._shared and not self.stopped():
                self._share()  # KDE's portal service can restart under a task; without a picture no step would ever ask again
            window = (self.backend.focused_window(fresh=True) or {}).get("window") or {}
            app, number = str(window.get("app_id") or window.get("wm_class") or ""), int(window.get("window_id") or 0)
            if not number:
                return Reading()
            if _is_yaver(app):
                return Reading(number, app, "Yaver")  # its own chat is never the place to work in
            left, top = getattr(self.backend.portal_input, "_stream_position", None) or (0, 0)
            self._watch(window, (left, top))
            window, seen = self.backend.visible_lines(app_id=app, window_id=number, cancel_event=self.cancel)
            lines = [(x + w // 2 - left, y + h // 2 - top, text, w) for x, y, w, h, text in seen]
            title = str(window.get("title") or "") if lines else ""
            if lines:
                lines += self._fields(seen, left, top)
                lines = self._controls(window, lines, left, top)
            self._check("\n".join([title, *(" ".join((line[2], *line[4:5])) for line in lines)]))
            return Reading(number, app, title, tuple(lines))
        finally:
            self._timed("read", started)

    def front(self) -> Reading:
        """Who is in front, without reading its words; `lines` holds its frame (x, y, width, height) only."""
        window = (self.backend.focused_window(fresh=True) or {}).get("window") or {}
        app, box = str(window.get("app_id") or window.get("wm_class") or ""), window.get("bounds") or {}
        if not window.get("window_id") or not box or _is_yaver(app):
            return Reading()
        left, top = getattr(self.backend.portal_input, "_stream_position", None) or (0, 0)
        return Reading(int(window["window_id"]), app, str(window.get("title") or ""),
                       ((int(box["x"]) - left, int(box["y"]) - top, int(box["width"]), int(box["height"])),))

    def only_the_user(self) -> str:
        """A permission or password window is in front: it is neither read nor asked about, only the user answers it."""
        from ..agent.portal_dialogs import asks_the_user
        window = (self.backend.focused_window(fresh=True) or {}).get("window") or {}
        if asks_the_user(str(window.get("app_id") or window.get("wm_class") or ""), str(window.get("title") or "")):
            return "Ekranda bir izin veya parola penceresi açık. Onu yalnız sen yanıtlayabilirsin; yanıtladıktan sonra devam etmemi söyle."
        return ""

    def glance(self, front: Reading, x: int, y: int, width: int, height: int = 48) -> list[tuple]:
        """The words around one point of the front window, under the same rules as a whole reading."""
        if not self.mcp.turn_open(self.token):
            return []
        started = time.monotonic()
        try:
            left, top = getattr(self.backend.portal_input, "_stream_position", None) or (0, 0)
            self._watch({"window_id": front.window, "bounds": dict(zip(("x", "y", "width", "height"),
                        (front.lines[0][0] + left, front.lines[0][1] + top, *front.lines[0][2:])))}, (left, top))
            wide = max(120, width + 80)
            window, seen = self.backend.visible_lines(app_id=front.app, window_id=front.window, cancel_event=self.cancel,
                                                      only=(x + left - wide // 2, y + top - height // 2, wide, height))
            if str(window.get("title") or "") != front.title:
                return []
            self._check("\n".join(line[4] for line in seen))
            return [(lx + w // 2 - left, ly + h // 2 - top, text, w) for lx, ly, w, h, text in seen]
        finally:
            self._timed("read", started)

    def _fields(self, seen, left: int, top: int) -> list[tuple]:
        look = self.backend._look
        if look is None:
            return []
        (x0, y0, w, h), (sx, sy) = look.crop, look.scale
        ox, oy = look.origin[0] + x0 / sx, look.origin[1] + y0 / sy
        words = [(int((x - ox) * sx), int((y - oy) * sy), int(ww * sx), int(hh * sy)) for x, y, ww, hh, _text in seen]
        boxes = [(round(ox + x / sx), round(oy + y / sy), round(bw / sx), round(bh / sy))
                 for x, y, bw, bh in empty_boxes(look.frame[y0:y0 + h, x0:x0 + w], words)]
        labels = [label_of(box, seen) for box in boxes]
        return [(x + w // 2 - left, y + h // 2 - top, FIELD_TR, w, label, label) for (x, y, w, h), label in zip(boxes, labels)]

    def _controls(self, window: dict[str, Any], lines: list[tuple], left: int, top: int) -> list[tuple]:
        box = window.get("bounds") or {}
        if box:
            lines = frame_named(lines, (box["x"] - left, box["y"] - top, box["width"], box["height"]))
        try:
            size, found = tree_of(self.backend.atspi_bridge, window, self.cancel)
            return merged(lines, (box["x"] - left, box["y"] - top, box["width"], box["height"]), size, found) if found else lines
        except Exception:
            return lines  # the words on the screen are enough to go on

    def named(self, front: Reading, words: str) -> tuple | None:
        """Where the program says its one control with this name is, without reading the page. A page in a browser is not asked."""
        if BROWSER_RE.search(front.app) or not self.mcp.turn_open(self.token):
            return None
        started = time.monotonic()
        try:
            window = (self.backend.focused_window(fresh=True) or {}).get("window") or {}
            if int(window.get("window_id") or 0) != front.window:
                return None
            size, found = tree_of(self.backend.atspi_bridge, window, self.cancel)
            return named(front.lines[0], size, found, words) if found else None
        except Exception:
            return None
        finally:
            self._timed("read", started)

    def _watch(self, window: dict[str, Any], corner: tuple[int, int]) -> None:
        """From now on a change means: in this window."""
        stream = self._stream()
        size = getattr(self.backend.portal_input, "_stream_size", None)
        self._front, self._cells = int(window.get("window_id") or 0), None
        if stream is None or not size:
            return
        listed, rows = self.backend._list_windows_raw(cancel_event=self.cancel)
        height = next((w.get("stacking", -1) for w in rows if w.get("window_id") == self._front), None) if listed else None
        own = [w for w in rows if _is_yaver(str(w.get("app_id") or "")) and w.get("bounds") and w.get("window_id") != self._front
               and not (w.get("minimized") or w.get("hidden") or w.get("kwin_hidden"))
               and w.get("stacking", -1) > height] if height is not None else []
        self._cells = cells_of(window, own, (*corner, *size), stream.change_size)

    def _other_window(self) -> bool:
        now = (self.backend.focused_window(fresh=True) or {}).get("window") or {}
        return bool(self._front and now.get("window_id") and now.get("window_id") != self._front)

    def show(self, at: tuple[int, int, int], text: str, seconds: float, app: str) -> tuple[bool, str]:
        """A frame around that place with the sentence, until it was read or heard. Presses nothing and needs no shared screen."""
        left, top = getattr(self.backend.portal_input, "_stream_position", None) or (0, 0)
        x, y, width = at
        width = max(28, width)
        with self.backend.guiding(seconds, self._spoken):
            return self._said(self._call("desktop.show_step", {
                "message_tr": text[:240], "target_name": text[:60], "app_id": app,
                "region": [max(0, x + left - width // 2 - 4), max(0, y + top - 15), width + 8, 30]}))

    def label_at(self, now: Reading, x: int, y: int) -> str:
        """The program's own name for what is at this point, from its accessibility tree."""
        window = (self.backend.focused_window(fresh=True) or {}).get("window") or {}
        box = window.get("bounds") or {}
        if window.get("window_id") != now.window or not box:
            return ""
        left, top = getattr(self.backend.portal_input, "_stream_position", None) or (0, 0)
        try:
            return self.backend.atspi_bridge.label_at(now.app, str(window.get("title") or ""), x + left - box["x"], y + top - box["y"],
                                                      frame=(box["width"], box["height"]), cancel_event=self.cancel)
        except Exception:
            return ""  # no answer is no proof; the caller goes on with the other signs

    def hint_at(self, now: Reading, x: int, y: int) -> str:
        """The words that appear when the pointer rests there. Presses nothing."""
        front = self.front()
        if front.window != now.window:
            return ""
        before, seen = [line[2] for line in self.glance(front, x, y, 420, 150)], getattr(self.backend, "_shown", None)
        if not self.act("desktop.hover", {"x": x, "y": y, "wait_ms": 750, "capture_change": False, "app_id": now.app, "window_id": now.window})[0]:
            return ""
        after = [(line[1], line[2]) for line in self.glance(front, x, y, 420, 150)]
        self.backend._shown = seen  # the press is still compared with what was there before the pointer came
        hint = hint_in(before, after, y)
        if hint:
            self.backend.note_hint(now.window, x, y, hint)  # the gate asks for the name of a sign, and only the host may tell it
        return hint

    def _spoken(self) -> bool:
        """The voice is still busy with it."""
        return bool(getattr(self.backend, "speech_busy", lambda: False)())

    def while_writing(self) -> None:
        """The user went to Yaver's window in the middle of a tour, probably to say something: it waits and does not take the focus back."""
        end = time.monotonic() + 45
        while time.monotonic() < end and not self.stopped():
            window = (self.backend.focused_window(fresh=True) or {}).get("window") or {}
            if not _is_yaver(str(window.get("app_id") or window.get("wm_class") or "")):
                return
            self.cancel.wait(.15)

    def rest(self, seconds: float) -> None:
        started = time.monotonic()
        while (spent := time.monotonic() - started) < seconds or (self._spoken() and spent < seconds + 25):
            if self.stopped():
                return
            self.cancel.wait(.05)

    def windows(self) -> list[tuple[int, str, str]]:
        """The titles as every tool gives them: a tab outside the task is not named."""
        if not self.mcp.turn_open(self.token):
            return []
        rows = self.backend.list_windows(limit=30, internal=True)
        rows = self.backend._veil_titles(rows).get("windows") or []
        rows = sorted(rows, key=lambda w: -int(w.get("stacking") or 0))  # the topmost first
        rows = [(int(w.get("window_id") or 0), str(w.get("app_id") or w.get("wm_class") or ""), str(w.get("title") or "")) for w in rows]
        rows = [row for row in rows if row[0] and not _is_yaver(row[1])]
        self._check("\n".join(row[2] for row in rows))
        return rows

    def observed(self, world) -> None:
        """The look after the last input, for the turn's own record: without one an input counts as not checked."""
        from ..agent.runtime import RuntimeToolRecord
        import uuid
        now = world.reading
        if now.lines:
            self.mcp._record_tool(RuntimeToolRecord(
                call_id=f"motor-{uuid.uuid4().hex[:8]}", capability="desktop.get_app_state", tool_name="motor.read", namespace="motor",
                ok=True, summary_tr=f"Ekran okundu ({len(now.lines)} satır)", elapsed_ms=0, verified=True,
                data={"ok": True, "window_id": now.window, "app_id": now.app}),
                conversation_id=self.mcp._conversation_id, turn_id=self.mcp._turn_id)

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

    def refused(self) -> str:
        if self._share_denied:
            return "user"
        records = self.mcp.turn_records
        last = records[-1] if records else None
        if last is None:
            return ""
        if not last.denied:
            return "policy" if not getattr(last, "ok", True) and self._forbidden() else ""
        source = str((last.data or {}).get("denial_source") or "")
        return "user" if source in ("", "user_rejected") else "policy" if source in ("yaver_policy", "os_security") else ""

    def _forbidden(self) -> bool:
        """The gate let the step pass and the tool itself stopped, because no input may go to the window in front."""
        from ..agent.portal_dialogs import input_block_reason
        window = (self.backend.focused_window(fresh=True) or {}).get("window") or {}
        return input_block_reason(str(window.get("app_id") or window.get("wm_class") or ""), str(window.get("title") or "")) is not None

    def _stopped_sharing(self) -> bool:
        return getattr(self.backend.portal_session, "control_revoked", False) is True

    def _share(self) -> tuple[bool, str]:
        """Screen sharing starts with the first step that needs it, through the gate; a task without the screen never starts it."""
        portal = self.backend.portal_session
        if getattr(portal, "active", False) and getattr(portal, "control_active", False):
            self._shared = True
            return True, ""
        if self._stopped_sharing():
            self._share_denied, self._share_refused = True, SHARE_STOPPED
        if not self._share_refused:
            answer = self._call("desktop.screen_share_start", {})
            shared, why = self._said(answer)
            if shared:
                self._shared = True
                return True, ""
            self._share_denied = self.refused() == "user" or _closed_by_user(answer) or self._stopped_sharing()
            self._share_refused = why or "Ekran paylaşımı başlatılamadı."  # KDE is not asked again in this task
        return False, self._share_refused

    @staticmethod
    def _said(result: dict[str, Any]) -> tuple[bool, str]:
        text = "\n".join(str(c.get("text") or "") for c in result.get("content") or [] if c.get("type") == "text")
        ok = not (result.get("isError") or result.get("ok") is False)
        if not ok and text.startswith("{"):
            try:  # one sentence for the model, not the whole record
                told = json.loads(text)
                text = re.sub(r"^\w+(?:Error|Exception): ", "", str(told.get("message") or told.get("summary") or "")) or text
            except (ValueError, AttributeError):
                pass
        elif not ok:
            text = re.sub(r"\s*:?\s*\{\s*\".*", "", text, flags=re.S) or text  # a sentence with a record behind it
        return ok, text or str(result.get("error") or "")

    def act(self, capability: str, params: dict[str, Any]) -> tuple[bool, str]:
        shared, why = self._share()
        return self._said(self._call(capability, params)) if shared else (False, why)

    def picture(self) -> tuple[str, str] | None:
        if not self._share()[0]:
            return None
        result = self._call("desktop.capture_screen", {})
        return next(((c["mimeType"], c["data"]) for c in result.get("content") or [] if c.get("type") == "image"), None)

    def _stream(self):
        return self.backend._change_stream()

    def drawn(self, last: tuple[int, bytes] | None, timeout_s: float) -> tuple[tuple[int, bytes] | None, bool]:
        """(the next frame or the same one, whether much of the screen differs: a window came or went)."""
        after = last[0] if last else None
        stream, end = self._stream(), time.monotonic() + timeout_s
        while not self.stopped() and time.monotonic() < end:
            frame = stream.latest_change(wait_after_seq=after, wait_timeout_s=.25, cancel=self.cancel) if stream is not None else None
            if frame is not None:
                return (frame[0], frame[2]), last is None or moved_cells(last[1], frame[2], stream.change_size) >= 3 * _CELLS
            if stream is None:
                self.cancel.wait(.25)
        return last, stream is None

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
                    break
                seq = frame[0]
                if moved_cells(base, frame[2], size, self._cells) < _CELLS:
                    continue
                latest, quiet_from, limit = frame[2], time.monotonic(), time.monotonic() + _SETTLE_S
                while (now := time.monotonic()) < min(limit, quiet_from + _QUIET_S):
                    nxt = stream.latest_change(wait_after_seq=seq, wait_timeout_s=min(limit, quiet_from + _QUIET_S) - now,
                                               cancel=self.cancel)
                    if nxt is None:
                        break
                    seq = nxt[0]
                    if moved_cells(latest, nxt[2], size, self._cells) >= _CELLS:
                        quiet_from = time.monotonic()
                    latest = nxt[2]
                return True
            return self._other_window()  # a dialog or another program came to the front
        finally:
            self._timed("wait", started)

    def _moved(self, mark, least: int) -> bool:
        stream = self._stream()
        frame = stream.latest_change() if stream is not None and mark is not None else None
        return frame is not None and moved_cells(mark[1], frame[2], stream.change_size, self._cells) >= least

    def stirred(self, mark) -> bool:
        """Even the smallest change since the mark: a short word moves less than `changed` asks for."""
        return self._moved(mark, 1)

    def differs(self, mark) -> bool:
        """The window is not as it was at the mark, now and without waiting: what was read then may stand elsewhere."""
        return self._moved(mark, _CELLS) or self._other_window()

    def spread(self, mark) -> int:
        """How many pixels from top to bottom changed since the mark: one line, or a whole page that is now selected."""
        import numpy as np
        stream = self._stream()
        frame = stream.latest_change() if stream is not None and mark is not None else None
        size = getattr(self.backend.portal_input, "_stream_size", None)
        if frame is None or not size:
            return 0
        w, h = stream.change_size
        old, new = (np.frombuffer(d, np.uint8).reshape(h, w).astype(np.int16) for d in (mark[1], frame[2]))
        rows = np.flatnonzero((np.abs(new - old) > 12).sum(axis=1) >= 2)
        return round((rows[-1] - rows[0] + 1) * size[1] / h) if len(rows) else 0

    def written(self, front: Reading, mark) -> list[str]:
        """The lines that stand now where something changed since the mark: what a field really holds after typing."""
        import numpy as np
        stream = self._stream()
        frame = stream.latest_change() if stream is not None and mark is not None and front.lines else None
        size = getattr(self.backend.portal_input, "_stream_size", None)
        if frame is None or not size:
            return []
        w, h = stream.change_size
        old, new = (np.frombuffer(d, np.uint8).reshape(h, w).astype(np.int16) for d in (mark[1], frame[2]))
        rows, cols = np.nonzero(np.abs(new - old) > 12)
        if not len(rows):
            return []
        kx, ky = size[0] / w, size[1] / h
        x0, x1, y0, y1 = cols.min() * kx, (cols.max() + 1) * kx, rows.min() * ky, (rows.max() + 1) * ky
        if y1 - y0 > 400:
            return []  # more than a field changed
        return [line[2] for line in self.glance(front, int((x0 + x1) / 2), int((y0 + y1) / 2), int(x1 - x0) + 160, int(y1 - y0) + 24)]

    def spot(self, x: int, y: int) -> tuple[int, int]:
        return self.backend._to_logical_xy(x, y, "image")

    def settled(self) -> None:
        """After a window came to the front: nothing may have moved, or it still fades in."""
        self.changed(self.mark(), .25)

    def stopped(self) -> str:
        if self.cancel.is_set():
            return "Görev durduruldu."
        if not self.mcp.turn_open(self.token):
            return "Tur sona erdi veya çalışma modu değişti; ekrana dokunulmuyor."
        marker = getattr(self.backend.portal_input, "presence_marker", None)
        if getattr(marker, "taken_over", False) is True:
            return "Kullanıcı fareyi veya klavyeyi devraldı."
        if self._shared and self._stopped_sharing():
            return SHARE_STOPPED
        if self.backend._user_words != self._words:
            return "Kullanıcı yeni bir şey yazdı."
        return ""

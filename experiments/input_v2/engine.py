"""Experiment only. The host owns the authorized session, MCP and policy callbacks."""
import io
import os
import time
import uuid

from PIL import Image
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.safety_constitution import assess_step_constitution
from yaver_linux.security import Mode

from .probe import APP, TITLE, Probe


def valid(window, pid, wid):
    return (pid != os.getpid() and pid > 1 and window.get("pid") == pid
            and window.get("window_id") == wid and type(wid) is int and wid > 0
            and window.get("app_id") == window.get("wm_class") == APP
            and window.get("title") == TITLE and window.get("focused") is True
            and window.get("hidden") is False and window.get("client_type") == "wayland"
            and not window.get("minimized"))


def panel_color(raw, size, point):
    with Image.open(io.BytesIO(raw)) as image:
        x, y = (round(v * pixels / logical) for v, pixels, logical in zip(point, image.size, size))
        if not (8 <= x < image.width - 8 and 8 <= y < image.height - 8):
            raise ValueError("panel outside stream")
        low, high = image.crop((x-8, y-8, x+8, y+8)).convert("L").getextrema()
        return True if low > 230 else False if high < 25 else None


class LabEngine(DesktopBackendAdapter):
    """One bound test window. Construct and dispose on the same worker thread."""

    def __init__(self, host, pid, wid):
        if not callable(host._input_allowed) or not host._input_allowed():
            raise PermissionError("host authorization missing")
        super().__init__(portal_session=host.portal_session, portal_input=host.portal_input,
                         input_allowed=host._input_allowed, screen_allowed=host._screen_allowed,
                         enable_mcp=False)
        self.host = host
        self.set_invalidation_callback(host._notify_desktop_mutation)
        self.authorize_focus()
        self.probe = Probe(pid)
        try:
            first = self.probe.read()
            current = host.focused_window(fresh=True).get("window") or {}
            self.authorize_focus()
            if not valid(current, pid, wid) or not first or first != self.probe.read():
                raise PermissionError("unstable focus during bind")
            self.identity = uuid.UUID(first[0])
            self.bounds = dict(current["bounds"])
            self.geometry = first[1:]
            if [round(x) for x in self.geometry] != [self.bounds[k] for k in ("x", "y", "width", "height")]:
                raise PermissionError(("geometry mismatch", first[1:], self.bounds))
            self.wid = wid
        except BaseException:
            self.probe.close()
            raise

    def close(self):
        self.probe.close()
        self.clear_raw_frame_cache()

    def _call_mcp_json(self, tool_name, arguments, *, cancel_event=None):
        return self.host._call_mcp_json(tool_name, arguments, cancel_event=cancel_event)

    def authorize_focus(self):
        # The local read must respect the same tool boundary as V1.
        config = self.host.build_mcp_config(enabled=self.host.enable_mcp)
        if not (self._input_allowed() and config.enabled and config.is_tool_permitted("focused_window")):
            raise PermissionError("focus read disabled")
        verdict = assess_step_constitution(f"mcp.{config.name}.focused_window", {}, mode=Mode.ROOT)
        if verdict.decision != "allow":
            raise PermissionError("focus read not authorized")

    def focused_window(self, *, cancel_event=None, fresh=False):
        # No stale-data fallback, including when a caller allows caching.
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("cancelled")
        self.authorize_focus()
        receipt = self.probe.read()
        if (not receipt or uuid.UUID(receipt[0]) != self.identity
                or receipt[1:] != self.geometry):
            raise PermissionError("focus, identity or geometry changed")
        return dict(ok=True, verified=True, backend="lab_kwin", window=dict(
            pid=self.probe.pid, window_id=self.wid, title=TITLE, app_id=APP, wm_class=APP,
            focused=True, hidden=False, client_type="wayland", bounds=self.bounds.copy()))

    def move(self, x, y, cancel):
        # Motion only. No tooltip wait. Dispatch is not a delivery receipt.
        def send(portal):
            portal.move_pointer_absolute(x, y, target_app=APP)
            return dict(ok=True, verified=False, input_dispatched=True)
        return self._run_portal_input(send, app_id=APP, window_id=self.wid,
                                      cancel_event=cancel, coordinates=True)

    def wait_panel(self, base, point, white, cancel):
        deadline = time.monotonic() + 2.5
        seq = base["frame_seq"]
        while not cancel.is_set() and time.monotonic() < deadline:
            frame = self._acquire_authorized_raw_frame(wait_after_seq=seq, cancel_event=cancel)
            if not frame.get("ok") or any(frame[k] != base[k] for k in ("generation", "logical_size", "monitor_pos")):
                break
            if frame["frame_seq"] <= seq:
                continue
            seq = frame["frame_seq"]
            if (cancel.is_set() or not self._screen_allowed() or not self.portal_session.active
                    or self.portal_session.generation != base["generation"]):
                break
            if panel_color(frame["raw_bytes"], base["logical_size"], point) is white:
                return dict(ok=True, verified=True, frame_seq=seq)
        return dict(ok=False, verified=False)

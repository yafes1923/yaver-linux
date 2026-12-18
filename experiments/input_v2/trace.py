"""Inclusive worker spans. No arguments, pixels or text are recorded."""
import sys
import time
from collections import defaultdict


class Trace:
    def start(self):
        self.started = {}
        self.totals = defaultdict(float)
        self.calls = defaultdict(int)
        self.original = sys.getprofile()
        sys.setprofile(self.profile)

    def stop(self):
        sys.setprofile(self.original)
        return {key: [self.calls[key], round(value/1e6, 3)] for key, value in self.totals.items()}

    def profile(self, frame, event, arg):
        name = frame.f_code.co_name
        if event.startswith("c_"):
            if arg.__name__ == "call" and name in ("move_pointer_absolute", "set_pointer_button", "send_shortcut"):
                name = "dbus." + name
            elif arg.__name__ == "sleep":
                name = "sleep"
            else:
                return
        elif name == "latest_frame" and frame.f_code.co_filename.endswith("/actions/portal.py"):
            name = "pipewire.buffer"
        elif name == "call_tool":
            name = "mcp." + str(frame.f_locals.get("tool_name", "tool"))
        elif name == "read" and frame.f_code.co_filename.endswith("/input_v2/probe.py"):
            name = "kwin.read"
        elif name not in ("_guard_input_target", "_ensure_target_focused", "detect_active_fullscreen_game",
                          "assess_step_constitution", "_guard_target", "frames_visual_diff",
                          "detect_changed_bbox", "_acquire_authorized_raw_frame", "panel_color", "observe"):
            return
        key = id(frame), name
        if event in ("call", "c_call"):
            self.started[key] = time.monotonic_ns()
        elif key in self.started:
            self.totals[name] += time.monotonic_ns() - self.started.pop(key)
            self.calls[name] += 1

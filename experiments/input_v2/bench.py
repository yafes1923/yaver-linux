"""Opt-in lab driver. Requires an already authorized, isolated GUI host."""
import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import psutil

from yaver_linux.agent.portal_input import detect_active_fullscreen_game
from yaver_linux.computer_use import DesktopInputLease
from yaver_linux.safety_constitution import assess_step_constitution
from yaver_linux.security import Mode
from .engine import APP, TITLE, LabEngine, panel_color, valid

clock = time.monotonic_ns


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def resources():
    root = psutil.Process()
    processes = [root, *root.children(recursive=True)]
    cpu, pss = {}, 0
    for proc in processes:
        try:
            cpu[proc.pid] = sum(proc.cpu_times()[:2])
            pss += proc.memory_full_info().pss
        except psutil.Error:
            continue
    return cpu, round(pss / 1048576, 2)


@contextmanager
def fixture():
    parent, child = socket.socketpair(type=socket.SOCK_DGRAM)
    with parent, child:
        target = subprocess.Popen(["/usr/bin/python", str(Path(__file__).with_name("fixture.py")), str(child.fileno())],
                                  env=dict(os.environ, GDK_BACKEND="wayland"), pass_fds=(child.fileno(),))
        try:
            other = subprocess.Popen(["/usr/bin/kdialog", "--title", "Odak Deneyi", "--msgbox", "Yaver V2 test"])
            try:
                yield target, other, parent
            finally:
                other.terminate()
                other.wait(timeout=3)
        finally:
            target.terminate()
            target.wait(timeout=3)


def receive(channel, kind, since, code=None):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        channel.settimeout(max(0.01, deadline - time.monotonic()))
        name, stamp, result = channel.recv(128).decode().split()
        if int(stamp) < since:
            continue
        require(name != "blur", "focus lost")
        if name == kind and (code is None or int(result) == code):
            return int(stamp)
    raise TimeoutError(kind)


def observe(adapter, pid):
    state = adapter.get_app_state(pid=pid, interactive_only=False)
    require(state.get("verified") and state.get("snapshot_id"), "missing AT-SPI snapshot")
    tree = state["state"]
    rows = [n for n in tree["accessibility_tree"] if n.get("name") == "Not alanı"]
    require(len(rows) == 1 and not tree.get("accessibility_tree_partial")
            and not tree.get("accessibility_tree_truncated"), "ambiguous AT-SPI node")
    return state["snapshot_id"], rows[0]


def timed(channel, label, call, kind, verify=None, code=None):
    worker = time.thread_time_ns()
    start = clock()
    result = call()
    end = clock()
    worker = time.thread_time_ns() - worker
    if not result.get("ok"):
        detail = str(result.get("error") or result.get("summary") or "")
        reason = next((k for k in ("iptal", "odak", "oyun", "izin", "kilit", "istemci", "kimlik", "konum", "güvenlik") if k in detail.lower()), "other")
        raise RuntimeError(f"{label} rejected ({reason})")
    stamp = receive(channel, kind, start, code)
    if verify:
        verify(result)
    return dict(worker=worker/1e6, call=(end-start)/1e6, received=(stamp-start)/1e6, confirmed=(clock()-start)/1e6)


def run(host, out, order, cancel, trace=None, *, physical=True):
    def policy(action, args):
        require(not cancel.is_set() and host._input_allowed() and not detect_active_fullscreen_game(),
                "cancelled, mode changed or game active")
        if physical:
            require(host.portal_input.active and host.portal_input._shared_session
                    and host.portal_session.active and host._screen_allowed(), "consent unavailable")
        require(assess_step_constitution("desktop." + action, args, mode=Mode.ROOT).decision == "allow",
                "policy refused")

    policy("get_app_state", {})
    with fixture() as (target, other, channel):
        pid = target.pid
        for _ in range(40):
            windows = host.list_windows(limit=60)["windows"]
            matches = [w for w in windows if w["pid"] == pid and w["app_id"] == APP and w["title"] == TITLE]
            peers = [w for w in windows if w["pid"] == other.pid and "Odak Deneyi" in w["title"]]
            if len(matches) == len(peers) == 1:
                break
            time.sleep(.1)
        require(len(matches) == len(peers) == 1, "fixtures missing")
        wid, peer = matches[0]["window_id"], peers[0]["window_id"]
        bounds = matches[0]["bounds"]
        require((bounds["width"], bounds["height"]) == (480, 248), "unexpected layout")
        def switch(adapter, window_id):
            policy("focus_app", dict(window_id=window_id))
            return adapter.activate_window(window_id=window_id, cancel_event=cancel)
        def check(adapter):
            current = adapter.focused_window(fresh=True)["window"]
            require(target.poll() is None and other.poll() is None and valid(current, pid, wid)
                    and current["bounds"] == bounds, "target changed")
        require(switch(host, wid).get("verified"), "initial focus")
        check(host)
        observe(host, pid)
        if physical:
            # Wayland need not emit a motion event at an unchanged coordinate.
            # Start every series at the point where a completed click leaves us.
            dx, dy = host.portal_input._stream_position or (0, 0)
            origin = dict(x=bounds["x"]-dx+160, y=bounds["y"]-dy+53, app_id=APP)
            policy("hover", origin)
            check(host)
            require(host.portal_hover(**origin, wait_ms=100, capture_change=False,
                                      cancel_event=cancel).get("ok"), "initial pointer position")
        v2 = LabEngine(host, pid, wid)
        white = False
        try:
            for index, engine in enumerate(order):
                adapter = host if engine == 1 else v2
                row = dict(version=engine, index=index)
                check(host)
                require(switch(host, peer).get("verified"), "peer focus")
                require(host.focused_window(fresh=True)["window"]["pid"] == other.pid, "unexpected peer")
                cpu, mem = resources()
                start = clock()
                if trace:
                    trace.start()
                try:
                    row["focus"] = timed(channel, "focus", lambda: switch(adapter, wid), "focus",
                                         lambda r: require(r.get("verified"), "focus unverified"))
                    check(adapter)
                    if physical:
                        dx, dy = host.portal_input._stream_position or (0, 0)
                        x, y = bounds["x"]-dx, bounds["y"]-dy
                        def move():
                            policy("hover", dict(app_id=APP, x=x+230, y=y+53))
                            if engine == 2:
                                return v2.move(x+230, y+53, cancel)
                            return host.portal_hover(x=x+230, y=y+53, app_id=APP, wait_ms=100,
                                                     capture_change=False, cancel_event=cancel)
                        row["move"] = timed(channel, "move", move, "move")
                        check(adapter)
                        def click():
                            args = dict(x=x+160, y=y+53, app_id=APP, window_id=wid)
                            policy("click", args)
                            return adapter.portal_click(**args, cancel_event=cancel)
                        def verify_click(_):
                            require("focused" in observe(adapter, pid)[1]["states"], "entry not focused")
                        row["click"] = timed(channel, "click", click, "click", verify_click)
                    check(adapter)
                    snap, node = observe(adapter, pid)
                    code = index % 2 + 1
                    def write():
                        args = dict(app_id=APP, snapshot_id=snap, element_index=node["index"],
                                    value=("Kuzey", "Deniz")[code-1])
                        policy("set_value", args)
                        with DesktopInputLease():
                            return adapter.set_semantic_value(**args, cancel_event=cancel)
                    def length(n):
                        require(observe(adapter, pid)[1]["text"]["character_count"] == n, "length mismatch")
                    row["write"] = timed(channel, "write", write, "text", lambda _: length(5), code)
                    if physical:
                        check(adapter)
                        def key():
                            args = dict(key="a", app_id=APP, expected_title_contains=TITLE)
                            policy("press_key", args)
                            return adapter.portal_press_key(**args, cancel_event=cancel)
                        started = clock()
                        def verify_key(_):
                            receive(channel, "text", started, code+2)
                            length(6)
                        row["key"] = timed(channel, "key", key, "key", verify_key)
                        check(adapter)
                        policy("wait_for_change", {})
                        base = adapter._acquire_authorized_raw_frame(fresh=True, cancel_event=cancel)
                        point = (x+200, y+160)
                        require(base.get("ok") and base["frame_seq"] > 0 and
                                panel_color(base["raw_bytes"], base["logical_size"], point) is white, "baseline")
                        adapter.cache_raw_frame(base["raw_bytes"], seq=base["frame_seq"],
                                                logical_size=base["logical_size"], generation=base["generation"],
                                                monitor_pos=base["monitor_pos"])
                        white = not white
                        def screen():
                            channel.send(b"toggle")
                            if engine == 2:
                                return v2.wait_panel(base, point, white, cancel)
                            return host.wait_for_screen_change(min_delta=.8, return_crop=False, cancel_event=cancel)
                        def verify_screen(result):
                            require(result.get("verified") and result["frame_seq"] > base["frame_seq"], "frame unchanged")
                            if engine == 1:
                                raw = host._last_raw_frame["raw_bytes"]
                                require(panel_color(raw, base["logical_size"], point) is white, "unrelated change")
                        row["screen"] = timed(channel, "screen", screen, "white" if white else "black", verify_screen)
                finally:
                    if trace:
                        row["trace"] = trace.stop()
                row["wall"] = (clock()-start)/1e6
                after, end_mem = resources()
                row.update(cpu=round(sum(after[k]-cpu[k] for k in after.keys() & cpu.keys()), 4),
                           pss=max(mem, end_mem), processes=len(after), churn=len(cpu.keys() ^ after.keys()))
                print(json.dumps(row), file=out, flush=True)
                print("completed", index, engine, round(row["wall"]), flush=True)
        finally:
            v2.close()
            host.clear_raw_frame_cache()

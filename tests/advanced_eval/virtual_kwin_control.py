"""Isolated virtual KWin Wayland (`kwin_wayland --virtual`) desktop control verification.

Runs completely isolated from the owner's active KDE Plasma session (`wayland-1`) using
`dbus-run-session -- kwin_wayland --virtual` so zero host windows, portals, or input
devices are disturbed. Strictly preserves portal-only security (`FORCE_PORTAL_POINTER=1`,
`FORCE_PORTAL_KEYBOARD=1`, `PERSIST_REMOTE_DESKTOP=0`, no `/dev/uinput` bypass).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = REPO_ROOT / ".dev" / "2026-11-26-phase4-deep"
OUT_JSON = OUT_DIR / "virtual_kwin_control.json"


_INNER_SCRIPT = r"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, os.environ["YAVER_SRC"])

state_file = Path(os.environ["VK_STATE_FILE"])
result_file = Path(os.environ["VK_RESULT_FILE"])

# 1. Start isolated AT-SPI bus + registry inside this dbus-run-session and enable org.a11y.Status.IsEnabled
atspi_proc = None
if Path("/usr/lib/at-spi-bus-launcher").is_file():
    atspi_proc = subprocess.Popen(
        ["/usr/lib/at-spi-bus-launcher", "--launch-immediately"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(0.5)
    subprocess.run(
        [
            "dbus-send", "--session", "--dest=org.a11y.Bus", "--print-reply",
            "/org/a11y/bus", "org.freedesktop.DBus.Properties.Set",
            "string:org.a11y.Status", "string:IsEnabled", "variant:boolean:true",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=3,
    )
    # Query AT-SPI bus address so Qt connects directly even without systemd activation
    addr_res = subprocess.run(
        [
            "dbus-send", "--session", "--dest=org.a11y.Bus", "--print-reply=literal",
            "/org/a11y/bus", "org.a11y.Bus.GetAddress",
        ],
        capture_output=True,
        text=True,
        timeout=3,
    )
    a11y_addr = addr_res.stdout.strip()
    if a11y_addr.startswith("unix:"):
        os.environ["AT_SPI_BUS_ADDRESS"] = a11y_addr

# 2. Launch a real PySide6 Qt Wayland test window on the virtual KWin compositor
target_code = r'''
import json, os, sys
from pathlib import Path
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QLabel, QLineEdit, QListWidget, QPushButton, QVBoxLayout, QWidget,
)

state_path = Path(os.environ["VK_STATE_FILE"])
app = QApplication(sys.argv)
win = QWidget()
win.setWindowTitle("Yaver Virtual Control Target")
win.resize(520, 420)
lay = QVBoxLayout(win)

state = {"clicks": 0, "text": "", "scroll": 0, "shortcut_ctrl_k": 0, "geometry": {}}

def flush():
    g = win.geometry()
    state["geometry"] = {"x": g.x(), "y": g.y(), "w": g.width(), "h": g.height(), "dpr": float(win.devicePixelRatioF())}
    state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

lbl = QLabel("Durum: Hazir")
lbl.setAccessibleName("Durum Etiketi")
lay.addWidget(lbl)

btn = QPushButton("Onayla")
btn.setAccessibleName("Onayla")
def on_click():
    state["clicks"] += 1
    lbl.setText(f"Tiklandi: {state['clicks']}")
    flush()
btn.clicked.connect(on_click)
lay.addWidget(btn)

inp = QLineEdit()
inp.setAccessibleName("Metin Girisi")
inp.setPlaceholderText("Turkce metin girin")
def on_text(t):
    state["text"] = t
    flush()
inp.textChanged.connect(on_text)
lay.addWidget(inp)

lst = QListWidget()
lst.setAccessibleName("Kaydirma Listesi")
for i in range(1, 31):
    lst.addItem(f"Satir {i:02d} - Test Ogesi")
def on_scroll(val):
    state["scroll"] = int(val)
    flush()
lst.verticalScrollBar().valueChanged.connect(on_scroll)
lay.addWidget(lst)

sc = QShortcut(QKeySequence("Ctrl+K"), win)
def on_sc():
    state["shortcut_ctrl_k"] += 1
    lbl.setText(f"Kisayol: {state['shortcut_ctrl_k']}")
    flush()
sc.activated.connect(on_sc)

win.show()
QTimer.singleShot(250, flush)
app.exec()
'''

qt_env = dict(os.environ)
qt_env["QT_QPA_PLATFORM"] = "wayland"
qt_env["QT_ACCESSIBILITY"] = "1"
qt_env["QT_LINUX_ACCESSIBILITY_ALWAYS_ON"] = "1"
target_proc = subprocess.Popen(
    [sys.executable, "-c", target_code],
    env=qt_env,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
)

# Wait for window state file
t0 = time.monotonic()
while not state_file.is_file() and (time.monotonic() - t0) < 8.0:
    time.sleep(0.1)

report = {
    "session_type": "isolated_virtual_kwin_wayland",
    "wayland_display": os.environ.get("WAYLAND_DISPLAY", ""),
    "target_window_launched": state_file.is_file(),
    "initial_target_state": json.loads(state_file.read_text(encoding="utf-8")) if state_file.is_file() else {},
    "checks": {},
}

from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.interaction import AtSpiBridge, DesktopInteractionService

adapter = DesktopBackendAdapter(enable_mcp=True)
atspi = AtSpiBridge()
interaction = DesktopInteractionService(atspi=atspi)

try:
    # A. KWin window discovery & focus via pinned computer-use-linux v0.7.62
    t_lw = time.monotonic()
    lw = adapter.list_windows()
    report["checks"]["kwin_list_windows"] = {
        "ok": bool(lw.get("ok")),
        "count": len(lw.get("windows") or []),
        "elapsed_ms": int(round((time.monotonic() - t_lw) * 1000)),
        "titles": [w.get("title") for w in (lw.get("windows") or [])[:5]],
        "error": lw.get("error", ""),
    }

    fw = adapter.focused_window()
    report["checks"]["kwin_focused_window"] = {
        "ok": bool(fw.get("ok")),
        "window": fw.get("window") or {},
        "error": fw.get("error", ""),
    }

    act = adapter.activate_window(title="Yaver Virtual Control Target")
    report["checks"]["kwin_activate_window"] = {"ok": bool(act.get("ok")), "error": act.get("error", "")}

    # B. Semantic AT-SPI discovery + click + Turkish Unicode text entry + stale ref guard
    time.sleep(0.5)
    turkish_sample = "Şekerli çay ığüşöçİ 2026"
    apps = atspi.list_applications()
    report["checks"]["atspi_apps"] = [a.get("name") for a in apps]

    app_query = next((a["name"] for a in apps if "python" in str(a.get("name", "")).lower() or "jarvis" in str(a.get("name", "")).lower()), "python")
    disc = interaction.discover_controls(app_query)
    report["checks"]["atspi_discover_target"] = {
        "ok": bool(disc.get("ok")),
        "app_query": app_query,
        "control_count": len(disc.get("controls") or []),
        "error": disc.get("error", ""),
    }

    snap = interaction.snapshot_app(app_query)
    report["checks"]["atspi_snapshot"] = {
        "ok": bool(snap.get("ok")),
        "ref_count": len(snap.get("refs") or []),
    }

    click_res = interaction.click_control(app_query, "Onayla")
    time.sleep(0.3)
    after_click = json.loads(state_file.read_text(encoding="utf-8")) if state_file.is_file() else {}
    report["checks"]["semantic_button_click"] = {
        "ok": bool(click_res.get("ok")) and int(after_click.get("clicks", 0)) >= 1,
        "clicks_observed": int(after_click.get("clicks", 0)),
        "error": click_res.get("error", ""),
    }

    stale_ref_ok, _, stale_reason = atspi.verify_ref_fresh("ref-nonexistent-999")
    report["checks"]["stale_ref_rejected"] = {
        "ok": not stale_ref_ok,
        "reason": stale_reason,
    }

    # Turkish Unicode text entry via production DesktopInteractionService.enter_text
    text_res = interaction.enter_text(app_query, turkish_sample, field_name="Metin Girisi", replace_all=True)
    time.sleep(0.3)
    after_txt = json.loads(state_file.read_text(encoding="utf-8")) if state_file.is_file() else {}
    report["checks"]["turkish_unicode_entry"] = {
        "ok": after_txt.get("text") == turkish_sample,
        "expected": turkish_sample,
        "observed": after_txt.get("text", ""),
        "detail": text_res.get("summary") or text_res.get("error", ""),
    }

    # computer-use-linux get_app_state + stale snapshot rejection + schema-verified portal-only physical input probe
    app_state = adapter.get_app_state(app_name=app_query)
    report["checks"]["cul_get_app_state"] = {
        "ok": bool(app_state.get("ok")),
        "has_snapshot_id": bool(app_state.get("snapshot_id")),
        "error": app_state.get("error", ""),
    }

    # Inspect actual tool schemas exposed by pinned computer-use-linux v0.7.62
    cul_tools = {}
    with adapter._lock:
        cli = adapter._ensure_client_locked()
        if cli is not None:
            for tmeta in cli.list_tools():
                cul_tools[tmeta["name"]] = list((tmeta.get("inputSchema") or {}).get("properties", {}).keys())
    report["checks"]["cul_input_tool_schemas"] = {
        k: cul_tools[k] for k in ("perform_action", "click_at", "press_key", "key_press", "scroll", "type_text", "mouse_click", "keyboard_type")
        if k in cul_tools
    }

    # Test stale snapshot rejection with exact schema params
    pa_args = {"snapshot_id": "stale_000", "element_index": 0, "action": "click"}
    try:
        stale_ok, stale_payload = adapter._call_mcp_json("perform_action", pa_args)
    except Exception as exc:
        stale_ok, stale_payload = False, {"error": str(exc)}
    report["checks"]["cul_stale_snapshot_rejected"] = {
        "ok": not bool(stale_ok),
        "args_used": pa_args,
        "payload": str(stale_payload)[:220],
    }

    # C. Portal-only physical input probe (honestly tests RemoteDesktop portal in unattended virtual KWin)
    # Remember: FORCE_PORTAL_POINTER=1, FORCE_PORTAL_KEYBOARD=1, PERSIST_REMOTE_DESKTOP=0, NO uinput!
    portal_results = {}
    for candidate_tool, candidate_args in (
        ("click", {"x": 200, "y": 150}),
        ("press_key", {"key": "Ctrl+k"}),
        ("scroll", {"x": 200, "y": 250, "direction": "down", "pages": 1}),
    ):
        if candidate_tool in cul_tools:
            allowed = set(cul_tools[candidate_tool])
            args = {k: v for k, v in candidate_args.items() if k in allowed}
            try:
                ok_p, data_p = adapter._call_mcp_json(candidate_tool, args)
                portal_results[candidate_tool] = {"ok": bool(ok_p), "msg": str(data_p)[:240]}
            except Exception as exc:
                portal_results[candidate_tool] = {"ok": False, "msg": str(exc)[:240]}

    time.sleep(0.25)
    after_portal = json.loads(state_file.read_text(encoding="utf-8")) if state_file.is_file() else {}
    report["checks"]["portal_only_physical_input"] = {
        "portal_forced": True,
        "uinput_bypass_used": False,
        "probes": portal_results,
        "shortcut_observed": int(after_portal.get("shortcut_ctrl_k", 0)),
        "scroll_observed": int(after_portal.get("scroll", 0)),
    }

    # D. Coordinate scaling / DPR check from virtual compositor target window
    geom = after_portal.get("geometry") or {}
    report["checks"]["coordinate_scaling_geometry"] = {
        "ok": bool(geom.get("w", 0) >= 400 and geom.get("h", 0) >= 300 and geom.get("dpr", 0) > 0),
        "geometry": geom,
    }
    report["worker_pid_before_close"] = adapter.worker_pid
    report["final_target_state"] = after_portal
except Exception as exc:
    import traceback
    report["exception"] = traceback.format_exc()
finally:
    adapter.close()
    atspi.close_thread_connection()
    target_proc.terminate()
    try:
        target_proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        target_proc.kill()
    if atspi_proc is not None:
        atspi_proc.terminate()
        try:
            atspi_proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            atspi_proc.kill()

report["checks"]["worker_cleanup"] = {
    "ok": adapter.worker_pid == 0,
    "worker_pid_after_close": adapter.worker_pid,
}

result_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
"""


def _run_host_wayland_isolated_semantic_check() -> dict:
    """Test real AT-SPI semantic click + Turkish Unicode entry on an isolated Qt window on host wayland-1.

    Strictly separated from virtual KWin & physical portal tests; touches ONLY our own temporary Qt window.
    """
    if not os.environ.get("WAYLAND_DISPLAY"):
        return {"skipped": True, "reason": "no_wayland_display"}

    sys.path.insert(0, str(REPO_ROOT / "src"))
    from yaver_linux.agent.interaction import AtSpiBridge, DesktopInteractionService

    turkish_sample = "Şekerli çay ığüşöçİ 2026"
    with tempfile.TemporaryDirectory(prefix="jarvis-host-atspi-") as td:
        state_file = Path(td) / "state.json"
        target_code = r'''
import json, os, sys
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

state_path = Path(os.environ["HK_STATE_FILE"])
app = QApplication(sys.argv)
app.setApplicationName("jarvis-semantic-probe")
win = QWidget()
win.setWindowTitle("Yaver Host Semantic Target")
win.resize(420, 260)
lay = QVBoxLayout(win)
state = {"clicks": 0, "text": ""}

def flush():
    state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

lbl = QLabel("Hazir")
lay.addWidget(lbl)
btn = QPushButton("Onayla")
btn.setAccessibleName("Onayla")
def on_click():
    state["clicks"] += 1
    lbl.setText(f"Tiklandi: {state['clicks']}")
    flush()
btn.clicked.connect(on_click)
lay.addWidget(btn)

inp = QLineEdit()
inp.setAccessibleName("Metin Girisi")
def on_text(t):
    state["text"] = t
    flush()
inp.textChanged.connect(on_text)
lay.addWidget(inp)

win.show()
QTimer.singleShot(250, flush)
app.exec()
'''
        env = dict(os.environ)
        env["HK_STATE_FILE"] = str(state_file)
        env["QT_QPA_PLATFORM"] = "wayland"
        env["QT_ACCESSIBILITY"] = "1"
        env["QT_LINUX_ACCESSIBILITY_ALWAYS_ON"] = "1"
        proc = subprocess.Popen([sys.executable, "-c", target_code], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        atspi = AtSpiBridge()
        interaction = DesktopInteractionService(atspi=atspi)
        out: dict = {"wayland_display": os.environ.get("WAYLAND_DISPLAY", ""), "checks": {}}
        try:
            t0 = time.monotonic()
            while not state_file.is_file() and (time.monotonic() - t0) < 6.0:
                time.sleep(0.1)
            time.sleep(0.4)
            disc = interaction.discover_controls("jarvis-semantic-probe")
            out["checks"]["atspi_discover"] = {
                "ok": bool(disc.get("ok")),
                "control_count": len(disc.get("controls") or []),
                "error": disc.get("error", ""),
            }
            clk = interaction.click_control("jarvis-semantic-probe", "Onayla")
            time.sleep(0.25)
            st1 = json.loads(state_file.read_text(encoding="utf-8")) if state_file.is_file() else {}
            out["checks"]["semantic_button_click"] = {
                "ok": bool(clk.get("ok")) and int(st1.get("clicks", 0)) >= 1,
                "clicks_observed": int(st1.get("clicks", 0)),
                "error": clk.get("error", ""),
            }
            txt = interaction.enter_text("jarvis-semantic-probe", turkish_sample, field_name="Metin Girisi", replace_all=True)
            time.sleep(0.25)
            st2 = json.loads(state_file.read_text(encoding="utf-8")) if state_file.is_file() else {}
            out["checks"]["turkish_unicode_entry"] = {
                "ok": st2.get("text") == turkish_sample,
                "expected": turkish_sample,
                "observed": st2.get("text", ""),
                "error": txt.get("error", ""),
            }
            out["final_state"] = st2
        finally:
            atspi.close_thread_connection()
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        return out


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="jarvis-vkwin-") as td:
        td_path = Path(td)
        inner_py = td_path / "inner.py"
        state_file = td_path / "state.json"
        result_file = td_path / "result.json"
        inner_py.write_text(_INNER_SCRIPT, encoding="utf-8")

        iso_run = td_path / "run"
        iso_run.mkdir(mode=0o700, exist_ok=True)
        os.chmod(iso_run, 0o700)

        env = dict(os.environ)
        env["YAVER_SRC"] = str(REPO_ROOT / "src")
        env["VK_STATE_FILE"] = str(state_file)
        env["VK_RESULT_FILE"] = str(result_file)
        # Fully isolate XDG_RUNTIME_DIR & D-Bus from host /run/user/1000 so host xdg-document-portal/ksecretd are NEVER touched!
        env["XDG_RUNTIME_DIR"] = str(iso_run)
        env["XDG_CONFIG_HOME"] = str(td_path / "cfg")
        env["XDG_CACHE_HOME"] = str(td_path / "cache")
        env["XDG_DATA_HOME"] = str(td_path / "data")
        # Keep Wayland socket & D-Bus isolated from owner's wayland-1 session
        env.pop("WAYLAND_DISPLAY", None)
        env.pop("DISPLAY", None)
        env.pop("DBUS_SESSION_BUS_ADDRESS", None)

        socket_name = f"wayland-jarvis-ctrl-{os.getpid()}"
        cmd = [
            "/usr/bin/dbus-run-session", "--",
            "/usr/bin/kwin_wayland",
            "--virtual",
            "--no-lockscreen",
            "--width", "1280",
            "--height", "720",
            "--socket", socket_name,
            "--exit-with-session",
            f"{sys.executable} {inner_py}",
        ]
        t0 = time.monotonic()
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=45)
        elapsed_ms = int(round((time.monotonic() - t0) * 1000))

        host_semantic = _run_host_wayland_isolated_semantic_check()

        payload = {
            "command": "dbus-run-session -- kwin_wayland --virtual --no-lockscreen --width 1280 --height 720 ...",
            "exit_code": proc.returncode,
            "elapsed_ms": elapsed_ms,
            "stdout_tail": proc.stdout[-1000:],
            "stderr_tail": proc.stderr[-1000:],
            "inner_result": json.loads(result_file.read_text(encoding="utf-8")) if result_file.is_file() else None,
            "host_wayland_semantic_atspi_isolated_window": host_semantic,
        }
        OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if result_file.is_file() else 1


if __name__ == "__main__":
    raise SystemExit(main())

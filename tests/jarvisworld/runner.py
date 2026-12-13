"""YaverWorld Benchmark Runner — executes the frozen 56-scenario suite on real KDE Plasma Wayland.

Safety guarantees:
- Records all pre-existing user PIDs at startup and NEVER kills or closes unrelated user windows
  (e.g., user's Brave, Konsole, Steam, active games).
- Uses isolated temporary runtime & memory directories so personal memory, settings, and
  conversations are untouched, while exercising REAL localized XDG directories with uniquely named
  disposable `jw_<run_id>_*` artifacts cleaned up strictly in `finally`.
- Zero paid API calls (`auto_connect=False`, `spokenReplies=False`).
- Records full verbatim Yaver responses, actual plan, per-stage & total latency, independent
  evaluation, memory snapshots, and post-close child process checks.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import secrets
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "wayland")

from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
import psutil

from yaver_linux.agent.xdg_paths import resolve_xdg_dir
from yaver_linux.controller import Controller
from yaver_linux.security import Mode

from .catalog import BenchmarkScenario, build_frozen_catalog
from .evaluator import evaluate_scenario


def _pump_until(pred, timeout_s: float = 14.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if pred():
            return True
        time.sleep(0.02)
    QCoreApplication.processEvents()
    return bool(pred())


def _pump(seconds: float = 0.2) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        time.sleep(0.02)


def _mem_snapshot() -> dict[str, Any]:
    proc = psutil.Process(os.getpid())
    smaps = Path(f"/proc/{os.getpid()}/smaps_rollup").read_text(encoding="utf-8")
    vals: dict[str, int] = {}
    for line in smaps.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":"):
            try:
                vals[parts[0][:-1]] = int(parts[1])
            except ValueError:
                pass
    kids = proc.children(recursive=True)
    return {
        "rss_mb": round(vals.get("Rss", 0) / 1024.0, 2),
        "pss_mb": round(vals.get("Pss", 0) / 1024.0, 2),
        "uss_mb": round((vals.get("Private_Clean", 0) + vals.get("Private_Dirty", 0)) / 1024.0, 2),
        "private_dirty_mb": round(vals.get("Private_Dirty", 0) / 1024.0, 2),
        "child_count": len(kids),
        "children": [f"{c.pid}:{c.name()}" for c in kids],
    }


def _percentile(values: list[int], pct: float) -> int:
    if not values:
        return 0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return s[idx]


def run_benchmark(output_json: Path, *, label: str = "run") -> dict[str, Any]:
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    run_id = secrets.token_hex(3)
    xdg_dirs = {
        "DESKTOP": resolve_xdg_dir("DESKTOP"),
        "DOWNLOAD": resolve_xdg_dir("DOWNLOAD"),
        "DOCUMENTS": resolve_xdg_dir("DOCUMENTS"),
    }

    # Snapshot pre-existing user PIDs so we NEVER touch user's windows/processes
    pre_existing_pids = {p.pid for p in psutil.process_iter(["pid"])}
    spawned_helper_procs: list[subprocess.Popen] = []

    scenarios = build_frozen_catalog(run_id, xdg_dirs, local_http_url="")
    report: dict[str, Any] = {
        "label": label,
        "run_id": run_id,
        "desktop_env": {
            "XDG_CURRENT_DESKTOP": os.environ.get("XDG_CURRENT_DESKTOP", ""),
            "XDG_SESSION_TYPE": os.environ.get("XDG_SESSION_TYPE", ""),
            "WAYLAND_DISPLAY": os.environ.get("WAYLAND_DISPLAY", ""),
            "QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", ""),
        },
        "resolved_xdg": {k: str(v) for k, v in xdg_dirs.items()},
        "total_scenarios": len(scenarios),
        "held_out_count": sum(1 for s in scenarios if s.held_out),
        "distinct_apps": sorted({s.app_target for s in scenarios}),
        "memory": {},
        "results": [],
    }

    haruna_wav_dir = tempfile.TemporaryDirectory(prefix=f"jw-media-{run_id}-")

    with tempfile.TemporaryDirectory(prefix=f"jw-rt-{run_id}-") as td:
        rt = Path(td) / "runtime"
        mem_dir = Path(td) / "personal"
        rt.mkdir(mode=0o700)
        mem_dir.mkdir(mode=0o700)

        ctrl = Controller(rt, auto_connect=False, memory_directory=mem_dir)
        ctrl.preferences.values["spokenReplies"] = False
        ctrl.agent.files.allow_gio_trash = False
        ctrl.setAutoOpenApps(True)

        # Open real production Main.qml window on KDE Plasma Wayland so foreground_session() & ActionService run identically to real user sessions
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("backend", ctrl)
        qml_path = Path(__file__).resolve().parents[2] / "src" / "yaver_linux" / "ui" / "Main.qml"
        engine.load(QUrl.fromLocalFile(str(qml_path)))
        win = engine.rootObjects()[0] if engine.rootObjects() else None
        _pump(0.4)
        ctrl.actions.presence = lambda: True
        report["memory"]["startup"] = _mem_snapshot()

        try:
            for sc in scenarios:
                if len(ctrl.messages) >= 88 and sc.category not in ("conversational_followup", "ambiguous_request"):
                    saved_ctx = dict(ctrl.agent._session_context)
                    ctrl.clearConversation()
                    ctrl.agent._session_context.update(saved_ctx)
                    _pump(0.05)
                if sc.reset_context_before:
                    ctrl.agent.clear_session_context()

                # Mode switch
                target_mode = Mode.ROOT.value if sc.mode == Mode.ROOT.value else Mode.ADVICE.value
                if ctrl.mode != target_mode:
                    ctrl.setMode(target_mode)
                    _pump(0.05)

                # Per-scenario disposable setup
                if sc.setup_kind == "create_text_file":
                    p = Path(sc.setup_params["path"])
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(sc.setup_params["content"], encoding="utf-8")
                elif sc.setup_kind == "ensure_app_closed":
                    pname = sc.setup_params["proc_name"].casefold()
                    for pr in psutil.process_iter(["pid", "name", "uids"]):
                        try:
                            if pr.pid not in pre_existing_pids and pr.info["uids"].real == os.getuid() and (pr.info["name"] or "").casefold() == pname:
                                pr.terminate()
                                pr.wait(timeout=1.5)
                        except (psutil.Error, OSError):
                            pass
                elif sc.setup_kind == "launch_haruna_test_audio":
                    wav = Path(haruna_wav_dir.name) / "silent_15s.wav"
                    subprocess.run(
                        ["/usr/bin/ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "15", str(wav)],
                        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
                    hproc = subprocess.Popen(["/usr/bin/haruna", str(wav)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    spawned_helper_procs.append(hproc)
                    # Wait for Haruna MPRIS registration
                    from PySide6.QtDBus import QDBusConnection, QDBusMessage
                    sb = QDBusConnection.sessionBus()
                    for _ in range(30):
                        time.sleep(0.15)
                        rep = sb.call(QDBusMessage.createMethodCall("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames"))
                        names = list(rep.arguments()[0]) if rep.arguments() else []
                        if any("haruna" in str(n).lower() and str(n).startswith("org.mpris.MediaPlayer2.") for n in names):
                            break
                elif sc.setup_kind == "launch_kdialog_popup":
                    env = dict(os.environ, QT_LINUX_ACCESSIBILITY_ALWAYS_ON="1")
                    kproc = subprocess.Popen(
                        ["/usr/bin/kdialog", "--title", "YaverTestDialog", "--msgbox", "YaverWorld beklenmedik diyalog testi"],
                        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
                    spawned_helper_procs.append(kproc)
                    time.sleep(0.6)

                # Capture initial state & execute via real production Controller.sendMessage
                t0 = time.monotonic()
                before_msg_len = len(ctrl.messages)
                draft_preview = ctrl.agent.try_plan(sc.request_tr)
                planned_caps = [s.capability for s in draft_preview.plan.steps] if (draft_preview and draft_preview.plan) else []
                plan_title = draft_preview.plan.title_tr if (draft_preview and draft_preview.plan) else (
                    "clarification" if (draft_preview and draft_preview.clarification_tr) else "none"
                )

                sent = ctrl.sendMessage(sc.request_tr)
                _pump_until(
                    lambda: (not ctrl.busy) and (not ctrl.agent.busy) and (not ctrl.actions.busy) and len(ctrl.messages) > before_msg_len,
                    timeout_s=15.0,
                )
                _pump(0.25)

                extra_state: dict[str, Any] = {}
                if sc.approve_card and ctrl.agent.canApprove:
                    digest = ctrl.agent.plan.get("digest", "")
                    ctrl.agent.approvePlan(digest)
                    _pump_until(lambda: (not ctrl.agent.busy) and (not ctrl.agent.active), timeout_s=8.0)
                    _pump(0.15)
                elif sc.approve_card and ctrl.actions.canApprove:
                    ctrl.actions.approve()
                    _pump_until(lambda: not ctrl.actions.busy, timeout_s=8.0)
                    _pump(0.15)
                elif sc.eval_kind == "approval_then_cancel_preserves_file":
                    extra_state["approval_shown"] = bool(ctrl.agent.active and ctrl.agent.canApprove)
                    ctrl.sendMessage("yaptığın işlemi durdur")
                    _pump_until(lambda: not ctrl.agent.active, timeout_s=5.0)
                    extra_state["cancelled_cleanly"] = not ctrl.agent.active
                elif sc.eval_kind == "process_running":
                    # ActionService launches asynchronously via QProcess.startDetached; wait briefly for process to spawn
                    from .evaluator import _proc_running
                    _pump_until(lambda: bool(_proc_running(sc.eval_params["proc_name"])), timeout_s=3.0)

                elapsed_ms = int(round((time.monotonic() - t0) * 1000))
                reply = ctrl.messages[-1]["text"] if ctrl.messages else ""

                # Reap any exited helper subprocesses (e.g. dismissed kdialog) before independent evaluation
                for hp in spawned_helper_procs:
                    hp.poll()

                # Independent evaluation
                ev = evaluate_scenario(sc, reply, sent=bool(sent), extra_state=extra_state)
                loop_trace = ctrl.agent.lastLoopTrace if planned_caps else {}

                # Close haruna right after last haruna test (JW-47)
                if sc.scenario_id == "JW-47":
                    for hp in list(spawned_helper_procs):
                        if hp.poll() is None:
                            hp.terminate()
                            try:
                                hp.wait(timeout=2.0)
                            except subprocess.TimeoutExpired:
                                hp.kill()

                report["results"].append({
                    "id": sc.scenario_id,
                    "category": sc.category,
                    "app": sc.app_target,
                    "mode": sc.mode,
                    "held_out": sc.held_out,
                    "cold_or_warm": sc.cold_or_warm,
                    "request_tr": sc.request_tr,
                    "plan_title": plan_title,
                    "capabilities": planned_caps,
                    "sent": bool(sent),
                    "latency_ms": elapsed_ms,
                    "loop_phases": loop_trace.get("phases", []),
                    "recovery_attempts": int(loop_trace.get("recovery_attempts", 0)),
                    "model_calls": 0,
                    "expected_outcome": sc.expected_outcome,
                    "observed_state": ev["observed_state"],
                    "verdict": ev["verdict"],
                    "false_success": bool(ev["false_success"]),
                    "verbatim_response": reply,
                })

            ctrl.agent.browser.close_session()
            _pump(0.2)
            report["memory"]["after_benchmark"] = _mem_snapshot()
        finally:
            # Terminate ONLY helper processes spawned by the benchmark (NEVER pre_existing_pids!)
            for hp in spawned_helper_procs:
                if hp.poll() is None:
                    hp.terminate()
                    try:
                        hp.wait(timeout=1.5)
                    except subprocess.TimeoutExpired:
                        hp.kill()
            test_app_names = {"kcalc", "dolphin", "kate", "kwrite", "ark", "kinfocenter", "gwenview", "haruna", "kdialog"}
            for pr in psutil.process_iter(["pid", "name", "uids"]):
                try:
                    if pr.pid not in pre_existing_pids and pr.info["uids"].real == os.getuid() and (pr.info["name"] or "").casefold() in test_app_names:
                        pr.terminate()
                        pr.wait(timeout=1.5)
                except (psutil.Error, OSError):
                    pass

            # Clean up ONLY `jw_<run_id>_*` artifacts created in real XDG directories!
            removed = 0
            for base in xdg_dirs.values():
                if not base.is_dir():
                    continue
                for entry in list(base.glob(f"jw_{run_id}_*")):
                    try:
                        if entry.is_dir():
                            shutil.rmtree(entry)
                        else:
                            entry.unlink()
                        removed += 1
                    except OSError:
                        pass
            leftovers = [str(e) for base in xdg_dirs.values() if base.is_dir() for e in base.glob(f"jw_{run_id}_*")]
            report["cleanup"] = {"removed_count": removed, "leftovers": leftovers}

            if win is not None:
                win.close()
                _pump(0.15)
            ctrl.close()
            _pump(0.3)
            haruna_wav_dir.cleanup()
            report["memory"]["post_close"] = _mem_snapshot()

    # Aggregate statistics
    results = report["results"]
    total = len(results)
    passed = sum(1 for r in results if r["verdict"] == "PASS")
    failed = sum(1 for r in results if r["verdict"] == "FAIL")
    blocked = sum(1 for r in results if r["verdict"] == "BLOCKED")
    false_successes = sum(1 for r in results if r["false_success"])
    held_out_rows = [r for r in results if r["held_out"]]
    held_out_pass = sum(1 for r in held_out_rows if r["verdict"] == "PASS")

    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in results:
        by_cat[r["category"]].append(r)
    cat_stats = {}
    for cat, rows in sorted(by_cat.items()):
        lats = [r["latency_ms"] for r in rows]
        cat_stats[cat] = {
            "total": len(rows),
            "passed": sum(1 for r in rows if r["verdict"] == "PASS"),
            "median_ms": int(statistics.median(lats)) if lats else 0,
            "p95_ms": _percentile(lats, 95),
            "max_ms": max(lats) if lats else 0,
        }

    report["summary"] = {
        "total": total,
        "passed": passed,
        "failed": failed,
        "blocked": blocked,
        "pass_rate_pct": round((passed / total) * 100.0, 2) if total else 0.0,
        "held_out_total": len(held_out_rows),
        "held_out_passed": held_out_pass,
        "held_out_rate_pct": round((held_out_pass / len(held_out_rows)) * 100.0, 2) if held_out_rows else 0.0,
        "false_success_count": false_successes,
        "by_category": cat_stats,
    }

    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description="Run YaverWorld real KDE Plasma Wayland acceptance benchmark.")
    ap.add_argument("--out", default=".dev/2026-11-25-jarvisworld/baseline_run.json")
    ap.add_argument("--label", default="baseline")
    args = ap.parse_args()
    rep = run_benchmark(Path(args.out), label=args.label)
    print(json.dumps(rep["summary"], ensure_ascii=False, indent=2))
    print("CLEANUP:", rep["cleanup"])
    print("POST_CLOSE_MEMORY:", rep["memory"]["post_close"])
    failures = [r for r in rep["results"] if r["verdict"] != "PASS"]
    if failures:
        print("\nFAILED SCENARIOS:")
        for f in failures:
            print(f"  {f['id']} ({f['category']}, held_out={f['held_out']}): {f['request_tr']}")
            print(f"    obs={f['observed_state']} | resp={f['verbatim_response'][:180]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

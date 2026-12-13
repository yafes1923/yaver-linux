"""Real KDE Plasma Wayland production acceptance, LoopGuard before/after benchmark,
persistent red system tray verification, and AFTER performance measurement.

Runs strictly in isolated temporary profiles:
- ZERO modifications to the owner's restored KDE taskbar or personal memory.
- ZERO live model calls / ZERO subscription quota consumed.
- Produces structured evidence under `.dev/2026-11-26-phase4-hardening/acceptance.json`.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from yaver_linux.agent.contracts import ActionPlanStep, ExecutionState
from yaver_linux.agent.loop_guard import AdaptiveLoopGuard, LoopGuardConfig
from yaver_linux.memory_store import MemoryStore
from yaver_linux.security import Mode


def _read_smaps_rollup(pid: int) -> dict[str, float]:
    out: dict[str, float] = {}
    try:
        for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines():
            for k in ("Rss:", "Pss:", "Private_Clean:", "Private_Dirty:"):
                if line.startswith(k):
                    out[k[:-1]] = int(line.split()[1]) / 1024.0
    except Exception:
        pass
    out["Uss"] = round(out.get("Private_Clean", 0.0) + out.get("Private_Dirty", 0.0), 2)
    return {k: round(v, 2) for k, v in out.items()}


def _cpu_ticks(pid: int) -> int:
    try:
        parts = Path(f"/proc/{pid}/stat").read_text().split(")")[1].split()
        return int(parts[11]) + int(parts[12])
    except Exception:
        return 0


def _child_pids(pid: int) -> list[int]:
    try:
        out = subprocess.check_output(["pgrep", "-P", str(pid)], text=True).strip()
        return [int(x) for x in out.splitlines() if x.strip()]
    except Exception:
        return []


def _kde_snw_items() -> list[str]:
    try:
        from PySide6.QtDBus import QDBusConnection, QDBusInterface
        bus = QDBusConnection.sessionBus()
        if not bus.isConnected():
            return []
        w = QDBusInterface("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher", "org.kde.StatusNotifierWatcher", bus)
        if not w.isValid():
            return []
        items = w.property("RegisteredStatusNotifierItems")
        return [str(x) for x in (items or [])]
    except Exception:
        return []


def run_loopguard_before_after_eval() -> list[dict]:
    """Deterministic before (legacy exact-dict counter) vs after (AdaptiveLoopGuard) benchmark for all 10 scenarios."""
    scenarios = []

    def _run_legacy(calls: list[tuple[str, dict]], *, max_budget: int = 12) -> tuple[int, bool, float]:
        t0 = time.perf_counter()
        counts: dict[str, int] = {}
        executed = 0
        stopped_early = False
        for cap, args in calls[:max_budget]:
            # Legacy had no arg normalization, no A-B-A-B, no A-B-C-A-B-C, no polling budget, no mutation reset
            sig = f"{cap}:{json.dumps(args, sort_keys=True)}"
            counts[sig] = counts.get(sig, 0) + 1
            if counts[sig] > 2:
                stopped_early = True
                break
            executed += 1
        return executed, stopped_early, round((time.perf_counter() - t0) * 1000.0, 4)

    def _run_after(calls: list[tuple[str, dict, bool]], *, max_budget: int = 12) -> tuple[int, int, int, bool, float]:
        t0 = time.perf_counter()
        lg = AdaptiveLoopGuard(LoopGuardConfig(max_identical_calls=2, warn_before_block=True))
        executed = 0
        warns = 0
        blocks = 0
        stopped_early = False
        for cap, args, is_mut in calls[:max_budget]:
            v = lg.check_call(cap, args, read_only=not is_mut)
            if v.warned:
                warns += 1
                continue
            if v.blocked:
                blocks += 1
                stopped_early = True
                break
            executed += 1
            if is_mut:
                lg.notify_mutation(cap)
        return executed, warns, blocks, stopped_early, round((time.perf_counter() - t0) * 1000.0, 4)

    # 1. Identical repeated calls (10 identical calls)
    c1 = [("files.read_text", {"path": "a.txt"})] * 10
    b_ex, b_st, b_ms = _run_legacy(c1)
    a_ex, a_w, a_b, a_st, a_ms = _run_after([(c, a, False) for c, a in c1])
    scenarios.append({"scenario": "1_identical_repeated_calls", "before_calls": b_ex, "before_stopped": b_st, "after_calls": a_ex, "after_warns": a_w, "after_blocks": a_b, "after_stopped": a_st, "before_ms": b_ms, "after_ms": a_ms})

    # 2. Alternating two-tool loop (A-B-A-B-A-B-A-B)
    c2 = [("browser.navigate", {"url": "https://a.test"}), ("browser.extract_text", {"sel": "body"})] * 5
    b_ex, b_st, b_ms = _run_legacy(c2)
    a_ex, a_w, a_b, a_st, a_ms = _run_after([(c, a, False) for c, a in c2])
    scenarios.append({"scenario": "2_alternating_two_tool_ABAB", "before_calls": b_ex, "before_stopped": b_st, "after_calls": a_ex, "after_warns": a_w, "after_blocks": a_b, "after_stopped": a_st, "before_ms": b_ms, "after_ms": a_ms})

    # 3. Repeating three-tool loop (A-B-C-A-B-C-A-B-C)
    c3 = [("tool_a", {"x": 1}), ("tool_b", {"x": 2}), ("tool_c", {"x": 3})] * 4
    b_ex, b_st, b_ms = _run_legacy(c3)
    a_ex, a_w, a_b, a_st, a_ms = _run_after([(c, a, False) for c, a in c3])
    scenarios.append({"scenario": "3_repeating_three_tool_ABCABC", "before_calls": b_ex, "before_stopped": b_st, "after_calls": a_ex, "after_warns": a_w, "after_blocks": a_b, "after_stopped": a_st, "before_ms": b_ms, "after_ms": a_ms})

    # 4. Equivalent arguments with superficial differences
    c4 = [
        ("files.read_text", {"path": "app/config.json", "limit": 100}),
        ("files.read_text", {"path": "  app/config.json  ", "limit": 100.0}),
        ("FILES.READ_TEXT", {"limit": 100, "path": "app/config.json", "extra": ""}),
        ("files.read_text", {"path": "app/config.json", "limit": 100}),
        ("files.read_text", {"path": "app/config.json ", "limit": 100.0}),
    ]
    b_ex, b_st, b_ms = _run_legacy(c4)
    a_ex, a_w, a_b, a_st, a_ms = _run_after([(c, a, False) for c, a in c4])
    scenarios.append({"scenario": "4_equivalent_superficial_args", "before_calls": b_ex, "before_stopped": b_st, "after_calls": a_ex, "after_warns": a_w, "after_blocks": a_b, "after_stopped": a_st, "before_ms": b_ms, "after_ms": a_ms})

    # 5. Legitimate multi-file reading (8 different files)
    c5 = [("files.read_text", {"path": f"src/file_{i}.py"}) for i in range(8)]
    b_ex, b_st, b_ms = _run_legacy(c5)
    a_ex, a_w, a_b, a_st, a_ms = _run_after([(c, a, False) for c, a in c5])
    scenarios.append({"scenario": "5_legitimate_multi_file", "before_calls": b_ex, "before_stopped": b_st, "after_calls": a_ex, "after_warns": a_w, "after_blocks": a_b, "after_stopped": a_st, "before_ms": b_ms, "after_ms": a_ms})

    # 6. Legitimate multi-source research (6 different URLs)
    c6 = [("browser.navigate", {"url": f"https://src{i}.example/post"}) for i in range(6)]
    b_ex, b_st, b_ms = _run_legacy(c6)
    a_ex, a_w, a_b, a_st, a_ms = _run_after([(c, a, False) for c, a in c6])
    scenarios.append({"scenario": "6_legitimate_multi_source", "before_calls": b_ex, "before_stopped": b_st, "after_calls": a_ex, "after_warns": a_w, "after_blocks": a_b, "after_stopped": a_st, "before_ms": b_ms, "after_ms": a_ms})

    # 7. Asynchronous readiness polling (4 polls of system.service_status -> legacy falsely stopped at 2, after allows bounded 5!)
    c7 = [("system.service_status", {"unit": "bluetooth.service"})] * 4
    b_ex, b_st, b_ms = _run_legacy(c7)
    a_ex, a_w, a_b, a_st, a_ms = _run_after([(c, a, False) for c, a in c7])
    scenarios.append({"scenario": "7_async_readiness_polling", "before_calls": b_ex, "before_stopped": b_st, "after_calls": a_ex, "after_warns": a_w, "after_blocks": a_b, "after_stopped": a_st, "before_ms": b_ms, "after_ms": a_ms})

    # 8. Successful alternative strategy after warning (2 repeats -> warn -> switch to alternative tool)
    c8 = [
        ("files.read_text", {"path": "x.conf"}, False),
        ("files.read_text", {"path": "x.conf"}, False),
        ("files.read_text", {"path": "x.conf"}, False),  # warns!
        ("system.validate_config_file", {"path": "x.conf"}, False),  # succeeds!
    ]
    b_ex, b_st, b_ms = _run_legacy([(c, a) for c, a, _ in c8])
    a_ex, a_w, a_b, a_st, a_ms = _run_after(c8)
    scenarios.append({"scenario": "8_alternative_after_warning", "before_calls": b_ex, "before_stopped": b_st, "after_calls": a_ex, "after_warns": a_w, "after_blocks": a_b, "after_stopped": a_st, "before_ms": b_ms, "after_ms": a_ms})

    # 9. Exhausted budget (14 distinct calls with max_budget=8)
    c9 = [("files.read_text", {"path": f"f{i}.txt"}) for i in range(14)]
    b_ex, b_st, b_ms = _run_legacy(c9, max_budget=8)
    a_ex, a_w, a_b, a_st, a_ms = _run_after([(c, a, False) for c, a in c9], max_budget=8)
    scenarios.append({"scenario": "9_exhausted_budget_hard_cap", "before_calls": b_ex, "before_stopped": b_st, "after_calls": a_ex, "after_warns": a_w, "after_blocks": a_b, "after_stopped": a_st, "before_ms": b_ms, "after_ms": a_ms})

    # 10. Post-mutation re-observation / resumed task (read -> read -> patch -> re-read to verify)
    c10 = [
        ("files.read_text", {"path": "app.ini"}, False),
        ("files.read_text", {"path": "app.ini"}, False),
        ("files.patch_text", {"path": "app.ini", "old_text": "a", "new_text": "b"}, True),
        ("files.read_text", {"path": "app.ini"}, False),
    ]
    b_ex, b_st, b_ms = _run_legacy([(c, a) for c, a, _ in c10])
    a_ex, a_w, a_b, a_st, a_ms = _run_after(c10)
    scenarios.append({"scenario": "10_post_mutation_reobservation_resume", "before_calls": b_ex, "before_stopped": b_st, "after_calls": a_ex, "after_warns": a_w, "after_blocks": a_b, "after_stopped": a_st, "before_ms": b_ms, "after_ms": a_ms})

    return scenarios


def measure_migration_and_micro_overheads() -> dict:
    with tempfile.TemporaryDirectory(prefix="jarvis-mig-") as td:
        d = Path(td)
        db_path = d / "memory.sqlite3"
        conn = sqlite3.connect(db_path)
        with conn:
            conn.execute("CREATE TABLE settings (id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL, history INTEGER NOT NULL, voice INTEGER NOT NULL, separate INTEGER NOT NULL DEFAULT 1)")
            conn.execute("INSERT INTO settings VALUES(1,1,1,0,1)")
            conn.execute("CREATE TABLE memories (id TEXT PRIMARY KEY, text TEXT NOT NULL, norm TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL)")
            for i in range(50):
                conn.execute("INSERT INTO memories VALUES(?,?,?,?,?)", (f"m{i}", f"Not {i}: CachyOS tercih", f"not {i}: cachyos tercih", "2026-10-01T10:00:00", "2026-10-01T10:00:00"))
            conn.execute("CREATE TABLE conversations (id TEXT PRIMARY KEY, title TEXT NOT NULL, updated TEXT NOT NULL)")
            conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, conversation TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE, role TEXT NOT NULL, text TEXT NOT NULL, norm TEXT NOT NULL, stamp TEXT NOT NULL, status TEXT NOT NULL, source TEXT NOT NULL, sources TEXT NOT NULL)")
            conn.execute("PRAGMA user_version=2")
        conn.close()
        os.chmod(db_path, 0o600)
        t0 = time.perf_counter()
        st = MemoryStore(d)
        mig_ms = (time.perf_counter() - t0) * 1000.0
        st.close()

    # LoopGuard 1000-call average
    lg = AdaptiveLoopGuard()
    t1 = time.perf_counter()
    for i in range(1000):
        lg.check_call("files.read_text", {"path": f"file_{i}.txt"})
    lg_us = ((time.perf_counter() - t1) * 1_000_000.0) / 1000.0
    return {"memory_v2_to_v3_migration_50_rows_ms": round(mig_ms, 2), "loop_guard_per_call_us": round(lg_us, 2)}


def main() -> int:
    out_dir = PROJECT_ROOT / ".dev" / "2026-11-26-phase4-hardening"
    out_dir.mkdir(parents=True, exist_ok=True)

    loop_eval = run_loopguard_before_after_eval()
    micro = measure_migration_and_micro_overheads()

    t_app0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="jarvis-hardening-accept-") as td:
        runtime = Path(td)
        workspace = runtime / "workspace"
        workspace.mkdir(mode=0o700)
        os.environ["QML_DISK_CACHE_PATH"] = str(runtime / "qml-cache")

        from PySide6.QtCore import QEventLoop, QTimer, QUrl
        from PySide6.QtQml import QQmlApplicationEngine
        from PySide6.QtQuickControls2 import QQuickStyle
        from PySide6.QtWidgets import QApplication, QSystemTrayIcon
        from shiboken6 import delete
        from yaver_linux.controller import Controller

        QQuickStyle.setStyle("Basic")
        app = QApplication(["jarvis-hardening-accept"])
        ctrl = Controller(runtime, auto_connect=False, memory_directory=runtime / "personal")
        ctrl._agent.set_workspace_root(workspace)

        engine = QQmlApplicationEngine()
        engine.addImageProvider("screen-preview", ctrl.visionImages)
        engine.rootContext().setContextProperty("backend", ctrl)
        engine.load(QUrl.fromLocalFile(str((PROJECT_ROOT / "src/yaver_linux/ui/Main.qml").resolve())))
        assert engine.rootObjects(), "Main.qml failed to load"
        startup_ms = (time.monotonic() - t_app0) * 1000.0

        def _pump(ms: int = 120):
            loop = QEventLoop()
            QTimer.singleShot(ms, loop.quit)
            loop.exec()

        # Warmup 600ms then measure steady idle CPU & QML tick responsiveness over 1200ms
        _pump(600)
        ticks: list[float] = []
        last_t = [time.monotonic()]
        def _on_tick():
            now = time.monotonic()
            ticks.append((now - last_t[0]) * 1000.0)
            last_t[0] = now
        tick_timer = QTimer()
        tick_timer.timeout.connect(_on_tick)
        tick_timer.start(50)

        pid = os.getpid()
        c0 = _cpu_ticks(pid)
        wt0 = time.monotonic()
        _pump(1200)
        wt1 = time.monotonic()
        c1 = _cpu_ticks(pid)
        tick_timer.stop()

        hz = os.sysconf("SC_CLK_TCK")
        idle_cpu_pct = round(((c1 - c0) / hz) / max(0.001, wt1 - wt0) * 100.0, 2)
        after_mem = _read_smaps_rollup(pid)
        worst_tick = round(max(ticks[1:]) if len(ticks) > 1 else 0.0, 2)

        # ---- Audit all registered capabilities ----
        cap_audit = ctrl._agent.executor.verification_engine.audit_registry(ctrl._agent.registry)
        by_rev: dict[str, int] = {}
        for item in cap_audit:
            r = item["reversibility"]
            by_rev[r] = by_rev.get(r, 0) + 1

        # ---- Physical KDE System Tray & Unified Authorization Verification ----
        snw_before = _kde_snw_items()
        tray = ctrl.tray_indicator
        tray_report: dict[str, object] = {
            "wayland_display": os.environ.get("WAYLAND_DISPLAY") or "",
            "qt_tray_available": bool(QSystemTrayIcon.isSystemTrayAvailable()),
            "tray_native_available": bool(tray.native_available),
            "snw_before": snw_before,
            "initial_visible": bool(tray.state.visible),
            "transitions": [],
        }

        # Controlled fake portal transport for deterministic unified session lifecycle verification
        # (does NOT bypass KDE; explicitly labeled as isolated_portal_transport_fixture)
        class _ControlledUnifiedTransport:
            def __init__(self):
                self.started_with_control = None
            def begin(self, cb, locked, *, request_control=False):
                self.started_with_control = bool(request_control)
                r_fd, w_fd = os.pipe()
                os.close(w_fd)
                cb({
                    "session": "/org/freedesktop/portal/desktop/session/jarvis_accept_1",
                    "streams": [[42, {"source_type": 1}]],
                    "fd": r_fd,
                    "locked": False,
                    "restore_token": "tok_accept",
                    "devices": 3 if request_control else 0,
                    "unified_control": bool(request_control),
                    "bus": None,
                })
            def close(self):
                pass

        controlled_transport = _ControlledUnifiedTransport()
        ctrl._desktop_tasks.portal.transport = controlled_transport
        ctrl._desktop_tasks.portal.presence = lambda: True

        # Switch to Root and trigger "ekranı paylaş" through real Controller.sendMessage()!
        ctrl.setMode(Mode.ROOT.value)
        _pump(80)

        scenarios_log: list[dict] = []

        def _send_and_record(user_text: str, mode_label: str = "deterministic_production_path"):
            before_count = len(ctrl._messages)
            t0 = time.perf_counter()
            ctrl.sendMessage(user_text)
            _pump(150)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            reply = ""
            if len(ctrl._messages) > before_count:
                for m in reversed(ctrl._messages[before_count:]):
                    if m.get("role") == "assistant":
                        reply = str(m.get("text") or "")
                        break
            scenarios_log.append({
                "input": user_text,
                "response": reply[:500],
                "latency_ms": elapsed_ms,
                "execution_mode": mode_label,
                "screen_active": bool(ctrl.screenActive),
                "control_active": bool(ctrl.desktopControlActive),
                "tray_visible": bool(tray.state.visible),
                "tray_tooltip": tray.state.tooltip,
            })
            return reply

        # Scenario 1: "ekranı paylaş" (Root unified) -> red tray appears on physical KDE StatusNotifierWatcher!
        _send_and_record("ekranı paylaş", "isolated_portal_transport_fixture_on_real_kde_tray")
        _pump(250)
        snw_during_unified = _kde_snw_items()
        tray_report["snw_during_unified"] = snw_during_unified
        tray_report["registered_in_physical_kde_tray"] = len(snw_during_unified) > len(snw_before)
        tray_report["transitions"].append({
            "phase": "unified_root_on",
            "visible": tray.state.visible,
            "tooltip": tray.state.tooltip,
            "show_stop_control": tray.state.show_stop_control,
            "show_stop_screen": tray.state.show_stop_screen,
        })

        # Scenario 2 & 3: "ekranımı görüyor musun", "fareyi kontrol edebiliyor musun"
        _send_and_record("ekranımı görüyor musun")
        _send_and_record("fareyi kontrol edebiliyor musun")

        # Scenario 4: Root -> Advice immediate revocation & Advice -> Root NO silent escalation!
        ctrl.setMode(Mode.ADVICE.value)
        _pump(120)
        tray_report["transitions"].append({
            "phase": "after_root_to_advice",
            "screen_active": bool(ctrl.screenActive),
            "control_active": bool(ctrl.desktopControlActive),
            "visible": tray.state.visible,
            "tooltip": tray.state.tooltip,
            "show_stop_control": tray.state.show_stop_control,
            "show_stop_screen": tray.state.show_stop_screen,
        })
        ctrl.setMode(Mode.ROOT.value)
        _pump(120)
        tray_report["transitions"].append({
            "phase": "after_advice_to_root_no_escalation",
            "screen_active": bool(ctrl.screenActive),
            "control_active": bool(ctrl.desktopControlActive),
            "visible": tray.state.visible,
            "tooltip": tray.state.tooltip,
        })

        # Scenario 5: "kontrolü durdur" & "ekran paylaşımını kapat"
        _send_and_record("kontrolü durdur")
        _send_and_record("ekran paylaşımını kapat")
        _pump(250)
        snw_after_stop = _kde_snw_items()
        tray_report["snw_after_stop"] = snw_after_stop
        tray_report["hidden_after_stop"] = (not tray.state.visible) and (len(snw_after_stop) <= len(snw_before))

        # Scenario 6-9: Safe temporary file creation -> independent verify -> rollback -> verify rollback!
        ctrl.setMode(Mode.ROOT.value)
        t_ver0 = time.perf_counter()
        test_file = workspace / "deneme_notu.txt"
        plan_w = ctrl._agent.executor.build_plan(
            "Geçici test dosyası oluştur",
            "şu dosyayı oluştur",
            [ActionPlanStep("s1", "files.write_text", "Dosya oluştur", {"path": str(test_file), "content": "Yaver doğrulama testi 2026"})],
            Mode.ROOT,
            workspace_root=str(workspace),
        )
        out_w = ctrl._agent.executor.execute_plan(plan_w, Mode.ROOT)
        ver_overhead_ms = round((time.perf_counter() - t_ver0) * 1000.0, 2)
        scenarios_log.append({
            "input": "şu dosyayı oluştur (deneme_notu.txt)",
            "response": out_w.summary_tr,
            "verification_status": out_w.step_results[0].verification_status,
            "verified": out_w.step_results[0].verified,
            "latency_ms": ver_overhead_ms,
            "execution_mode": "deterministic_production_executor",
        })
        _send_and_record("dosya gerçekten oluşmuş mu")
        _send_and_record("yaptığın değişikliği geri al")
        _send_and_record("geri geldi mi kontrol et")

        # Scenario 10-13: Launch real safe calculator (`kcalc`) on worker thread (never blocking Qt GUI thread!)
        kcalc_bin = shutil.which("kcalc")
        launched_pid = 0
        if kcalc_bin:
            import threading
            plan_app = ctrl._agent.executor.build_plan(
                "Hesap makinesini aç",
                "hesap makinesini aç",
                [ActionPlanStep("a1", "desktop.launch_app", "KCalc başlat", {"app": "kcalc"})],
                Mode.ROOT,
            )
            box_app: dict[str, object] = {"done": False, "outcome": None}
            def _run_app_plan():
                box_app["outcome"] = ctrl._agent.executor.execute_plan(plan_app, Mode.ROOT)
                box_app["done"] = True
            t_app = threading.Thread(target=_run_app_plan, daemon=True)
            t_app.start()
            t_wait0 = time.monotonic()
            while not box_app["done"] and (time.monotonic() - t_wait0) < 10.0:
                _pump(60)
            out_app = box_app["outcome"]
            launched_pid = int((out_app.step_results[0].data or {}).get("pid") or 0) if (out_app and out_app.step_results) else 0
            scenarios_log.append({
                "input": "hesap makinesini aç",
                "response": out_app.summary_tr if out_app else "timeout",
                "pid": launched_pid,
                "verification_status": out_app.step_results[0].verification_status if (out_app and out_app.step_results) else "",
                "verified": out_app.step_results[0].verified if (out_app and out_app.step_results) else False,
                "execution_mode": "real_local_app_via_production_executor",
            })
            _send_and_record("açıldı mı bi kontrol et")
            # Cleanly terminate test kcalc so we leave desktop spotless AND trigger real contradiction check!
            if launched_pid > 0:
                try:
                    os.kill(launched_pid, 15)
                except OSError:
                    pass
                _pump(350)
            _send_and_record("yaptığın işlem olmadı tekrar bak")
            _send_and_record("işlem neden olmadı")

        # Scenario 14: Conversational continuity ("az önce ne yapıyoduk")
        _send_and_record("az önce ne yapıyoduk")

        kids_pre = _child_pids(pid)
        ts0 = time.monotonic()
        delete(engine)
        ctrl.close()
        shutdown_ms = round((time.monotonic() - ts0) * 1000.0, 1)
        kids_post = _child_pids(pid)

    report = {
        "display": os.environ.get("WAYLAND_DISPLAY") or "",
        "capability_count": len(cap_audit),
        "capability_reversibility_counts": by_rev,
        "tray_verification": tray_report,
        "scenarios": scenarios_log,
        "loopguard_before_after": loop_eval,
        "performance_after": {
            "startup_ms": round(startup_ms, 1),
            "rss_mib": after_mem.get("Rss", 0.0),
            "pss_mib": after_mem.get("Pss", 0.0),
            "uss_mib": after_mem.get("Uss", 0.0),
            "idle_cpu_pct": idle_cpu_pct,
            "qml_worst_tick_ms": worst_tick,
            "shutdown_ms": shutdown_ms,
            "children_pre": kids_pre,
            "children_post": kids_post,
            "file_verification_overhead_ms": ver_overhead_ms,
            **micro,
        },
        "live_model_calls": 0,
    }
    out_path = out_dir / "acceptance.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "saved": str(out_path),
        "capability_count": report["capability_count"],
        "capability_reversibility_counts": by_rev,
        "tray_native": tray_report["tray_native_available"],
        "registered_in_physical_kde_tray": tray_report.get("registered_in_physical_kde_tray"),
        "hidden_after_stop": tray_report.get("hidden_after_stop"),
        "snw_before": tray_report["snw_before"],
        "snw_during_unified": tray_report.get("snw_during_unified"),
        "snw_after_stop": tray_report.get("snw_after_stop"),
        "scenario_count": len(scenarios_log),
        "performance_after": report["performance_after"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

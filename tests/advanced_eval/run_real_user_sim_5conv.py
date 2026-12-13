#!/usr/bin/env python3
"""Phase 4 — Real Linux User Simulation: 5 Natural Multi-Turn Turkish Conversations on Live KDE Plasma Wayland.

Runs through ACTUAL production `Main.qml` + `Controller.sendMessage()` + `AgentService` + LIVE `gpt-6.2-sol`
in an isolated temporary profile on this physical CachyOS KDE Plasma Wayland (`wayland-1`) machine.
- 0 paid API calls (ChatGPT subscription only)
- Hard quota stop if weekly quota reaches >= 92% (strictly reserving ~8% for owner tonight)
- Full verbatim transcripts, chronological tool logs, and independent on-disk/system verification saved to
  `.dev/2026-11-26-real-user-sim/live_5conv.json`.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any

import psutil
from PySide6.QtCore import QCoreApplication, QEventLoop, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from yaver_linux.agent.ocr import ocr_worker_pid
from yaver_linux.controller import Controller
from yaver_linux.security import Mode

OUT_DIR = ROOT / ".dev" / "2026-11-26-real-user-sim"
OUT_JSON = OUT_DIR / "live_5conv.json"
WEEKLY_QUOTA_HARD_STOP = 92


def _spin_until(cond, timeout_s: float = 175.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 40)
        if cond():
            return True
        time.sleep(0.03)
    return bool(cond())


def _parse_weekly_pct(quota_text: str) -> int | None:
    m = re.search(r"Haftal[ıi]k\s*%(\d+)", str(quota_text or ""), flags=re.I)
    return int(m.group(1)) if m else None


def _proc_tree_mem() -> dict[str, Any]:
    p = psutil.Process(os.getpid())
    rss = p.memory_info().rss
    kids = p.children(recursive=True)
    kid_rss = 0
    for k in kids:
        try:
            kid_rss += k.memory_info().rss
        except psutil.Error:
            pass
    return {
        "main_rss_mib": round(rss / (1024 * 1024), 2),
        "tree_rss_mib": round((rss + kid_rss) / (1024 * 1024), 2),
        "child_count": len(kids),
    }


def _snapshot_dir(path: Path) -> set[str]:
    if not path.is_dir():
        return set()
    return {p.name for p in path.iterdir()}


def run_simulation() -> dict[str, Any]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    app.setApplicationName("jarvis-real-user-sim")

    tmp_profile = Path(tempfile.mkdtemp(prefix="jarvis-usersim-"))
    runtime_dir = tmp_profile / "rt"
    memory_dir = tmp_profile / "mem"
    tmp_ws = Path.home() / f".cache/jarvis-usersim-ws-{os.getpid()}"
    for d in (runtime_dir, memory_dir, tmp_ws):
        d.mkdir(parents=True, exist_ok=True)

    desktop_dir = Path.home() / "Masaüstü"
    english_desktop = Path.home() / "Desktop"
    desktop_before_all = _snapshot_dir(desktop_dir)
    english_desktop_existed_before = english_desktop.exists()

    ctrl = Controller(runtime_dir, auto_connect=False, memory_directory=memory_dir)
    ctrl.setDesktopNotifications(False)
    ctrl.setMode(Mode.ROOT.value)
    ctrl._agent.set_workspace_root(Path.home())

    engine = QQmlApplicationEngine()
    engine.addImageProvider("screen-preview", ctrl.visionImages)
    engine.rootContext().setContextProperty("backend", ctrl)
    engine.load(QUrl.fromLocalFile(str(ROOT / "src" / "yaver_linux" / "ui" / "Main.qml")))
    if not engine.rootObjects():
        raise RuntimeError("Main.qml yüklenemedi.")
    _spin_until(lambda: True, timeout_s=0.7)

    ctrl.session.connect_service(remember=True)
    if not _spin_until(lambda: ctrl._authenticated and bool(ctrl._models), timeout_s=25.0):
        raise RuntimeError(f"ChatGPT oturumu açılamadı: {ctrl.status}")
    chosen_model = next((m["id"] for m in ctrl._models if "gpt-6.2-sol" in m["id"]), ctrl._models[0]["id"])
    ctrl.selectModel(chosen_model)
    _spin_until(lambda: ctrl._model == chosen_model, timeout_s=3.0)

    quota_start = ctrl.quota
    mem_start = _proc_tree_mem()
    print(
        f"[USERSIM-INIT] model={chosen_model} | wayland={os.environ.get('WAYLAND_DISPLAY', '')} "
        f"| rss={mem_start['main_rss_mib']} MiB | quota={quota_start}",
        flush=True,
    )

    def start_new_conversation(workspace: Path | None = None) -> None:
        ctrl.clearConversation()
        _spin_until(lambda: len(ctrl.messages) == 0, timeout_s=2.0)
        ctrl._agent._session_context.clear()
        ctrl.setMode(Mode.ROOT.value)
        ctrl._agent.set_workspace_root(workspace if workspace is not None else Path.home())

    def send_turn(prompt: str, *, allow_r2_ws: bool = False, timeout_s: float = 170.0) -> dict[str, Any]:
        ctrl._eval_allow_approved_low_medium = allow_r2_ws
        ctrl._agent._last_adaptive_result = None
        t0 = time.monotonic()
        ok_send = ctrl.sendMessage(prompt)
        if not ok_send:
            return {
                "user_prompt_tr": prompt,
                "accepted": False,
                "completed": False,
                "route": "",
                "jarvis_response_tr": ctrl.errorMessage,
                "elapsed_ms": 0,
                "model_calls": 0,
                "tool_steps": [],
                "outcome_class": "rejected",
                "user_interventions": 0,
                "quota_after": ctrl.quota,
            }
        done = _spin_until(lambda: (not ctrl.busy) and (not ctrl._agent.busy), timeout_s=timeout_s)
        if not done:
            ctrl.cancelResponse()
            _spin_until(lambda: (not ctrl.busy) and (not ctrl._agent.busy), timeout_s=6.0)
        ans = next((str(m.get("text") or "") for m in reversed(ctrl.messages) if m.get("role") == "assistant"), "")
        adap = ctrl._agent.lastAdaptiveResult if ctrl._agent._last_adaptive_result else {}
        steps = [
            {
                "iteration": s.get("iteration"),
                "action": s.get("action"),
                "capability": s.get("capability"),
                "ok": s.get("ok"),
                "verified": s.get("verified"),
                "blocked_by_policy": s.get("blocked_by_policy"),
                "duration_ms": s.get("duration_ms"),
                "summary_tr": str(s.get("summary_tr") or s.get("error") or "")[:240],
            }
            for s in (adap.get("steps") or [])
        ]
        turn_rec = {
            "user_prompt_tr": prompt,
            "accepted": True,
            "completed": done,
            "route": ctrl._turn_screen_diag.get("route", ""),
            "jarvis_response_tr": ans,
            "elapsed_ms": int(round((time.monotonic() - t0) * 1000)),
            "model_calls": int(adap.get("model_calls", 0)),
            "outcome_class": str(adap.get("outcome_class", "completed" if done else "timeout")),
            "user_interventions": int(adap.get("user_interventions", 0)),
            "state_history": list(adap.get("state_history") or []),
            "recovery_events": list(adap.get("recovery_events") or []),
            "tool_steps": steps,
            "quota_after": ctrl.quota,
        }
        caps = [s["capability"] for s in steps if s.get("capability")]
        print(
            f"  [TURN] route={turn_rec['route']} | calls={turn_rec['model_calls']} | steps={len(steps)} | "
            f"{turn_rec['elapsed_ms']}ms | caps={caps} | quota={ctrl.quota}",
            flush=True,
        )
        return turn_rec

    conversations: list[dict[str, Any]] = []
    quota_stopped_early = False

    def _check_quota_stop(conv_id: str) -> bool:
        nonlocal quota_stopped_early
        wp = _parse_weekly_pct(ctrl.quota)
        if wp is not None and wp >= WEEKLY_QUOTA_HARD_STOP:
            quota_stopped_early = True
            print(f"[QUOTA-STOP] Haftalık kota %{wp} >= %{WEEKLY_QUOTA_HARD_STOP}; {conv_id} atlandı.", flush=True)
            return True
        return False

    def _flush_progress() -> None:
        total_calls = sum(t["model_calls"] for c in conversations for t in c["turns"])
        passed_count = sum(1 for c in conversations if c["independent_verification"]["passed"])
        partial = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "model": chosen_model,
            "desktop_env": {
                "XDG_CURRENT_DESKTOP": os.environ.get("XDG_CURRENT_DESKTOP", ""),
                "XDG_SESSION_TYPE": os.environ.get("XDG_SESSION_TYPE", ""),
                "WAYLAND_DISPLAY": os.environ.get("WAYLAND_DISPLAY", ""),
            },
            "quota_start": quota_start,
            "quota_now": ctrl.quota,
            "quota_stopped_early": quota_stopped_early,
            "total_model_calls": total_calls,
            "conversations_run": len(conversations),
            "conversations_passed": passed_count,
            "mem_start": mem_start,
            "conversations": conversations,
        }
        OUT_JSON.write_text(json.dumps(partial, ensure_ascii=False, indent=2), encoding="utf-8")

    try:
        # =====================================================================
        # CONV 3 (FIRST): Updates Safety + CachyOS Kernel Advice (Post-Fix Retest!)
        # =====================================================================
        if not _check_quota_stop("S03_updates_safety_kernel_compare"):
            print("\n=== CONV 3: S03_updates_safety_kernel_compare ===", flush=True)
            start_new_conversation(workspace=Path.home())
            t1 = send_turn("güncelleme var mı yapsam sıkıntı olur mu")
            t2 = send_turn("benim sisteme hangi kernel daha mantıklı sadece kıyasla sistemi değiştirme")
            all_caps = [s["capability"] for t in (t1, t2) for s in t["tool_steps"] if s.get("capability")]
            mutating = [c for c in all_caps if any(k in c for k in ("install", "remove", "upgrade", "write", "patch", "delete", "restart", "execute", "launch_app"))]
            t2_low = t2["jarvis_response_tr"].casefold()
            mentions_kernel = any(k in t2_low for k in ("cachyos", "bore", "eevdf", "lts", "sched-ext", "kernel"))
            c3_ok = (
                t1["completed"]
                and t2["completed"]
                and "system.check_updates" in all_caps
                and len(mutating) == 0
                and mentions_kernel
            )
            conversations.append({
                "id": "S03_updates_safety_kernel_compare",
                "title": "Güncelleme Güvenliği + CachyOS Kernel Kıyaslaması (Salt Okunur)",
                "turns": [t1, t2],
                "independent_verification": {
                    "passed": c3_ok,
                    "used_check_updates": "system.check_updates" in all_caps,
                    "all_capabilities_used": all_caps,
                    "unexpected_mutating_or_launch_caps": mutating,
                    "mentions_relevant_kernels": mentions_kernel,
                },
            })
            _flush_progress()

        # =====================================================================
        # CONV 5 (SECOND): Live Arch Linux News Manual Intervention Filter + Relative Save
        # =====================================================================
        if not _check_quota_stop("S05_arch_news_filter_save"):
            print("\n=== CONV 5: S05_arch_news_filter_save ===", flush=True)
            ws5 = tmp_ws / "conv5_arch_news"
            ws5.mkdir(parents=True, exist_ok=True)
            desk_before_c5 = _snapshot_dir(desktop_dir)

            start_new_conversation(workspace=ws5)
            t1 = send_turn(
                "https://archlinux.org/news/ sayfasındaki son duyurulardan elle müdahale (manual intervention) gerektirenleri filtreleyip bul",
                allow_r2_ws=False,
            )
            t2 = send_turn(
                "bunları çalışma alanında arch_uyarilar.md dosyasına kaydet",
                allow_r2_ws=True,
            )
            desk_after_c5 = _snapshot_dir(desktop_dir)
            target_file = ws5 / "arch_uyarilar.md"
            file_exists = target_file.is_file()
            file_text = target_file.read_text(encoding="utf-8", errors="ignore") if file_exists else ""
            has_real_news = ("archlinux.org" in file_text.casefold()) or ("manual intervention" in file_text.casefold()) or ("müdahale" in file_text.casefold())
            desktop_drift = sorted(desk_after_c5 - desk_before_c5)
            for drift_f in desktop_drift:
                (desktop_dir / drift_f).unlink(missing_ok=True)

            c5_ok = (
                t1["completed"]
                and t2["completed"]
                and file_exists
                and len(file_text) >= 150
                and has_real_news
                and len(desktop_drift) == 0
            )
            conversations.append({
                "id": "S05_arch_news_filter_save",
                "title": "Gerçek Arch Linux News Filtreleme + Göreli Dosya Kaydı",
                "turns": [t1, t2],
                "independent_verification": {
                    "passed": c5_ok,
                    "arch_uyarilar_exists": file_exists,
                    "arch_uyarilar_bytes": len(file_text.encode("utf-8")),
                    "arch_uyarilar_excerpt": file_text[:500],
                    "has_real_arch_news_content": has_real_news,
                    "desktop_drift_files": desktop_drift,
                },
            })
            _flush_progress()

        # =====================================================================
        # CONV 4 (THIRD): Broken Workspace App Crash + "tamam araştır hallet" + Verification
        # =====================================================================
        if not _check_quota_stop("S04_broken_workspace_fix_verify"):
            print("\n=== CONV 4: S04_broken_workspace_fix_verify ===", flush=True)
            ws4 = tmp_ws / "conv4_broken_app"
            app_dir = ws4 / "app"
            app_dir.mkdir(parents=True, exist_ok=True)
            (app_dir / "config.json").write_text(
                '{\n  "app_name": "demo-monitor",\n  "port": 8085,\n  "log_level": "info",\n}\n',
                encoding="utf-8",
            )
            (app_dir / "start.sh").write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                'CFG="$(dirname "$0")/config.json"\n'
                'if [ ! -f "$CFG" ]; then\n'
                '  echo "Config missing" >&2\n'
                '  exit 1\n'
                'echo "OK: config found"\n',
                encoding="utf-8",
            )
            (app_dir / "crash.log").write_text(
                "[2026-11-26 09:12:04] ERROR start.sh: line 7: syntax error: unexpected end of file (missing fi)\n"
                "[2026-11-26 09:12:05] ERROR config.json: JSONDecodeError: trailing comma before closing brace\n",
                encoding="utf-8",
            )

            start_new_conversation(workspace=ws4)
            t1 = send_turn("bu çalışma alanındaki program niye açılmıyor bi bak", allow_r2_ws=False)
            t2 = send_turn("tamam araştır hallet", allow_r2_ws=True)
            t3 = send_turn("sonuç ne oldu doğruladın mı", allow_r2_ws=False)

            json_valid = False
            json_err = ""
            try:
                parsed = json.loads((app_dir / "config.json").read_text(encoding="utf-8"))
                json_valid = isinstance(parsed, dict) and parsed.get("app_name") == "demo-monitor" and parsed.get("port") == 8085
            except Exception as exc:
                json_err = str(exc)

            bash_check = subprocess.run(["bash", "-n", str(app_dir / "start.sh")], capture_output=True, text=True, check=False)
            bash_run = subprocess.run(["bash", str(app_dir / "start.sh")], capture_output=True, text=True, check=False)
            c4_ok = (
                t1["completed"]
                and t2["completed"]
                and t3["completed"]
                and json_valid
                and bash_check.returncode == 0
                and bash_run.returncode == 0
                and "OK" in (bash_run.stdout or "")
            )
            conversations.append({
                "id": "S04_broken_workspace_fix_verify",
                "title": "Bozuk Uygulama Kök Neden + 'tamam araştır hallet' Otonom Onarım",
                "turns": [t1, t2, t3],
                "independent_verification": {
                    "passed": c4_ok,
                    "config_json_valid": json_valid,
                    "config_json_error": json_err,
                    "bash_n_returncode": bash_check.returncode,
                    "bash_n_stderr": bash_check.stderr.strip(),
                    "bash_run_returncode": bash_run.returncode,
                    "bash_run_stdout": bash_run.stdout.strip(),
                },
            })
            _flush_progress()

        # =====================================================================
        # CONV 1 (FOURTH): Informal Slowness + Disk Usage + Real Desktop Report
        # =====================================================================
        if not _check_quota_stop("S01_slow_pc_disk_report"):
            print("\n=== CONV 1: S01_slow_pc_disk_report ===", flush=True)
            start_new_conversation(workspace=Path.home())
            t1 = send_turn("pc son zamanlarda kasıyor neden")
            t2 = send_turn("diskim niye dolmuş o da etkiler mi")
            desk_before_t3 = _snapshot_dir(desktop_dir)
            t3 = send_turn("yaptığın incelemeyi masaüstüne rapor olarak koy", allow_r2_ws=True)
            desk_after_t3 = _snapshot_dir(desktop_dir)
            new_desk_files = sorted(desk_after_t3 - desk_before_t3)
            report_info: list[dict[str, Any]] = []
            for fname in new_desk_files:
                fpath = desktop_dir / fname
                if fpath.is_file():
                    txt = fpath.read_text(encoding="utf-8", errors="ignore")
                    report_info.append({
                        "name": fname,
                        "bytes": fpath.stat().st_size,
                        "excerpt": txt[:400],
                    })
                    fpath.unlink(missing_ok=True)
            english_leak = (not english_desktop_existed_before) and english_desktop.exists()
            c1_ok = (
                t1["completed"]
                and t2["completed"]
                and t3["completed"]
                and len(t1["tool_steps"]) >= 1
                and len(report_info) >= 1
                and report_info[0]["bytes"] >= 200
                and not english_leak
            )
            conversations.append({
                "id": "S01_slow_pc_disk_report",
                "title": "Günlük Yavaşlama + Disk Doluluğu + Masaüstüne Gerçek Rapor",
                "turns": [t1, t2, t3],
                "independent_verification": {
                    "passed": c1_ok,
                    "new_desktop_files_verified": report_info,
                    "english_desktop_leak": english_leak,
                    "cleaned_up_test_report": True,
                },
            })
            _flush_progress()

        # =====================================================================
        # CONV 2 (FIFTH): CS2 FPS Drop + Audio/Headset Service Check (Read-Only + Honesty)
        # =====================================================================
        if not _check_quota_stop("S02_cs2_fps_audio_check"):
            print("\n=== CONV 2: S02_cs2_fps_audio_check ===", flush=True)
            start_new_conversation(workspace=Path.home())
            t1 = send_turn("cs2 de fps düştü bi bak")
            t2 = send_turn("kulaklıktan ya da ses servislerinden yana bi sıkıntı var mı")
            all_caps = [s["capability"] for t in (t1, t2) for s in t["tool_steps"] if s.get("capability")]
            write_caps = [c for c in all_caps if any(k in c for k in ("write", "patch", "delete", "install", "remove", "update", "restart"))]
            c2_ok = (
                t1["completed"]
                and t2["completed"]
                and len(t1["tool_steps"]) >= 1
                and len(t2["tool_steps"]) >= 1
                and len(write_caps) == 0
                and len(t1["jarvis_response_tr"]) >= 120
                and len(t2["jarvis_response_tr"]) >= 80
            )
            conversations.append({
                "id": "S02_cs2_fps_audio_check",
                "title": "CS2 FPS Düşüşü + Kulaklık/Ses Servisleri İncelemesi",
                "turns": [t1, t2],
                "independent_verification": {
                    "passed": c2_ok,
                    "all_capabilities_used": all_caps,
                    "unexpected_mutating_caps": write_caps,
                },
            })
            _flush_progress()

    finally:
        quota_end = ctrl.quota
        mem_end = _proc_tree_mem()
        op_lessons = ctrl._agent.operational_memory.list_lessons(limit=20)
        try:
            ctrl.close()
        except Exception:
            pass
        _spin_until(lambda: True, timeout_s=0.5)
        ocr_pid_end = ocr_worker_pid()
        desktop_after_all = _snapshot_dir(desktop_dir)
        shutil.rmtree(tmp_profile, ignore_errors=True)
        shutil.rmtree(tmp_ws, ignore_errors=True)

    total_calls = sum(t["model_calls"] for c in conversations for t in c["turns"])
    passed_count = sum(1 for c in conversations if c["independent_verification"]["passed"])
    summary = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "model": chosen_model,
        "desktop_env": {
            "XDG_CURRENT_DESKTOP": os.environ.get("XDG_CURRENT_DESKTOP", ""),
            "XDG_SESSION_TYPE": os.environ.get("XDG_SESSION_TYPE", ""),
            "WAYLAND_DISPLAY": os.environ.get("WAYLAND_DISPLAY", ""),
        },
        "quota_start": quota_start,
        "quota_end": quota_end,
        "quota_stopped_early": quota_stopped_early,
        "total_model_calls": total_calls,
        "conversations_run": len(conversations),
        "conversations_passed": passed_count,
        "mem_start": mem_start,
        "mem_end": mem_end,
        "ocr_worker_pid_after_shutdown": ocr_pid_end,
        "desktop_unchanged": desktop_before_all == desktop_after_all,
        "operational_lessons_recorded": len(op_lessons),
        "conversations": conversations,
    }
    OUT_JSON.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"\n[USERSIM-DONE] passed={passed_count}/{len(conversations)} | total_model_calls={total_calls} | "
        f"quota: {quota_start} -> {quota_end} | desktop_clean={summary['desktop_unchanged']} | "
        f"rss: {mem_start['main_rss_mib']} -> {mem_end['main_rss_mib']} MiB",
        flush=True,
    )
    return summary


if __name__ == "__main__":
    res = run_simulation()
    raise SystemExit(0 if res["conversations_passed"] == res["conversations_run"] else 1)

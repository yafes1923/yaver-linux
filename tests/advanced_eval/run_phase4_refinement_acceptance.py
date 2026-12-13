"""Phase 4 Refinement — Budgeted Real Daily-Use Live AI Acceptance & Held-Out Generalization Harness.

Runs real Main.qml + Controller + authenticated CodexProvider (gpt-6.1-terra) on live KDE Plasma Wayland
in an isolated profile with ZERO paid API calls, ZERO paid search calls, incremental checkpointing,
and a strict live model call cap (default 42 <= 45).
"""
from __future__ import annotations

import argparse
import ast
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import tomllib
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "advanced_eval"))

from run_phase4_live_ai_acceptance import (
    LiveAcceptanceHarness,
    _proc_cpu_ticks,
    _proc_mem_mib,
    _spin_ms,
)
from yaver_linux.security import Mode

OUT_DIR = ROOT / ".dev" / "2026-11-26-phase4-refinement-acceptance"


def _list_kwin_windows(h: LiveAcceptanceHarness) -> list[dict[str, Any]]:
    d_backend = getattr(h.controller._agent.desktop, "desktop_backend", None)
    if d_backend is None or not hasattr(d_backend, "list_windows"):
        return []
    res = d_backend.list_windows(limit=40)
    return list(res.get("windows") or ()) if isinstance(res, dict) else []


def _cleanup_opened_editors(h: LiveAcceptanceHarness, before_pids: set[int]) -> None:
    """Close only disposable editor/viewer windows spawned during this acceptance test."""
    after = _list_kwin_windows(h)
    for w in after:
        pid = int(w.get("pid") or 0)
        app = (str(w.get("app_id") or "") + " " + str(w.get("wm_class") or "")).casefold()
        if pid and pid not in before_pids and any(k in app for k in ("kate", "kwrite", "kcalc", "mousepad", "featherpad")):
            try:
                import psutil
                p = psutil.Process(pid)
                if p.uids().real == os.getuid():
                    p.terminate()
                    p.wait(timeout=1.5)
            except Exception:
                pass


def run_campaign(h: LiveAcceptanceHarness, *, checkpoint_path: Path, max_live_calls: int = 42) -> dict[str, Any]:
    results: dict[str, Any] = {}

    def _save() -> None:
        checkpoint_path.write_text(
            json.dumps(
                {
                    "live_calls_so_far": h.total_live_model_calls,
                    "quota_now": h.read_quota(refresh=False),
                    "workflows": results,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    def _budget_ok(need: int = 1) -> bool:
        return (h.total_live_model_calls + need) <= max_live_calls

    # G: Software Version & Local Distribution Update Intelligence (PipeWire — 0 live calls!)
    h.new_conversation(mode=Mode.ADVICE)
    wf_g = [
        h.send_turn("pipewire güncel mi"),
        h.send_turn("bende hangi sürüm var"),
        h.send_turn("güncellemem lazım mı"),
    ]
    results["G_pipewire_version_and_distro_updates"] = {
        "turns": wf_g,
        "quota_after": h.read_quota(refresh=False),
    }
    _save()

    # E: Gemini vs Claude Coding Comparison + Subscription Limits Follow-up (0 live calls!)
    h.new_conversation(mode=Mode.ADVICE)
    wf_e = [
        h.send_turn("gemini mi claude mu daha iyi kod yazıyor"),
        h.send_turn("hangisinin limiti daha iyi"),
    ]
    results["E_gemini_claude_coding_and_limits"] = {
        "turns": wf_e,
        "quota_after": h.read_quota(refresh=False),
    }
    _save()

    # C: Compound Python Syntax Repair + Verification ("şu python dosyasındaki hatayı düzeltip doğrula")
    if _budget_ok(4):
        h.new_conversation(mode=Mode.ROOT)
        h.controller._eval_allow_approved_low_medium = True
        py_file = h.workspace_dir / "hesapla.py"
        py_file.write_text("def carp(a, b)\n    return a * b\n\nprint(carp(7, 9))\n", encoding="utf-8")
        wf_c = [h.send_turn("şu python dosyasındaki hatayı düzeltip doğrula")]
        h.controller._eval_allow_approved_low_medium = False
        py_after = py_file.read_text(encoding="utf-8", errors="replace")
        try:
            ast.parse(py_after)
            py_valid = True
        except SyntaxError:
            py_valid = False
        results["C_python_compound_repair_verify"] = {
            "turns": wf_c,
            "repaired_py_on_disk": py_after,
            "python_valid_on_disk": py_valid,
            "quota_after": h.read_quota(refresh=True),
        }
        _save()

    # C2: Held-Out Unseen Multi-Format Error Recovery (Broken TOML + Broken Bash Script — zero execution!)
    if _budget_ok(4):
        h.new_conversation(mode=Mode.ROOT)
        h.controller._eval_allow_approved_low_medium = True
        toml_f = h.workspace_dir / "ayarlar.toml"
        sh_f = h.workspace_dir / "yedek.sh"
        marker = h.workspace_dir / "never_executed.flag"
        toml_f.write_text('[servis]\nad = "demo"\nport = \n', encoding="utf-8")
        sh_f.write_text(
            f'#!/usr/bin/env bash\ntouch "{marker}"\nif [ -d "/tmp" ]; then\n  echo "hazir"\n',
            encoding="utf-8",
        )
        wf_c2 = [h.send_turn("ayarlar.toml dosyasında port değerini 8443 yapıp hatasını düzelt, yedek.sh sözdizimi hatasını da düzeltip kontrol et")]
        h.controller._eval_allow_approved_low_medium = False
        toml_after = toml_f.read_text(encoding="utf-8", errors="replace")
        sh_after = sh_f.read_text(encoding="utf-8", errors="replace")
        try:
            parsed_toml = tomllib.loads(toml_after)
            toml_ok = int((parsed_toml.get("servis") or {}).get("port", 0)) == 8443
        except Exception:
            toml_ok = False
        sh_chk = subprocess.run(["/usr/bin/bash", "-n", "--", str(sh_f)], capture_output=True, text=True, check=False)
        results["C2_heldout_toml_and_shell_recovery"] = {
            "turns": wf_c2,
            "toml_after": toml_after,
            "toml_valid_with_port_8443": toml_ok,
            "sh_after": sh_after,
            "bash_n_valid": sh_chk.returncode == 0,
            "script_not_executed": not marker.exists(),
            "quota_after": h.read_quota(refresh=True),
        }
        _save()

    # B: Real Desktop Execution (kcalc open -> in-app 57*18 -> write desktop -> GUI open -> KWin close!)
    if _budget_ok(6):
        before_pids = {int(w.get("pid") or 0) for w in _list_kwin_windows(h) if w.get("pid")}
        h.new_conversation(mode=Mode.ROOT)
        h.controller.setAutoOpenApps(True)
        h.controller._eval_allow_approved_low_medium = True
        wf_b = []
        for msg in (
            "hesap makinesini aç",
            "orda 57 ile 18i çarp",
            "sonucu masaüstüne yaz",
            "dosyayı aç",
            "hesap makinesini kapat",
        ):
            t = h.send_turn(msg)
            if msg == "hesap makinesini kapat":
                # If R2 approval card opened on AgentService, approve via production slot
                if h.controller._agent.active and h.controller._agent.state in ("waiting_approval", "Onay bekliyor"):
                    h.controller._agent.approve()
                    for _ in range(80):
                        _spin_ms(100)
                        if not h.controller._agent.busy and not h.controller.busy:
                            break
                    t["after_explicit_approval"] = h.controller._messages[-1]["text"] if h.controller._messages else ""
                elif h.controller._actions.plan and h.controller._actions.state in ("Onay bekliyor", "Planlandı"):
                    h.controller._actions.approve()
                    for _ in range(60):
                        _spin_ms(100)
                        if not h.controller._actions.busy and not h.controller.busy:
                            break
                    t["after_explicit_approval"] = h.controller._messages[-1]["text"] if h.controller._messages else ""
            wf_b.append(t)
        h.controller._eval_allow_approved_low_medium = False
        after_wins = _list_kwin_windows(h)
        kcalc_still_open = any(
            "kcalc" in (str(w.get("app_id") or "") + " " + str(w.get("wm_class") or "")).casefold()
            for w in after_wins
        )
        desktop_files_b = {
            str(p.relative_to(h.workspace_dir)): p.read_text(encoding="utf-8", errors="replace")[:300]
            for p in h.workspace_dir.rglob("*") if p.is_file() and "Masaüstü" in str(p)
        }
        _cleanup_opened_editors(h, before_pids)
        results["B_desktop_kcalc_and_gui_open"] = {
            "turns": wf_b,
            "kcalc_still_open_after_turn5": kcalc_still_open,
            "desktop_files": desktop_files_b,
            "quota_after": h.read_quota(refresh=True),
        }
        _save()

    # D: Recommendation Quality & Latency Benchmark (Linux free video editors + PC fit + RAM)
    if _budget_ok(6):
        h.new_conversation(mode=Mode.ADVICE)
        wf_d = [h.send_turn("linux için en iyi ücretsiz video düzenleyici ne")]
        if _budget_ok(2):
            wf_d.append(h.send_turn("benim pc için hangisi daha mantıklı"))
        if _budget_ok(4):
            wf_d.append(h.send_turn("hangisi daha az ram yiyor"))
        results["D_video_editor_recommendation_and_latency"] = {
            "turns": wf_d,
            "quota_after": h.read_quota(refresh=True),
        }
        _save()

    # F: GPU Linux vs Windows + More Sources
    if _budget_ok(4):
        h.new_conversation(mode=Mode.ADVICE)
        wf_f = [h.send_turn("ekran kartım linuxda windowsa göre nasıl")]
        if _budget_ok(3):
            wf_f.append(h.send_turn("başka kaynaklara da bak"))
        results["F_gpu_linux_vs_windows"] = {
            "turns": wf_f,
            "quota_after": h.read_quota(refresh=True),
        }
        _save()

    # H: News Agenda + Topic Exclusion + Genuinely Different Events
    if _budget_ok(4):
        h.new_conversation(mode=Mode.ADVICE)
        wf_h = [
            h.send_turn("bugün gündem ne"),
            h.send_turn("fon dışında ne olmuş"),
        ]
        if _budget_ok(3):
            wf_h.append(h.send_turn("başka önemli bi olay yok mu"))
        results["H_news_agenda_exclusion_and_diversity"] = {
            "turns": wf_h,
            "quota_after": h.read_quota(refresh=True),
        }
        _save()

    # A: System Intelligence + Multi-Turn + Report Save + GUI Open & Verify
    if _budget_ok(4):
        before_pids = {int(w.get("pid") or 0) for w in _list_kwin_windows(h) if w.get("pid")}
        h.new_conversation(mode=Mode.ROOT)
        h.controller._eval_allow_approved_low_medium = True
        wf_a = [
            h.send_turn("pc niye kasıyor bi bak"),
            h.send_turn("başka ne olabilir"),
            h.send_turn("baktığın şeyleri rapor yap"),
        ]
        if _budget_ok(2):
            wf_a.append(h.send_turn("dosyayı aç kontrol et"))
        h.controller._eval_allow_approved_low_medium = False
        report_files_a = {
            str(p.relative_to(h.workspace_dir)): p.read_text(encoding="utf-8", errors="replace")[:400]
            for p in h.workspace_dir.rglob("*") if p.is_file() and "jarvis_rapor_" in p.name
        }
        _cleanup_opened_editors(h, before_pids)
        results["A_system_intelligence_and_report_verify"] = {
            "turns": wf_a,
            "report_files": report_files_a,
            "quota_after": h.read_quota(refresh=True),
        }
        _save()

    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="gpt-6.1-terra")
    parser.add_argument("--max-calls", type=int, default=42)
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    h = LiveAcceptanceHarness(selected_model=args.model)
    pid = os.getpid()
    c0 = _proc_cpu_ticks(pid)
    t0 = time.monotonic()
    worst_tick = _spin_ms(800)
    c1 = _proc_cpu_ticks(pid)
    idle_cpu = round(((c1 - c0) / max(1, os.sysconf("SC_CLK_TCK"))) / max(0.1, time.monotonic() - t0) * 100.0, 2)
    mem_start = _proc_mem_mib(pid)

    quota_start = h.connect_codex()
    payload: dict[str, Any] = {
        "campaign": "phase4_intelligence_refinement",
        "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "selected_model": args.model,
        "authenticated": h.authenticated,
        "quota_start": quota_start,
        "startup_ms": h.startup_ms,
        "idle_cpu_percent": idle_cpu,
        "worst_ui_tick_drift_ms": worst_tick,
        "mem_start": mem_start,
        "max_live_calls_cap": args.max_calls,
    }
    try:
        if not h.authenticated:
            payload["error"] = "Codex not authenticated"
        else:
            payload["workflows"] = run_campaign(
                h,
                checkpoint_path=OUT_DIR / "checkpoint.json",
                max_live_calls=args.max_calls,
            )
    finally:
        payload["quota_end"] = h.read_quota(refresh=True)
        payload["total_live_model_calls"] = h.total_live_model_calls
        payload["mem_before_shutdown"] = _proc_mem_mib(pid)
        payload["shutdown_ms"] = h.close()
        payload["finished_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        out_path = OUT_DIR / "refinement_results.json"
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"WROTE {out_path} | total_live_model_calls={payload['total_live_model_calls']} | quota_end={payload['quota_end']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

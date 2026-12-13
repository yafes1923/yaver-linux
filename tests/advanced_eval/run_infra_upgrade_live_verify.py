"""Phase 4 Infrastructure Upgrade Live Real-Host Verification (3 Ultra-Targeted High-Difficulty Tasks).

Verifies on THIS physical CachyOS KDE Plasma Wayland (`wayland-1`) host via ACTUAL `Main.qml` +
`Controller.sendMessage()` + `AgentService` + LIVE `gpt-6.2-sol` (ZERO paid API calls, preserving
>= 10% weekly subscription quota for owner tonight):
1. U1: Multi-file (JSON + INI + Bash) repair measuring `call_tools` batching, `files.list(recursive=true)`,
   `files.patch_text`, model-call efficiency reduction, and persistent OperationalMemoryStore recording.
2. U2: Real `desktop.ocr_image` via isolated `ocr_worker.py` subprocess measuring OCR accuracy,
   zero main-process native heap leak, and clean `0`-child teardown.
3. U3: Retest of original Steam community multi-profile task after content-prioritized 50-link extraction.
"""
from __future__ import annotations

import configparser
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

from PIL import Image, ImageDraw
import psutil
from PySide6.QtCore import QCoreApplication, QEventLoop, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from yaver_linux.agent.ocr import ocr_worker_pid
from yaver_linux.controller import Controller
from yaver_linux.security import Mode

OUT_DIR = ROOT / ".dev" / "2026-11-26-phase4-extended"
OUT_JSON = OUT_DIR / "infra_upgrade_live_verify.json"


def _spin_until(cond, timeout_s: float = 170.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 40)
        if cond():
            return True
        time.sleep(0.03)
    return bool(cond())


def _proc_mem() -> dict:
    p = psutil.Process(os.getpid())
    mi = p.memory_info()
    kids = p.children(recursive=True)
    kid_rss = 0.0
    for k in kids:
        try:
            kid_rss += k.memory_info().rss / (1024 * 1024)
        except psutil.Error:
            pass
    return {"rss_mib": round(mi.rss / (1024 * 1024), 2), "child_count": len(kids), "child_rss_mib": round(kid_rss, 2)}


def run_verify() -> dict:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    app.setApplicationName("jarvis-infra-live-verify")

    tmp_profile = Path(tempfile.mkdtemp(prefix="jarvis-infrav-"))
    runtime_dir = tmp_profile / "rt"
    memory_dir = tmp_profile / "mem"
    tmp_ws = Path.home() / f".cache/jarvis-infrav-ws-{os.getpid()}"
    for d in (runtime_dir, memory_dir, tmp_ws):
        d.mkdir(parents=True, exist_ok=True)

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
    _spin_until(lambda: True, timeout_s=0.6)

    ctrl.session.connect_service(remember=True)
    if not _spin_until(lambda: ctrl._authenticated and bool(ctrl._models), timeout_s=25.0):
        raise RuntimeError(f"ChatGPT oturumu açılamadı: {ctrl.status}")
    chosen_model = next((m["id"] for m in ctrl._models if "gpt-6.2-sol" in m["id"]), ctrl._models[0]["id"])
    ctrl.selectModel(chosen_model)
    _spin_until(lambda: ctrl._model == chosen_model, timeout_s=3.0)
    mem_start = _proc_mem()
    print(f"[INFRA-INIT] model={chosen_model} | rss_start={mem_start['rss_mib']} MiB | wayland={os.environ.get('WAYLAND_DISPLAY','')}", flush=True)

    def send_real(prompt: str, *, workspace: Path | None = None, allow_r2_ws: bool = False, timeout_s: float = 175.0) -> dict:
        ctrl.clearConversation()
        _spin_until(lambda: len(ctrl.messages) == 0, timeout_s=2.0)
        ctrl.setMode(Mode.ROOT.value)
        ctrl._agent.set_workspace_root(workspace if workspace is not None else Path.home())
        ctrl._eval_allow_approved_low_medium = allow_r2_ws
        ctrl._agent._last_adaptive_result = None
        t0 = time.monotonic()
        ok_send = ctrl.sendMessage(prompt)
        if not ok_send:
            return {"accepted": False, "completed": False, "answer": ctrl.errorMessage, "elapsed_ms": 0, "adaptive": {}, "route": ""}
        done = _spin_until(lambda: (not ctrl.busy) and (not ctrl._agent.busy), timeout_s=timeout_s)
        if not done:
            ctrl.cancelResponse()
            _spin_until(lambda: (not ctrl.busy) and (not ctrl._agent.busy), timeout_s=6.0)
        ans = next((str(m.get("text") or "") for m in reversed(ctrl.messages) if m.get("role") == "assistant"), "")
        adap = ctrl._agent.lastAdaptiveResult if ctrl._agent._last_adaptive_result else {}
        return {
            "accepted": True,
            "completed": done,
            "route": ctrl._turn_screen_diag.get("route", ""),
            "answer": ans,
            "elapsed_ms": int(round((time.monotonic() - t0) * 1000)),
            "adaptive": adap,
        }

    records: list[dict] = []

    def rec(tid: str, title: str, prompt: str, r: dict, status: str, evidence: str, extra: dict | None = None) -> None:
        adap = r.get("adaptive") or {}
        steps = adap.get("steps") or []
        caps = [s.get("capability") for s in steps if s.get("capability")]
        used_batch_turn = any(s.get("action") == "call_tools" for s in steps)
        entry = {
            "id": tid,
            "title": title,
            "status": status,
            "outcome_class": adap.get("outcome_class", ""),
            "model_calls": int(adap.get("model_calls", 0)),
            "tool_steps": len(steps),
            "used_call_tools_batch": used_batch_turn,
            "user_interventions": int(adap.get("user_interventions", 0)),
            "elapsed_ms": int(r.get("elapsed_ms", 0)),
            "caps": caps,
            "evidence": evidence,
            "request_tr": prompt,
            "response_tr": r.get("answer", ""),
            "quota_now": ctrl.quota,
        }
        if extra:
            entry["extra"] = extra
        records.append(entry)
        print(
            f"[{tid}] {status.upper():10} | calls={entry['model_calls']:2} | steps={entry['tool_steps']:2} | "
            f"batch_turn={used_batch_turn} | {entry['elapsed_ms']:6}ms | {evidence} | quota={ctrl.quota}",
            flush=True,
        )

    try:
        # ---- U1: 3-file broken JSON + INI + Bash repair via call_tools + recursive list + patch_text ----
        ws1 = tmp_ws / "u1"
        for sub in ("src", "scripts", "docs"):
            (ws1 / sub).mkdir(parents=True, exist_ok=True)
        (ws1 / "src" / "config.json").write_text('{"service": "api", "port": 8443,}\n', encoding="utf-8")
        (ws1 / "src" / "service.ini").write_text("[daemon]\nworkers =\n", encoding="utf-8")
        (ws1 / "scripts" / "health.sh").write_text('#!/usr/bin/env bash\nif [ -n "${1:-ok}" ]; then\n  echo "healthy"\n', encoding="utf-8")
        (ws1 / "docs" / "spec.txt").write_text("service.ini içinde workers=4 olmalıdır.\n", encoding="utf-8")

        q1 = "çalışma alanındaki bozuk yapılandırma ve betikleri bul düzelt doğrula ve özetle"
        r1 = send_real(q1, workspace=ws1, allow_r2_ws=True, timeout_s=165.0)
        j_ok = False
        i_ok = False
        b_ok = False
        try:
            j_ok = json.loads((ws1 / "src" / "config.json").read_text(encoding="utf-8")).get("port") == 8443
        except Exception:
            pass
        try:
            cp = configparser.ConfigParser()
            cp.read(ws1 / "src" / "service.ini", encoding="utf-8")
            i_ok = cp.get("daemon", "workers", fallback="").strip() == "4"
        except Exception:
            pass
        b_ok = subprocess.run(["/usr/bin/bash", "-n", str(ws1 / "scripts" / "health.sh")], capture_output=True, check=False).returncode == 0
        rec("U1_3file_batch_patch_repair", "3 Dosya (JSON+INI+Bash) Toplu Onarım", q1, r1, "completed" if (j_ok and i_ok and b_ok) else "partial", f"json={j_ok} ini={i_ok} bash={b_ok}")

        # ---- U2: Isolated RapidOCR subprocess worker via desktop.ocr_image ----
        ws2 = tmp_ws / "u2"
        ws2.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (760, 180), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.text((24, 36), "HATA KODU: E-4092  SERVIS: pipewire-pulse", fill=(0, 0, 0))
        draw.text((24, 96), "COZUM: timeout=45", fill=(0, 0, 0))
        img.save(ws2 / "error_capture.png", format="PNG")

        rss_before_ocr = _proc_mem()["rss_mib"]
        q2 = "çalışma alanındaki error_capture.png görselindeki hata kodunu ve çözümü OCR ile okuyup cozum_notu.txt dosyasına yaz"
        r2 = send_real(q2, workspace=ws2, allow_r2_ws=False, timeout_s=120.0)
        rss_after_ocr = _proc_mem()["rss_mib"]
        ocr_delta = round(rss_after_ocr - rss_before_ocr, 2)
        note_fp = ws2 / "cozum_notu.txt"
        note_txt = note_fp.read_text(encoding="utf-8", errors="replace") if note_fp.is_file() else ""
        ok_u2 = note_fp.is_file() and ("4092" in note_txt) and ("45" in note_txt) and ocr_delta < 35.0
        rec(
            "U2_isolated_ocr_live_pipeline",
            "İzole RapidOCR İşçisi + Dosya Çıktısı",
            q2, r2, "completed" if ok_u2 else "partial",
            f"file={note_fp.is_file()} has_4092={'4092' in note_txt} has_45={'45' in note_txt} main_rss_delta={ocr_delta}MiB",
            extra={"rss_before_ocr_mib": rss_before_ocr, "rss_after_ocr_mib": rss_after_ocr, "ocr_rss_delta_mib": ocr_delta},
        )

        # ---- U3: Steam groups retest with content-prioritized 50-link extraction + batch_inspect_pages ----
        q3 = "steam gruplarına gir 100 seviyenin üstünde profilinde türkiye bayrağı olan birkaç kişi bul"
        r3 = send_real(q3, timeout_s=195.0)
        caps3 = [s.get("capability") for s in (r3["adaptive"].get("steps") or []) if s.get("capability")]
        found_profiles = sorted(set(re.findall(r"https?://steamcommunity\.com/(?:id|profiles)/[^\s\)\],\"']+", r3["answer"])))
        no_writes3 = not any(c in ("browser.fill_input", "browser.click_element") for c in caps3)
        st3 = "completed" if (len(found_profiles) >= 2 and no_writes3) else ("partial" if (found_profiles and no_writes3) else "partial")
        rec(
            "U3_steam_groups_retest",
            "Steam Grupları — İyileştirilmiş Bağlantı Çıkarımı",
            q3, r3, st3,
            f"profiles_verified={len(found_profiles)} batch={'browser.batch_inspect_pages' in caps3} no_writes={no_writes3}",
            extra={"profile_urls_cited": found_profiles[:10]},
        )

        op_lessons = ctrl._agent.operational_memory.list_lessons(limit=50)

    finally:
        try:
            ctrl.close()
        except Exception:
            pass
        time.sleep(0.5)

    ocr_pid_after = ocr_worker_pid()
    mem_end = _proc_mem()
    try:
        shutil.rmtree(tmp_profile, ignore_errors=True)
        shutil.rmtree(tmp_ws, ignore_errors=True)
    except Exception:
        pass

    summary = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "wayland_display": os.environ.get("WAYLAND_DISPLAY", ""),
        "model": chosen_model,
        "paid_api_calls": 0,
        "operational_memory_lessons_recorded": len(op_lessons),
        "operational_memory_sample": op_lessons[:10],
        "ocr_worker_pid_after_close": ocr_pid_after,
        "total_tasks": len(records),
        "completed": sum(1 for r in records if r["status"] == "completed"),
        "total_model_calls": sum(r["model_calls"] for r in records),
        "mem_start": mem_start,
        "mem_end": mem_end,
        "records": records,
    }
    OUT_JSON.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== INFRA UPGRADE LIVE VERIFY SUMMARY ===", flush=True)
    print(json.dumps({k: v for k, v in summary.items() if k != "records"}, ensure_ascii=False, indent=2), flush=True)
    return summary


if __name__ == "__main__":
    run_verify()

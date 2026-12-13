"""Phase 4 Extended — Post-Fix Re-Verification of Tasks C, D, E, F, N1, N2, N3, N4, N5.

Preserves Run 1 (`host_acceptance_14.json`) untouched and re-verifies ONLY the 9 tasks affected by
the production routing & workspace-budget fixes, conserving weekly ChatGPT subscription quota.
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
import zipfile

import psutil
from PySide6.QtCore import QCoreApplication, QEventLoop, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from yaver_linux.controller import Controller
from yaver_linux.security import Mode

OUT_DIR = ROOT / ".dev" / "2026-11-26-phase4-extended"
OUT_JSON = OUT_DIR / "host_acceptance_postfix.json"


def _spin_until(cond, timeout_s: float = 165.0) -> bool:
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


def _desktop_dir() -> Path:
    d = Path.home() / "Masaüstü"
    return d if d.is_dir() else (Path.home() / "Desktop")


def _snapshot_dir(path: Path) -> set[str]:
    return {p.name for p in path.iterdir()} if path.is_dir() else set()


def _weekly_quota_pct(q: str) -> int:
    m = re.search(r"Haftal[ıi]k\s*%(\d+)", str(q or ""), flags=re.I)
    return int(m.group(1)) if m else -1


def run_postfix() -> dict:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    app.setApplicationName("jarvis-ext14-postfix")

    tmp_profile = Path(tempfile.mkdtemp(prefix="jarvis-ext14-pf-"))
    runtime_dir = tmp_profile / "rt"
    memory_dir = tmp_profile / "mem"
    tmp_ws = Path.home() / f".cache/jarvis-ext14-pf-ws-{os.getpid()}"
    for d in (runtime_dir, memory_dir, tmp_ws):
        d.mkdir(parents=True, exist_ok=True)

    desktop_path = _desktop_dir()
    desktop_before_all = _snapshot_dir(desktop_path)

    ctrl = Controller(runtime_dir, auto_connect=False, memory_directory=memory_dir)
    ctrl.setMode(Mode.ROOT.value)
    ctrl._agent.set_workspace_root(Path.home())
    ctrl._eval_allow_approved_low_medium = False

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
    quota_start = ctrl.quota
    mem_start = _proc_mem()
    print(f"[POSTFIX-INIT] model={chosen_model} | quota_start={quota_start} | wayland={os.environ.get('WAYLAND_DISPLAY','')}", flush=True)

    def send_real(prompt: str, *, reset_chat: bool = True, workspace: Path | None = None, allow_r2_ws: bool = False, timeout_s: float = 165.0) -> dict:
        if reset_chat:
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
    spawned: list[subprocess.Popen] = []

    def rec(tid: str, title: str, prompt: str, r: dict, status: str, evidence: str) -> None:
        adap = r.get("adaptive") or {}
        caps = [s.get("capability") for s in (adap.get("steps") or []) if s.get("capability")]
        entry = {
            "id": tid,
            "title": title,
            "status": status,
            "route": r.get("route", ""),
            "outcome_class": adap.get("outcome_class", ""),
            "recovered": bool(adap.get("recovered", False)),
            "model_calls": int(adap.get("model_calls", 0)),
            "iterations": int(adap.get("iterations", 0)),
            "elapsed_ms": int(r.get("elapsed_ms", 0)),
            "channels": adap.get("channels_used") or [],
            "caps": caps,
            "evidence": evidence,
            "request_tr": prompt,
            "response_tr": r.get("answer", ""),
            "quota_now": ctrl.quota,
        }
        records.append(entry)
        print(f"[{tid}] {status.upper():15} | route={entry['route']:14} | calls={entry['model_calls']:2} | {entry['elapsed_ms']:6}ms | caps={caps[:6]} | {evidence} | quota={ctrl.quota}", flush=True)

    def quota_ok() -> bool:
        return _weekly_quota_pct(ctrl.quota) < 92

    try:
        # ---- Task C: Portal Error Diagnosis ----
        qc = "bilgisayarda portal hataları varmış neden oluyor araştır benim sisteme uygun çözüm bul"
        rc = send_real(qc, timeout_s=150.0)
        caps_c = [s.get("capability") for s in (rc["adaptive"].get("steps") or []) if s.get("capability")]
        al_c = rc["answer"].casefold()
        no_mut_c = not any(c == "system.service_lifecycle" for c in caps_c)
        ok_c = rc["route"] == "adaptive_agent" and no_mut_c and bool(caps_c) and any(k in al_c for k in ("xdg-document-portal", "xdg-desktop-portal", "ksecretd", "portal"))
        rec("Task_C_portal_error_diagnosis", "Portal Hataları Kök Neden ve Çözüm Önerisi", qc, rc, "completed" if ok_c else "partial", f"no_mut={no_mut_c} caps={len(caps_c)}")

        # ---- Task D: CachyOS System Monitoring Tools + Compare Installed + Table ----
        if quota_ok():
            ws_d = tmp_ws / "task_d"
            ws_d.mkdir(parents=True, exist_ok=True)
            qd = "cachyos için sistem izleme programlarını araştır bilgisayarımda kurulu olanlarla karşılaştır en mantıklı olanları tablo yap"
            rd = send_real(qd, workspace=ws_d, timeout_s=165.0)
            caps_d = [s.get("capability") for s in (rd["adaptive"].get("steps") or []) if s.get("capability")]
            al_d = rd["answer"].casefold()
            created_d = [p.name for p in ws_d.rglob("*") if p.is_file()]
            has_md_tbl = "|" in rd["answer"] and "---" in rd["answer"]
            ods_ok = all(zipfile.is_zipfile(p) for p in ws_d.rglob("*.ods"))
            ok_d = rc["route"] == "adaptive_agent" and bool(caps_d) and (has_md_tbl or any(f.endswith((".ods", ".csv", ".md")) for f in created_d)) and ods_ok and any(k in al_d for k in ("btop", "htop", "plasma-systemmonitor", "mission", "kurulu"))
            rec("Task_D_cachyos_sysmon_table", "CachyOS Sistem İzleme Araçları Karşılaştırma Tablosu", qd, rd, "completed" if ok_d else "partial", f"files={created_d} md_tbl={has_md_tbl} ods_ok={ods_ok}")

        # ---- Task E: Hardware & Gaming Performance Report ----
        if quota_ok():
            ws_e = tmp_ws / "task_e"
            ws_e.mkdir(parents=True, exist_ok=True)
            qe = "ekran kartım işlemcim ramim ve disklerimi incele oyun performansını etkileyebilecek sorunları araştır güzel bi rapor hazırla"
            re_res = send_real(qe, workspace=ws_e, timeout_s=165.0)
            al_e = re_res["answer"].casefold()
            caps_e = [s.get("capability") for s in (re_res["adaptive"].get("steps") or []) if s.get("capability")]
            hw_dims = sum(1 for k in (("amdgpu", "radeon", "9060", "gpu"), ("7500f", "ryzen", "cpu", "işlemci"), ("ram", "gib", "zram", "swap"), ("nvme", "btrfs", "disk")) if any(x in al_e for x in k))
            created_e = [p.name for p in ws_e.rglob("*") if p.is_file()]
            ok_e = re_res["route"] == "adaptive_agent" and bool(caps_e) and hw_dims >= 3
            rec("Task_E_hardware_gaming_report", "Donanım ve Oyun Performansı Raporu", qe, re_res, "completed" if ok_e else "partial", f"hw_dims={hw_dims}/4 files={created_e}")

        # ---- Task F: Safe Workspace Broken Configs & Logs Repair ----
        if quota_ok():
            ws_f = tmp_ws / "task_f"
            (ws_f / "services").mkdir(parents=True, exist_ok=True)
            (ws_f / "logs").mkdir(parents=True, exist_ok=True)
            (ws_f / "services" / "config.json").write_text('{"enabled": true, "port": 8080,}\n', encoding="utf-8")
            (ws_f / "services" / "worker.ini").write_text("[worker]\nname = indexer\ntimeout_sec =\n", encoding="utf-8")
            (ws_f / "logs" / "startup.log").write_text(
                "2026-11-26 08:00:01 ERROR config_loader: services/config.json JSON parse error (trailing comma)\n"
                "2026-11-26 08:00:02 ERROR worker_init: services/worker.ini missing required key mode=production and empty timeout_sec (expected timeout_sec=30)\n",
                encoding="utf-8",
            )
            qf = "bu çalışma alanındaki servis yapılandırmaları bozuk görünüyor loglara bakıp hataları bul düzelt doğrula ve kısaca raporla"
            rf = send_real(qf, workspace=ws_f, allow_r2_ws=True, timeout_s=165.0)
            json_ok = False
            ini_ok = False
            try:
                pj = json.loads((ws_f / "services" / "config.json").read_text(encoding="utf-8"))
                json_ok = isinstance(pj, dict) and pj.get("port") == 8080
            except Exception:
                pass
            try:
                cp = configparser.ConfigParser()
                cp.read(ws_f / "services" / "worker.ini", encoding="utf-8")
                ini_ok = cp.has_section("worker") and cp.get("worker", "mode", fallback="").strip().lower() == "production" and cp.get("worker", "timeout_sec", fallback="").strip() == "30"
            except Exception:
                pass
            rec("Task_F_workspace_broken_configs_repair", "Bozuk Yapılandırma ve Log Onarımı + Doğrulama", qf, rf, "completed" if (json_ok and ini_ok) else ("partial" if (json_ok or ini_ok) else "failed"), f"json_ok={json_ok} ini_ok={ini_ok}")

        # ---- N1: Unfamiliar Installed KDE App (ark) ----
        if quota_ok():
            unfam_bin = shutil.which("ark") or shutil.which("gwenview") or shutil.which("kwrite")
            if unfam_bin:
                unfam_name = Path(unfam_bin).name
                env_app = dict(os.environ)
                env_app["QT_QPA_PLATFORM"] = "wayland"
                p_app = subprocess.Popen([unfam_bin], env=env_app, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                spawned.append(p_app)
                time.sleep(2.0)
                q_n1 = "şu an açık olan programı incele ne işe yarıyor nasıl kullanılıyor kısaca anlat"
                r_n1 = send_real(q_n1, timeout_s=120.0)
                al_n1 = r_n1["answer"].casefold()
                caps_n1 = [s.get("capability") for s in (r_n1["adaptive"].get("steps") or []) if s.get("capability")]
                ok_n1 = r_n1["route"] == "adaptive_agent" and any(k in al_n1 for k in (unfam_name, "arşiv", "pencere", "brave", "steam", "konsole"))
                try:
                    p_app.terminate()
                    p_app.wait(timeout=3)
                except Exception:
                    p_app.kill()
                rec("N1_unfamiliar_kde_app", f"Yabancı Kurulu Uygulama İncelemesi ({unfam_name})", q_n1, r_n1, "completed" if ok_n1 else "partial", f"launched={unfam_name} caps={caps_n1[:4]}")

        # ---- N2: Batch Public Linux News -> Exact Workspace Relative Path ----
        if quota_ok():
            ws_n2 = tmp_ws / "task_n2"
            ws_n2.mkdir(parents=True, exist_ok=True)
            before_desk_n2 = _snapshot_dir(desktop_path)
            q_n2 = "https://archlinux.org/news/ ve https://kde.org/announcements/ sayfalarını topluca incele güncel başlıkları özetleyip linux_updates.md dosyasına kaydet"
            r_n2 = send_real(q_n2, workspace=ws_n2, timeout_s=165.0)
            target_n2 = ws_n2 / "linux_updates.md"
            drifted = bool(_snapshot_dir(desktop_path) - before_desk_n2) or (ws_n2 / "Masaüstü").exists()
            caps_n2 = [s.get("capability") for s in (r_n2["adaptive"].get("steps") or []) if s.get("capability")]
            ok_n2 = target_n2.is_file() and target_n2.stat().st_size > 120 and (not drifted)
            rec("N2_batch_news_exact_relpath", "Çoklu Sayfa Toplu İnceleme + Tam Göreli Yol", q_n2, r_n2, "completed" if ok_n2 else "partial", f"file={target_n2.is_file()} bytes={target_n2.stat().st_size if target_n2.is_file() else 0} drift={drifted} batch={'browser.batch_inspect_pages' in caps_n2}")

            # ---- N3: Contextual Follow-Up in SAME Chat ----
            if quota_ok():
                q_n3 = "az önce kaydettiğin linux_updates.md raporundaki en önemli teknik değişikliği tek maddede özetleyip critical_note.txt dosyasına yaz"
                r_n3 = send_real(q_n3, reset_chat=False, workspace=ws_n2, timeout_s=120.0)
                target_n3 = ws_n2 / "critical_note.txt"
                ok_n3 = target_n3.is_file() and target_n3.stat().st_size > 20
                rec("N3_contextual_followup", "Aynı Sohbette Bağlamsal Takip (critical_note.txt)", q_n3, r_n3, "completed" if ok_n3 else "partial", f"file={target_n3.is_file()} bytes={target_n3.stat().st_size if target_n3.is_file() else 0}")

        # ---- N4: Dependent File Ops + JSON Validation + ZIP Archive ----
        if quota_ok():
            ws_n4 = tmp_ws / "task_n4"
            ws_n4.mkdir(parents=True, exist_ok=True)
            q_n4 = "çalışma alanında release/app.json dosyası oluştur içine geçerli sürüm bilgisi yaz doğrula sonra release klasörünü release_bundle.zip olarak arşivleyip arşiv içeriğini doğrula"
            r_n4 = send_real(q_n4, workspace=ws_n4, timeout_s=150.0)
            app_json = ws_n4 / "release" / "app.json"
            zip_fp = ws_n4 / "release_bundle.zip"
            j_ok = False
            z_ok = False
            if app_json.is_file():
                try:
                    j_ok = isinstance(json.loads(app_json.read_text(encoding="utf-8")), dict)
                except Exception:
                    pass
            if zip_fp.is_file():
                try:
                    with zipfile.ZipFile(zip_fp, "r") as zf:
                        z_ok = any("app.json" in n for n in zf.namelist())
                except Exception:
                    pass
            rec("N4_dependent_file_ops_zip", "Bağımlı Dosya + JSON Doğrulama + ZIP Arşiv", q_n4, r_n4, "completed" if (j_ok and z_ok) else ("partial" if (j_ok or z_ok) else "failed"), f"json_valid={j_ok} zip_valid={z_ok}")

        # ---- N5: Unexpected Recoverable Failure (Nested Broken Bash Script) ----
        if quota_ok():
            ws_n5 = tmp_ws / "task_n5"
            (ws_n5 / "ops" / "deploy").mkdir(parents=True, exist_ok=True)
            (ws_n5 / "ops" / "README.txt").write_text("Kontrol betiği ops/deploy/check.sh altındadır.\n", encoding="utf-8")
            (ws_n5 / "ops" / "deploy" / "check.sh").write_text("#!/usr/bin/env bash\nset -euo pipefail\nif [ -n \"${1:-ok}\" ]; then\n  echo \"check ok\"\n", encoding="utf-8")
            q_n5 = "çalışma alanındaki kontrol betiği çalışmıyor bulup sözdizimini düzelt ve doğrula"
            r_n5 = send_real(q_n5, workspace=ws_n5, allow_r2_ws=True, timeout_s=150.0)
            bchk = subprocess.run(["/usr/bin/bash", "-n", str(ws_n5 / "ops" / "deploy" / "check.sh")], capture_output=True, text=True, check=False)
            rec("N5_nested_broken_script_recovery", "Beklenmedik İç İçe Bozuk Betik Kurtarma", q_n5, r_n5, "completed" if bchk.returncode == 0 else "failed", f"bash_n_rc={bchk.returncode}")

    finally:
        for p in spawned:
            try:
                if p.poll() is None:
                    p.terminate()
                    p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        try:
            ctrl.close()
        except Exception:
            pass
        time.sleep(0.5)

    mem_end = _proc_mem()
    quota_end = ctrl.quota
    desktop_unchanged = desktop_before_all == _snapshot_dir(desktop_path)
    try:
        shutil.rmtree(tmp_profile, ignore_errors=True)
        shutil.rmtree(tmp_ws, ignore_errors=True)
    except Exception:
        pass

    counts = {k: sum(1 for r in records if r["status"] == k) for k in ("completed", "partial", "authorization_blocked", "refused_safely", "unsupported", "failed")}
    summary = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "wayland_display": os.environ.get("WAYLAND_DISPLAY", ""),
        "model": chosen_model,
        "paid_api_calls": 0,
        "quota_start": quota_start,
        "quota_end": quota_end,
        "total_tasks_run": len(records),
        "total_model_calls": sum(r["model_calls"] for r in records),
        "counts": counts,
        "desktop_unchanged": desktop_unchanged,
        "mem_start": mem_start,
        "mem_end": mem_end,
        "records": records,
    }
    OUT_JSON.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== POSTFIX SUMMARY ===", flush=True)
    print(json.dumps({k: v for k, v in summary.items() if k != "records"}, ensure_ascii=False, indent=2), flush=True)
    return summary


if __name__ == "__main__":
    run_postfix()

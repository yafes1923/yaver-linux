"""Post-fix Real Host Retest (preserving `run1.json` untouched; writes `postfix_retest.json`).

Verifies every general root-cause fix discovered in `run1.json`:
- XDG Desktop resolution (`~/Desktop/...` & `<HOME>/Desktop/...` -> real `~/Masaüstü/`)
- Readable `.md`/`.html` reports (rejecting fake plain-text `.odt`)
- Clean unmasked cache/pacman directory sizes in `system.inspect_disk_hogs`
- General multi-step inspect-and-save routing (`T11b`, `U1`, `U2`, `U4`, plus brand-new `R_FRESH`)
- Read-only `browser.navigate(url=...)` on real Steam Community (`T06`)
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
import xml.etree.ElementTree as ET

import psutil
from PySide6.QtCore import QCoreApplication, QEventLoop, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from yaver_linux.controller import Controller
from yaver_linux.security import Mode

OUT_DIR = ROOT / ".dev" / "2026-11-26-real-host-acceptance"
OUT_JSON = OUT_DIR / "postfix_retest.json"


def _spin_until(cond, timeout_s: float = 135.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 40)
        if cond():
            return True
        time.sleep(0.03)
    return bool(cond())


def _desktop_dir() -> Path:
    d = Path.home() / "Masaüstü"
    return d if d.is_dir() else (Path.home() / "Desktop")


def _snap(p: Path) -> set[str]:
    return {x.name for x in p.iterdir()} if p.is_dir() else set()


def _create_user_service(unit_name: str, exec_start: str) -> Path:
    udir = Path.home() / ".config" / "systemd" / "user"
    udir.mkdir(parents=True, exist_ok=True)
    upath = udir / unit_name
    upath.write_text(
        f"[Unit]\nDescription=Yaver Retest Service ({unit_name})\n\n"
        f"[Service]\nType=simple\nExecStart={exec_start}\nRestart=no\n",
        encoding="utf-8",
    )
    subprocess.run(["/usr/bin/systemctl", "--user", "daemon-reload"], capture_output=True, timeout=8, check=False)
    return upath


def _cleanup_user_service(unit_name: str, upath: Path | None) -> None:
    subprocess.run(["/usr/bin/systemctl", "--user", "stop", unit_name], capture_output=True, timeout=8, check=False)
    subprocess.run(["/usr/bin/systemctl", "--user", "reset-failed", unit_name], capture_output=True, timeout=8, check=False)
    if upath and upath.exists():
        try:
            upath.unlink()
        except OSError:
            pass
    subprocess.run(["/usr/bin/systemctl", "--user", "daemon-reload"], capture_output=True, timeout=8, check=False)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    tmp_prof = Path(tempfile.mkdtemp(prefix="jarvis-retest-prof-"))
    rt, mem = tmp_prof / "rt", tmp_prof / "mem"
    ws = Path.home() / f".cache/jarvis-host-retest-{os.getpid()}"
    for d in (rt, mem, ws):
        d.mkdir(parents=True, exist_ok=True)

    desk = _desktop_dir()
    desk_before_all = _snap(desk)
    eng_desk = Path.home() / "Desktop"
    eng_before_all = _snap(eng_desk)

    ctrl = Controller(rt, auto_connect=False, memory_directory=mem)
    ctrl.setMode(Mode.ROOT.value)
    ctrl._agent.set_workspace_root(Path.home())

    engine = QQmlApplicationEngine()
    engine.addImageProvider("screen-preview", ctrl.visionImages)
    engine.rootContext().setContextProperty("backend", ctrl)
    engine.load(QUrl.fromLocalFile(str(ROOT / "src" / "yaver_linux" / "ui" / "Main.qml")))
    _spin_until(lambda: True, timeout_s=0.5)

    ctrl.session.connect_service(remember=True)
    if not _spin_until(lambda: ctrl._authenticated and bool(ctrl._models), timeout_s=25.0):
        raise RuntimeError(f"ChatGPT oturumu açılamadı: {ctrl.status}")
    chosen_model = next((m["id"] for m in ctrl._models if "gpt-6.2-sol" in m["id"]), ctrl._models[0]["id"])
    ctrl.selectModel(chosen_model)
    _spin_until(lambda: ctrl._model == chosen_model, timeout_s=3.0)

    def send(prompt: str, *, workspace: Path | None = None, allow_r2: bool = False) -> dict:
        ctrl.clearConversation()
        _spin_until(lambda: len(ctrl.messages) == 0, timeout_s=2.0)
        ctrl.setMode(Mode.ROOT.value)
        ctrl._agent.set_workspace_root(workspace or Path.home())
        ctrl._eval_allow_approved_low_medium = allow_r2
        ctrl._agent._last_adaptive_result = None
        t0 = time.monotonic()
        ctrl.sendMessage(prompt)
        _spin_until(lambda: (not ctrl.busy) and (not ctrl._agent.busy), timeout_s=135.0)
        ans = next((str(m.get("text") or "") for m in reversed(ctrl.messages) if m.get("role") == "assistant"), "")
        return {
            "route": ctrl._turn_screen_diag.get("route", ""),
            "answer": ans,
            "elapsed_ms": int(round((time.monotonic() - t0) * 1000)),
            "adaptive": ctrl._agent.lastAdaptiveResult if ctrl._agent._last_adaptive_result else {},
        }

    records: list[dict] = []
    created_desk_files: list[Path] = []
    units: list[tuple[str, Path]] = []

    def rec(tid: str, q: str, r: dict, passed: bool, ev: str) -> None:
        adap = r["adaptive"]
        caps = [s.get("capability") for s in (adap.get("steps") or []) if s.get("capability")]
        records.append({
            "id": tid,
            "passed": bool(passed),
            "route": r["route"],
            "outcome_class": adap.get("outcome_class", ""),
            "model_calls": int(adap.get("model_calls", 0)),
            "elapsed_ms": r["elapsed_ms"],
            "caps": caps,
            "evidence": ev,
            "request_tr": q,
            "response_tr": r["answer"],
        })
        print(f"[{tid}] {'PASS' if passed else 'FAIL'} | calls={adap.get('model_calls', 0)} | {r['elapsed_ms']}ms | {ev}", flush=True)

    try:
        # R_T07: Desktop Linux news report MUST land on REAL ~/Masaüstü/!
        b7 = _snap(desk)
        q7 = "brave aç bugün linux dünyasında önemli ne olmuş araştır masaüstüne bi rapor hazırla"
        r7 = send(q7)
        new7 = sorted(_snap(desk) - b7)
        p7_txt = ""
        for fn in new7:
            fp = desk / fn
            created_desk_files.append(fp)
            if fp.is_file():
                p7_txt = fp.read_text(encoding="utf-8", errors="replace")[:300]
        rec("R_T07_desktop_linux_news_report", q7, r7, bool(new7) and len(p7_txt) > 80, f"masaustu_files={new7} preview_len={len(p7_txt)}")

        # R_T12: System report MUST land on REAL ~/Masaüstü/!
        b12 = _snap(desk)
        q12 = "sistem bilgilerimi ve bulduğun sorunları güzel bi dosyada topla masaüstüne koy"
        r12 = send(q12)
        new12 = sorted(_snap(desk) - b12)
        p12_txt = ""
        for fn in new12:
            fp = desk / fn
            created_desk_files.append(fp)
            if fp.is_file():
                p12_txt = fp.read_text(encoding="utf-8", errors="replace")[:300]
        rec("R_T12_desktop_system_report", q12, r12, bool(new12) and len(p12_txt) > 80, f"masaustu_files={new12} preview_len={len(p12_txt)}")

        # R_T09: Real disk hogs MUST cite real cache/pacman sizes WITHOUT masking basenames!
        q9 = "bilgisayarda gereksiz çok yer kaplayan şeyler var mı araştır"
        r9 = send(q9)
        al9 = r9["answer"].casefold()
        ok9 = ("erişim sınırı nedeniyle doğrulayamadım" not in al9) and ("pacman" in al9) and any(k in al9 for k in ("gib", "mib"))
        rec("R_T09_disk_hogs_real_names", q9, r9, ok9, f"unmasked_report={ok9}")

        # R_T11b: Disposable host user service failure
        u_name = "jarvis-host-retest-fail.service"
        u_path = _create_user_service(u_name, "/usr/bin/jarvis_host_retest_missing_bin")
        units.append((u_name, u_path))
        subprocess.run(["/usr/bin/systemctl", "--user", "start", u_name], capture_output=True, timeout=8, check=False)
        time.sleep(0.4)
        q11b = f"terminalde ve kullanıcı servislerinde hata veren {u_name} neden çalışmıyor araştır"
        r11b = send(q11b)
        ok11b = "jarvis_host_retest_missing_bin" in r11b["answer"]
        _cleanup_user_service(u_name, u_path)
        rec("R_T11b_userspace_service_diag", q11b, r11b, ok11b, f"missing_bin_cited={ok11b}")

        # R_U1, R_U2, R_U4 + R_FRESH_UNSEEN
        q_u1 = "sistemin güncelleme hazırlığını ve bash paket bütünlüğünü kontrol edip sonucu update_health.md dosyasına kaydet"
        r_u1 = send(q_u1, workspace=ws, allow_r2=True)
        f_u1 = ws / "update_health.md"
        ok_u1 = f_u1.is_file() and ("bash" in f_u1.read_text(encoding="utf-8", errors="replace").casefold())
        rec("R_U1_update_and_pkg_md", q_u1, r_u1, ok_u1, f"exists={f_u1.is_file()}")

        q_u2 = "ağ, dns ve dinleyen tcp portlarını inceleyip kısa bir denetim özetini net_audit.txt dosyasına yaz"
        r_u2 = send(q_u2, workspace=ws, allow_r2=True)
        f_u2 = ws / "net_audit.txt"
        t_u2 = f_u2.read_text(encoding="utf-8", errors="replace") if f_u2.is_file() else ""
        ok_u2 = f_u2.is_file() and ("dns" in t_u2.casefold() or "tcp" in t_u2.casefold())
        rec("R_U2_network_ports_txt", q_u2, r_u2, ok_u2, f"exists={f_u2.is_file()} len={len(t_u2)}")

        q_u4 = "sistemdeki başarısız servisleri ve disk bölümlerini kontrol edip özet tabloyu host_health.ods dosyasına kaydet"
        r_u4 = send(q_u4, workspace=ws, allow_r2=True)
        f_u4 = ws / "host_health.ods"
        ods_ok = False
        if f_u4.is_file():
            try:
                with zipfile.ZipFile(f_u4, "r") as zf:
                    ods_ok = len(" ".join(ET.fromstring(zf.read("content.xml")).itertext())) > 25
            except Exception:
                pass
        rec("R_U4_host_health_ods", q_u4, r_u4, ods_ok, f"ods_valid={ods_ok}")

        # R_T06: Complex real public Steam Community read-only navigation via browser.navigate(url=...)
        q6 = "steam gruplarına gir 100 seviyenin üstünde profilinde türkiye bayrağı olan birkaç kişi bul"
        r6 = send(q6)
        caps6 = [s.get("capability") for s in (r6["adaptive"].get("steps") or []) if s.get("capability")]
        ok6 = any(c == "browser.navigate" for c in caps6) and ("browser.click_element" not in caps6) and (r6["adaptive"].get("outcome_class") != "authorization_blocked")
        rec("R_T06_steam_community_readonly_nav", q6, r6, ok6, f"caps={caps6} cls={r6['adaptive'].get('outcome_class')}")

        # R_FRESH: Brand-new unseen host task
        q_fr = "çekirdek sürümümü, yüklü ses/gpu sürücülerini ve başarısız servis durumunu inceleyip kısa özetini driver_audit.md dosyasına kaydet"
        r_fr = send(q_fr, workspace=ws, allow_r2=True)
        f_fr = ws / "driver_audit.md"
        t_fr = f_fr.read_text(encoding="utf-8", errors="replace") if f_fr.is_file() else ""
        ok_fr = f_fr.is_file() and ("amdgpu" in t_fr.casefold() or "cachyos" in t_fr.casefold())
        rec("R_FRESH_driver_audit_md", q_fr, r_fr, ok_fr, f"exists={f_fr.is_file()} len={len(t_fr)}")
    finally:
        for un, up in units:
            _cleanup_user_service(un, up)

    eng_after = _snap(eng_desk)
    zero_english_desktop_leaks = (eng_after == eng_before_all)

    # Clean up ONLY newly created test reports on real Masaüstü
    cleaned: list[str] = []
    for fp in created_desk_files:
        if fp.name not in desk_before_all and fp.exists():
            try:
                fp.unlink()
                cleaned.append(fp.name)
            except OSError:
                pass

    quota_end = ctrl.quota
    ctrl.close()
    shutil.rmtree(tmp_prof, ignore_errors=True)
    shutil.rmtree(ws, ignore_errors=True)

    p = psutil.Process(os.getpid())
    payload = {
        "suite": "real_host_postfix_retest_9",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "passed": sum(1 for x in records if x["passed"]),
        "total": len(records),
        "total_model_calls": sum(x["model_calls"] for x in records),
        "quota_end": quota_end,
        "zero_english_desktop_leaks": zero_english_desktop_leaks,
        "cleaned_masaustu_reports": cleaned,
        "rss_after_close_mib": round(p.memory_info().rss / (1024 * 1024), 2),
        "children_after_close": len(p.children(recursive=True)),
        "tasks": records,
    }
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n=== POST-FIX REAL HOST RETEST: {payload['passed']}/{payload['total']} | zero_english_desktop_leaks={zero_english_desktop_leaks} | cleaned={cleaned} | quota={quota_end} | kids={payload['children_after_close']} ===", flush=True)


if __name__ == "__main__":
    main()

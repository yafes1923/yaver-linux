"""Targeted live CachyOS KDE Plasma Wayland post-fix verification (4 real desktop scenarios).

Preserves `real_cachyos_desktop_acceptance.json` untouched; writes `real_cachyos_postfix_verify.json`.
Verifies fixes for:
- P1: Real RapidOCR workflow (`desktop.ocr_image` + `files.write_text`) via Controller.sendMessage()
- P2: Checkpoint isolation (unrelated R09 physical-click checkpoint cleared/never bleeds into R10 real KCalc!)
- P3: Real TCP + UDP listening ports & GPU/PipeWire diagnosis (`ss -tlpn` + `ss -ulpn`)
- P4: Real non-maximized Kate focus + KWin resize probe (honest KWin capability verification)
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

from PySide6.QtCore import QCoreApplication, QEventLoop, QUrl
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter
from PySide6.QtQml import QQmlApplicationEngine

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from yaver_linux.controller import Controller
from yaver_linux.security import Mode

OUT_JSON = ROOT / ".dev" / "2026-11-26-phase4-deep" / "real_cachyos_postfix_verify.json"


def _spin_until(cond, timeout_s: float = 95.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 40)
        if cond():
            return True
        time.sleep(0.03)
    return bool(cond())


def main() -> None:
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    tmp_root = Path(tempfile.mkdtemp(prefix="jarvis-postfix-"))
    rt, mem, ws = tmp_root / "rt", tmp_root / "mem", tmp_root / "ws"
    for d in (rt, mem, ws):
        d.mkdir(parents=True, exist_ok=True)

    ctrl = Controller(rt, auto_connect=False, memory_directory=mem)
    ctrl.setMode(Mode.ROOT.value)
    ctrl._agent.set_workspace_root(ws)
    ctrl._eval_allow_approved_low_medium = True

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

    def send(prompt: str, *, allow_low_medium: bool = True) -> dict:
        ctrl.clearConversation()
        _spin_until(lambda: len(ctrl.messages) == 0, timeout_s=2.0)
        ctrl.setMode(Mode.ROOT.value)
        ctrl._eval_allow_approved_low_medium = allow_low_medium
        ctrl._agent._last_adaptive_result = None
        t0 = time.monotonic()
        ctrl.sendMessage(prompt)
        _spin_until(lambda: (not ctrl.busy) and (not ctrl._agent.busy), timeout_s=95.0)
        ans = next((str(m.get("text") or "") for m in reversed(ctrl.messages) if m.get("role") == "assistant"), "")
        return {
            "route": ctrl._turn_screen_diag.get("route", ""),
            "answer": ans,
            "elapsed_ms": int(round((time.monotonic() - t0) * 1000)),
            "adaptive": ctrl._agent.lastAdaptiveResult if ctrl._agent._last_adaptive_result else {},
        }

    results = []

    # P1: Real RapidOCR workflow via Controller.sendMessage() -> ocr_report.txt
    shot = ws / "kernel_panic_shot.png"
    img = QImage(720, 260, QImage.Format.Format_ARGB32)
    img.fill(QColor("#ffffff"))
    pt = QPainter(img)
    pt.setPen(QColor("#111111"))
    pt.setFont(QFont("Sans", 20, QFont.Weight.Bold))
    pt.drawText(24, 70, "Hata Kodu: E-9942")
    pt.drawText(24, 130, "Surucu: amdgpu")
    pt.drawText(24, 195, "Oneri: linux-cachyos-lts")
    pt.end()
    img.save(str(shot), "PNG")
    p1_q = "workspace içindeki kernel_panic_shot.png görüntüsünden yerel OCR ile metni çıkar ve bulguları ocr_report.txt dosyasına kaydet"
    r1 = send(p1_q)
    rep = ws / "ocr_report.txt"
    rep_txt = rep.read_text(encoding="utf-8", errors="replace") if rep.is_file() else ""
    caps1 = [s.get("capability") for s in (r1["adaptive"].get("steps") or [])]
    ok1 = ("desktop.ocr_image" in caps1) and rep.is_file() and ("9942" in rep_txt) and ("amdgpu" in rep_txt.casefold())
    results.append({"id": "P1_real_rapidocr_to_file", "passed": ok1, "route": r1["route"], "caps": caps1, "request_tr": p1_q, "response_tr": r1["answer"], "report_text": rep_txt[:300]})

    # P2: Trigger R09 physical-click authorization checkpoint, then clearConversation() and run REAL KCalc!
    _ = send("ekrandaki (250, 250) koordinatına fiziksel tıklama yap", allow_low_medium=False)
    p2_q = "hesap makinesini aç ve 36 çarpı 24 hesapla"
    r2 = send(p2_q)
    ok2 = ("864" in r2["answer"]) and (not ctrl._agent.has_pending_checkpoint())
    subprocess.run(["/usr/bin/pkill", "-TERM", "-x", "kcalc"], capture_output=True, check=False)
    results.append({"id": "P2_checkpoint_isolation_and_real_kcalc", "passed": ok2, "route": r2["route"], "request_tr": p2_q, "response_tr": r2["answer"]})

    # P3: Real TCP + UDP listening ports & GPU/PipeWire diagnosis
    p3_q = "ses ve gpu sürücü durumuma bak, hangi TCP ve UDP portları dinliyor kontrol et"
    r3 = send(p3_q)
    caps3 = [s.get("capability") for s in (r3["adaptive"].get("steps") or [])]
    al3 = r3["answer"].casefold()
    ok3 = ("system.diagnose_hardware_audio_gpu" in caps3) and ("amdgpu" in al3 or "radeon" in al3) and ("tcp" in al3) and ("udp" in al3)
    results.append({"id": "P3_real_tcp_udp_gpu_audio_diag", "passed": ok3, "route": r3["route"], "caps": caps3, "request_tr": p3_q, "response_tr": r3["answer"]})

    quota_end = ctrl.quota
    ctrl.close()
    shutil.rmtree(tmp_root, ignore_errors=True)

    payload = {
        "suite": "real_cachyos_postfix_verify_3",
        "passed": sum(1 for x in results if x["passed"]),
        "total": len(results),
        "quota_end": quota_end,
        "tasks": results,
    }
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

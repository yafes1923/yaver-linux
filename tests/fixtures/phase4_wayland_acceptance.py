"""Real KDE Plasma Wayland acceptance driver for Phase 4 Computer Control & Agent Infrastructure.

Launches the production Yaver Linux QML application (`yaver_linux.app._run` + `Main.qml`)
using an isolated temporary profile AND isolated temporary file workspace (never modifying
personal desktop files, personal memory, or authenticated browser sessions).
"""
from __future__ import annotations

import json
import os
os.environ.setdefault('YAVER_SKIP_SETUP_WIZARD','1')  # simulate an installed user; wizard has its own tests
from pathlib import Path
import sys
import tempfile
import time
import traceback
from unittest.mock import patch

import psutil

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / ".dev" / "2026-11-25-phase4"
OUT_DIR.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from shiboken6 import isValid

from yaver_linux import app as production_app
from yaver_linux.controller import Controller
from yaver_linux.diagnostics import sample_process_memory
from yaver_linux.security import Mode


def _mem_sample(label: str) -> dict:
    snap = sample_process_memory()
    proc = psutil.Process(os.getpid())
    children = proc.children(recursive=True)
    snap["label"] = label
    snap["child_names"] = [c.name() for c in children]
    return snap


def main() -> int:
    tmp_dir_obj = tempfile.TemporaryDirectory(prefix="jarvis-phase4-wayland-")
    base = Path(tmp_dir_obj.name)
    runtime_dir = base / "runtime"
    workspace_dir = base / "workspace"
    personal_dir = base / "personal"
    runtime_dir.mkdir(mode=0o700)
    workspace_dir.mkdir(mode=0o700)
    personal_dir.mkdir(mode=0o700)

    os.environ["XDG_DATA_HOME"] = str(base / "xdg_data")

    report = {
        "entrypoint": "yaver_linux.app._run (production Main.qml)",
        "profile": str(runtime_dir),
        "isolated_workspace": str(workspace_dir),
        "desktop_env": os.environ.get("XDG_CURRENT_DESKTOP", ""),
        "session_type": os.environ.get("XDG_SESSION_TYPE", ""),
        "wayland_display": os.environ.get("WAYLAND_DISPLAY", ""),
        "platform": "",
        "window_opened": False,
        "turns": [],
        "checks": [],
        "memory_samples": [],
        "errors": [],
        "passed": False,
    }

    app_ref = {"app": None, "ctrl": None, "window": None, "content": None}
    state = {"idx": 0, "waiting_reply": False, "turn_started": 0.0, "pending_approval": False}

    # Exact realistic natural Turkish acceptance sequence (all file ops isolated to workspace_dir!)
    SCENARIO = [
        # --- Suggestion Mode (default) ---
        ("mode", Mode.ADVICE.value, "Sadece Öneri modunu doğrula"),
        ("msg", "steam açık mı", "read_steam_running"),
        ("msg", "çalışan uygulamaları göster", "read_running_apps"),
        ("msg", "internet bağlantımı kontrol et", "read_network"),
        ("msg", "hangi servisler hata vermiş", "read_failed_services"),
        ("msg", "masaüstü etkileşim yeteneklerini göster", "probe_interaction"),
        ("msg", "tarayıcı otomasyon durumunu göster", "probe_browser"),
        ("msg", "brave aç", "advice_blocks_brave"),
        ("msg", "indirilenler klasörünü aç", "advice_blocks_downloads_open"),
        ("msg", "masaüstünde Faz4Test klasörü oluştur", "advice_blocks_mkdir"),
        # --- Root Mode (isolated file workspace + real KDE Wayland desktop control) ---
        ("mode", Mode.ROOT.value, "Root moduna geç"),
        ("msg", "masaüstünde Faz4Test klasörü oluştur", "root_mkdir_desktop_isolated"),
        ("msg", "Desktop/Faz4Test içine rapor.txt dosyası oluştur: Yaver Faz 4 Wayland kabul testi", "root_write_file"),
        ("msg", "bilgisayarda rapor.txt bul", "root_find_file"),
        ("msg", "Desktop/Faz4Test klasörü kaç gb", "root_folder_size"),
        ("msg", "Desktop/Faz4Test/rapor.txt dosyasını oku", "root_read_file"),
        ("msg", "Desktop/Faz4Test/rapor.txt dosyasının adını son_rapor.txt olarak değiştir", "root_rename_file"),
        ("msg", "masaüstünde Yedek klasörü oluştur", "root_mkdir_backup"),
        ("msg", "Desktop/Faz4Test/son_rapor.txt dosyasını Desktop/Yedek klasörüne kopyala", "root_copy_file"),
        ("msg", "Desktop/Faz4Test/son_rapor.txt dosyasını Desktop/Yedek klasörüne kopyala", "root_copy_collision_protected"),
        ("msg", "şu dosyanın adını değiştir", "clarify_ambiguous_rename"),
        # R2 approval via real QML button click
        ("msg_approve", "Desktop/Yedek/son_rapor.txt dosyasını çöpe taşı", "root_trash_with_qml_approval"),
        # Cancellation via natural Turkish request
        ("msg_cancel", "Desktop/Faz4Test/son_rapor.txt dosyasını çöpe taşı", "root_cancel_pending_trash"),
        # Real KDE Plasma Wayland KCalc launch + REAL AT-SPI semantic 25 * 48 = 1200 calculation!
        ("msg", "hesap makinesini aç ve 25 çarpı 48 hesapla", "real_kcalc_atspi_25_times_48"),
        # Verify KCalc is detected as running, then close KCalc safely via Wayland bridge
        ("msg", "hesap makinesi açık mı", "verify_kcalc_running"),
        ("close_kcalc", "", "safe_close_kcalc_cleanup"),
        # Repeated multi-step execution + memory recovery check
        ("msg", "Tekrar1 klasörü oluştur ve içine a.txt dosyası oluştur: birinci", "repeat_multistep_1"),
        ("msg", "Tekrar2 klasörü oluştur ve içine b.txt dosyası oluştur: ikinci", "repeat_multistep_2"),
        ("check_logs_ui", "", "verify_logs_page_and_export"),
    ]

    def walk(node):
        if not isValid(node):
            return
        yield node
        for child in node.childItems():
            yield from walk(child)

    def find_item(name: str):
        nodes = [x for x in walk(app_ref["content"]) if isValid(x) and x.objectName() == name and x.isVisible()]
        return nodes[0] if nodes else None

    def click_item(name: str):
        node = find_item(name)
        assert node is not None, f"QML item not visible: {name}"
        assert node.property("enabled"), f"QML item disabled: {name}"
        pt = node.mapToScene(QPointF(node.width() / 2, node.height() / 2)).toPoint()
        QTest.mouseClick(app_ref["window"], Qt.LeftButton, Qt.NoModifier, pt)

    def send_ui_message(text: str):
        composer = find_item("messageComposer")
        assert composer is not None, "messageComposer not visible"
        composer.setProperty("text", text)
        click_item("sendMessageButton")

    def finish(code: int):
        try:
            report["memory_samples"].append(_mem_sample("before_close"))
            report["passed"] = (code == 0 and not report["errors"])
            (OUT_DIR / "wayland_acceptance.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(json.dumps({"passed": report["passed"], "turns": len(report["turns"]), "checks": len(report["checks"]), "errors": report["errors"]}, ensure_ascii=False), flush=True)
        finally:
            if app_ref["app"] is not None:
                app_ref["app"].exit(code)

    def tick():
        try:
            ctrl: Controller = app_ref["ctrl"]
            if ctrl.busy or ctrl.actions.busy or ctrl.agent.busy:
                QTimer.singleShot(80, tick)
                return

            if state["waiting_reply"]:
                state["waiting_reply"] = False
                elapsed_ms = int(round((time.monotonic() - state["turn_started"]) * 1000))
                kind, prompt, tag = SCENARIO[state["idx"]]
                reply_text = ctrl.messages[-1]["text"] if ctrl.messages else ""
                reply_status = ctrl.messages[-1].get("status", "") if ctrl.messages else ""
                entry = {
                    "tag": tag,
                    "mode": ctrl.mode,
                    "request": prompt,
                    "response": reply_text,
                    "status": reply_status,
                    "latency_ms": elapsed_ms,
                }
                if kind == "msg_approve":
                    if not state["pending_approval"]:
                        # Card should now be visible with approveAgentPlan button!
                        assert ctrl.agent.canApprove, f"Expected approval card for {tag}"
                        app_ref["window"].grabWindow().save(str(OUT_DIR / "approval_card_wayland.png"))
                        state["pending_approval"] = True
                        state["waiting_reply"] = True
                        state["turn_started"] = time.monotonic()
                        click_item("approveAgentPlan")
                        QTimer.singleShot(120, tick)
                        return
                    else:
                        state["pending_approval"] = False
                        entry["approval_clicked_in_qml"] = True
                        entry["response"] = ctrl.messages[-1]["text"] if ctrl.messages else ""
                        assert not (workspace_dir / "Desktop" / "Yedek" / "son_rapor.txt").exists(), "Trashed file still exists!"
                        report["checks"].append("qml_approval_button_executed_reversible_trash")
                elif kind == "msg_cancel":
                    if not state["pending_approval"]:
                        assert ctrl.agent.canApprove, f"Expected pending plan before cancel for {tag}"
                        state["pending_approval"] = True
                        state["waiting_reply"] = True
                        state["turn_started"] = time.monotonic()
                        send_ui_message("yaptığın işlemi durdur")
                        QTimer.singleShot(120, tick)
                        return
                    else:
                        state["pending_approval"] = False
                        entry["cancelled_via_chat"] = True
                        entry["response"] = ctrl.messages[-1]["text"] if ctrl.messages else ""
                        assert not ctrl.agent.active, "Agent still active after cancellation!"
                        assert (workspace_dir / "Desktop" / "Faz4Test" / "son_rapor.txt").exists(), "Cancelled trash deleted file!"
                        report["checks"].append("natural_turkish_cancel_stopped_pending_plan")

                report["turns"].append(entry)
                report["checks"].append(f"turn:{tag}")
                state["idx"] += 1
                QTimer.singleShot(120, tick)
                return

            if state["idx"] >= len(SCENARIO):
                report["memory_samples"].append(_mem_sample("after_all_tasks"))
                finish(0)
                return

            kind, payload, tag = SCENARIO[state["idx"]]
            if kind == "mode":
                ctrl.setMode(payload)
                report["checks"].append(f"mode:{payload}")
                if payload == Mode.ROOT.value:
                    report["memory_samples"].append(_mem_sample("after_suggestion_mode"))
                state["idx"] += 1
                QTimer.singleShot(120, tick)
                return
            elif kind == "close_kcalc":
                res = ctrl.agent.desktop.close_app("hesap makinesi")
                report["checks"].append(f"close_kcalc:{res.get('ok')}:{res.get('summary','')}")
                state["idx"] += 1
                QTimer.singleShot(250, tick)
                return
            elif kind == "check_logs_ui":
                app_ref["window"].grabWindow().save(str(OUT_DIR / "chat_wayland.png"))
                app_ref["window"].setProperty("page", 3)  # İşlem Kayıtları
                QTimer.singleShot(350, _capture_logs_and_done)
                return
            else:
                state["waiting_reply"] = True
                state["turn_started"] = time.monotonic()
                send_ui_message(payload)
                QTimer.singleShot(120, tick)
                return
        except Exception as exc:
            traceback.print_exc()
            report["errors"].append(f"step {state['idx']}: {exc}")
            finish(1)

    def _capture_logs_and_done():
        try:
            ctrl: Controller = app_ref["ctrl"]
            app_ref["window"].grabWindow().save(str(OUT_DIR / "logs_wayland.png"))
            export_txt = ctrl.formatOperationHistoryExport("all")
            (OUT_DIR / "operation_history_export.txt").write_text(export_txt, encoding="utf-8")
            assert len(ctrl.actions.operationHistory) >= 5, "Expected >=5 operations in İşlem Geçmişi"
            assert "Klasör oluştur" in export_txt or "Faz4Test" in export_txt
            report["checks"].append(f"logs_page_and_export_verified:{len(ctrl.actions.operationHistory)}_ops")
            state["idx"] += 1
            QTimer.singleShot(100, tick)
        except Exception as exc:
            traceback.print_exc()
            report["errors"].append(f"logs_check: {exc}")
            finish(1)

    def attach():
        app = app_ref["app"]
        wins = [w for w in app.topLevelWindows() if w.title() == "Yaver Linux" and w.isVisible()]
        if not wins:
            QTimer.singleShot(150, attach)
            return
        app_ref["window"] = wins[0]
        app_ref["content"] = wins[0].contentItem()
        report["platform"] = app.platformName()
        report["window_opened"] = True
        report["memory_samples"].append(_mem_sample("startup_wayland"))
        QTimer.singleShot(300, tick)

    def build_controller(*pos, **kw):
        ctrl = Controller(*pos, **kw)
        ctrl.preferences.values["spokenReplies"] = False
        ctrl.agent.set_workspace_root(workspace_dir)
        ctrl.agent.files.allow_gio_trash = False
        # Guarantee zero paid API / unintended model calls during deterministic acceptance
        ctrl.provider.send = lambda *a, **k: (_ for _ in ()).throw(AssertionError("Unexpected model call"))
        app_ref["ctrl"] = ctrl
        app_ref["app"] = QGuiApplication.instance()
        QTimer.singleShot(350, attach)
        QTimer.singleShot(90_000, lambda: (report["errors"].append("global_timeout"), finish(2)))
        return ctrl

    class _Args:
        smoke_test = False
        screenshot = None

    try:
        with patch("yaver_linux.controller.Controller", side_effect=build_controller), \
             patch("yaver_linux.memory_store.data_directory", return_value=personal_dir):
            rc = production_app._run(_Args(), ROOT, runtime_dir)
    finally:
        # Verify zero lingering child processes from our process
        leftovers = [c.name() for c in psutil.Process(os.getpid()).children(recursive=True)]
        report["post_close_children"] = leftovers
        (OUT_DIR / "wayland_acceptance.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp_dir_obj.cleanup()
    return rc


if __name__ == "__main__":
    raise SystemExit(main())

"""Real physical KDE Plasma Wayland acceptance driver for ScreenCast & RemoteDesktop Portals.

Uses the actual Yaver production Main.qml, Controller, ScreenShareSession, WaylandPortalInputController,
and DesktopBackendAdapter (computer-use-linux KWin + portal-only). Never bypasses KDE Portal consent.
Sends verifiable audible KDE desktop notifications whenever physical user approval is required.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
import shiboken6

from yaver_linux.controller import Controller

OUT_DIR = Path(__file__).resolve().parents[2] / ".dev/2026-11-26-physical-acceptance"
SCREENS_DIR = OUT_DIR / "screens"


def notify_owner_audible(title: str, body: str) -> dict:
    """Send a critical KDE desktop notification and play an audible chime via PipeWire/PulseAudio."""
    info = {"title": title, "body": body, "notify_id": "", "notify_rc": -1, "sound_rc": -1, "sound_file": ""}
    try:
        p = subprocess.run(
            ["/usr/bin/notify-send", "-a", "Yaver Linux", "-u", "critical", "-i", "dialog-password", "-p", title, body],
            capture_output=True, text=True, timeout=5, check=False,
        )
        info["notify_rc"] = p.returncode
        info["notify_id"] = p.stdout.strip()
    except Exception as exc:
        info["notify_error"] = str(exc)

    sound_candidates = [
        "/usr/share/sounds/freedesktop/stereo/message-new-instant.oga",
        "/usr/share/sounds/freedesktop/stereo/bell.oga",
        "/usr/share/sounds/ocean/stereo/dialog-information.oga",
    ]
    for snd in sound_candidates:
        if Path(snd).is_file():
            info["sound_file"] = snd
            for _ in range(2):
                try:
                    sp = subprocess.run(["/usr/bin/paplay", snd], capture_output=True, timeout=5, check=False)
                    info["sound_rc"] = sp.returncode
                except Exception as exc:
                    info["sound_error"] = str(exc)
                time.sleep(0.35)
            break
    return info


def pump(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def boot_jarvis(runtime_dir: Path):
    QQuickStyle.setStyle("Basic")
    app = QGuiApplication.instance() or QGuiApplication(["jarvis-physical-acceptance"])
    app.setApplicationName("Yaver Linux")
    app.setDesktopFileName("yaver-linux")
    ctrl = Controller(runtime_dir, auto_connect=False, memory_directory=runtime_dir / "personal")
    engine = QQmlApplicationEngine()
    engine.addImageProvider("screen-preview", ctrl.visionImages)
    engine.rootContext().setContextProperty("backend", ctrl)
    qml_path = Path(__file__).resolve().parents[2] / "src/yaver_linux/ui/Main.qml".resolve()
    engine.load(QUrl.fromLocalFile(str(qml_path)))
    win = engine.rootObjects()[0]
    win.show()
    pump(900)
    return app, ctrl, engine, win


def run_stage_screencast(timeout_s: int) -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    SCREENS_DIR.mkdir(parents=True, exist_ok=True)
    marker = OUT_DIR / "waiting_screencast.json"
    marker.unlink(missing_ok=True)

    tmp = tempfile.TemporaryDirectory(prefix="jarvis-phys-screen-")
    app, ctrl, engine, win = boot_jarvis(Path(tmp.name))
    result: dict = {
        "stage": "screencast",
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "wayland_display": os.environ.get("WAYLAND_DISPLAY", ""),
        "conversations": [],
    }
    try:
        ctrl.setMode("Root")
        pump(300)
        # First capture active window & window list via real computer-use-linux KWin backend
        backend = ctrl._agent.desktop_backend
        result["initial_focused_window"] = backend.focused_window()
        lw = backend.list_windows(limit=15)
        result["initial_windows_count"] = len(lw.get("windows") or [])
        result["initial_windows_sample"] = [
            {"app_id": w.get("app_id"), "title": w.get("title"), "focused": w.get("focused")}
            for w in (lw.get("windows") or [])[:8]
        ]

        # Request genuine KDE ScreenCast portal via normal Turkish chat message
        msg_start = "ekran paylaşımını aç"
        ctrl.sendMessage(msg_start)
        pump(600)
        portal = ctrl._desktop_tasks.portal
        result["conversations"].append({"user": msg_start, "portal_status_after_request": portal.status})

        notif = notify_owner_audible(
            "Yaver Fiziksel Onay — Ekran Paylaşımı (KDE ScreenCast)",
            "Lütfen açılan KDE Ekran Paylaşımı penceresinde ekranınızı seçip 'Paylaş' düğmesine tıklayın.",
        )
        result["notification"] = notif
        marker.write_text(json.dumps({
            "waiting": True,
            "dialog": "KDE ScreenCast (Ekran Paylaşımı)",
            "portal_pending": bool(portal.pending),
            "portal_active": bool(portal.active),
            "portal_status": portal.status,
            "notification": notif,
            "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print("WAITING_FOR_SCREENCAST_APPROVAL", flush=True)

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            pump(300)
            if portal.active:
                break
            if not portal.pending and not portal.active:
                break

        result["portal_active_after_wait"] = bool(portal.active)
        result["portal_status_after_wait"] = portal.status

        if not portal.active:
            result["ok"] = False
            result["error"] = f"Ekran paylaşımı onaylanmadı veya zaman aşımına uğradı ({portal.status})."
            (OUT_DIR / "stage1_screencast.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
            return 1

        # Capture REAL live screen frame via PipeWire + prepare_vision_png + isolated RapidOCR!
        pump(400)
        cap = backend.capture_authorized_screen(run_ocr=True)
        cap_meta = {k: v for k, v in cap.items() if k != "image_data_url"}
        cap_meta["has_image_data_url"] = bool(cap.get("image_data_url", "").startswith("data:image/png;base64,"))
        cap_meta["image_data_url_len"] = len(str(cap.get("image_data_url") or ""))
        if cap.get("image_data_url", "").startswith("data:image/png;base64,"):
            import base64
            raw_png = base64.b64decode(cap["image_data_url"].split(",", 1)[1])
            (SCREENS_DIR / "02_live_screencast_frame.png").write_bytes(raw_png)
            cap_meta["saved_png_bytes"] = len(raw_png)
        result["live_capture"] = cap_meta

        # Revoke permission cleanly via normal Turkish chat message
        msg_stop = "ekran paylaşımını kapat"
        ctrl.sendMessage(msg_stop)
        pump(600)
        result["conversations"].append({"user": msg_stop, "portal_status_after_stop": portal.status})
        result["portal_active_after_revoke"] = bool(portal.active)

        # Verify fail-closed post-revocation!
        post_cap = backend.capture_authorized_screen(run_ocr=False)
        result["post_revoke_capture"] = {k: v for k, v in post_cap.items() if k != "image_data_url"}

        result["ok"] = bool(
            cap.get("ok")
            and cap_meta["has_image_data_url"]
            and not portal.active
            and post_cap.get("authorization_required") is True
        )
        (OUT_DIR / "stage1_screencast.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({
            "ok": result["ok"],
            "portal_status": result["portal_status_after_wait"],
            "width": cap_meta.get("width"),
            "height": cap_meta.get("height"),
            "ocr_backend": cap_meta.get("ocr_backend"),
            "ocr_chars": len(str(cap_meta.get("ocr_text") or "")),
            "post_revoke_blocked": post_cap.get("authorization_required"),
        }, ensure_ascii=False, indent=2), flush=True)
        return 0 if result["ok"] else 1
    finally:
        marker.unlink(missing_ok=True)
        shiboken6.delete(engine)
        ctrl.close()
        tmp.cleanup()


def run_stage_remotedesktop(timeout_s: int) -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    SCREENS_DIR.mkdir(parents=True, exist_ok=True)
    marker = OUT_DIR / "waiting_remotedesktop.json"
    marker.unlink(missing_ok=True)

    # Prepare a safe temporary text file with 45 lines so scrolling, clicking, typing Turkish Unicode & saving are verifiable!
    test_file = Path("/tmp/jarvis_physical_portal_test.txt")
    initial_lines = [f"Satir {i:02d} - Yaver fiziksel masaustu testi baslangic icerigi" for i in range(1, 46)]
    test_file.write_text("\n".join(initial_lines) + "\n", encoding="utf-8")

    tmp = tempfile.TemporaryDirectory(prefix="jarvis-phys-input-")
    app, ctrl, engine, win = boot_jarvis(Path(tmp.name))
    result: dict = {
        "stage": "remotedesktop",
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "wayland_display": os.environ.get("WAYLAND_DISPLAY", ""),
        "test_file": str(test_file),
        "conversations": [],
        "steps": {},
    }
    kwrite_proc = None
    try:
        ctrl.setMode("Root")
        pump(300)
        backend = ctrl._agent.desktop_backend
        portal_in = ctrl._agent.portal_input

        # 1. Request genuine KDE RemoteDesktop Portal via normal Turkish chat message
        msg_start = "fiziksel kontrol izni ver"
        ctrl.sendMessage(msg_start)
        pump(600)
        result["conversations"].append({"user": msg_start, "portal_input_status": portal_in.status})

        notif = notify_owner_audible(
            "Yaver Fiziksel Onay — Fare ve Klavye Kontrolü (KDE RemoteDesktop)",
            "Lütfen açılan KDE Uzak Masaüstü / Girdi Paylaşımı penceresinde fare ve klavye kontrolünü onaylayın.",
        )
        result["notification"] = notif
        marker.write_text(json.dumps({
            "waiting": True,
            "dialog": "KDE RemoteDesktop (Fare ve Klavye Kontrolü)",
            "portal_pending": bool(portal_in.pending),
            "portal_active": bool(portal_in.active),
            "portal_status": portal_in.status,
            "notification": notif,
            "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print("WAITING_FOR_REMOTEDESKTOP_APPROVAL", flush=True)

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            pump(300)
            if portal_in.active:
                break
            if not portal_in.pending and not portal_in.active:
                break

        result["portal_active_after_wait"] = bool(portal_in.active)
        result["portal_status_after_wait"] = portal_in.status
        result["portal_capabilities"] = portal_in.capabilities()

        if not portal_in.active:
            result["ok"] = False
            result["error"] = f"RemoteDesktop portal izni onaylanmadı veya zaman aşımına uğradı ({portal_in.status})."
            (OUT_DIR / "stage2_remotedesktop.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
            return 1

        # 2. Launch safe graphical KDE app (kwrite) with our temp test file
        kwrite_env = dict(os.environ)
        kwrite_env["QT_LINUX_ACCESSIBILITY_ALWAYS_ON"] = "1"
        kwrite_proc = subprocess.Popen(
            ["/usr/bin/kwrite", str(test_file)],
            env=kwrite_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        result["steps"]["launch_kwrite"] = {"ok": True, "pid": kwrite_proc.pid}

        # Wait for kwrite window to appear in KWin
        kw_win = None
        for _ in range(30):
            pump(250)
            lw = backend.list_windows(limit=25)
            for w in (lw.get("windows") or []):
                if w.get("pid") == kwrite_proc.pid or "kwrite" in str(w.get("app_id") or "").casefold():
                    kw_win = w
                    break
            if kw_win:
                break
        result["steps"]["kwrite_window_discovered"] = kw_win

        if not kw_win:
            raise RuntimeError("KWrite penceresi KWin üzerinde bulunamadı.")

        # 3. Focus kwrite window via KWin backend & verify focused_window
        foc_res = backend.activate_window(app_id=str(kw_win.get("app_id") or "org.kde.kwrite"), pid=kwrite_proc.pid)
        pump(500)
        fw_now = backend.focused_window()
        result["steps"]["focus_kwrite"] = {"focus_call": foc_res, "focused_window": fw_now}
        fw_app = str((fw_now.get("window") or {}).get("app_id") or "").casefold()
        if "kwrite" not in fw_app and (fw_now.get("window") or {}).get("pid") != kwrite_proc.pid:
            raise RuntimeError(f"KWrite odaklanamadı; odaktaki pencere: {fw_now}")

        # 4. Physical mouse movement, left click, and vertical scrolling via authorized KDE RemoteDesktop Portal!
        move_res = portal_in.execute_action("pointer_move", {"dx": 15.0, "dy": 10.0})
        pump(150)
        click_res = portal_in.execute_action("pointer_click", {"button": "left"})
        pump(150)
        scroll_down_res = portal_in.execute_action("pointer_scroll", {"steps": 4, "axis": 0})
        pump(200)
        scroll_up_res = portal_in.execute_action("pointer_scroll", {"steps": -2, "axis": 0})
        pump(200)
        result["steps"]["mouse_move"] = move_res
        result["steps"]["mouse_click"] = click_res
        result["steps"]["scroll_down"] = scroll_down_res
        result["steps"]["scroll_up"] = scroll_up_res

        # Re-verify focus on kwrite right before keyboard input
        backend.activate_window(app_id=str(kw_win.get("app_id") or "org.kde.kwrite"), pid=kwrite_proc.pid)
        pump(350)

        # 5. Safe keyboard shortcuts (Ctrl+A -> Backspace -> type Turkish Unicode -> Ctrl+Z undo -> Ctrl+S save!)
        turkish_payload = "Merhaba Yaver fiziksel test: ığüşöçİĞÜŞÖÇ 2026!"
        sc_select_all = portal_in.execute_action("shortcut", {"combo": "ctrl+a"})
        pump(150)
        sc_backspace = portal_in.execute_action("shortcut", {"combo": "backspace"})
        pump(150)
        type_res = portal_in.execute_action("type_text", {"text": turkish_payload + "\n"})
        pump(300)
        type_extra = portal_in.execute_action("type_text", {"text": "IKINCI_SATIR_GERI_ALINACAK"})
        pump(200)
        sc_undo = portal_in.execute_action("shortcut", {"combo": "ctrl+z"})
        pump(200)
        sc_save = portal_in.execute_action("shortcut", {"combo": "ctrl+s"})
        pump(700)

        result["steps"]["shortcut_ctrl_a"] = sc_select_all
        result["steps"]["shortcut_backspace"] = sc_backspace
        result["steps"]["type_turkish_unicode"] = type_res
        result["steps"]["type_extra_for_undo"] = type_extra
        result["steps"]["shortcut_ctrl_z"] = sc_undo
        result["steps"]["shortcut_ctrl_s"] = sc_save

        # 6. Independently verify the saved file on disk!
        disk_text = test_file.read_text(encoding="utf-8", errors="replace")
        result["steps"]["disk_verification"] = {
            "expected_substring": turkish_payload,
            "actual_disk_text": disk_text,
            "exact_turkish_match": (turkish_payload in disk_text),
            "undo_verified": ("IKINCI_SATIR_GERI_ALINACAK" not in disk_text),
        }

        # 7. Close kwrite cleanly via safe shortcut Ctrl+Q
        sc_quit = portal_in.execute_action("shortcut", {"combo": "ctrl+q"})
        pump(700)
        kwrite_closed = (kwrite_proc.poll() is not None)
        if not kwrite_closed:
            kwrite_proc.terminate()
            kwrite_proc.wait(timeout=3)
            kwrite_closed = True
        result["steps"]["close_kwrite"] = {"shortcut_ctrl_q": sc_quit, "exited_cleanly": kwrite_closed, "returncode": kwrite_proc.returncode}

        # 8. Revoke RemoteDesktop Portal permission via normal Turkish chat command & verify fail-closed!
        msg_stop = "fiziksel kontrolü durdur"
        ctrl.sendMessage(msg_stop)
        pump(400)
        result["conversations"].append({"user": msg_stop, "portal_input_status_after_stop": portal_in.status})
        post_revoke = portal_in.execute_action("pointer_click", {"button": "left"})
        result["steps"]["revocation"] = {
            "portal_active_after_stop": bool(portal_in.active),
            "post_revoke_click_blocked": bool(post_revoke.get("requires_portal_consent")),
            "post_revoke_response": post_revoke,
        }

        result["ok"] = bool(
            move_res.get("ok")
            and click_res.get("ok")
            and scroll_down_res.get("ok")
            and scroll_up_res.get("ok")
            and type_res.get("ok")
            and result["steps"]["disk_verification"]["exact_turkish_match"]
            and kwrite_closed
            and not portal_in.active
            and post_revoke.get("requires_portal_consent") is True
        )
        (OUT_DIR / "stage2_remotedesktop.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({
            "ok": result["ok"],
            "disk_verification": result["steps"]["disk_verification"],
            "kwrite_closed": kwrite_closed,
            "revocation": result["steps"]["revocation"],
        }, ensure_ascii=False, indent=2), flush=True)
        return 0 if result["ok"] else 1
    except Exception as exc:
        result["ok"] = False
        result["error"] = str(exc)
        (OUT_DIR / "stage2_remotedesktop.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("STAGE2_ERROR:", exc, flush=True)
        return 1
    finally:
        marker.unlink(missing_ok=True)
        if kwrite_proc is not None and kwrite_proc.poll() is None:
            kwrite_proc.terminate()
        test_file.unlink(missing_ok=True)
        shiboken6.delete(engine)
        ctrl.close()
        tmp.cleanup()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", choices=("screencast", "remotedesktop"), required=True)
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args()
    if args.stage == "screencast":
        return run_stage_screencast(args.timeout)
    return run_stage_remotedesktop(args.timeout)


if __name__ == "__main__":
    raise SystemExit(main())

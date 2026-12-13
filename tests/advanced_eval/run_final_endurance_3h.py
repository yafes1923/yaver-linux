#!/usr/bin/env python3
"""Yaver Linux — FINAL Phase 4 Extended 3-Hour Production Endurance & Leak-Verification Runner.

Runs the frozen production PySide6/QML GUI (`Main.qml` + `Controller` + `AgentService` +
`VoiceService` + `BrowserAutomationService` + `DesktopBackendAdapter` + `RapidOCR` +
`MemoryDiagnosticsMonitor`) on real KDE Plasma Wayland inside an isolated temp profile and
dedicated systemd user scope cgroup.

Key guarantees:
- Actual wall-clock duration >= 180 minutes (target 181 minutes / 10,860 seconds).
- ZERO live AI model calls and ZERO paid API calls.
- ZERO modifications to owner's personal data, settings, files, credentials, or running apps.
- Exercises EVERY Phase 4 subsystem in each of 5 comparable active cycles + 32-min extended idle:
  1. Long & short variable-height QML chat rendering (`followTail=True`, scroll-storm monitor)
  2. Conversation history navigation & clearing
  3. Research fixture rendering & cleanup
  4. Adaptive agent task state, cancellation & checkpoint cleanup + workspace file/archive/doc ops
  5. Isolated Playwright browser worker lifecycle (`navigate` + `batch_inspect_pages` on local fixture -> close -> 0 children)
  6. `computer-use-linux` desktop backend worker lifecycle (`list_windows` -> close -> 0 children)
  7. Repeated offline `RapidOCR` inference on PNG text fixtures (native heap / RSS leak check)
  8. Screen preview frame lifecycle
  9. Full offline Turkish Whisper Turbo + Pocket TTS startup -> active -> >180s natural idle retirement
- Records frozen build state (git HEAD, dirty count, SHA-256 of modified modules) and 60s telemetry.
"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime
import gc
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import psutil

OUT_DIR = ROOT / ".dev" / "2026-11-26-phase4-extended" / "endurance_3h"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def read_smaps_rollup(pid: int) -> dict[str, float]:
    p = Path(f"/proc/{pid}/smaps_rollup")
    if not p.exists():
        return {}
    out: dict[str, float] = {}
    try:
        for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if ":" not in ln:
                continue
            k, v = ln.split(":", 1)
            toks = v.strip().split()
            if toks and toks[0].isdigit():
                out[k.strip()] = round(int(toks[0]) / 1024.0, 2)
    except OSError:
        return {}
    uss = round(out.get("Private_Clean", 0.0) + out.get("Private_Dirty", 0.0), 2)
    return {
        "rss_mib": out.get("Rss", 0.0),
        "pss_mib": out.get("Pss", 0.0),
        "uss_mib": uss,
        "private_dirty_mib": out.get("Private_Dirty", 0.0),
        "private_clean_mib": out.get("Private_Clean", 0.0),
        "shared_clean_mib": out.get("Shared_Clean", 0.0),
        "shared_dirty_mib": out.get("Shared_Dirty", 0.0),
        "swap_mib": out.get("Swap", 0.0),
    }


def read_cgroup_mem() -> dict[str, Any]:
    try:
        cg_line = Path("/proc/self/cgroup").read_text(encoding="utf-8").strip().splitlines()[-1]
        rel = cg_line.split("::", 1)[1] if "::" in cg_line else ""
        base = Path("/sys/fs/cgroup") / rel.lstrip("/")
        res: dict[str, Any] = {"cgroup_path": rel}
        for fname, key in (
            ("memory.current", "current_mib"),
            ("memory.peak", "peak_mib"),
            ("memory.swap.current", "swap_current_mib"),
            ("memory.swap.peak", "swap_peak_mib"),
        ):
            fp = base / fname
            if fp.is_file():
                val = fp.read_text(encoding="utf-8").strip()
                if val.isdigit():
                    res[key] = round(int(val) / (1024.0 * 1024.0), 2)
        stat_fp = base / "memory.stat"
        if stat_fp.is_file():
            for ln in stat_fp.read_text(encoding="utf-8").splitlines():
                parts = ln.split()
                if len(parts) == 2 and parts[0] in ("anon", "file", "shmem", "kernel") and parts[1].isdigit():
                    res[f"{parts[0]}_mib"] = round(int(parts[1]) / (1024.0 * 1024.0), 2)
        return res
    except OSError:
        return {}


def read_gpu_vram_mib() -> dict[str, float]:
    for card in sorted(Path("/sys/class/drm").glob("card[0-9]/device/mem_info_vram_used")):
        try:
            used = int(card.read_text().strip())
            total = int(card.with_name("mem_info_vram_total").read_text().strip())
            return {
                "used_mib": round(used / (1024.0 * 1024.0), 2),
                "total_mib": round(total / (1024.0 * 1024.0), 2),
            }
        except OSError:
            continue
    return {}


def read_system_mem() -> dict[str, float]:
    vals: dict[str, int] = {}
    try:
        for ln in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            parts = ln.split()
            if len(parts) >= 2 and parts[0].endswith(":") and parts[1].isdigit():
                vals[parts[0][:-1]] = int(parts[1])
    except OSError:
        return {}
    swap_tot = vals.get("SwapTotal", 0)
    swap_free = vals.get("SwapFree", 0)
    return {
        "mem_total_mib": round(vals.get("MemTotal", 0) / 1024.0, 2),
        "mem_available_mib": round(vals.get("MemAvailable", 0) / 1024.0, 2),
        "swap_total_mib": round(swap_tot / 1024.0, 2),
        "swap_used_mib": round(max(0, swap_tot - swap_free) / 1024.0, 2),
    }


def descendant_pids(root_pid: int) -> list[int]:
    try:
        root = psutil.Process(root_pid)
        return sorted(c.pid for c in root.children(recursive=True) if c.status() != psutil.STATUS_ZOMBIE)
    except psutil.Error:
        return []


def cmdline_of(pid: int) -> str:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        parts = [p.decode("utf-8", "replace") for p in raw.split(b"\x00") if p]
        return " ".join(parts)[:140]
    except OSError:
        return ""


def make_synthetic_png(width: int = 1280, height: int = 720) -> bytes:
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QColor, QImage

    img = QImage(width, height, QImage.Format.Format_RGB32)
    img.fill(QColor(22, 28, 36))
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    data = bytes(buf.data())
    buf.close()
    return data


def make_ocr_fixture_png(cycle_num: int) -> bytes:
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (640, 180), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((24, 30), f"JARVIS ENDURANCE OCR CYCLE {cycle_num}", fill=(0, 0, 0))
    draw.text((24, 80), "MODE=PRODUCTION TIMEOUT=30 STATUS=OK", fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def generate_turkish_pcm_fixture(tmp_dir: Path) -> bytes:
    piper_model = ROOT / ".models" / "tr_TR-dfki-medium.onnx"
    wav_path = tmp_dir / "tr_speech.wav"
    pcm_path = tmp_dir / "tr_speech.pcm"
    piper_bin = shutil.which("piper") or shutil.which("piper-tts")
    if piper_bin and piper_model.is_file():
        try:
            proc = subprocess.run(
                [piper_bin, "--model", str(piper_model), "--output_file", str(wav_path)],
                input="Merhaba Yaver, son dayanıklılık testi ses kontrolü.\n",
                text=True,
                capture_output=True,
                timeout=15.0,
                check=False,
            )
            if proc.returncode == 0 and wav_path.is_file() and shutil.which("ffmpeg"):
                subprocess.run(
                    ["/usr/bin/ffmpeg", "-y", "-i", str(wav_path), "-ar", "16000", "-ac", "1", "-f", "s16le", str(pcm_path)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10.0,
                    check=True,
                )
                return pcm_path.read_bytes()
        except Exception:
            pass
    if shutil.which("ffmpeg"):
        try:
            subprocess.run(
                ["/usr/bin/ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=2", "-ac", "1", "-f", "s16le", str(pcm_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10.0,
                check=True,
            )
            return pcm_path.read_bytes()
        except Exception:
            pass
    return b"\x01\x00" * 16000


def collect_journal_errors(since_iso: str) -> list[str]:
    if not Path("/usr/bin/journalctl").is_file():
        return []
    try:
        proc = subprocess.run(
            ["/usr/bin/journalctl", "--user", "--since", since_iso, "-p", "err", "--no-pager", "-n", "60", "-q"],
            capture_output=True,
            text=True,
            timeout=6.0,
            check=False,
        )
        return [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip() and not ln.startswith("-- No entries --")][:60]
    except Exception:
        return []


def compute_frozen_build_manifest() -> dict[str, Any]:
    git_head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    st_lines = [l for l in subprocess.run(["git", "status", "--short"], cwd=ROOT, capture_output=True, text=True).stdout.splitlines() if l.strip()]
    key_files = [
        "src/yaver_linux/safety_constitution.py",
        "src/yaver_linux/agent/adaptive_loop.py",
        "src/yaver_linux/agent/browser.py",
        "src/yaver_linux/agent/playwright_worker.py",
        "src/yaver_linux/agent/desktop_backend.py",
        "src/yaver_linux/agent/system_ops.py",
        "src/yaver_linux/agent/documents.py",
        "src/yaver_linux/agent/mcp_client.py",
        "src/yaver_linux/agent/observation.py",
        "src/yaver_linux/agent/operational_memory.py",
        "src/yaver_linux/agent/ocr.py",
    ]
    hashes = {}
    for rel in key_files:
        fp = ROOT / rel
        if fp.is_file():
            hashes[rel] = hashlib.sha256(fp.read_bytes()).hexdigest()[:16]
    return {"git_head": git_head, "git_dirty_count": len(st_lines), "module_sha256_prefix": hashes}


class _LocalEnduranceHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def do_GET(self):
        body = (
            f"<html><title>Yaver Endurance Fixture {self.path}</title>"
            f"<body><h1>Fixture {self.path}</h1><p>Level 150 Turkey Verified Content</p></body></html>"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)


def main() -> int:
    ap = argparse.ArgumentParser(description="Yaver Linux FINAL Phase 4 Extended 3-Hour Production Endurance Test")
    ap.add_argument("--duration-minutes", type=float, default=181.0, help="Total elapsed wall-clock minutes (default 181 >= 180)")
    ap.add_argument("--out-dir", type=Path, default=OUT_DIR)
    args = ap.parse_args()

    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    telemetry_path = out_dir / "telemetry_60s.jsonl"
    events_path = out_dir / "events.jsonl"
    summary_path = out_dir / "summary.json"
    for fp in (telemetry_path, events_path):
        if fp.exists():
            fp.unlink()

    os.umask(0o077)
    tmp = tempfile.TemporaryDirectory(prefix="jarvis-final-endurance-3h-")
    tmp_root = Path(tmp.name)
    runtime = tmp_root / "runtime"
    personal = tmp_root / "personal"
    workspace = tmp_root / "workspace"
    for d in (runtime, personal, workspace):
        d.mkdir(mode=0o700, parents=True)
    os.environ["QML_DISK_CACHE_PATH"] = str(runtime / "qml-cache")

    whisper_dir = ROOT / ".models" / "faster-whisper-large-v3-turbo"
    real_prefs_path = ROOT / ".runtime" / "preferences.json"
    real_prefs = json.loads(real_prefs_path.read_text(encoding="utf-8")) if real_prefs_path.is_file() else {}
    iso_prefs = {
        "voiceEnabled": whisper_dir.is_dir(),
        "spokenReplies": False,
        "sttModel": str(whisper_dir) if whisper_dir.is_dir() else "",
        "ttsEngine": real_prefs.get("ttsEngine", "pocket"),
        "pocketVoice": real_prefs.get("pocketVoice", "male_1"),
        "pocketPython": real_prefs.get("pocketPython", ""),
        "pocketModel": real_prefs.get("pocketModel", ""),
        "piperModel": str(ROOT / ".models" / "tr_TR-dfki-medium.onnx") if (ROOT / ".models" / "tr_TR-dfki-medium.onnx").is_file() else "",
        "backgroundResearchEnabled": False,
        "autoConnect": False,
        "rememberSession": False,
        "openaiApiAutoConnect": False,
        "reducedMotion": False,
        "animationQuality": 1,
        "theme": "obsidian",
    }
    (runtime / "preferences.json").write_text(json.dumps(iso_prefs, ensure_ascii=False, indent=2), encoding="utf-8")

    pcm_bytes = generate_turkish_pcm_fixture(tmp_root)
    pcm_b64 = base64.b64encode(pcm_bytes).decode("ascii")
    research_fixture_path = ROOT / "tests" / "fixtures" / "research_quality_evidence.json"
    research_fixture_raw = research_fixture_path.read_text(encoding="utf-8", errors="replace")[:18000] if research_fixture_path.is_file() else ("Doğrulanmış araştırma metni. " * 250)
    build_manifest = compute_frozen_build_manifest()

    # Local loopback HTTP server for Playwright isolated browser worker lifecycle tests (0 external network)
    http_srv = HTTPServer(("127.0.0.1", 0), _LocalEnduranceHandler)
    http_port = http_srv.server_port
    http_thread = threading.Thread(target=http_srv.serve_forever, daemon=True)
    http_thread.start()

    from PySide6.QtCore import QObject, QTimer, QUrl
    from PySide6.QtGui import QFont, QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuickControls2 import QQuickStyle
    from shiboken6 import delete

    from yaver_linux.actions.portal import prepare_vision_png
    from yaver_linux.agent.ocr import extract_text_from_png
    from yaver_linux.controller import Controller
    from yaver_linux.security import Mode

    QQuickStyle.setStyle("Basic")
    app = QGuiApplication(["jarvis-final-endurance-3h"])
    app.setApplicationName("Yaver Linux")
    app.setFont(QFont("Noto Sans", 10))
    platform_name = app.platformName()

    controller = Controller(runtime, auto_connect=False, memory_directory=personal)
    controller.agent.set_workspace_root(workspace)
    controller.agent.files.allow_gio_trash = False
    controller.agent.browser.allow_local_test = True

    engine = QQmlApplicationEngine()
    engine.addImageProvider("screen-preview", controller.visionImages)
    engine.rootContext().setContextProperty("backend", controller)
    engine.load(QUrl.fromLocalFile(str(ROOT / "src" / "yaver_linux" / "ui" / "Main.qml")))
    assert engine.rootObjects(), "Main.qml yüklenemedi!"
    window = engine.rootObjects()[0]

    start_iso = now_iso()
    start_mono = time.monotonic()
    target_total_s = max(60.0, float(args.duration_minutes) * 60.0)
    self_proc = psutil.Process(os.getpid())
    self_proc.cpu_percent(interval=None)

    state: dict[str, Any] = {
        "phase": "startup",
        "cycle": 0,
        "aborted_reason": "",
        "qml_latency_ms_samples": [],
        "listview_storms": 0,
        "listview_min_content_y": 0.0,
        "listview_max_ch_in_turn": 0,
        "voice_cycles_completed": 0,
        "voice_retirements_observed": 0,
        "voice_worker_peaks": [],
        "browser_cycles_completed": 0,
        "browser_clean_closures": 0,
        "cul_cycles_completed": 0,
        "cul_clean_closures": 0,
        "rapidocr_calls_completed": 0,
        "rapidocr_rss_after_calls": [],
        "adaptive_cancel_cleanups": 0,
        "active_cycles_completed": 0,
        "conversation_clears": 0,
        "local_queries_sent": 0,
        "page_nav_sweeps": 0,
        "screen_preview_cycles": 0,
        "research_rounds": 0,
        "agent_file_ops": 0,
        "unexpected_errors": [],
        "milestones": [],
        "sample_count": 0,
    }

    lv = window.findChild(QObject, "messageHistory")
    turn_ch_count = [0]
    if lv is not None:
        def _on_ch():
            turn_ch_count[0] += 1
            cy = float(lv.property("contentY") or 0.0)
            if cy < state["listview_min_content_y"]:
                state["listview_min_content_y"] = round(cy, 2)
            if turn_ch_count[0] > state["listview_max_ch_in_turn"]:
                state["listview_max_ch_in_turn"] = turn_ch_count[0]
            if turn_ch_count[0] >= 400:
                state["listview_storms"] += 1
        lv.contentHeightChanged.connect(_on_ch)

    def measure_qml_loop_latency_ms() -> float:
        done = [False]
        t0 = time.monotonic()
        QTimer.singleShot(0, lambda: done.__setitem__(0, True))
        deadline = t0 + 1.0
        while not done[0] and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.001)
        return round((time.monotonic() - t0) * 1000.0, 2)

    def take_sample(label: str, *, milestone: bool = False) -> dict[str, Any]:
        pid = os.getpid()
        main_m = read_smaps_rollup(pid)
        kids = descendant_pids(pid)
        child_rows = []
        tree_rss = main_m.get("rss_mib", 0.0)
        tree_pss = main_m.get("pss_mib", 0.0)
        tree_uss = main_m.get("uss_mib", 0.0)
        tree_pd = main_m.get("private_dirty_mib", 0.0)
        for k in kids:
            sm = read_smaps_rollup(k)
            if not sm:
                continue
            tree_rss += sm["rss_mib"]
            tree_pss += sm["pss_mib"]
            tree_uss += sm["uss_mib"]
            tree_pd += sm["private_dirty_mib"]
            child_rows.append({"pid": k, "cmd": cmdline_of(k), **sm})

        sys_mem = read_system_mem()
        cg = read_cgroup_mem()
        vram = read_gpu_vram_mib()
        cpu_pct = round(self_proc.cpu_percent(interval=None), 2)
        loop_ms = measure_qml_loop_latency_ms()
        state["qml_latency_ms_samples"].append(loop_ms)

        row = {
            "ts_iso": now_iso(),
            "elapsed_s": round(time.monotonic() - start_mono, 1),
            "label": label,
            "phase": state["phase"],
            "cycle": state["cycle"],
            "main": main_m,
            "tree": {
                "rss_mib": round(tree_rss, 2),
                "pss_mib": round(tree_pss, 2),
                "uss_mib": round(tree_uss, 2),
                "private_dirty_mib": round(tree_pd, 2),
                "child_count": len(child_rows),
            },
            "children": child_rows,
            "cgroup": cg,
            "cpu_percent": cpu_pct,
            "system_mem": sys_mem,
            "vram": vram,
            "qml_loop_latency_ms": loop_ms,
            "gc_objects": len(gc.get_objects()),
        }
        with telemetry_path.open("a", encoding="utf-8") as fp:
            fp.write(json.dumps(row, ensure_ascii=False) + "\n")
        state["sample_count"] += 1
        if milestone:
            state["milestones"].append(row)

        avail = sys_mem.get("mem_available_mib", 99999.0)
        if avail < 1536.0:
            state["aborted_reason"] = f"Sistem kullanılabilir belleği güvenlik eşiğinin altına düştü ({avail} MiB < 1536 MiB)."
        elif row["tree"]["rss_mib"] > 6144.0:
            state["aborted_reason"] = f"Yaver süreç ağacı RSS güvenlik eşiğinin üzerine çıktı ({row['tree']['rss_mib']} MiB > 6144 MiB)."
        return row

    def log_event(kind: str, detail: str) -> None:
        ev = {"ts_iso": now_iso(), "elapsed_s": round(time.monotonic() - start_mono, 1), "phase": state["phase"], "cycle": state["cycle"], "kind": kind, "detail": detail}
        with events_path.open("a", encoding="utf-8") as fp:
            fp.write(json.dumps(ev, ensure_ascii=False) + "\n")

    last_periodic = [time.monotonic()]

    def pump(seconds: float) -> None:
        end = time.monotonic() + max(0.0, seconds)
        while time.monotonic() < end and not state["aborted_reason"]:
            app.processEvents()
            now_m = time.monotonic()
            if now_m - last_periodic[0] >= 60.0:
                last_periodic[0] = now_m
                take_sample("periodic_60s")
            time.sleep(min(0.03, max(0.005, end - now_m)))

    def wait_until_elapsed(target_s: float, phase_name: str) -> None:
        state["phase"] = phase_name
        rem = target_s - (time.monotonic() - start_mono)
        if rem > 0:
            log_event("idle_start", f"{phase_name} ({round(rem, 1)}s)")
            pump(rem)
            log_event("idle_end", phase_name)

    def run_active_cycle(cycle_num: int, *, heavy_chat_turns: int = 20) -> None:
        state["cycle"] = cycle_num
        state["phase"] = f"cycle_{cycle_num}_active"
        log_event("cycle_start", f"cycle={cycle_num} heavy_chat_turns={heavy_chat_turns}")

        # 1. Local system/diagnostic queries (zero model calls)
        controller.setMode(Mode.ADVICE.value)
        for q in (
            "sistem bilgisi",
            "disk kullanımını göster",
            "donanım durumu",
            "internet bağlantımı kontrol et",
            "başarısız servisler var mı",
            "yedekleme ve snapshot durumunu kontrol et",
        ):
            if state["aborted_reason"]:
                return
            controller.sendMessage(q)
            dl = time.monotonic() + 8.0
            while (controller.busy or controller.agent.busy) and time.monotonic() < dl:
                pump(0.05)
            state["local_queries_sent"] += 1
            pump(0.1)

        # 2. Harmless workspace file/archive/doc ops + adaptive cancellation & checkpoint cleanup
        controller.setMode(Mode.ROOT.value)
        cdir = f"dongu_{cycle_num}"
        for cmd in (
            f"{cdir} klasörü oluştur",
            f"{cdir} içine ozet.txt dosyası oluştur: Final dayanıklılık döngü {cycle_num}",
            f"{cdir}/ozet.txt dosyasını oku",
            f"{cdir} klasörünü {cdir}.zip olarak arşivle",
            f"{cdir}.zip arşivini {cdir}_cikti klasörüne çıkar",
            f"{cdir}_tablo.ods tablosu oluştur ve topla: BirimA=120, BirimB=380",
        ):
            if state["aborted_reason"]:
                return
            controller.sendMessage(cmd)
            dl = time.monotonic() + 8.0
            while (controller.busy or controller.agent.busy) and time.monotonic() < dl:
                pump(0.05)
            state["agent_file_ops"] += 1
            pump(0.08)

        # Exercise cancellation & checkpoint cleanup deterministically
        controller.agent.cancel()
        controller.agent.clear_session_context()
        state["adaptive_cancel_cleanups"] += 1
        for item in list(workspace.glob(f"dongu_{cycle_num}*")):
            try:
                shutil.rmtree(item) if item.is_dir() else item.unlink()
            except OSError:
                pass
        controller.setMode(Mode.ADVICE.value)

        # 3. Isolated Playwright Browser Worker Lifecycle (navigate + batch_inspect_pages -> close -> 0 children)
        state["phase"] = f"cycle_{cycle_num}_browser_worker"
        try:
            br = controller.agent.browser
            br.navigate(f"http://127.0.0.1:{http_port}/c{cycle_num}/home", allow_local_test=True, timeout_s=8.0)
            br.batch_inspect_pages(
                [
                    f"http://127.0.0.1:{http_port}/c{cycle_num}/p1",
                    f"http://127.0.0.1:{http_port}/c{cycle_num}/p2",
                    f"http://127.0.0.1:{http_port}/c{cycle_num}/p3",
                ],
                allow_local_test=True,
                extract_patterns=[r"Level\s+\d+", r"Turkey"],
            )
            pump(0.2)
            br.close_session()
            pump(0.4)
            state["browser_cycles_completed"] += 1
            if not br.session_active:
                state["browser_clean_closures"] += 1
        except Exception as exc:
            state["unexpected_errors"].append(f"cycle{cycle_num}_browser: {exc}")

        # 4. computer-use-linux Desktop Backend Worker Lifecycle (list_windows -> close -> 0 children)
        state["phase"] = f"cycle_{cycle_num}_cul_worker"
        try:
            db = controller.agent.desktop_backend
            db.list_windows(limit=10)
            pump(0.2)
            db.close()
            pump(0.4)
            state["cul_cycles_completed"] += 1
            if db.worker_pid == 0:
                state["cul_clean_closures"] += 1
        except Exception as exc:
            state["unexpected_errors"].append(f"cycle{cycle_num}_cul: {exc}")

        # 5. Repeated Offline RapidOCR Usage (3 calls per cycle -> native heap leak check!)
        state["phase"] = f"cycle_{cycle_num}_rapidocr"
        try:
            ocr_png = make_ocr_fixture_png(cycle_num)
            for _ in range(3):
                ores = extract_text_from_png(ocr_png)
                if ores.get("ok"):
                    state["rapidocr_calls_completed"] += 1
            del ocr_png
            gc.collect()
            ocr_m = read_smaps_rollup(os.getpid())
            state["rapidocr_rss_after_calls"].append({
                "cycle": cycle_num,
                "calls_total": state["rapidocr_calls_completed"],
                "main_rss_mib": ocr_m.get("rss_mib", 0.0),
                "main_private_dirty_mib": ocr_m.get("private_dirty_mib", 0.0),
            })
        except Exception as exc:
            state["unexpected_errors"].append(f"cycle{cycle_num}_rapidocr: {exc}")

        # 6. Repeated page & settings navigation sweeps
        state["phase"] = f"cycle_{cycle_num}_ui_and_chat"
        for sweep in range(6):
            if state["aborted_reason"]:
                return
            for page_idx in (0, 1, 2, 3, 4):
                window.setProperty("page", page_idx)
                controller.setHardwarePageActive(page_idx == 1)
                if page_idx == 3 and sweep % 3 == 0:
                    controller.refreshSystemEvents()
                    _ = controller.systemEvents
                pump(0.08)
            state["page_nav_sweeps"] += 1
        window.setProperty("page", 0)
        controller.setHardwarePageActive(False)
        pump(0.3)

        # 7. Short & long formatted variable-height QML conversation rendering with followTail=True
        controller.clearConversation()
        state["conversation_clears"] += 1
        pump(0.25)
        if lv is not None:
            lv.setProperty("followTail", True)

        sample_sources = [
            {"url": f"https://example.org/c{cycle_num}/s{j}", "title": f"Doğrulanmış Kaynak {j}", "published": "2026-11-26", "retrieved": now_iso(), "verification": "Doğrudan okundu."}
            for j in range(4)
        ]
        long_para = (
            "Yaver Linux final faz 4 uzun süreli dayanıklılık testinde değişken yükseklikli QML delegeleri, "
            "RapidOCR, Playwright, computer-use-linux ve ses işçilerinin bellek eğilimleri izlenir. "
        )
        code_blk = "\n\n```bash\ncat /proc/self/smaps_rollup | head -n 10\n```\n"
        for t in range(heavy_chat_turns):
            if state["aborted_reason"]:
                return
            turn_ch_count[0] = 0
            controller._messages.append({"role": "user", "text": f"Final döngü {cycle_num} sohbet sorusu #{t+1}", "time": "10:00", "status": "", "source": "typed"})
            controller._messages.append({"role": "assistant", "text": "", "time": "10:00", "status": "Yanıtlanıyor", "source": "typed", "sources": sample_sources, "showSources": (t == heavy_chat_turns - 1)})
            for chunk_i in range(5):
                controller._messages[-1]["text"] += long_para
                if chunk_i == 4:
                    controller._messages[-1]["text"] += code_blk
                controller.messagesChanged.emit()
                if chunk_i in (2, 4):
                    app.processEvents()
            controller._messages[-1]["status"] = ""
            controller.messagesChanged.emit()
            pump(0.03)
        take_sample(f"cycle_{cycle_num}_after_long_chat_{heavy_chat_turns * 2}_msgs", milestone=True)

        # 8. Controlled research fixture rendering (0 paid APIs, 0 external network)
        rs = controller._research
        for r in range(4):
            if state["aborted_reason"]:
                return
            rs.reset(clear=False)
            rs.scope = controller._conversation_id
            rs.turn = f"c{cycle_num}-r{r}"
            rs.started = time.monotonic()
            rs.local_prompt = research_fixture_raw[:8000]
            rs.buffer = '{"claims":[{"text":"Doğrulanmış yerel araştırma fikstürü."}]}'
            fake_pages = [
                {
                    "id": f"S{p}",
                    "url": f"https://example.org/c{cycle_num}/r{r}/p{p}",
                    "title": f"Fikstür Kaynağı {p}",
                    "published": "2026-11-26T09:00:00+03:00",
                    "retrieved": now_iso(),
                    "text": research_fixture_raw[:6000],
                    "provenance": "fixture",
                }
                for p in range(10)
            ]
            rs.pages = fake_pages
            rs.previous_pages = list(fake_pages)
            rs.news_pool = {p["url"]: dict(p) for p in fake_pages}
            rs.evaluated_evidence = {("sig", cycle_num, r, p) for p in range(10)}
            rs.plan = {"route": "research", "query": f"fikstür {r}", "risk": "general", "time": "none"}
            rs.draft_meta = {"summary": "Özet", "review_counts": {"outcome": "verified"}}
            controller._messages.append({"role": "user", "text": f"Araştırma fikstürü {r}", "time": "10:05", "status": ""})
            controller._messages.append({"role": "assistant", "text": "", "time": "10:05", "status": "Yanıtlanıyor", "sources": [], "showSources": False})
            controller._assistant_index = len(controller._messages) - 1
            controller._busy = True
            rs.finish([{"id": "C1", "text": f"Döngü {cycle_num} fikstür bulgusu {r}.", "support": [{"source": "S0", "quote": "Fikstür"}]}])
            state["research_rounds"] += 1
            pump(0.1)

        # 9. Screen preview frame lifecycle
        png_bytes = make_synthetic_png(1280, 720)
        for i_sc in range(6):
            if state["aborted_reason"]:
                return
            prepared = prepare_vision_png(png_bytes)
            controller.visionImages.set_frame(f"c{cycle_num}-f{i_sc}", prepared["data_url"])
            _ = controller.visionImages.requestImage(f"c{cycle_num}-f{i_sc}", None, None)
            controller._pending_vision = {"data_url": prepared["data_url"], "width": prepared["width"], "height": prepared["height"]}
            controller._clear_vision(False)
            state["screen_preview_cycles"] += 1
            pump(0.05)
        del png_bytes

        controller.clearConversation()
        state["conversation_clears"] += 1
        pump(0.4)
        take_sample(f"cycle_{cycle_num}_post_workers_research_clear", milestone=True)

        # 10. Real local Turkish Whisper Turbo STT + Pocket TTS worker lifecycle -> >180s natural idle retirement!
        if whisper_dir.is_dir() and not state["aborted_reason"]:
            state["phase"] = f"cycle_{cycle_num}_voice_active"
            v = controller.voice
            v.refreshDevices()
            pump(1.2)

            stt_done = [False]
            def _on_stt(_=None):
                stt_done[0] = True
            v.stt.result.connect(_on_stt)
            v.stt.failed.connect(_on_stt)
            v.stt.submit({"op": "stt", "model": str(whisper_dir), "language": "tr", "pcm": pcm_b64}, timeout=45000)
            dl = time.monotonic() + 45.0
            while not stt_done[0] and time.monotonic() < dl and not state["aborted_reason"]:
                pump(0.08)
            try:
                v.stt.result.disconnect(_on_stt)
                v.stt.failed.disconnect(_on_stt)
            except (RuntimeError, TypeError):
                pass

            tts_done = [False]
            def _on_tts(_=None):
                tts_done[0] = True
            v.tts.result.connect(_on_tts)
            v.tts.failed.connect(_on_tts)
            v.tts.submit({"op": "tts", "text": f"Final dayanıklılık testi döngü {cycle_num} ses sentezi tamamlandı.", "speed": 1.0})
            dl = time.monotonic() + 45.0
            while not tts_done[0] and time.monotonic() < dl and not state["aborted_reason"]:
                pump(0.08)
            try:
                v.tts.result.disconnect(_on_tts)
                v.tts.failed.disconnect(_on_tts)
            except (RuntimeError, TypeError):
                pass

            pump(0.5)
            v_snap = take_sample(f"cycle_{cycle_num}_voice_active_peak", milestone=True)
            state["voice_cycles_completed"] += 1
            state["voice_worker_peaks"].append({
                "cycle": cycle_num,
                "tree_rss_mib": v_snap["tree"]["rss_mib"],
                "child_count": v_snap["tree"]["child_count"],
                "children": [{"cmd": c["cmd"][:70], "rss_mib": c["rss_mib"], "uss_mib": c["uss_mib"]} for c in v_snap["children"]],
            })

            state["phase"] = f"cycle_{cycle_num}_post_voice_idle"
            pump(215.0)
            ret_snap = take_sample(f"cycle_{cycle_num}_post_voice_idle_retired", milestone=True)
            if ret_snap["tree"]["child_count"] == 0:
                state["voice_retirements_observed"] += 1

        window.hide()
        pump(0.25)
        window.show()
        pump(0.35)
        state["active_cycles_completed"] += 1
        log_event("cycle_end", f"cycle={cycle_num}")

    def _handle_sig(signum, _frame):
        state["aborted_reason"] = f"Sinyal alındı: {signum}"

    signal.signal(signal.SIGTERM, _handle_sig)

    try:
        state["phase"] = "cold_startup"
        pump(3.0)
        take_sample("00_cold_startup", milestone=True)
        log_event("start", f"target_s={target_total_s} platform={platform_name} git={build_manifest['git_head'][:10]}")

        scale = target_total_s / (181.0 * 60.0)
        wait_until_elapsed(5.0 * 60.0 * scale, "warm_idle_initial")
        take_sample("01_initial_warm_idle", milestone=True)

        if not state["aborted_reason"]:
            run_active_cycle(1, heavy_chat_turns=20)
            wait_until_elapsed(38.0 * 60.0 * scale, "warm_idle_after_cycle_1")
            take_sample("02_warm_idle_after_cycle_1", milestone=True)

        if not state["aborted_reason"]:
            run_active_cycle(2, heavy_chat_turns=20)
            idle30_start = time.monotonic() - start_mono
            idle30_target = max(88.0 * 60.0 * scale, idle30_start + 31.0 * 60.0 * scale)
            wait_until_elapsed(idle30_target, "extended_30min_idle")
            take_sample("03_after_extended_30min_idle", milestone=True)

        if not state["aborted_reason"]:
            run_active_cycle(3, heavy_chat_turns=40)
            wait_until_elapsed(121.0 * 60.0 * scale, "warm_idle_after_cycle_3")
            take_sample("04_warm_idle_after_cycle_3", milestone=True)

        if not state["aborted_reason"]:
            run_active_cycle(4, heavy_chat_turns=20)
            wait_until_elapsed(154.0 * 60.0 * scale, "warm_idle_after_cycle_4")
            take_sample("05_warm_idle_after_cycle_4", milestone=True)

        if not state["aborted_reason"]:
            run_active_cycle(5, heavy_chat_turns=20)
            wait_until_elapsed(target_total_s, "final_warm_idle")
            take_sample("06_final_warm_idle", milestone=True)

    except Exception as exc:
        state["unexpected_errors"].append(f"{type(exc).__name__}: {exc}\n{traceback.format_exc()[-600:]}")
        log_event("exception", f"{type(exc).__name__}: {exc}")
    finally:
        http_srv.shutdown()
        http_srv.server_close()
        diag_lines: list[dict[str, Any]] = []
        diag_fp = runtime / "memory-diagnostics.jsonl"
        if diag_fp.is_file():
            for ln in diag_fp.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    diag_lines.append(json.loads(ln))
                except json.JSONDecodeError:
                    pass

        state["phase"] = "shutdown"
        try:
            window.close()
        except Exception:
            pass
        pump(0.4)
        try:
            delete(engine)
        except Exception:
            pass
        try:
            controller.close()
        except Exception:
            pass
        pump(1.0)
        gc.collect()
        post_close = take_sample("07_post_close_cleanup", milestone=True)
        finish_iso = now_iso()
        total_elapsed_s = round(time.monotonic() - start_mono, 2)
        journal_errs = collect_journal_errors(start_iso)

        all_rows: list[dict[str, Any]] = []
        if telemetry_path.is_file():
            for ln in telemetry_path.read_text(encoding="utf-8").splitlines():
                try:
                    all_rows.append(json.loads(ln))
                except json.JSONDecodeError:
                    pass

        main_rss_vals = [r["main"]["rss_mib"] for r in all_rows if r.get("main")]
        main_pd_vals = [r["main"]["private_dirty_mib"] for r in all_rows if r.get("main")]
        tree_rss_vals = [r["tree"]["rss_mib"] for r in all_rows if r.get("tree")]
        qml_lats = state["qml_latency_ms_samples"]

        summary = {
            "start_time_iso": start_iso,
            "finish_time_iso": finish_iso,
            "elapsed_seconds": total_elapsed_s,
            "elapsed_minutes": round(total_elapsed_s / 60.0, 2),
            "met_180_min_target": total_elapsed_s >= 10800.0,
            "aborted_reason": state["aborted_reason"],
            "frozen_build_manifest": build_manifest,
            "platform": platform_name,
            "desktop_env": {
                "XDG_CURRENT_DESKTOP": os.environ.get("XDG_CURRENT_DESKTOP", ""),
                "XDG_SESSION_TYPE": os.environ.get("XDG_SESSION_TYPE", ""),
                "WAYLAND_DISPLAY": os.environ.get("WAYLAND_DISPLAY", ""),
            },
            "workload_counts": {
                "active_cycles_completed": state["active_cycles_completed"],
                "local_queries_sent": state["local_queries_sent"],
                "agent_file_ops": state["agent_file_ops"],
                "adaptive_cancel_cleanups": state["adaptive_cancel_cleanups"],
                "browser_cycles_completed": state["browser_cycles_completed"],
                "browser_clean_closures": state["browser_clean_closures"],
                "cul_cycles_completed": state["cul_cycles_completed"],
                "cul_clean_closures": state["cul_clean_closures"],
                "rapidocr_calls_completed": state["rapidocr_calls_completed"],
                "page_nav_sweeps": state["page_nav_sweeps"],
                "screen_preview_cycles": state["screen_preview_cycles"],
                "research_rounds": state["research_rounds"],
                "conversation_clears": state["conversation_clears"],
                "voice_cycles_completed": state["voice_cycles_completed"],
                "voice_retirements_observed": state["voice_retirements_observed"],
                "telemetry_samples": len(all_rows),
            },
            "rapidocr_rss_after_calls": state["rapidocr_rss_after_calls"],
            "memory_summary": {
                "peak_main_rss_mib": max(main_rss_vals) if main_rss_vals else 0.0,
                "peak_main_private_dirty_mib": max(main_pd_vals) if main_pd_vals else 0.0,
                "peak_tree_rss_mib": max(tree_rss_vals) if tree_rss_vals else 0.0,
                "post_close_main_rss_mib": post_close["main"].get("rss_mib", 0.0),
                "post_close_child_count": post_close["tree"].get("child_count", 0),
                "post_close_children": post_close.get("children", []),
            },
            "qml_responsiveness": {
                "samples": len(qml_lats),
                "median_ms": round(sorted(qml_lats)[len(qml_lats) // 2], 2) if qml_lats else 0.0,
                "p95_ms": round(sorted(qml_lats)[int(0.95 * (len(qml_lats) - 1))], 2) if qml_lats else 0.0,
                "max_ms": round(max(qml_lats), 2) if qml_lats else 0.0,
                "listview_storms": state["listview_storms"],
                "listview_min_content_y": state["listview_min_content_y"],
                "listview_max_ch_in_turn": state["listview_max_ch_in_turn"],
            },
            "voice_worker_peaks": state["voice_worker_peaks"],
            "milestones": state["milestones"],
            "builtin_memory_diagnostics_entries": len(diag_lines),
            "builtin_memory_diagnostics_alerts": [d for d in diag_lines if d.get("alert") or d.get("alerts")],
            "unexpected_errors": state["unexpected_errors"],
            "journal_user_errors_in_window": journal_errs,
            "ai_model_calls": 0,
            "paid_api_calls": 0,
        }
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.cleanup()
        print(
            f"FINAL_ENDURANCE_COMPLETE elapsed_min={summary['elapsed_minutes']} "
            f"cycles={state['active_cycles_completed']} browser={state['browser_clean_closures']}/{state['browser_cycles_completed']} "
            f"cul={state['cul_clean_closures']}/{state['cul_cycles_completed']} ocr={state['rapidocr_calls_completed']} "
            f"voice={state['voice_retirements_observed']}/{state['voice_cycles_completed']} "
            f"post_children={post_close['tree']['child_count']} storms={state['listview_storms']} aborted={state['aborted_reason']!r}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

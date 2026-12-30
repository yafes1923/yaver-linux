"""Phase 5 Yaver Guardian — Opt-in, Lightweight, Deterministic Local Health & Security Monitor.

Design & Safety Invariants:
- 100% local deterministic monitoring by default: ZERO idle AI requests, ZERO idle tokens,
  ZERO paid API calls, ZERO heavy continuous daemons (no auditd/Falco/osquery/AIDE daemon).
- Strictly READ-ONLY: NEVER automatically modifies security settings, kills processes,
  installs updates, or deletes files.
- Never collects secrets, private keys, or sensitive file contents (metadata/stat only).
- Honestly reports unavailable privileged telemetry (e.g., SMART details requiring root/Polkit).
- Distinguishes genuine degradation from normal Linux page cache (`MemAvailable`), gaming,
  compilation, and rendering workloads using sustained measurements, hysteresis, cooldowns,
  and lightweight rolling baselines.
- Critical alerts are NEVER silently suppressed during gaming or DND; non-critical alerts
  are deferred appropriately.
- Exact Arch/CachyOS package vulnerability matching via `security.archlinux.org/all.json`
  (TTL-cached locally) + `pacman -Q` + `/usr/bin/vercmp`.
"""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
import copy
import hashlib
import stat
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import threading
import time
import urllib.request
import uuid
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

import psutil

from .automation import finite_number, send_kde_notification
from ..pacman_order import pacman_order
from .contracts import CapabilitySpec, RiskLevel

TZ_ISTANBUL = ZoneInfo("Europe/Istanbul")

DEFAULT_GUARDIAN_THRESHOLDS: dict[str, float] = {
    "cpu_temp_warn_c": 85.0,
    "cpu_temp_crit_c": 93.0,
    "gpu_edge_warn_c": 85.0,
    "gpu_edge_crit_c": 95.0,
    "gpu_junction_warn_c": 98.0,
    "gpu_junction_crit_c": 108.0,
    "nvme_temp_warn_c": 65.0,
    "nvme_temp_crit_c": 75.0,
    "psi_cpu_some_avg60_warn": 35.0,
    "psi_mem_full_avg60_warn": 10.0,
    "psi_io_full_avg60_warn": 25.0,
    "ram_avail_pct_warn": 12.0,
    "ram_avail_pct_crit": 6.0,
    "disk_used_pct_warn": 85.0,
    "disk_used_pct_crit": 93.0,
    "ssd_io_latency_warn_ms": 25.0,
    "ssd_io_latency_crit_ms": 60.0,
    "thermal_trend_delta_c": 18.0,
    "thermal_trend_explained_cpu_pct": 30.0,
    "jarvis_pss_warn_mib": 750.0,
    "jarvis_pss_crit_mib": 1400.0,
    "cooldown_noncritical_s": 900.0,
    "cooldown_critical_s": 300.0,
}

def threshold_range(key: str) -> tuple[float, float]:
    """Uyarının gerçekten çıkabileceği aralık; dışındaki değer uyarıyı susturur ya da sürekli çaldırır."""
    if key == "thermal_trend_delta_c":
        return 1.0, 100.0
    if key.endswith("_c"):
        return 30.0, 120.0
    if "_pct" in key:
        return 1.0, 99.0
    if key.startswith("psi_"):
        return 0.1, 100.0
    if key.endswith("_ms"):
        return 1.0, 10000.0
    if key.endswith("_mib"):
        return 1.0, 1048576.0
    return 0.0, 604800.0


THRESHOLD_LABELS_TR = {
    "cpu_temp_warn_c": "İşlemci uyarı sıcaklığı", "cpu_temp_crit_c": "İşlemci kritik sıcaklığı",
    "gpu_edge_warn_c": "GPU uyarı sıcaklığı", "gpu_edge_crit_c": "GPU kritik sıcaklığı",
    "disk_used_pct_warn": "Disk doluluk uyarısı", "disk_used_pct_crit": "Disk doluluk kritik sınırı",
    "ram_avail_pct_warn": "En az boş RAM uyarısı", "ram_avail_pct_crit": "En az boş RAM kritik sınırı",
    "nvme_temp_warn_c": "NVMe uyarı sıcaklığı", "nvme_temp_crit_c": "NVMe kritik sıcaklığı",
}


def valid_threshold(key: str, value: Any) -> float | None:
    number = finite_number(value)
    low, high = threshold_range(key)
    return number if number is not None and low <= number <= high else None


# Finding lifecycle (2026-12-05): each rule is one tracked issue (active -> resolved, or
# acknowledged by the owner) instead of a new row per scan.
_SEV_RANK = {"low": 1, "medium": 2, "high": 3, "critical": 4}
_SECURITY_RULES = frozenset((
    "auth_failure_burst", "new_listening_port", "persistence_changed", "sensitive_file_changed",
    "yaver_managed_file_modified", "arch_pkg_vulnerabilities",
    "realtime_password_access", "realtime_cookie_access", "realtime_persistence_event",
    "realtime_sensitive_file_event", "realtime_suspicious_process",
    "realtime_suspicious_network", "realtime_privilege_escalation",
    "realtime_ransomware_behavior",
    "malware_eicar_test", "malware_hash_match", "malware_pattern_match",
    "malware_disguised_executable", "malware_double_extension",
    "malware_yarax_match", "malware_clamav_match",
    "suspicious_desktop_launcher", "ransomware_note_detected",
    "guardian_self_tampered",
))
# Event findings describe something that happened (a log event, a new port/unit, a changed
# file). They stay active until the owner verifies them; a quiet scan does not "resolve" them.
_STICKY_RULES = frozenset((
    "auth_failure_burst", "new_listening_port", "persistence_changed", "sensitive_file_changed",
    "yaver_managed_file_modified", "journal_oom", "journal_amdgpu", "journal_kwin",
    "realtime_password_access", "realtime_cookie_access", "realtime_persistence_event",
    "realtime_sensitive_file_event", "realtime_suspicious_process",
    "realtime_suspicious_network", "realtime_privilege_escalation",
    "realtime_ransomware_behavior",
    "malware_eicar_test", "malware_hash_match", "malware_pattern_match",
    "malware_disguised_executable", "malware_double_extension",
    "malware_yarax_match", "malware_clamav_match",
    "suspicious_desktop_launcher", "ransomware_note_detected",
    "guardian_self_tampered",
))
_CRITICAL_REMINDER_S = 3600.0
CUSTOM_RULE_METRICS: dict[str, tuple[str, str]] = {
    "cpu_temp_c": ("İşlemci sıcaklığı", "°C"),
    "gpu_edge_c": ("Ekran kartı sıcaklığı", "°C"),
    "nvme_temp_c": ("NVMe disk sıcaklığı", "°C"),
    "cpu_percent": ("İşlemci kullanımı", "%"),
    "ram_percent": ("Bellek kullanımı", "%"),
    "ram_avail_pct": ("Boş bellek", "%"),
    "disk_root_pct": ("Disk kullanımı", "%"),
    "jarvis_pss_mib": ("Yaver bellek kullanımı", "MiB"),
}
_STATE_LABEL_TR = {
    "critical": "Kritik sorun var",
    "attention": "Dikkat gerekli",
    "ok": "Sorun saptanmadı",
    "partial": "Ölçülen alanlarda sorun yok",
    "unknown": "Henüz ölçülmedi",
}

EXTENDED_COVERAGE_CATEGORIES_TR: tuple[tuple[str, str], ...] = (
    ("python_deps", "Python ve .venv bağımlılıkları"),
    ("aur", "AUR / yabancı paketler"),
    ("flatpak", "Flatpak uygulamaları"),
    ("appimage", "AppImage dosyaları"),
    ("local_executables", "Yerel araçlar (~/.local/bin)"),
    ("ai_and_desktop_components", "Yapay zekâ ve masaüstü bileşenleri"),
)

EXTENDED_COVERAGE_BADGES_TR: dict[str, tuple[str, str]] = {
    "audited": ("Denetlendi (bilinen açık yok)", "ok"),
    "affected": ("Açık güvenlik kaydı bulundu", "critical"),
    "outdated_unknown": ("Daha yeni sürüm var", "warning"),
    "unverified": ("Doğrulanamadı", "unverified"),
    "not_installed": ("Kurulu değil", "muted"),
}


def load_extended_coverage_summary(runtime_dir: Path) -> dict[str, Any]:
    """Read `extended-coverage.json` safely and format the 4 honest coverage badges for UI/bridge."""
    base = Path(runtime_dir)
    candidates = [
        base / "extended-coverage.json" if base.name == "actions" else base / "actions" / "extended-coverage.json",
        base / "actions" / "extended-coverage.json",
    ]
    raw: dict[str, Any] | None = None
    for cand in candidates:
        if cand.is_file():
            try:
                loaded = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("categories"), dict):
                    raw = loaded
                    break
            except (OSError, ValueError):
                continue

    counts = {k: 0 for k in EXTENDED_COVERAGE_BADGES_TR}
    if raw is None:
        return {
            "available": False,
            "checked_at": 0.0,
            "checked_at_tr": "",
            "badge_counts": counts,
            "categories": [],
        }

    cats_raw = raw.get("categories") or {}
    categories: list[dict[str, Any]] = []
    for key, title_tr in EXTENDED_COVERAGE_CATEGORIES_TR:
        entry = cats_raw.get(key)
        if not isinstance(entry, dict):
            continue
        status = str(entry.get("status") or "unverified").strip()
        if status not in EXTENDED_COVERAGE_BADGES_TR:
            status = "unverified"
        badge_tr, tone = EXTENDED_COVERAGE_BADGES_TR[status]
        counts[status] += 1
        items = entry.get("items") if isinstance(entry.get("items"), list) else []
        eol_runtimes = entry.get("eol_runtimes") if isinstance(entry.get("eol_runtimes"), list) else []
        preview: list[dict[str, Any]] = []
        for it in items[:5]:
            if not isinstance(it, dict):
                continue
            ist = str(it.get("status") or status).strip()
            if ist not in EXTENDED_COVERAGE_BADGES_TR:
                ist = "unverified"
            ibadge, itone = EXTENDED_COVERAGE_BADGES_TR[ist]
            ver = str(it.get("version") or it.get("installed") or "").strip()
            latest = str(it.get("latest") or "").strip()
            issues = it.get("issues") if isinstance(it.get("issues"), list) else []
            detail = str(it.get("reason_tr") or it.get("remediation_tr") or "").strip()
            if issues and not detail:
                detail = ", ".join(str(x) for x in issues[:4])
            preview_row = {
                "name": str(it.get("name") or ""),
                "version": ver,
                "latest": latest,
                "status": ist,
                "badge_tr": ibadge,
                "tone": itone,
                "detail_tr": detail,
                "issues": [str(x) for x in issues[:8]],
            }
            if key == "python_deps":
                from .guardian_alerts import build_vulnerability_plain_card
                preview_row.update({
                    "origin": str(it.get("origin") or ""),
                    "managed_by": str(it.get("managed_by") or ("pacman" if it.get("origin") == "system-site-packages" else "venv")),
                    "pacman_package": str(it.get("pacman_package") or ""),
                    "cve_aliases": [str(x) for x in (it.get("cve_aliases") or [])[:6]],
                    "severity": str(it.get("severity") or ""),
                    "fixed_version": str(it.get("fixed_version") or ""),
                    "fix_available": bool(it.get("fix_available", False)),
                    "upstream_fix_commit": str(it.get("upstream_fix_commit") or ""),
                    "remediation_tr": str(it.get("remediation_tr") or ""),
                })
                card_src = dict(preview_row)
                card_src.setdefault("package", preview_row["name"])
                card_src.setdefault("source", "OSV PyPI")
                preview_row.update(
                    build_vulnerability_plain_card(
                        card_src,
                        check_removal_impact=(ist == "affected" and not bool(it.get("fix_available", False))),
                    )
                )
            preview.append(preview_row)
        for rt_name in eol_runtimes[:3]:
            preview.append({
                "name": str(rt_name),
                "version": "EOL",
                "latest": "",
                "status": "affected",
                "badge_tr": EXTENDED_COVERAGE_BADGES_TR["affected"][0],
                "tone": "critical",
                "detail_tr": "Destek sonuna ulaşmış Flatpak çalışma zamanı",
            })
        total_cnt = int(entry.get("total_count") if entry.get("total_count") is not None else (entry.get("count") or 0))
        aff_cnt = int(
            entry.get("affected_count")
            if entry.get("affected_count") is not None
            else (len(eol_runtimes) if eol_runtimes else sum(1 for x in items if isinstance(x, dict) and x.get("status") == "affected"))
        )
        clean_cnt = int(
            entry.get("clean_count")
            if entry.get("clean_count") is not None
            else (max(0, total_cnt - aff_cnt) if status in ("audited", "affected") else 0)
        )
        categories.append({
            "id": key,
            "title_tr": title_tr,
            "status": status,
            "badge_tr": badge_tr,
            "tone": tone,
            "count": total_cnt,
            "total_count": total_cnt,
            "clean_count": clean_cnt,
            "affected_count": aff_cnt,
            "note_tr": str(entry.get("note_tr") or "").strip(),
            "items_preview": preview,
        })

    checked_ts = float(raw.get("checked_at") or 0.0)
    checked_tr = ""
    if checked_ts > 0:
        try:
            checked_tr = datetime.fromtimestamp(checked_ts, tz=TZ_ISTANBUL).strftime("%d.%m.%Y %H:%M")
        except (OSError, OverflowError, ValueError):
            checked_tr = ""

    return {
        "available": bool(categories),
        "checked_at": checked_ts,
        "checked_at_tr": checked_tr,
        "badge_counts": counts,
        "categories": categories,
    }


def rule_domain(rule_id: str) -> str:
    rid = str(rule_id or "")
    if rid in _SECURITY_RULES or rid.startswith(("realtime_", "malware_", "rootkit_", "ransomware_")):
        return "security"
    return "health"


def format_alert_tr(finding: dict[str, Any]) -> tuple[str, str]:
    """Concise, modern desktop notification title and <=2-line body for a Guardian finding."""
    kind = str(finding.get("alert_kind") or "new")
    area = "Güvenlik" if rule_domain(finding.get("rule_id", "")) == "security" else "Sistem sağlığı"
    title_txt = " ".join(str(finding.get("title_tr") or "").split()).strip()
    meas = " ".join(str(finding.get("measurements_tr") or "").split()).strip()
    if kind == "resolved":
        line1 = title_txt or "Uyarı normale döndü."
        return area, f"{line1[:90]}\nDurum normale döndü."
    if not title_txt:
        title_txt = "Yeni durum algılandı."
    if kind == "escalated":
        # Plain fact instead of an alarming "(kötüleşti)": the current severity of the same event.
        sev_tr = {"critical": "kritik", "high": "yüksek", "medium": "orta", "low": "düşük"}.get(str(finding.get("severity") or ""), "")
        if sev_tr:
            title_txt = f"{title_txt} · önem: {sev_tr}"
    if meas:
        # Pass the whole measurement: the desktop formatter keeps plain lines and moves PIDs, paths and file names
        # to the event detail. Cutting here hid the "PID" marker and left a half sentence ending in "…" on screen.
        return area, f"{title_txt[:100]}\n{meas[:400]}"
    return area, title_txt[:140]


_GAME_PROCS = frozenset((
    "cs2", "dota2", "gamescope", "wine64-preloader", "wineserver", "proton",
    "cyberpunk2077.exe", "eldenring.exe", "valorant", "hl2_linux", "factorio",
    "minecraft-launcher", "lutris", "heroic", "theforest.exe", "mangohud",
    "apex", "r5apex.exe", "gta5.exe", "witcher3.exe", "bg3",
))
SMART_CHECK_INTERVAL_S = 86400.0  # Daily SSD SMART check (24h)
DEFAULT_QUICK_SCAN_SCHEDULE: dict[str, Any] = {
    "enabled": True,
    "frequency": "daily",
    "hour": 13,
    "minute": 0,
}
DEFAULT_FULL_SCAN_SCHEDULE: dict[str, Any] = {
    "enabled": True,
    "frequency": "weekly",
    "weekday": 6,  # Pazar
    "hour": 21,
    "minute": 0,
}
_QUICK_FREQ_SECONDS: dict[str, float] = {
    "daily": 86400.0,
    "every_3_days": 3 * 86400.0,
    "weekly": 7 * 86400.0,
}
_FULL_FREQ_SECONDS: dict[str, float] = {
    "weekly": 7 * 86400.0,
    "biweekly": 14 * 86400.0,
    "monthly": 30 * 86400.0,
}


def _normalize_scan_schedule(raw: Any, defaults: dict[str, Any], valid_freqs: set[str]) -> dict[str, Any]:
    out = dict(defaults)
    if isinstance(raw, dict):
        if "enabled" in raw:
            out["enabled"] = bool(raw["enabled"])
        freq = str(raw.get("frequency") or out["frequency"]).strip().casefold()
        if freq == "off":
            out["enabled"] = False
            out["frequency"] = "off"
        elif freq in valid_freqs:
            out["frequency"] = freq
        if "hour" in raw:
            try:
                out["hour"] = max(0, min(23, int(raw["hour"])))
            except (TypeError, ValueError):
                pass
        if "minute" in raw:
            try:
                out["minute"] = max(0, min(59, int(raw["minute"])))
            except (TypeError, ValueError):
                pass
        if "weekday" in defaults and "weekday" in raw:
            try:
                out["weekday"] = max(0, min(6, int(raw["weekday"])))
            except (TypeError, ValueError):
                pass
    if not out.get("enabled"):
        out["frequency"] = out.get("frequency") if out.get("frequency") in valid_freqs else defaults["frequency"]
    return out
_COMPILE_PROCS = frozenset((
    "gcc", "g++", "cc1", "cc1plus", "clang", "clang++", "rustc", "cargo",
    "ninja", "make", "cmake", "ld", "lld", "mold", "makepkg",
))
_RENDER_PROCS = frozenset(("ffmpeg", "blender", "gst-launch-1.0", "x264", "x265", "handbrakecli"))

_SECRET_MASK_RE = re.compile(r"(?i)(token|password|parola|secret|apikey|api_key|authorization)\s*[:=]\s*\S+")


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _iso_to_ts(iso_s: str | None) -> float:
    try:
        dt = datetime.fromisoformat(str(iso_s or "").replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return time.time()


def _fmt_tr(iso_s: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(TZ_ISTANBUL).strftime("%d.%m.%Y %H:%M")
    except Exception:
        return "—"


def _mask_log_line(line: str) -> str:
    return _SECRET_MASK_RE.sub(r"\1=[MASKED]", " ".join(str(line or "").split()))[:220]


def read_linux_psi() -> dict[str, dict[str, float]]:
    """Read Linux kernel Pressure Stall Information from /proc/pressure/{cpu,memory,io}."""
    out: dict[str, dict[str, float]] = {}
    for res in ("cpu", "memory", "io"):
        p = Path(f"/proc/pressure/{res}")
        if not p.is_file():
            continue
        entry: dict[str, float] = {}
        try:
            for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                parts = line.strip().split()
                if not parts:
                    continue
                kind = parts[0]
                if kind not in ("some", "full"):
                    continue
                for kv in parts[1:]:
                    if "=" in kv:
                        k, v = kv.split("=", 1)
                        try:
                            entry[f"{kind}_{k}"] = float(v)
                        except ValueError:
                            pass
        except OSError:
            continue
        out[res] = entry
    return out


def read_sensors_temps() -> dict[str, Any]:
    """Read hardware temperatures & hardware-specific crit/max limits from sysfs (no lm-sensors package needed)."""
    temps: dict[str, Any] = {
        "cpu_c": None,
        "gpu_edge_c": None,
        "gpu_junction_c": None,
        "gpu_mem_c": None,
        "nvme_c": None,
        "ddr_ram_c": None,
        "gpu_power_w": None,
        "gpu_power_cap_w": None,
        "gpu_fan_rpm": None,
        "hw_limits": {},
        "available": False,
    }
    from ..system_info import sensor_tree
    data = sensor_tree()
    temps["available"] = bool(data)

    for chip, features in (data.items() if isinstance(data, dict) else []):
        if not isinstance(features, dict):
            continue
        low = chip.lower()
        if any(k in low for k in ("k10temp", "coretemp", "zenpower")):
            for fname in ("Tctl", "Package id 0", "Tdie", "Tccd1"):
                f = features.get(fname)
                if isinstance(f, dict):
                    for k, v in f.items():
                        if k.endswith("_input") and isinstance(v, (int, float)) and 0 < v < 150:
                            temps["cpu_c"] = round(float(v), 1)
                        elif k.endswith("_crit") and isinstance(v, (int, float)) and 50 < v < 125:
                            temps["hw_limits"]["cpu_crit"] = round(float(v), 1)
                        elif k.endswith("_max") and isinstance(v, (int, float)) and 50 < v < 115:
                            temps["hw_limits"]["cpu_max"] = round(float(v), 1)
                    if temps["cpu_c"] is not None:
                        break
        elif "amdgpu" in low or "nouveau" in low:
            for key_name, target in (("edge", "gpu_edge_c"), ("junction", "gpu_junction_c"), ("mem", "gpu_mem_c")):
                f = features.get(key_name)
                if isinstance(f, dict):
                    for k, v in f.items():
                        if k.endswith("_input") and isinstance(v, (int, float)) and 0 < v < 150:
                            temps[target] = round(float(v), 1)
                        elif k.endswith("_crit") and isinstance(v, (int, float)) and 40 < v < 140:
                            temps["hw_limits"][f"{target}_crit"] = round(float(v), 1)
            ppt = features.get("PPT")
            if isinstance(ppt, dict):
                for k, v in ppt.items():
                    if k.endswith("_average") and isinstance(v, (int, float)) and v >= 0:
                        temps["gpu_power_w"] = round(float(v), 1)
                    elif k.endswith("_cap") and isinstance(v, (int, float)) and v > 0:
                        temps["gpu_power_cap_w"] = round(float(v), 1)
            fan = features.get("fan1")
            if isinstance(fan, dict):
                for k, v in fan.items():
                    if k.endswith("_input") and isinstance(v, (int, float)) and v >= 0:
                        temps["gpu_fan_rpm"] = int(round(float(v)))
        elif "nvme" in low:
            f = features.get("Composite")
            if isinstance(f, dict):
                for k, v in f.items():
                    if k.endswith("_input") and isinstance(v, (int, float)) and 0 < v < 120:
                        temps["nvme_c"] = round(float(v), 1)
                    elif k.endswith("_max") and isinstance(v, (int, float)) and 40 < v < 110:
                        temps["hw_limits"]["nvme_max"] = round(float(v), 1)
                    elif k.endswith("_crit") and isinstance(v, (int, float)) and 40 < v < 120:
                        temps["hw_limits"]["nvme_crit"] = round(float(v), 1)
        elif "spd5118" in low or "jc42" in low:
            f = features.get("temp1")
            if isinstance(f, dict):
                for k, v in f.items():
                    if k.endswith("_input") and isinstance(v, (int, float)) and 0 < v < 110:
                        temps["ddr_ram_c"] = round(float(v), 1)
                    elif k.endswith("_crit") and isinstance(v, (int, float)) and 40 < v < 110:
                        temps["hw_limits"]["ddr_ram_crit"] = round(float(v), 1)
    return temps


def read_hardware_profile() -> dict[str, str]:
    """Read local CPU, GPU, and NVMe model names (read-only, zero privilege)."""
    cpu_model = ""
    try:
        for ln in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore").splitlines():
            if ln.lower().startswith("model name"):
                cpu_model = ln.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    gpu_model = ""
    try:
        if shutil.which("lspci"):
            r = subprocess.run(["lspci"], capture_output=True, text=True, timeout=2.0, check=False)
            for ln in (r.stdout or "").splitlines():
                if any(k in ln.lower() for k in ("vga compatible", "3d controller", "display controller")):
                    part = ln.split(":", 2)[-1].strip()
                    gpu_model = re.sub(r"\s*\(rev [^)]+\)$", "", part)
                    break
    except Exception:
        pass
    nvme_model = ""
    try:
        for m in sorted(Path("/sys/block").glob("nvme*n*/device/model")):
            txt = m.read_text(encoding="utf-8", errors="ignore").strip()
            if txt:
                nvme_model = txt
                break
    except OSError:
        pass
    return {"cpu_model": cpu_model, "gpu_model": gpu_model, "nvme_model": nvme_model}


def derive_hardware_thresholds(temps: dict[str, Any], cpu_model: str = "") -> dict[str, float]:
    """Derive hardware-specific thermal thresholds from real `sensors -j` limits & CPU family."""
    derived: dict[str, float] = {}
    limits = (temps or {}).get("hw_limits") or {}
    # CPU: use sensor crit/max if reported; otherwise derive from AMD Ryzen / Intel TjMax specs
    cpu_crit = limits.get("cpu_crit")
    if isinstance(cpu_crit, (int, float)) and 70 <= cpu_crit <= 115:
        derived["cpu_temp_crit_c"] = round(float(cpu_crit) - 2.0, 1)
        derived["cpu_temp_warn_c"] = round(float(cpu_crit) - 10.0, 1)
    elif "ryzen" in cpu_model.casefold():
        # AMD Ryzen 7000/9000 (Zen 4/5) TjMax is 95°C; Ryzen 5000 (Zen 3) is 90-95°C
        tjmax = 95.0 if re.search(r"\b[789]\d{3}", cpu_model) else 90.0
        derived["cpu_temp_crit_c"] = round(tjmax - 2.0, 1)
        derived["cpu_temp_warn_c"] = round(tjmax - 10.0, 1)
    elif "intel" in cpu_model.casefold():
        derived["cpu_temp_crit_c"] = 95.0
        derived["cpu_temp_warn_c"] = 85.0

    # GPU edge / junction directly from amdgpu/nouveau sensor limits
    gpu_edge_crit = limits.get("gpu_edge_c_crit")
    if isinstance(gpu_edge_crit, (int, float)) and 75 <= gpu_edge_crit <= 115:
        derived["gpu_edge_crit_c"] = round(float(gpu_edge_crit) - 2.0, 1)
        derived["gpu_edge_warn_c"] = round(float(gpu_edge_crit) - 12.0, 1)
    gpu_junc_crit = limits.get("gpu_junction_c_crit")
    if isinstance(gpu_junc_crit, (int, float)) and 85 <= gpu_junc_crit <= 125:
        derived["gpu_junction_crit_c"] = round(float(gpu_junc_crit) - 2.0, 1)
        derived["gpu_junction_warn_c"] = round(float(gpu_junc_crit) - 12.0, 1)

    # NVMe directly from NVMe Composite max / crit sensor thresholds
    nvme_crit = limits.get("nvme_crit")
    nvme_max = limits.get("nvme_max")
    if isinstance(nvme_crit, (int, float)) and 60 <= nvme_crit <= 100:
        derived["nvme_temp_crit_c"] = round(float(nvme_crit) - 2.0, 1)
    if isinstance(nvme_max, (int, float)) and 55 <= nvme_max <= 95:
        derived["nvme_temp_warn_c"] = round(float(nvme_max) - 5.0, 1)
    elif isinstance(nvme_crit, (int, float)) and 60 <= nvme_crit <= 100:
        derived["nvme_temp_warn_c"] = round(float(nvme_crit) - 10.0, 1)
    return derived


def read_gpu_vram_usage() -> dict[str, Any]:
    """Read unprivileged AMDGPU/DRM busy% and VRAM usage from sysfs."""
    out: dict[str, Any] = {"available": False, "gpu_busy_pct": None, "vram_used_mib": None, "vram_total_mib": None, "vram_pct": None}
    drm = Path("/sys/class/drm")
    if not drm.is_dir():
        return out
    for card in sorted(drm.glob("card[0-9]*/device")):
        used_p = card / "mem_info_vram_used"
        total_p = card / "mem_info_vram_total"
        busy_p = card / "gpu_busy_percent"
        if used_p.is_file() and total_p.is_file():
            try:
                used = int(used_p.read_text(encoding="utf-8").strip())
                total = int(total_p.read_text(encoding="utf-8").strip())
                out["available"] = True
                out["vram_used_mib"] = round(used / (1024 * 1024), 1)
                out["vram_total_mib"] = round(total / (1024 * 1024), 1)
                if total > 0:
                    out["vram_pct"] = round((used / total) * 100.0, 1)
                if busy_p.is_file():
                    out["gpu_busy_pct"] = float(busy_p.read_text(encoding="utf-8").strip())
                break
            except Exception:
                continue
    return out


def read_smart_status() -> dict[str, Any]:
    """Read unprivileged UDisks2 NVMe/ATA SMART (including SmartGetAttributes) + fallback smartctl."""
    now_ts = int(time.time())
    out: dict[str, Any] = {
        "available": False,
        "udisks_available": False,
        "privileged_required": False,
        "measured_at_epoch": now_ts,
        "devices": [],
        "udisks_drives": [],
        "note_tr": "",
    }
    # 1. Unprivileged UDisks2 NVMe/ATA SMART (works immediately without root or Polkit!)
    try:
        from ..system_info import collect_storage_health
        sh = collect_storage_health()
        listed = [d for d in (sh.get("drives") or []) if isinstance(d, dict)]
        chips = [d for d in listed if d.get("kind") in ("emmc", "sd")]
        drives = [d for d in listed if d.get("smart_available") and d not in chips]
        if chips:
            out["available"] = any(d.get("smart_available") for d in chips)
            out["devices"] = [{**d, "measured_at_epoch": d.get("smart_updated_epoch") or now_ts} for d in chips if d.get("kind") == "emmc" or len(listed) == len(chips)]
            if len(listed) == len(chips):  # no drive here knows SMART: nothing to ask smartctl or the owner's password for
                out["smart_applies"] = False
                out["note_tr"] = ("eMMC aşınma kaydı çekirdekten yetkisiz ve salt okunur alınır; bu disk türünde SMART yoktur."
                                  if out["available"] else str(chips[0].get("uncertainty") or ""))
                return out
        if drives:
            out["udisks_available"] = True
            out["udisks_drives"] = drives[:6]
            for d in drives[:6]:
                if d.get("full_smart_available"):
                    out["available"] = True
                    out["devices"].append({
                        "kind": d.get("kind") or "nvme",
                        "device": d.get("interface") or "NVMe",
                        "model": str(d.get("model") or ""),
                        "passed": bool(d.get("critical_warning_clean", True)) and str(d.get("selftest_status") or "").lower() != "failed",
                        "critical_warning": d.get("critical_warning", ""),
                        "critical_warning_clean": bool(d.get("critical_warning_clean", True)),
                        "selftest_status": str(d.get("selftest_status") or ""),
                        "percentage_used": d.get("wear_percentage_used"),
                        "available_spare": d.get("available_spare_pct"),
                        "available_spare_threshold": d.get("available_spare_threshold_pct"),
                        "temperature_c": d.get("temperature_c"),
                        "power_on_hours": d.get("power_on_hours"),
                        "power_cycles": d.get("power_cycles"),
                        "media_errors": d.get("media_errors", 0),
                        "num_err_log_entries": d.get("num_err_log_entries"),
                        "warning_temp_time": d.get("warning_temp_time"),
                        "critical_temp_time": d.get("critical_temp_time"),
                        "unsafe_shutdowns": d.get("unsafe_shutdowns"),
                        "total_data_written_tb": d.get("total_data_written_tb"),
                        "smart_updated_epoch": d.get("smart_updated_epoch"),
                        "measured_at_epoch": d.get("smart_updated_epoch") or now_ts,
                        "source": "udisks2_nvme_smart",
                    })
            if any(d.get("source") == "udisks2_nvme_smart" for d in out["devices"]):
                out["note_tr"] = "UDisks2 üzerinden ayrıcalıksız tam NVMe SMART (tahmini aşınma, yedek blok, medya hatası, sıcaklık) okunuyor."
                return out
    except Exception:
        pass

    smartctl = shutil.which("smartctl", path="/usr/bin:/usr/sbin")  # Debian keeps it in /usr/sbin, outside a user's PATH
    if not smartctl:
        out["note_tr"] = (
            "UDisks2 NVMe sağlığı izleniyor; tam tahmini aşınma ve medya sayaçları için smartctl kurulu değil."
            if out["udisks_available"] else "smartctl kurulu değil."
        )
        return out
    try:
        scan = subprocess.run([smartctl, "--scan"], capture_output=True, text=True, timeout=3.0, check=False)
        devs = [ln.split()[0] for ln in scan.stdout.splitlines() if ln.strip().startswith("/dev/")]
    except Exception:
        devs = []
    if not devs:
        out["note_tr"] = "UDisks2 NVMe sağlığı aktif; taranabilir smartctl aygıtı algılanmadı." if out["udisks_available"] else "Taranabilir SMART diski algılanmadı."
        return out
    for dev in devs[:4]:
        try:
            r = subprocess.run([smartctl, "-j", "-H", "-A", dev], capture_output=True, text=True, timeout=4.0, check=False)
            if r.stdout.strip():
                j = json.loads(r.stdout)
                msgs = [str(m.get("string") or "") for m in (j.get("smartctl", {}).get("messages") or [])]
                if any("permission denied" in m.lower() or "operation not permitted" in m.lower() for m in msgs):
                    out["privileged_required"] = True
                    continue
                nvme = j.get("nvme_smart_health_information_log") or {}
                out["available"] = True
                out["devices"].append({
                    "device": dev,
                    "model": str(j.get("model_name") or ""),
                    "passed": (j.get("smart_status") or {}).get("passed"),  # None: the drive did not say
                    "critical_warning": nvme.get("critical_warning", 0),
                    "percentage_used": nvme.get("percentage_used"),
                    "available_spare": nvme.get("available_spare"),
                    "available_spare_threshold": nvme.get("available_spare_threshold"),
                    "temperature_c": (j.get("temperature") or {}).get("current"),
                    "power_on_hours": (j.get("power_on_time") or {}).get("hours"),
                    "power_cycles": nvme.get("power_cycles"),
                    "media_errors": nvme.get("media_errors", 0),
                    "num_err_log_entries": nvme.get("num_err_log_entries"),
                    "warning_temp_time": nvme.get("warning_temp_time"),
                    "critical_temp_time": nvme.get("critical_temp_time"),
                    "unsafe_shutdowns": nvme.get("unsafe_shutdowns", 0),
                    "measured_at_epoch": now_ts,
                    "source": "smartctl",
                })
        except Exception:
            out["privileged_required"] = True
    if not out["available"] and out["privileged_required"]:
        if out["udisks_available"]:
            out["note_tr"] = (
                "UDisks2 ile NVMe kritik uyarı, sıcaklık ve çalışma saati izleniyor; "
                "tahmini aşınma ve medya hata sayacı için Polkit yetkili SMART gerekir."
            )
        else:
            out["note_tr"] = (
                "Ayrıntılı SMART tahmini aşınma/hata sayacı ayrıcalıklı (Polkit/root) erişim gerektirir; "
                "salt okunur NVMe sıcaklık (`sensors`) ve disk doluluk oranı izleniyor."
            )
    return out


def detect_active_workload() -> dict[str, Any]:
    """Identify legitimate heavy desktop workloads (gaming, compilation, rendering) via unified workload_state."""
    try:
        from ..workload_state import detect_workload
        wl = detect_workload()
        games = list(wl.get("active_games") or [])
        heavy_all = list(wl.get("active_heavy") or [])
        compiles = [p for p in heavy_all if p in _COMPILE_PROCS]
        renders = [p for p in heavy_all if p in _RENDER_PROCS]
        return {
            "gaming": bool(wl.get("gaming")),
            "cooldown_active": bool(wl.get("cooldown_active")),
            "compiling": bool(compiles),
            "rendering": bool(renders),
            "heavy_legitimate": bool(wl.get("gaming") or compiles or renders or wl.get("high_gpu_load")),
            "processes": (games + heavy_all)[:8],
        }
    except Exception:
        pass
    games = []
    compiles = []
    renders = []
    try:
        for p in psutil.process_iter(["name"]):
            name = str(p.info.get("name") or "").lower()
            if name in _GAME_PROCS and name not in games:
                games.append(name)
            elif name in _COMPILE_PROCS and name not in compiles:
                compiles.append(name)
            elif name in _RENDER_PROCS and name not in renders:
                renders.append(name)
    except Exception:
        pass
    return {
        "gaming": bool(games),
        "compiling": bool(compiles),
        "rendering": bool(renders),
        "heavy_legitimate": bool(games or compiles or renders),
        "processes": (games + compiles + renders)[:8],
    }


def read_failed_services() -> dict[str, list[str]]:
    """Failed units per scope. "unread" names the scopes systemd did not answer for: no answer is not "none failed"."""
    failed: dict[str, list[str]] = {"system": [], "user": [], "unread": []}
    for scope, extra in (("system", []), ("user", ["--user"])):
        try:
            r = subprocess.run(["systemctl", *extra, "--failed", "--plain", "--no-legend", "--no-pager"],
                               capture_output=True, text=True, timeout=3.0, check=False)
        except (OSError, subprocess.SubprocessError):
            failed["unread"].append(scope)
            continue
        if r.returncode != 0:
            failed["unread"].append(scope)
            continue
        for ln in r.stdout.splitlines():
            parts = ln.replace("●", " ").split()  # systemctl marks failed units with a bullet of its own
            if parts:
                failed[scope].append(parts[0])
    return failed


_KNOWN_LEGIT_LISTENING_APPS: dict[int, dict[str, Any]] = {
    27036: {"app": "Steam Uzaktan Oynatma", "steam": True, "packages": frozenset({"steam", "steam-native-runtime"})},
    27040: {"app": "Steam Yerel Ağ Aktarımı", "steam": True, "packages": frozenset({"steam", "steam-native-runtime"})},
    27031: {"app": "Steam Yayın Akışı", "steam": True, "packages": frozenset({"steam", "steam-native-runtime"})},
    27032: {"app": "Steam Yayın Akışı", "steam": True, "packages": frozenset({"steam", "steam-native-runtime"})},
    1716: {"app": "KDE Connect", "bins": frozenset({"kdeconnectd"}), "packages": frozenset({"kdeconnect"})},
    5355: {"app": "systemd-resolved (LLMNR)", "system_port": True, "bins": frozenset({"systemd-resolved"}), "packages": frozenset({"systemd"})},
    5353: {"app": "mDNS / Avahi", "system_port": True, "bins": frozenset({"avahi-daemon", "systemd-resolved"}), "packages": frozenset({"avahi", "systemd"})},
    631: {"app": "CUPS Yazıcı Servisi", "system_port": True, "bins": frozenset({"cupsd"}), "packages": frozenset({"cups"})},
    57621: {"app": "Spotify Yerel Keşif", "bins": frozenset({"spotify"}), "packages": frozenset({"spotify", "spotify-launcher"})},
    8384: {"app": "Syncthing Arayüzü", "bins": frozenset({"syncthing"}), "packages": frozenset({"syncthing"})},
    22000: {"app": "Syncthing Eşitleme", "bins": frozenset({"syncthing"}), "packages": frozenset({"syncthing"})},
}

_PORT_SUSPICIOUS_DIRS = ("/tmp/", "/var/tmp/", "/dev/shm/", "/run/user/")
_TRUSTED_BIN_PREFIXES = ("/usr/bin/", "/usr/sbin/", "/usr/lib/", "/usr/lib32/", "/usr/libexec/", "/bin/", "/sbin/", "/opt/")


def _socket_inode_owners() -> dict[str, dict[str, Any]]:
    """Map socket inode numbers to visible owning processes via `/proc/<pid>/fd` (zero root)."""
    owners: dict[str, dict[str, Any]] = {}
    try:
        entries = os.listdir("/proc")
    except OSError:
        return owners
    for entry in entries:
        if not entry.isdigit():
            continue
        fd_dir = f"/proc/{entry}/fd"
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            continue
        inodes: list[str] = []
        for fd_name in fds[:160]:
            try:
                link = os.readlink(f"{fd_dir}/{fd_name}")
            except OSError:
                continue
            if link.startswith("socket:[") and link.endswith("]"):
                inodes.append(link[8:-1])
        if not inodes:
            continue
        pid = int(entry)
        exe_raw = ""
        comm = ""
        try:
            exe_raw = os.readlink(f"/proc/{pid}/exe")
        except OSError:
            pass
        try:
            comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            pass
        deleted = exe_raw.endswith(" (deleted)")
        exe = exe_raw.replace(" (deleted)", "")
        info = {"pid": pid, "proc_name": comm or (Path(exe).name if exe else ""), "exe": exe, "exe_deleted": deleted}
        for ino in inodes:
            if ino not in owners:
                owners[ino] = info
    return owners


def _is_verified_steam_exe(exe: str, pkg: str | None) -> bool:
    """Verify Steam binary by real install path or pacman ownership — NEVER by process name alone."""
    if not exe:
        return False
    low = exe.casefold()
    if any(low.startswith(d) for d in _PORT_SUSPICIOUS_DIRS) or "/.cache/" in low or "/downloads/" in low:
        return False
    if pkg in ("steam", "steam-native-runtime"):
        return True
    home_steam = str(Path.home() / ".local/share/Steam").casefold()
    home_steam_alt = str(Path.home() / ".steam").casefold()
    if low.startswith((home_steam + "/", home_steam_alt + "/", "/usr/lib/steam/", "/usr/lib32/steam/")):
        base = Path(exe).name.casefold()
        if base in ("steam", "steamwebhelper", "steam-runtime-launcher-service", "srt-bwrap", "pressure-vessel-adverb"):
            return True
    return False


def classify_listening_port(entry: dict[str, Any], *, pkg_lookup: Callable[[str], str | None] | None = None) -> dict[str, Any]:
    """Classify a listening TCP socket by verified process origin and behavior (never blind name trust)."""
    port = int(entry.get("port") or 0)
    public = bool(entry.get("public"))
    pid = entry.get("pid")
    proc_name = str(entry.get("proc_name") or "").strip()
    exe = str(entry.get("exe") or "").strip()
    exe_deleted = bool(entry.get("exe_deleted"))
    pkg = entry.get("package")
    if pkg is None and exe and not exe_deleted and callable(pkg_lookup):
        pkg = pkg_lookup(exe)

    known = _KNOWN_LEGIT_LISTENING_APPS.get(port)
    if known is None and 1714 <= port <= 1764 and Path(exe).name == "kdeconnectd":
        # KDE Connect takes the next free port of its documented range when 1716 is in use.
        known = _KNOWN_LEGIT_LISTENING_APPS[1716]
    res = {
        **entry,
        "package": pkg,
        "known_service": known["app"] if known else "",
        "legitimate": False,
        "suspicious": False,
        "risk": "low",
        "origin_class": "unknown",
        "reason_tr": "",
    }

    if not public:
        res.update(legitimate=True, risk="low", origin_class="loopback", reason_tr="Yalnız yerel makine (loopback) bağlantısı.")
        return res

    # Red flags checked FIRST — even if process claims a legitimate app name or port!
    exe_low = exe.casefold()
    if exe_deleted:
        res.update(
            suspicious=True, risk="critical", origin_class="deleted_binary",
            reason_tr=f"Diskten silinmiş program dosyası ({proc_name or '?'}) port {port} üzerinden dinliyor.",
        )
        return res
    if exe and (any(exe_low.startswith(d) for d in _PORT_SUSPICIOUS_DIRS) or "/.cache/" in exe_low):
        res.update(
            suspicious=True, risk="critical", origin_class="temp_binary",
            reason_tr=f"Geçici/önbellek dizinindeki ikili ({exe}) dışa açık port {port} dinliyor.",
        )
        return res

    if pid is None and not exe:
        if known and known.get("system_port"):
            res.update(
                legitimate=True, risk="low", origin_class="system_port_unprivileged",
                reason_tr=f"Bilinen sistem portu ({known['app']}); süreç başka kullanıcı/root yetkisinde (tam süreç doğrulaması için ayrıcalık gerekir).",
            )
            return res
        res.update(
            legitimate=False, risk="medium", origin_class="hidden_other_user",
            reason_tr=f"Port {port} dinleyen sürecin sahibi normal kullanıcı yetkisiyle görülemedi.",
        )
        return res

    # Verified Steam ports (e.g. 27036 Steam Remote Play, 27040 Steam Local Transfer)
    if known and known.get("steam"):
        if _is_verified_steam_exe(exe, pkg):
            res.update(
                legitimate=True, risk="low", origin_class="verified_steam",
                reason_tr=f"Doğrulanan Steam uygulaması ({exe}) — {known['app']}.",
            )
            return res
        res.update(
            suspicious=True, risk="high", origin_class="impersonation_or_unexpected",
            reason_tr=f"Steam portu ({port}) doğrulanmayan ikili tarafından dinleniyor: {exe or proc_name}.",
        )
        return res

    # Other verified known desktop/system apps
    if known:
        exe_base = Path(exe).name.casefold() if exe else ""
        bins_ok = not known.get("bins") or exe_base in known["bins"]
        pkg_ok = bool(pkg and pkg in (known.get("packages") or frozenset()))
        path_ok = bool(exe and any(exe_low.startswith(p) for p in _TRUSTED_BIN_PREFIXES))
        if (pkg_ok or path_ok) and bins_ok:
            res.update(
                legitimate=True, risk="low", origin_class="verified_package",
                reason_tr=f"Doğrulanan {known['app']} ({pkg or exe}).",
            )
            return res
        res.update(
            suspicious=True, risk="high", origin_class="impersonation_or_unexpected",
            reason_tr=f"Bilinen {known['app']} portu ({port}) doğrulanmayan süreçle dinleniyor: {exe or proc_name}.",
        )
        return res

    # Unknown port owned by a real pacman-packaged system binary (e.g. local dev server / known app)
    if pkg and exe and any(exe_low.startswith(p) for p in _TRUSTED_BIN_PREFIXES):
        res.update(
            legitimate=False, risk="medium", origin_class="packaged_unknown_port",
            reason_tr=f"{pkg} paketine ait süreç ({proc_name}) alışılmadık genel port {port} dinliyor.",
        )
        return res

    # Unknown unpackaged binary listening publicly
    res.update(
        suspicious=True, risk="high", origin_class="unverified_public_listener",
        reason_tr=f"Paket yöneticisi dışı süreç ({proc_name or '?'} · {exe or 'yol yok'}) dışa açık port {port} dinliyor.",
    )
    return res


def read_listening_ports(*, resolve_owners: bool = True) -> list[dict[str, Any]]:
    """Read listening TCP ports without root via `/proc/net/tcp*` and enrich with verified process origin."""
    listeners: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    inode_owners = _socket_inode_owners() if resolve_owners else {}
    for path, ipv6 in (("/proc/net/tcp", False), ("/proc/net/tcp6", True)):
        p = Path(path)
        if not p.is_file():
            continue
        try:
            for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines()[1:]:
                cols = ln.split()
                if len(cols) < 10 or cols[3] != "0A":  # 0A == TCP_LISTEN
                    continue
                addr_hex, port_hex = cols[1].split(":")
                port = int(port_hex, 16)
                inode = cols[9]
                if not ipv6:
                    b = bytes.fromhex(addr_hex)
                    ip = ".".join(str(x) for x in reversed(b))
                    public = ip not in ("127.0.0.1",) and not ip.startswith("127.")
                else:
                    ip = "::1" if addr_hex == "00000000000000000000000001000000" else "::" if addr_hex == "0" * 32 else addr_hex
                    public = ip not in ("::1",)
                key = (ip, port)
                if key not in seen:
                    seen.add(key)
                    owner = inode_owners.get(inode) or {}
                    listeners.append({
                        "ip": ip,
                        "port": port,
                        "public": public,
                        "inode": inode,
                        "pid": owner.get("pid"),
                        "proc_name": owner.get("proc_name", ""),
                        "exe": owner.get("exe", ""),
                        "exe_deleted": bool(owner.get("exe_deleted")),
                    })
        except OSError:
            continue
    if resolve_owners and listeners:
        pub_exes = sorted({os.path.realpath(x["exe"]) for x in listeners if x.get("public") and x.get("exe") and not x.get("exe_deleted")})
        pkg_map: dict[str, str | None] = {}
        if pub_exes:
            try:
                from .security_investigation import _pacman_owners
                pkg_map = _pacman_owners(pub_exes, timeout_s=3.0)
            except Exception:
                pkg_map = {}
        listeners = [
            classify_listening_port(
                x,
                pkg_lookup=lambda exe_p: pkg_map.get(os.path.realpath(exe_p)),
            )
            for x in listeners
        ]
    return listeners


def read_ssd_io_stat(block: Path = Path("/sys/block")) -> dict[str, Any]:
    """Read unprivileged kernel block I/O counters of the NVMe, SATA or eMMC disk for latency deltas."""
    out: dict[str, Any] = {"available": False, "device": "", "reads": 0, "read_ms": 0, "writes": 0, "write_ms": 0}
    if not block.is_dir():
        return out
    cands = sorted(block.glob("nvme*n*")) or sorted(block.glob("sd[a-z]")) or sorted(block.glob("mmcblk[0-9]"))
    for dev in cands:
        st_p = dev / "stat"
        if not st_p.is_file():
            continue
        try:
            cols = [int(x) for x in st_p.read_text(encoding="utf-8").split()]
            if len(cols) >= 8:
                out.update({
                    "available": True,
                    "device": dev.name,
                    "reads": cols[0],
                    "read_ms": cols[3],
                    "writes": cols[4],
                    "write_ms": cols[7],
                })
                break
        except Exception:
            continue
    return out


def system_journal_readable(roots: tuple[Path, ...] = (Path("/var/log/journal"), Path("/run/log/journal"))) -> bool:
    """Kernel, service and coredump messages are in the system journal, which only root and the `adm`/`systemd-journal`
    groups can read. For everybody else journalctl succeeds with an empty answer, which is not "no error"."""
    for root in roots:
        try:
            if any(os.access(f, os.R_OK) for f in root.glob("*/system*.journal")):
                return True
        except OSError:
            continue
    return False


def read_incremental_journal(cursor_file: Path, *, max_lines: int = 120) -> dict[str, Any]:
    """Read new priority>=err journal entries using bounded fields + cursor file (zero daemon, no env leaks)."""
    res: dict[str, Any] = {
        "available": False,
        "oom_events": [],
        "amdgpu_errors": [],
        "kwin_errors": [],
        "auth_failures": [],
        "crashes": [],
        "crash_records": [],
        "other_errors": 0,
    }
    if not shutil.which("journalctl"):
        return res
    cursor_file.parent.mkdir(parents=True, exist_ok=True)
    saved_cursor = ""
    if cursor_file.is_file():
        try:
            saved_cursor = cursor_file.read_text(encoding="utf-8").strip()
        except OSError:
            saved_cursor = ""
    cmd = [
        "journalctl",
        "-p", "err..emerg",
        "-n", str(max_lines),
        "-o", "json",
        "--output-fields=MESSAGE,_SYSTEMD_UNIT,SYSLOG_IDENTIFIER,PRIORITY,__CURSOR,__REALTIME_TIMESTAMP",
        "--no-pager",
    ]
    if saved_cursor:
        cmd.append(f"--after-cursor={saved_cursor}")
    else:
        cmd.extend(["--since", "-30 min"])
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=4.0, check=False)
        if r.returncode != 0:
            return res
        res["available"] = True
        res["system_visible"] = system_journal_readable()
        last_cursor = saved_cursor
        for ln in r.stdout.splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                obj = json.loads(ln)
            except ValueError:
                continue
            if obj.get("__CURSOR"):
                last_cursor = str(obj["__CURSOR"])
            msg = _mask_log_line(str(obj.get("MESSAGE") or ""))
            unit = str(obj.get("_SYSTEMD_UNIT") or obj.get("SYSLOG_IDENTIFIER") or "")
            low = f"{unit} {msg}".lower()
            if "out of memory" in low or "oom-killer" in low or "killed process" in low:
                res["oom_events"].append(f"{unit}: {msg}")
            elif "amdgpu" in low and any(k in low for k in ("reset", "ring", "hang", "fault", "timeout")):
                res["amdgpu_errors"].append(f"{unit}: {msg}")
            elif "kwin" in low and any(k in low for k in ("crash", "segfault", "freeze", "assert", "fatal")):
                res["kwin_errors"].append(f"{unit}: {msg}")
            elif any(k in low for k in ("authentication failure", "failed password", "invalid user", "polkit")) and "failed" in low:
                res["auth_failures"].append(f"{unit}: {msg}")
            elif "systemd-coredump" in low or "dumped core" in low or "segfault" in low:
                res["crashes"].append(f"{unit}: {msg}")
                ts_us = obj.get("__REALTIME_TIMESTAMP")
                when_tr = "Zaman bilinmiyor"
                if ts_us and str(ts_us).isdigit():
                    try:
                        when_tr = datetime.fromtimestamp(int(ts_us) / 1_000_000.0, tz=timezone.utc).astimezone(TZ_ISTANBUL).strftime("%d.%m.%Y %H:%M")
                    except (OSError, ValueError):
                        pass
                app_m = re.search(r"Process\s+\d+\s+\(([^)]+)\)", msg) or re.search(r"^([A-Za-z0-9_.+-]+)\[\d+\]", msg)
                app_name = (app_m.group(1) if app_m else (unit or "Bilinmeyen uygulama")).strip()[:60]
                sig_m = re.search(r"dumped core|SIG[A-Z0-9]+|segfault[^.;]*", msg, re.I)
                reason_tr = sig_m.group(0).strip()[:100] if sig_m else "Neden bilinmiyor (günlük incelemesi gerekir)"
                res["crash_records"].append({
                    "app": app_name,
                    "time_tr": when_tr,
                    "reason": reason_tr,
                    "status_tr": "Aktif inceleme",
                    "resolved": False,
                })
            else:
                res["other_errors"] += 1
        if last_cursor and last_cursor != saved_cursor:
            try:
                cursor_file.write_text(last_cursor, encoding="utf-8")
            except OSError:
                pass
    except Exception:
        pass
    return res


# Persistence locations (names only) and sensitive files (stat metadata only: never contents).
_SENSITIVE_PATHS: tuple[tuple[str, str], ...] = (
    ("ssh_authorized_keys", "~/.ssh/authorized_keys"),
    ("ssh_authorized_keys2", "~/.ssh/authorized_keys2"),
    ("ssh_config", "~/.ssh/config"),
    ("bashrc", "~/.bashrc"),
    ("bash_profile", "~/.bash_profile"),
    ("profile", "~/.profile"),
    ("zshrc", "~/.zshrc"),
    ("fish_config", "~/.config/fish/config.fish"),
    ("fish_conf_d", "~/.config/fish/conf.d"),
    ("environment_d", "~/.config/environment.d"),
    ("etc_sudoers", "/etc/sudoers"),
    ("etc_sudoers_d", "/etc/sudoers.d"),
    ("etc_passwd", "/etc/passwd"),
    ("etc_shadow", "/etc/shadow"),
    ("etc_group", "/etc/group"),
    ("etc_ld_so_preload", "/etc/ld.so.preload"),
)
_SENSITIVE_LABELS_TR = {
    "ssh_authorized_keys": "SSH yetkili anahtarları", "ssh_authorized_keys2": "SSH yetkili anahtarları (2)",
    "ssh_config": "SSH istemci yapılandırması", "bashrc": "Bash başlangıç dosyası", "bash_profile": "Bash oturum dosyası",
    "profile": "Oturum profili", "zshrc": "Zsh başlangıç dosyası", "fish_config": "Fish yapılandırması",
    "fish_conf_d": "Fish conf.d klasörü", "environment_d": "Oturum ortam değişkenleri",
    "etc_sudoers": "sudoers", "etc_sudoers_d": "sudoers.d klasörü", "etc_passwd": "/etc/passwd",
    "etc_shadow": "/etc/shadow", "etc_group": "/etc/group", "etc_ld_so_preload": "/etc/ld.so.preload (önyükleme kütüphanesi)",
}
_MANAGED_LEDGER = "jarvis-managed-files.json"


def _unit_names(directory: Path) -> list[str]:
    try:
        return sorted(p.name for p in directory.iterdir()
                      if p.suffix in (".service", ".timer", ".path", ".socket") and (p.is_file() or p.is_symlink()))
    except OSError:
        return []


def _sha256_small(path: Path, limit: int = 262_144) -> str:
    try:
        if not path.is_file() or path.stat().st_size > limit:
            return ""
        import hashlib
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def record_yaver_managed_file(runtime_dir: Path, path: Path, content: str | bytes) -> None:
    """Remember the exact content Yaver wrote to a persistence file (path + SHA-256), so the
    health & security monitor can tell Yaver's own units from others by content, not by name."""
    import hashlib
    data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
    ledger = Path(runtime_dir) / _MANAGED_LEDGER
    try:
        current = json.loads(ledger.read_text(encoding="utf-8")) if ledger.is_file() else {}
        if not isinstance(current, dict):
            current = {}
    except (OSError, ValueError):
        current = {}
    current[str(Path(path).expanduser())] = hashlib.sha256(data).hexdigest()
    try:
        ledger.parent.mkdir(parents=True, exist_ok=True)
        tmp = ledger.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(list(current.items())[-200:]), ensure_ascii=False), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, ledger)
    except OSError:
        pass


_PER_ACTOR_RULES = frozenset({"realtime_password_access", "realtime_cookie_access", "realtime_suspicious_process"})


_STORE_ALIASES = {"kwalletd": "kwallet"}
# One access is reported by both observers within seconds (inotify write = critical, fanotify open = high);
# a known accessor's second report inside this window updates the issue without a second toast.
_ACTOR_BURST_S = 60.0


GUARDIAN_NOTIFICATION_PREFIX = "guardian:"
GUARDIAN_ISSUE_NOTIFICATION_PREFIX = "guardian-issue:"
GUARDIAN_VULN_NOTIFICATION_PREFIX = "guardian-vuln:"
GUARDIAN_FIX_NOTIFICATION_PREFIX = "guardian-fix:"


def guardian_notification_key(issue: dict[str, Any]) -> str:
    """Desktop-notification identity of an issue: replaced while it changes, withdrawn once it is not active.
    A "resolved" notice is its own short-lived toast; it must not replace (and so lose) the alert it follows."""
    if issue.get("alert_kind") == "resolved":
        return ""
    key = str(issue.get("_issue_key") or issue.get("key") or issue.get("issue_key") or "")
    return GUARDIAN_NOTIFICATION_PREFIX + key if key else ""


def reconcile_guardian_notifications(
    active_issues: list[dict[str, Any]],
    *,
    active_vuln_packages: Any = None,
    active_fix_packages: Any = None,
) -> list[str]:
    """Withdraw desktop notifications of issues/vulnerabilities/fixes that were resolved or dismissed."""
    try:
        from ..desktop_notifications import reconcile_keyed_notifications
        live_raw_keys = {
            str(i.get("_issue_key") or i.get("key") or i.get("issue_key") or "").strip()
            for i in (active_issues or ())
            if isinstance(i, dict)
        }
        live_raw_keys.discard("")
        live_guardian = {GUARDIAN_NOTIFICATION_PREFIX + k for k in live_raw_keys}
        live_issue = {GUARDIAN_ISSUE_NOTIFICATION_PREFIX + k for k in live_raw_keys}

        if active_vuln_packages is not None:
            vuln_pkgs = {str(p or "").strip().casefold() for p in active_vuln_packages if str(p or "").strip()}
        else:
            vuln_pkgs = set()
            for i in (active_issues or ()):
                if not isinstance(i, dict):
                    continue
                k = str(i.get("_issue_key") or i.get("key") or i.get("issue_key") or "").strip()
                if k.startswith(("vuln:", "python:")):
                    pkg = k.split(":", 1)[1].strip().casefold()
                    if pkg:
                        vuln_pkgs.add(pkg)
                ev = i.get("evidence") if isinstance(i.get("evidence"), dict) else {}
                for row in (ev.get("matched") or ()):
                    if isinstance(row, dict):
                        p = str(row.get("package") or row.get("name") or "").strip().casefold()
                        if p:
                            vuln_pkgs.add(p)
                for p in (ev.get("packages") or ()):
                    pn = str(p or "").strip().casefold()
                    if pn:
                        vuln_pkgs.add(pn)

        if active_fix_packages is not None:
            fix_pkgs = {str(p or "").strip().casefold() for p in active_fix_packages if str(p or "").strip()}
        else:
            fix_pkgs = set()
            for i in (active_issues or ()):
                if not isinstance(i, dict):
                    continue
                ev = i.get("evidence") if isinstance(i.get("evidence"), dict) else {}
                for row in (ev.get("matched") or ()):
                    if isinstance(row, dict) and row.get("fix_available"):
                        p = str(row.get("package") or row.get("name") or "").strip().casefold()
                        if p:
                            fix_pkgs.add(p)

        live_vuln = {GUARDIAN_VULN_NOTIFICATION_PREFIX + p for p in vuln_pkgs}
        live_fix = {GUARDIAN_FIX_NOTIFICATION_PREFIX + p for p in fix_pkgs}

        withdrawn: list[str] = []
        withdrawn.extend(reconcile_keyed_notifications(GUARDIAN_NOTIFICATION_PREFIX, live_guardian))
        withdrawn.extend(reconcile_keyed_notifications(GUARDIAN_ISSUE_NOTIFICATION_PREFIX, live_issue))
        withdrawn.extend(reconcile_keyed_notifications(GUARDIAN_VULN_NOTIFICATION_PREFIX, live_vuln))
        withdrawn.extend(reconcile_keyed_notifications(GUARDIAN_FIX_NOTIFICATION_PREFIX, live_fix))
        return withdrawn
    except Exception:
        return []


def _issue_key_for(rule_id: str, evidence: dict[str, Any]) -> str:
    """Issue identity. Secret-store access rules get one issue per protected store (`rule:store`),
    and persistence/sensitive-file events get one issue per target path so a second persistence
    mechanism (e.g. systemd unit after autostart .desktop) never overwrites or suppresses the first."""
    if rule_id in ("realtime_password_access", "realtime_cookie_access"):
        store = str(evidence.get("tag") or evidence.get("category") or "")
        store = _STORE_ALIASES.get(store, store)
        if store:
            return f"{rule_id}:{store}"
    if rule_id in (
        "realtime_persistence_event",
        "realtime_sensitive_file_event",
        "suspicious_desktop_launcher",
        "ransomware_note_detected",
    ) or rule_id.startswith("malware_"):
        target = str(evidence.get("target") or evidence.get("path") or evidence.get("file") or "").strip()
        if target:
            short = hashlib.sha256(target.encode("utf-8")).hexdigest()[:12]
            return f"{rule_id}:{short}"
    return rule_id


def _actor_fingerprint(rule_id: str, evidence: dict[str, Any]) -> str:
    """Who-and-where identity of a realtime finding: store tag + program path (or name when the exe is unknown)."""
    if rule_id == "realtime_suspicious_process":
        return str(evidence.get("exe") or evidence.get("name") or "")
    acc = (evidence.get("accessors") or [{}])[0] or {}
    who = str(acc.get("exe") or acc.get("name") or "?")
    store = str(evidence.get("tag") or evidence.get("category") or "")
    # The inotify observer names the KWallet store "kwalletd", the fanotify access monitor "kwallet": same store.
    store = _STORE_ALIASES.get(store, store)
    return f"{store}|{who}"


def _is_jarvis_rendered_unit(path: Path) -> bool:
    """Content provenance, not a name check: the unit (or its .service sibling for a timer) names a Yaver profile
    and the file is byte-identical to what Yaver renders for that profile in either scheduler mode."""
    if path.name == "yaver-muhafiz.service":
        from .guardian_daemon import is_installed_daemon_unit
        return is_installed_daemon_unit(path)
    try:
        service = path if path.suffix == ".service" else path.with_suffix(".service")
        svc_text = service.read_text(encoding="utf-8")
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    m = re.search(r'--profile "([^"]+)"', svc_text)
    if not m:
        return False
    from .automation import AutomationService
    renderer = AutomationService.__new__(AutomationService)
    renderer.runtime_dir = Path(m.group(1))
    for disc in (False, True):
        try:
            svc, tmr = renderer._render_systemd_units(discovery_only=disc, svc_name=service.name)
        except Exception:
            return False
        if text == (svc if path.suffix == ".service" else tmr):
            return True
    return False


def load_yaver_managed_files(runtime_dir: Path) -> dict[str, str]:
    try:
        data = json.loads((Path(runtime_dir) / _MANAGED_LEDGER).read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def read_persistence_and_integrity_metadata() -> dict[str, Any]:
    """Read persistence entries & sensitive-file metadata ONLY (never reads secret contents!)."""
    home = Path.home()
    autostart_dir = home / ".config" / "autostart"
    systemd_user_dir = home / ".config" / "systemd" / "user"
    autostart_files = sorted(p.name for p in autostart_dir.glob("*.desktop")) if autostart_dir.is_dir() else []
    user_units = _unit_names(systemd_user_dir) if systemd_user_dir.is_dir() else []
    meta_files: dict[str, dict[str, Any]] = {}
    for label, raw in _SENSITIVE_PATHS:
        path = Path(os.path.expanduser(raw))
        try:
            st = path.stat()  # metadata only; the file itself is never opened
            meta_files[label] = {"exists": True, "mtime": int(st.st_mtime), "size": int(st.st_size),
                                 "mode": oct(st.st_mode & 0o7777), "uid": int(st.st_uid)}
        except PermissionError:
            meta_files[label] = {"exists": True, "privileged_required": True}
        except FileNotFoundError:
            meta_files[label] = {"exists": False}
        except OSError:
            meta_files[label] = {"exists": None}
    return {
        "autostart_files": autostart_files[:60],
        "user_systemd_units": user_units[:80],
        # Unit files are configuration (not secrets): their digest proves which ones Yaver wrote.
        "user_unit_hashes": {n: _sha256_small(systemd_user_dir / n) for n in user_units[:80]},
        "user_unit_paths": {n: str(systemd_user_dir / n) for n in user_units[:80]},
        "autostart_hashes": {n: _sha256_small(autostart_dir / n) for n in autostart_files[:60]},
        "user_units_local": _unit_names(home / ".local" / "share" / "systemd" / "user")[:60],
        "system_autostart_files": sorted(p.name for p in Path("/etc/xdg/autostart").glob("*.desktop"))[:120],
        "system_units": _unit_names(Path("/etc/systemd/system"))[:200],
        "sensitive_metadata": meta_files,
    }


def _vercmp(v1: str, v2: str) -> int:
    """Exact Arch Linux version comparison via `/usr/bin/vercmp`, or the same rules in Python where it is missing or fails."""
    if shutil.which("vercmp"):
        try:
            r = subprocess.run(["vercmp", str(v1), str(v2)], capture_output=True, text=True, timeout=2.0, check=False)
            if r.returncode == 0:
                return int(r.stdout.strip())
        except Exception:
            pass
    return pacman_order(str(v1), str(v2))


_ARCH_VULN_MEM_CACHE: dict[tuple[str, int, int], tuple[float, dict[str, Any]]] = {}


def _stat_mtime_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _normalize_pacman_upstream_version(raw_ver: str) -> str:
    """Strip Arch epoch ('1:') and pkgrel ('-1') to obtain clean upstream version for OSV/vendor matching."""
    v = str(raw_ver or "").strip()
    if ":" in v:
        v = v.split(":", 1)[1]
    if "-" in v:
        v = v.split("-", 1)[0]
    return v.strip()


def _is_exact_four_part_chromium_version(ver: str) -> bool:
    """True only for real 4-part Chromium build versions (NEVER synthetic X.0.0.0!)."""
    s = str(ver or "").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+\.\d+", s):
        return False
    parts = s.split(".")
    return not (parts[1] == "0" and parts[2] == "0" and parts[3] == "0")


def _detect_brave_chromium_major_version() -> str:
    """Read Brave's exact 4-part Chromium build version if reported by `brave --version`; NEVER fabricate X.0.0.0."""
    for bin_path in ("/opt/brave-bin/brave", "/usr/bin/brave", shutil.which("brave") or ""):
        if not bin_path or not Path(bin_path).is_file():
            continue
        try:
            r = subprocess.run([bin_path, "--version"], capture_output=True, text=True, timeout=3.0, check=False)
            m = re.search(r"\bChromium[:\s]+(\d+\.\d+\.\d+\.\d+)\b", r.stdout or "")
            if m and _is_exact_four_part_chromium_version(m.group(1)):
                return m.group(1)
        except Exception:
            continue
    return ""


def _brave_chromium_version(brave_version: str) -> str:
    """Exact Chromium build behind this Brave release, from Brave's own release record; '' if unknown.

    `brave --version` only tells the major number. Asking with "159.0.0.0" reported every fix already
    shipped in 159 as an open hole.
    """
    from .package_coverage import fetch_json
    tag = brave_version.split(":", 1)[-1].rsplit("-", 1)[0]
    if not re.fullmatch(r"\d+(?:\.\d+)+", tag):
        return ""
    name = str(fetch_json(f"https://api.github.com/repos/brave/brave-browser/releases/tags/v{tag}").get("name") or "")
    match = re.search(r"Chromium (\d+\.\d+\.\d+\.\d+)\b", name)
    return match[1] if match else ""



def _parse_dotted_version(ver: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"(\d+(?:\.\d+)+)", str(ver or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def _compare_dotted(left_t: tuple[int, ...], right_t: tuple[int, ...]) -> int:
    size = max(len(left_t), len(right_t))
    l = left_t + (0,) * (size - len(left_t))
    r = right_t + (0,) * (size - len(right_t))
    return -1 if l < r else (1 if l > r else 0)


def _is_strictly_non_linux_advisory(text: str) -> bool:
    """Yalnızca açıkça Linux dışı platform(lar) belirtildiğinde True döner; 'linux' geçerse ASLA True dönmez."""
    if re.search(r"\blinux\b", text, re.I):
        return False
    non_linux = {"windows", "android", "mac", "macos", "ios", "chromeos", "chrome os"}
    for pattern in (
        r"\bon\s+(?:on\s+)?([A-Za-z0-9 ,/&-]+?)\s+prior to\b",
        r"\bprior to\s+\d+(?:\.\d+)+\s+on\s+([A-Za-z0-9 ,/&-]+?)(?:[.;,]|$)",
        r"\b(?:only\s+affects|affects\s+only|specific\s+to)\s+([A-Za-z0-9 ,/&-]+?)(?:[.;,]|$)",
    ):
        m = re.search(pattern, text, re.I)
        if not m:
            continue
        tokens = [t.strip().lower() for t in re.split(r"[,/&]|\band\b", m.group(1)) if t.strip()]
        if tokens and all(t in non_linux for t in tokens):
            return True
    return False


def verify_osv_records_for_version(
    vuln_ids: list[str],
    installed_upstream_version: str,
    *,
    fetch_detail: Any,
    host_os: str = "linux",
    ecosystem_hint: str = "",
) -> dict[str, Any]:
    """Açık uçlu OSV ECOSYSTEM aralıklarını ('introduced: 0', 'fixed' yok) upstream sürümle doğrular.

    Kırmızı-takım güvenceleri (v2):
    - Çoklu 'prior to' sürümü (farklı dallar) varsa ASLA ilkini seçip güvenli ilan etmez -> `unverified`.
    - 'on Windows and Linux' veya 'on Linux, Mac, and Windows' asla elenmez; yalnız tamamen Linux dışı elenir.
    - Yapısal `affected[].ranges` içinde açık `fixed` varsa önce o değerlendirilir; açık uçlu Debian:12
      aralıkları (`[{'introduced': '0'}]`) metindeki 4 parçalı upstream `prior to <fixed>` ile doğrulanır.
    - Düzeltme sürümü okunamayan veya ağ hatası veren kayıtlar ASLA gizlenmez -> `unverified` (`needs_review`).
    - Etkilenen kayıtlar için okunan düzeltme sürümlerini (`fixed_versions` ve en yüksek `fixed_version`) döndürür.
    """
    installed = _parse_dotted_version(installed_upstream_version)
    if installed is None:
        return {
            "affected": [],
            "not_applicable": [],
            "unverified": list(vuln_ids),
            "fixed_version": "",
            "fixed_versions": {},
        }
    affected: list[str] = []
    not_applicable: list[str] = []
    unverified: list[str] = []
    fixed_versions: dict[str, str] = {}
    prior_to_re = re.compile(r"\bprior to\s+(\d+(?:\.\d+)+)\b", re.I)

    for vid in vuln_ids:
        try:
            detail = fetch_detail(vid)
        except Exception:
            unverified.append(vid)
            continue
        if not isinstance(detail, dict):
            unverified.append(vid)
            continue
        text = " ".join(
            part for part in (str(detail.get("summary") or ""), str(detail.get("details") or "")) if part
        )
        if host_os.lower() == "linux" and _is_strictly_non_linux_advisory(text):
            not_applicable.append(vid)
            continue

        # 1. Yapısal affected[].ranges (uygun ekosistem eşleşiyorsa ve açık fixed varsa)
        structural_decision: bool | None = None
        structural_fixed_str = ""
        if ecosystem_hint:
            for aff in detail.get("affected") or ():
                if not isinstance(aff, dict):
                    continue
                eco = str((aff.get("package") or {}).get("ecosystem") or "")
                if eco.lower() != ecosystem_hint.lower():
                    continue
                for rng in aff.get("ranges") or ():
                    if not isinstance(rng, dict):
                        continue
                    fixed_events = [str(ev["fixed"]) for ev in (rng.get("events") or ()) if isinstance(ev, dict) and ev.get("fixed")]
                    if fixed_events:
                        parsed_pairs: list[tuple[str, tuple[int, ...]]] = []
                        for fx in fixed_events:
                            fx_base = fx.split("-", 1)[0].strip()
                            parsed = _parse_dotted_version(fx_base)
                            if parsed is not None:
                                parsed_pairs.append((fx_base, parsed))
                        if parsed_pairs:
                            higher = [(s, t) for s, t in parsed_pairs if _compare_dotted(installed, t) < 0]
                            structural_decision = bool(higher)
                            if higher:
                                best_s, best_t = higher[0]
                                for cand_s, cand_t in higher[1:]:
                                    if _compare_dotted(cand_t, best_t) > 0:
                                        best_s, best_t = cand_s, cand_t
                                structural_fixed_str = best_s
                            break
                if structural_decision is not None:
                    break
        if structural_decision is True:
            affected.append(vid)
            if structural_fixed_str:
                fixed_versions[vid] = structural_fixed_str
            continue
        if structural_decision is False:
            not_applicable.append(vid)
            continue

        # 2. Açık uçlu metin doğrulaması: birden fazla farklı 'prior to' varsa belirsiz bırak (needs_review)!
        matches = sorted(set(prior_to_re.findall(text)))
        if len(matches) != 1:
            unverified.append(vid)
            continue
        fixed = _parse_dotted_version(matches[0])
        if fixed is None:
            unverified.append(vid)
        elif _compare_dotted(installed, fixed) < 0:
            affected.append(vid)
            fixed_versions[vid] = matches[0]
        else:
            not_applicable.append(vid)

    best_fixed_ver = ""
    best_fixed_tuple: tuple[int, ...] | None = None
    for vid in affected:
        fx_s = fixed_versions.get(vid, "")
        fx_t = _parse_dotted_version(fx_s) if fx_s else None
        if fx_t is not None and (best_fixed_tuple is None or _compare_dotted(fx_t, best_fixed_tuple) > 0):
            best_fixed_tuple = fx_t
            best_fixed_ver = fx_s

    return {
        "affected": affected,
        "not_applicable": not_applicable,
        "unverified": unverified,
        "fixed_version": best_fixed_ver,
        "fixed_versions": fixed_versions,
    }


def query_osv_for_third_party_packages(
    installed: dict[str, str],
    *,
    allow_network: bool = True,
    timeout_s: float = 5.0,
    chromium_version: str = "",
    fetch_fn: Callable[..., Any] | None = None,
    max_pages: int = 15,
) -> dict[str, Any]:
    """Query OSV.dev ONLY with positive-control-verified ecosystem/version pairs and full pagination.

    Security invariant (anti-silent-false-negative):
    - NEVER treats an HTTP 200 empty list as verified coverage unless the ecosystem/package pair
      passes a known-vulnerable positive control (`Debian:12` `chromium` `120.0.6099.109-1~deb12u1`).
    - Follows `next_page_token` completely; if pagination or network fails partway, marks coverage
      `unverified` (never `audited`).
    - `OSS-Fuzz` uses git commit hashes (not semver) and silently returns `[]` for semver strings,
      so it is NOT used for semver package auditing.
    - Packages without a positive-control-verified OSV ecosystem (e.g. `onlyoffice-bin`) are
      honestly reported in `unverified_packages` rather than claimed covered.
    """
    out: dict[str, Any] = {
        "available": False,
        "positive_control_verified": False,
        "pagination_incomplete": False,
        "coverage_status": "unverified",
        "source": "api.osv.dev/v1/querybatch",
        "checked_packages": [],
        "unverified_packages": [],
        "matched": [],
        "note_tr": "OSV/üretici veritabanında kayıt bulunmaması paketin kesin güvenli olduğu anlamına gelmez.",
    }
    if "onlyoffice-bin" in installed:
        out["unverified_packages"].append({
            "package": "onlyoffice-bin",
            "installed": installed["onlyoffice-bin"],
            "reason_tr": (
                "OSV.dev üzerinde ONLYOFFICE DesktopEditors için semver tabanlı pozitif-kontrol doğrulamalı "
                "ekosistem bulunamadı (OSS-Fuzz commit tabanlı olduğundan yanlış negatif üretir); "
                "üretici sürüm notlarından ayrıca doğrulanmalıdır."
            ),
        })

    brave_ver = installed.get("brave-bin", "")
    raw_brave_chromium = str(chromium_version or _detect_brave_chromium_major_version()).strip() if brave_ver else ""
    brave_chromium_ver = raw_brave_chromium if _is_exact_four_part_chromium_version(raw_brave_chromium) else ""
    if not allow_network or os.environ.get("YAVER_SIMULATE_OFFLINE") == "1":
        out["note_tr"] = "Çevrimdışı modda OSV sorgusu çalıştırılmadı; üçüncü parti uygulamalar üretici duyurularından doğrulanmalıdır."
        if brave_ver and not brave_chromium_ver:
            out["unverified_packages"].append({
                "package": "brave-bin",
                "installed": brave_ver,
                "verification_status": "unverified",
                "verification_label_tr": "Doğrulanamadı",
                "reason_tr": "Brave içindeki tam 4 parçalı Chromium motor sürümü okunamadı; sahte açık üretmemek için OSV sorgusu atlandı.",
            })
        return out
    if brave_ver and not brave_chromium_ver:
        out["unverified_packages"].append({
            "package": "brave-bin",
            "installed": brave_ver,
            "verification_status": "unverified",
            "verification_label_tr": "Doğrulanamadı",
            "reason_tr": "Brave içindeki tam 4 parçalı Chromium motor sürümü okunamadı (sentetik X.0.0.0 ile sorgulama yapılmaz); durum doğrulanamadı olarak bırakıldı.",
        })
    if not brave_chromium_ver:
        return out

    def _default_fetch(url: str, body: Any = None) -> Any:
        headers = {"User-Agent": "YaverLinux-Guardian/0.2 (OSV Positive-Control Audit)"}
        data_b = None
        method = "GET"
        if body is not None:
            data_b = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
            method = "POST"
        req = urllib.request.Request(url, data=data_b, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return json.loads(resp.read(2 * 1024 * 1024).decode("utf-8"))

    fetcher = fetch_fn or _default_fetch

    try:
        # Page 1: always include known-vulnerable positive control in the same batch!
        base_brave_query = {"package": {"ecosystem": "Debian:12", "name": "chromium"}, "version": f"{brave_chromium_ver}-1~deb12u1"}
        payload = {
            "queries": [
                {"package": {"ecosystem": "Debian:12", "name": "chromium"}, "version": "120.0.6099.109-1~deb12u1"},
                dict(base_brave_query),
            ]
        }
        data = fetcher("https://api.osv.dev/v1/querybatch", payload)
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list) or len(results) != 2:
            return out
        ctrl_vulns = results[0].get("vulns") if isinstance(results[0], dict) else []
        ctrl_ok = bool(ctrl_vulns and len(ctrl_vulns) > 0)
        out["positive_control_verified"] = ctrl_ok
        if not ctrl_ok:
            out["note_tr"] = "OSV pozitif kontrol doğrulaması başarısız; boş sonuç güvenli kabul edilmedi."
            return out

        raw_ids: list[str] = []
        seen_ids: set[str] = set()

        def _collect(entry: Any) -> str:
            if not isinstance(entry, dict):
                return ""
            for v in entry.get("vulns") or ():
                if isinstance(v, dict) and v.get("id"):
                    vid = str(v["id"])
                    if vid not in seen_ids:
                        seen_ids.add(vid)
                        raw_ids.append(vid)
            return str(entry.get("next_page_token") or "")

        next_tok = _collect(results[1])
        pages_fetched = 1
        pagination_incomplete = False
        while next_tok:
            if pages_fetched >= max(1, int(max_pages)):
                pagination_incomplete = True
                break
            pages_fetched += 1
            page_data = fetcher(
                "https://api.osv.dev/v1/querybatch",
                {"queries": [{**base_brave_query, "page_token": next_tok}]},
            )
            page_res = page_data.get("results") if isinstance(page_data, dict) else None
            if not isinstance(page_res, list) or len(page_res) != 1:
                pagination_incomplete = True
                break
            next_tok = _collect(page_res[0])

        out["pagination_incomplete"] = pagination_incomplete
        if pagination_incomplete:
            out["available"] = False
            out["coverage_status"] = "unverified"
            out["note_tr"] = "OSV.dev sayfalama yanıtı tamamlanamadı; eksik liste güvenli kabul edilmedi (unverified)."
            out["checked_packages"].append({
                "package": "brave-bin",
                "installed": brave_ver,
                "chromium_engine_version": brave_chromium_ver,
                "ecosystem": "Debian:12 (upstream sürüm doğrulamalı v2)",
                "upstream_name": "chromium",
                "positive_control_vulns": len(ctrl_vulns),
                "raw_vuln_count": len(raw_ids),
                "pages_fetched": pages_fetched,
                "pagination_incomplete": True,
                "coverage_status": "unverified",
                "filtered_not_applicable_count": 0,
                "unverified_vuln_ids": list(raw_ids),
                "vuln_ids": [],
            })
            return out

        out["available"] = True

        def _fetch_osv_vuln(vid: str) -> dict[str, Any]:
            return fetcher(f"https://api.osv.dev/v1/vulns/{vid}")

        verified = verify_osv_records_for_version(
            raw_ids, brave_chromium_ver, fetch_detail=_fetch_osv_vuln, host_os="linux", ecosystem_hint="Debian:12"
        )
        aff_ids, skip_ids, unk_ids = verified["affected"], verified["not_applicable"], verified["unverified"]
        fixed_ver = str(verified.get("fixed_version") or "").strip()
        fix_avail = bool(fixed_ver)
        pkg_status = "affected" if aff_ids else ("needs_review" if unk_ids else "audited")
        v_status = "potential_match" if (aff_ids or unk_ids) else "unaffected"
        v_label = "Olası eşleşme" if v_status == "potential_match" else "Etkilenmiyor"
        out["coverage_status"] = pkg_status
        out["checked_packages"].append({
            "package": "brave-bin",
            "installed": brave_ver,
            "chromium_engine_version": brave_chromium_ver,
            "ecosystem": "Debian:12 (upstream sürüm doğrulamalı v2)",
            "upstream_name": "chromium",
            "positive_control_vulns": len(ctrl_vulns),
            "raw_vuln_count": len(raw_ids),
            "pages_fetched": pages_fetched,
            "pagination_incomplete": False,
            "coverage_status": pkg_status,
            "verification_status": v_status,
            "verification_label_tr": v_label,
            "fixed_version": fixed_ver,
            "fix_available": fix_avail,
            "filtered_not_applicable_count": len(skip_ids),
            "unverified_vuln_ids": unk_ids,
            "vuln_ids": aff_ids,
        })
        if aff_ids:
            shown = ", ".join(aff_ids[:4]) + (f" (+{len(aff_ids) - 4} diğer)" if len(aff_ids) > 4 else "")
            fix_note = f" Düzeltme sürümü: Chromium {fixed_ver}." if fixed_ver else ""
            out["matched"].append({
                "package": "brave-bin",
                "installed": brave_ver,
                "chromium_engine_version": brave_chromium_ver,
                "fixed": fixed_ver or "henüz yok",
                "fixed_version": fixed_ver,
                "fix_available": fix_avail,
                "verification_status": "potential_match",
                "verification_label_tr": "Olası eşleşme",
                "source": "osv.dev (Debian vekil · upstream sürüm doğrulamalı v2)",
                "issues": aff_ids,
                "unverified_issues": unk_ids,
                "remediation_tr": (
                    f"`brave-bin` (Chromium {brave_chromium_ver}) sürümü için Debian vekil OSV kayıtlarında "
                    f"{len(aff_ids)} olası eşleşme bulundu ({shown}).{fix_note} ({len(skip_ids)} düzeltilmiş/Linux dışı kayıt elendi; "
                    f"{len(unk_ids)} doğrulanamayan kayıt ayrı tutuluyor.)"
                ),
            })
    except Exception as exc:
        out["available"] = False
        out["coverage_status"] = "unverified"
        out["note_tr"] = f"OSV.dev sorgusuna erişilemedi (yarım/başarısız sorgu güvenli sayılmaz): {exc}"
    return out


def installed_outside_arch() -> dict[str, str]:
    """Installed packages that Arch's own repositories do not carry; {} when pacman cannot tell."""
    try:
        got = subprocess.run(["pacman", "-Q"], capture_output=True, text=True, timeout=4.0, check=False).stdout
        known = subprocess.run(["pacman", "-Slq", "core", "extra", "multilib"], capture_output=True, text=True,
                               timeout=6.0, check=False).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return {}
    names = set(known)
    pairs = (ln.split() for ln in got.splitlines())
    return {p[0]: p[1] for p in pairs if len(p) == 2 and p[0] not in names} if len(names) > 1000 else {}


def refresh_package_coverage(runtime_dir: Path, *, force: bool = False) -> dict[str, Any]:
    """Background audit of packages the Arch tracker does not know (network; minutes for the kernel)."""
    from . import package_coverage as pc
    path = Path(runtime_dir) / pc.FILE_NAME
    installed = installed_outside_arch()
    if not installed or not (force or pc.is_due(path, installed)):
        return {"ok": True, "skipped": True}

    def brave() -> dict[str, Any]:
        exact = _brave_chromium_version(installed["brave-bin"])
        if not exact or not _is_exact_four_part_chromium_version(exact):
            return {
                "status": "unverified",
                "verification_status": "unverified",
                "verification_label_tr": "Doğrulanamadı",
                "open": [],
                "unverified_open": [],
                "fixed_version": "",
                "fix_available": False,
                "reason_tr": "Brave'in içindeki tam 4 parçalı Chromium sürümü kesin belirlenemedi.",
            }
        res = query_osv_for_third_party_packages(installed, timeout_s=30.0, chromium_version=exact)
        if not res.get("positive_control_verified"):
            raise ValueError("kaynak doğrulanamadı")
        if res.get("pagination_incomplete") or not res.get("available"):
            return {
                "status": "unverified",
                "verification_status": "unverified",
                "verification_label_tr": "Doğrulanamadı",
                "open": [],
                "unverified_open": [],
                "fixed_version": "",
                "fix_available": False,
                "reason_tr": str(res.get("note_tr") or "OSV sayfalama tamamlanamadı; doğrulanamadı olarak bırakıldı."),
            }
        checked_row = next((c for c in res.get("checked_packages") or () if c.get("package") == "brave-bin"), {})
        hit = next((m for m in res.get("matched") or () if m.get("package") == "brave-bin"), None)
        ids = list((hit or {}).get("issues") or [])
        unk_ids = list(checked_row.get("unverified_vuln_ids") or [])
        skipped_n = int(checked_row.get("filtered_not_applicable_count") or 0)
        fixed_ver = str((hit or {}).get("fixed_version") or checked_row.get("fixed_version") or "").strip()
        fix_avail = bool((hit or {}).get("fix_available")) if (hit or {}).get("fix_available") is not None else bool(fixed_ver)
        if ids:
            return {
                "status": "affected",
                "verification_status": "potential_match",
                "verification_label_tr": "Olası eşleşme",
                "open": ids,
                "unverified_open": unk_ids,
                "chromium_version": exact,
                "fixed_version": fixed_ver,
                "fix_available": fix_avail,
                "reason_tr": (hit or {}).get("remediation_tr") or f"Brave'in Chromium {exact} sürümünde olası açık kaydı var.",
            }
        if unk_ids:
            shown = ", ".join(unk_ids[:3])
            return {
                "status": "needs_review",
                "verification_status": "potential_match",
                "verification_label_tr": "Olası eşleşme",
                "open": [],
                "unverified_open": unk_ids,
                "chromium_version": exact,
                "fixed_version": "",
                "fix_available": False,
                "reason_tr": (
                    f"Brave (Chromium {exact}) için {len(unk_ids)} kaydın düzeltme sürümü kesinleştirilemedi "
                    f"({shown}); incelenmesi gerekiyor ({skipped_n} eski/Linux dışı kayıt elendi)."
                ),
            }
        return {
            "status": "audited",
            "verification_status": "unaffected",
            "verification_label_tr": "Etkilenmiyor",
            "open": [],
            "unverified_open": [],
            "chromium_version": exact,
            "fixed_version": "",
            "fix_available": False,
            "reason_tr": (
                f"Brave'in Chromium {exact} sürümü için doğrulanmış açık kayıt bulunmadı"
                + (f" ({skipped_n} eski veya Linux dışı kayıt elendi)." if skipped_n else ".")
            ),
        }
    data = pc.refresh(path, installed, brave=brave)
    return {"ok": not data["failed"], "failed": data["failed"], "count": len(data["packages"])}


def _running_kernel_info() -> tuple[str, str]:
    """Return `(running_kernel_package, running_kernel_release)` without privilege."""
    try:
        rel = os.uname().release
    except OSError:
        rel = ""
    pkg = ""
    if rel:
        try:
            pkg = (Path("/usr/lib/modules") / rel / "pkgbase").read_text(encoding="utf-8").strip()
        except OSError:
            pkg = ""
    return pkg, rel


def _running_kernel_is(package: str) -> bool:
    running_pkg, _ = _running_kernel_info()
    return bool(running_pkg and running_pkg == package)


def _apply_package_coverage(
    out: dict[str, Any],
    rows: dict[str, dict[str, Any]],
    *,
    running_kernel_pkg: str | None = None,
    running_kernel_release: str | None = None,
) -> None:
    """Replace the name-based guess with the stored audit; separate standby kernels & needs_review honestly."""
    from .package_coverage import GAP_STATUSES, STATUS_TR, row_verification_status
    from .guardian_alerts import VERIFICATION_STATUS_LABELS_TR, build_vulnerability_plain_card

    if running_kernel_pkg is None or running_kernel_release is None:
        detected_pkg, detected_rel = _running_kernel_info()
        if running_kernel_pkg is None:
            running_kernel_pkg = detected_pkg
        if running_kernel_release is None:
            running_kernel_release = detected_rel

    out["running_kernel_package"] = running_kernel_pkg
    out["running_kernel_release"] = running_kernel_release
    out.setdefault("standby_kernel_vulnerabilities", [])
    out.setdefault("needs_review", [])

    out["untracked_package_details"] = [
        {
            "name": n,
            "version": r["version"],
            "coverage_status": r["status"],
            "status_tr": STATUS_TR.get(r["status"], "Doğrulanamadı"),
            "verification_status": row_verification_status(r, n)[0],
            "verification_label_tr": row_verification_status(r, n)[1],
            "mapped_to": "",
            "reason_tr": r["reason_tr"],
            **({"unverified_open": list(r.get("unverified_open") or [])} if r.get("unverified_open") else {}),
        }
        for n, r in rows.items()
    ]
    gap = sorted((n for n, r in rows.items() if r["status"] in GAP_STATUSES), key=lambda n: (not n.startswith("linux-"), n))
    out["coverage_gap_count"], out["coverage_gap_packages"] = len(gap), gap
    out["extra_audited_count"] = sum(r["status"] in ("audited", "affected", "covered_by") for r in rows.values())
    out["data_only_count"] = sum(r["status"] == "data_only" for r in rows.values())

    for name, row in rows.items():
        status = str(row.get("status") or "")
        unverified_open = list(row.get("unverified_open") or [])
        if status == "needs_review" or (unverified_open and status != "affected"):
            review_item = {
                "package": name,
                "installed": row["version"],
                "fixed": "belirsiz",
                "severity": "Unknown",
                "avg": "OSV inceleme gerekir",
                "issues": unverified_open,
                "unverified_open": unverified_open,
                "type": "application",
                "applicability": "unknown",
                "status": "needs_review",
                "verification_status": "potential_match",
                "verification_label_tr": VERIFICATION_STATUS_LABELS_TR["potential_match"],
                "impact_scope": "active_system",
                "source": "OSV / üretici duyurusu",
                "remediation_tr": row.get("reason_tr") or "Düzeltme sürümü doğrulanamadı; üretici sürüm notlarını inceleyin.",
            }
            review_item.update(build_vulnerability_plain_card(review_item))
            out["needs_review"].append(review_item)
        if status != "affected":
            continue
        kernel = name.startswith("linux-")
        fixable = row.get("fixable") if kernel else row.get("open")
        if not fixable:
            continue  # nothing the owner can install yet: stays in the package detail, not an alarm
        is_running = (bool(running_kernel_pkg) and running_kernel_pkg == name) if kernel else None
        is_standby = bool(kernel and is_running is False)
        impact_scope = "standby_kernel" if is_standby else "active_system"
        v_status, v_label = row_verification_status(row, name)
        fixed_ver = str(row.get("fixed_version") or "").strip()
        fix_avail = bool(row.get("fix_available")) if row.get("fix_available") is not None else bool(fixed_ver)
        entry = {
            "package": name,
            "installed": row["version"],
            "fixed": fixed_ver or ("yeni sürüm" if fix_avail else "henüz yok"),
            "fixed_version": fixed_ver,
            "fix_available": fix_avail,
            # These records carry no agreed severity, so none is invented. A CISA KEV hit still raises it.
            "severity": "Unknown",
            "avg": "kernel.org CVE" if kernel else ("Debian vekil OSV" if v_status == "potential_match" else "OSV / üretici duyurusu"),
            "issues": list(fixable),
            "type": "kernel" if kernel else "application",
            "applicability": "affected",
            "verification_status": v_status,
            "verification_label_tr": v_label,
            "is_running_kernel": is_running,
            "running_kernel_package": running_kernel_pkg,
            "running_kernel_release": running_kernel_release,
            "impact_scope": impact_scope,
            "source": (
                "kernel.org CVE kayıtları (OSV)"
                if kernel else (
                    "Debian vekil OSV (upstream sürüm doğrulamalı)"
                    if v_status == "potential_match" else "OSV ve üretici duyurusu"
                )
            ),
            "remediation_tr": (
                row["reason_tr"]
                + (
                    f" Bu çekirdek kurulu ama şu an çalışmıyor (aktif çekirdek: {running_kernel_pkg or running_kernel_release})."
                    if is_standby else ""
                )
                + " Düzeltme, onaylı tam sistem güncellemesiyle gelir."
            ),
        }
        entry.update(build_vulnerability_plain_card(entry))
        if is_standby:
            out["standby_kernel_vulnerabilities"].append(entry)
        else:
            out["matched"].append(entry)


VULN_UNSUPPORTED_TR = "Paket açığı karşılaştırması yalnız Arch tabanlı dağıtımlarda var; bu bilgisayarın paketleri denetlenmedi."


def check_arch_package_vulnerabilities(
    cache_path: Path,
    *,
    allow_network: bool = True,
    ttl_s: int = 6 * 3600,
    installed_override: dict[str, str] | None = None,
    advisories_override: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Match installed Arch/CachyOS packages against official Arch Security Tracker with exact `vercmp`."""
    # Fast-path memoization when neither /var/lib/pacman/local nor the advisory cache changed
    # (eliminates ~552 vercmp subprocess forks every 5-minute Guardian tick!).
    cache_key: tuple[str, int, int] | None = None
    if installed_override is None and advisories_override is None:
        pac_mtime = _stat_mtime_ns(Path("/var/lib/pacman/local"))
        adv_mtime = _stat_mtime_ns(Path(cache_path))
        if pac_mtime and adv_mtime:
            from .package_coverage import FILE_NAME
            coverage_mtime = _stat_mtime_ns(Path(cache_path).with_name(FILE_NAME))
            cache_key = (f"{Path(cache_path).resolve()}|{coverage_mtime}", pac_mtime, adv_mtime)
            cached = _ARCH_VULN_MEM_CACHE.get(cache_key)
            if cached is not None:
                cached_at, cached_payload = cached
                if (time.time() - cached_at) < min(ttl_s, 1800) and (time.time() - (adv_mtime / 1e9)) < ttl_s:
                    return copy.deepcopy(cached_payload)
    out: dict[str, Any] = {
        "available": False,
        "source": "security.archlinux.org/all.json",
        "installed_count": 0,
        "cachyos_specific_count": 0,
        "arch_tracked_count": 0,
        "mapped_upstream_count": 0,
        "vendor_app_count": 0,
        "other_third_party_count": 0,
        "uncertain_coverage_count": 0,
        "untracked_distro_count": 0,
        "untracked_package_details": [],
        "osv_third_party": {},
        "advisory_age_hours": None,
        "advisory_fresh": False,
        "matched": [],
        "note_tr": "",
    }
    if installed_override is not None:
        installed = dict(installed_override)
    else:
        if not shutil.which("pacman"):
            out["unsupported"] = True
            out["note_tr"] = VULN_UNSUPPORTED_TR
            return out
        try:
            r = subprocess.run(["pacman", "-Q"], capture_output=True, text=True, timeout=4.0, check=False)
            installed = {}
            for ln in r.stdout.splitlines():
                parts = ln.strip().split()
                if len(parts) == 2:
                    installed[parts[0]] = parts[1]
        except Exception as exc:
            out["note_tr"] = f"pacman -Q okunamadı: {exc}"
            return out
    out["installed_count"] = len(installed)
    # The Arch tracker covers packages that exist in Arch's own repositories. CachyOS's optimized rebuilds
    # (pkgrel like "1.1") keep the Arch name and upstream version, so they ARE matched by vercmp; only
    # packages absent from core/extra/multilib (CachyOS-only, AUR, local) are outside its coverage.
    arch_names: set[str] | None = None
    if installed_override is None and shutil.which("pacman"):
        try:
            rs = subprocess.run(["pacman", "-Slq", "core", "extra", "multilib"], capture_output=True, text=True,
                                timeout=6.0, check=False)
            names = {ln.strip() for ln in rs.stdout.splitlines() if ln.strip()}
            arch_names = names if rs.returncode == 0 and len(names) > 1000 else None
        except Exception:
            arch_names = None
    if arch_names is not None:
        cachy_pkgs = sorted(p for p in installed if p not in arch_names)
    else:
        cachy_pkgs = sorted(p for p in installed if "cachyos" in p.lower())

    # Safe upstream source-package mapping for CachyOS kernels (preserves CachyOS patch awareness)
    _UPSTREAM_KERNEL_MAP: dict[str, str] = {
        "linux-cachyos": "linux",
        "linux-cachyos-headers": "linux-headers",
        "linux-cachyos-lts": "linux-lts",
        "linux-cachyos-lts-headers": "linux-lts-headers",
        "linux-cachyos-bore": "linux",
        "linux-cachyos-bore-headers": "linux-headers",
        "linux-cachyos-eevdf": "linux",
        "linux-cachyos-eevdf-headers": "linux-headers",
    }
    _VENDOR_OSV_APPS: dict[str, str] = {
        "brave-bin": "Brave / Chromium güvenlik duyuruları ve OSV/NVD takibi gerektirir (Arch takipçisinde yok).",
        "onlyoffice-bin": "ONLYOFFICE üretici güvenlik duyuruları ve OSV/NVD takibi gerektirir (Arch takipçisinde yok).",
        "google-chrome": "Google Chrome / Chromium üretici duyuruları ve OSV/NVD takibi gerektirir.",
        "visual-studio-code-bin": "Microsoft VS Code üretici duyuruları ve OSV/NVD takibi gerektirir.",
    }
    mapped_upstream: dict[str, str] = {}
    vendor_app_details: list[dict[str, str]] = []
    other_third_party_details: list[dict[str, str]] = []
    untracked_details: list[dict[str, str]] = []
    for pkg in cachy_pkgs:
        ver = str(installed.get(pkg) or "")
        if pkg in _UPSTREAM_KERNEL_MAP:
            mapped_upstream[pkg] = _UPSTREAM_KERNEL_MAP[pkg]
            untracked_details.append({
                "name": pkg,
                "version": ver,
                "coverage_status": "upstream_mapped_partial",
                "mapped_to": _UPSTREAM_KERNEL_MAP[pkg],
                "reason_tr": (
                    f"CachyOS çekirdek paketi; üst kaynak '{_UPSTREAM_KERNEL_MAP[pkg]}' sürüm çizgisiyle kısmi eşleştirilir. "
                    "Dağıtıma özgü CachyOS yamaları ve sürüm farkları nedeniyle tam Arch kapsamıyla özdeş değildir."
                ),
            })
        elif pkg in _VENDOR_OSV_APPS:
            entry = {
                "name": pkg,
                "version": ver,
                "coverage_status": "vendor_or_osv_needed",
                "mapped_to": "",
                "reason_tr": _VENDOR_OSV_APPS[pkg],
            }
            vendor_app_details.append(entry)
            untracked_details.append(entry)
        else:
            is_distro_cfg = pkg.startswith("cachyos-") or any(
                k in pkg for k in ("-theme", "-config", "-settings", "-wallpapers", "-mirrorlist", "-keyring", "plymouth", "limine-", "fish-", "zsh-", "oh-my-zsh", "chwd")
            )
            entry = {
                "name": pkg,
                "version": ver,
                "coverage_status": "distro_config_uncovered" if is_distro_cfg else "uncertain_third_party",
                "mapped_to": "",
                "reason_tr": (
                    "CachyOS dağıtım/yapılandırma/tema paketi; Arch güvenlik takipçisinde karşılığı yok (kayıt olmaması kesin güvenli anlamına gelmez)."
                    if is_distro_cfg else
                    "Üçüncü parti veya özel depo/AUR paketi; güvenilir güvenlik beslemesi yok, kapsam dışı bırakıldı (kayıt olmaması kesin güvenli anlamına gelmez)."
                ),
            }
            untracked_details.append(entry)
            if not is_distro_cfg:
                other_third_party_details.append(entry)

    # Keep arch_tracked_count strictly for native Arch packages; report upstream-mapped CachyOS kernels separately
    # so partial upstream kernel matching is NEVER conflated with full Arch security coverage!
    uncertain_details = vendor_app_details + other_third_party_details
    out["cachyos_specific_count"] = len(cachy_pkgs)
    out["mapped_upstream_count"] = len(mapped_upstream)
    out["vendor_app_count"] = len(vendor_app_details)
    out["other_third_party_count"] = len(other_third_party_details)
    out["uncertain_coverage_count"] = len(uncertain_details)
    out["untracked_distro_count"] = max(0, len(cachy_pkgs) - len(mapped_upstream) - len(uncertain_details))
    out["untracked_packages"] = cachy_pkgs[:60]
    out["untracked_package_details"] = untracked_details[:80]
    out["arch_tracked_count"] = max(0, len(installed) - len(cachy_pkgs))
    coverage_rows: dict[str, dict[str, Any]] = {}
    if installed_override is None and arch_names is not None:
        from . import package_coverage as pc
        coverage_rows = pc.current_rows(Path(cache_path).with_name(pc.FILE_NAME), {p: installed[p] for p in cachy_pkgs})
    else:
        out["osv_third_party"] = query_osv_for_third_party_packages(installed, allow_network=allow_network)

    advisories: list[dict[str, Any]] | None = advisories_override
    if advisories_override is not None:
        out["advisory_age_hours"] = 0.0
        out["advisory_fresh"] = True
    if advisories is None:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_age_s = (time.time() - cache_path.stat().st_mtime) if cache_path.is_file() else 1e9
        use_cache = cache_path.is_file() and cache_age_s < ttl_s
        if use_cache:
            try:
                advisories = json.loads(cache_path.read_text(encoding="utf-8"))
                out["advisory_age_hours"] = round(cache_age_s / 3600.0, 2)
                out["advisory_fresh"] = cache_age_s <= 24 * 3600
            except Exception:
                advisories = None
        if advisories is None and allow_network and os.environ.get("YAVER_SIMULATE_OFFLINE") != "1":
            try:
                req = urllib.request.Request(
                    "https://security.archlinux.org/all.json",
                    headers={"User-Agent": "YaverLinux-Guardian/0.1 (Arch Security Audit)"},
                )
                with urllib.request.urlopen(req, timeout=8.0) as resp:
                    raw = resp.read(12 * 1024 * 1024)
                    advisories = json.loads(raw.decode("utf-8"))
                    if isinstance(advisories, list) and cache_path.parent.is_dir():
                        cache_path.write_text(json.dumps(advisories, ensure_ascii=False), encoding="utf-8")
                        out["advisory_age_hours"] = 0.0
                        out["advisory_fresh"] = True
            except Exception as exc:
                if cache_path.is_file():
                    try:
                        advisories = json.loads(cache_path.read_text(encoding="utf-8"))
                        age_h = round((time.time() - cache_path.stat().st_mtime) / 3600.0, 2)
                        out["advisory_age_hours"] = age_h
                        out["advisory_fresh"] = age_h <= 24.0
                        out["note_tr"] = f"Çevrimdışı önbellekteki Arch kayıtları kullanıldı ({age_h} sa önce)."
                    except Exception:
                        out["note_tr"] = f"Arch güvenlik takipçisine erişilemedi: {exc}"
                else:
                    out["note_tr"] = f"Arch güvenlik takipçisine erişilemedi: {exc}"

    if not isinstance(advisories, list):
        return out

    out["available"] = True
    matched: list[dict[str, Any]] = []
    pending_upstream_review: list[dict[str, Any]] = []
    unaffected_critical: list[dict[str, Any]] = []
    upstream_to_installed: dict[str, list[tuple[str, str]]] = {}
    for c_pkg, u_pkg in mapped_upstream.items():
        if c_pkg in installed:
            upstream_to_installed.setdefault(u_pkg, []).append((c_pkg, installed[c_pkg]))

    def _strip_kernel_pkgrel(v: str) -> str:
        base = str(v or "").split("-", 1)[0]
        for marker in (".arch", ".cachyos", ".lqx", ".zen"):
            if marker in base:
                base = base.split(marker, 1)[0]
        return base

    for adv in advisories:
        if not isinstance(adv, dict):
            continue
        status = str(adv.get("status") or "").strip().lower()
        if status not in ("vulnerable", "fixed", "testing"):
            continue
        pkgs = adv.get("packages") or []
        fixed_ver = str(adv.get("fixed") or "").strip()
        affected_ver = str(adv.get("affected") or "").strip()
        severity = str(adv.get("severity") or "Unknown").strip()
        sev_low = severity.lower()
        adv_name = str(adv.get("name") or "")
        issues = list(adv.get("issues") or [])[:4]
        adv_type = str(adv.get("type") or "")
        any_affected_in_adv = False
        checked_reasons: list[str] = []
        for pkg in pkgs:
            pkg_s = str(pkg)
            candidates: list[tuple[str, str, bool]] = []
            if pkg_s in installed:
                candidates.append((pkg_s, installed[pkg_s], False))
            for c_name, c_ver in upstream_to_installed.get(pkg_s, ()):
                candidates.append((c_name, c_ver, True))
            if not candidates:
                if sev_low == "critical":
                    checked_reasons.append(f"{pkg_s} kurulu değil")
                continue
            for cand_pkg, inst_ver, is_cachy_kernel in candidates:
                cmp_inst = _strip_kernel_pkgrel(inst_ver) if is_cachy_kernel else inst_ver
                cmp_fixed = _strip_kernel_pkgrel(fixed_ver) if (is_cachy_kernel and fixed_ver) else fixed_ver
                cmp_aff = _strip_kernel_pkgrel(affected_ver) if (is_cachy_kernel and affected_ver) else affected_ver
                is_vuln = False
                if cmp_fixed:
                    if _vercmp(cmp_inst, cmp_fixed) < 0:
                        is_vuln = True
                    elif sev_low == "critical":
                        checked_reasons.append(f"{cand_pkg} {inst_ver} >= {fixed_ver} (düzeltilmiş)")
                elif status == "vulnerable":
                    if not cmp_aff or _vercmp(cmp_inst, cmp_aff) <= 0:
                        is_vuln = True
                    else:
                        pending_upstream_review.append({
                            "package": cand_pkg,
                            "installed": inst_ver,
                            "observed_affected": affected_ver,
                            "severity": severity,
                            "avg": adv_name,
                            "issues": issues,
                            "applicability": "unknown",
                            "reason_tr": (
                                f"Arch takipçisinde '{adv_name}' kaydı 'vulnerable' ve düzeltme sürümü girilmemiş "
                                f"(ilk gözlenen: {affected_ver}, kurulu: {inst_ver}); kesin güvenli veya kesin açık "
                                "sayılmadan üst kaynak doğrulaması önerilir."
                            ),
                        })
                if is_vuln:
                    any_affected_in_adv = True
                    cachy_note = (
                        f" (CachyOS çekirdek eşleştirmesi: üst kaynak `{pkg_s}`; CachyOS yama setini doğrulayın.)"
                        if is_cachy_kernel else ""
                    )
                    remediation_tr = (
                        f"Arch/CachyOS güvenliği için kısmi güncelleme yerine onaylı tam sistem güncellemesiyle `{cand_pkg}` paketini {fixed_ver} veya üstüne yükseltin (otomatik kurulum yapılmaz).{cachy_note}"
                        if fixed_ver
                        else f"`{cand_pkg}` için henüz düzeltme sürümü yayınlanmadı; ilgili servisi kısıtlayın veya güncel duyuruyu izleyin.{cachy_note}"
                    )
                    matched.append({
                        "package": cand_pkg,
                        "installed": inst_ver,
                        "fixed": fixed_ver or "henüz yok",
                        "fixed_version": fixed_ver,
                        "fix_available": bool(fixed_ver),
                        "severity": severity,
                        "avg": adv_name,
                        "issues": issues,
                        "type": adv_type,
                        "applicability": "affected",
                        "verification_status": "verified_affected",
                        "verification_label_tr": "Doğrulanmış açık",
                        "mapped_upstream": pkg_s if is_cachy_kernel else "",
                        "remediation_tr": remediation_tr,
                    })
        if sev_low == "critical" and not any_affected_in_adv and checked_reasons:
            reason_joined = "; ".join(checked_reasons[:3])
            is_fixed_here = "(düzeltilmiş)" in reason_joined
            unaffected_critical.append({
                "avg": adv_name,
                "packages": [str(p) for p in pkgs[:4]],
                "severity": severity,
                "issues": issues,
                "type": adv_type,
                "applicability": "unaffected",
                "verification_status": "fixed" if is_fixed_here else "unaffected",
                "verification_label_tr": "Düzeltildi" if is_fixed_here else "Etkilenmiyor",
                "reason_tr": reason_joined,
            })
    rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    matched.sort(key=lambda m: (0 if m.get("cisa_kev_hit") else 1, rank.get(m["severity"].lower(), 4), m["package"]))
    out["total_matched_count"] = len(matched)
    out["matched_truncated"] = len(matched) > 40
    out["matched"] = matched[:40]
    out["standby_kernel_vulnerabilities"] = []
    out["needs_review"] = []
    running_kpkg, running_krel = _running_kernel_info()
    out["running_kernel_package"] = running_kpkg
    out["running_kernel_release"] = running_krel
    # Separate standby kernels and enrich active matched records with 5-question plain cards
    from .guardian_alerts import build_vulnerability_plain_card
    active_matched: list[dict[str, Any]] = []
    for item in out["matched"]:
        pkg_name = str(item.get("package") or "")
        is_kernel = pkg_name.startswith("linux-") and not pkg_name.endswith("-headers")
        if is_kernel and running_kpkg:
            is_running = (pkg_name == running_kpkg)
            item["is_running_kernel"] = is_running
            item["running_kernel_package"] = running_kpkg
            item["running_kernel_release"] = running_krel
            item["impact_scope"] = "active_system" if is_running else "standby_kernel"
        else:
            item.setdefault("impact_scope", "active_system")
        item.update(build_vulnerability_plain_card(item))
        if item.get("impact_scope") == "standby_kernel":
            out["standby_kernel_vulnerabilities"].append(item)
        else:
            active_matched.append(item)
    out["matched"] = active_matched
    out["pending_upstream_review_count"] = len(pending_upstream_review)
    out["pending_upstream_review"] = pending_upstream_review[:40]
    if coverage_rows:
        _apply_package_coverage(
            out,
            coverage_rows,
            running_kernel_pkg=running_kpkg,
            running_kernel_release=running_krel,
        )
    matched = out["matched"]
    out["total_matched_count"] = len(matched)
    out["standby_kernel_count"] = len(out["standby_kernel_vulnerabilities"])
    out["needs_review_count"] = len(out["needs_review"])
    out["unaffected_critical_total"] = len(unaffected_critical)
    out["unaffected_critical"] = unaffected_critical[:20]
    if matched:
        out["applicability"] = "affected"
    elif out["advisory_fresh"]:
        out["applicability"] = "unaffected"
    else:
        out["applicability"] = "unknown"
    if cache_key is not None and out.get("available"):
        # Re-read adv_mtime in case network refresh updated cache_path during this call
        final_key = (cache_key[0], cache_key[1], _stat_mtime_ns(Path(cache_path)))
        _ARCH_VULN_MEM_CACHE.clear()
        _ARCH_VULN_MEM_CACHE[final_key] = (time.time(), copy.deepcopy(out))
    return out


_SECURITY_SENSITIVE_PKG_RE = re.compile(
    r"^(?:linux(?:-|$)|openssl|gnutls|nss|ca-certificates|openssh|sudo|polkit|systemd|glibc|gnupg|gpgme|"
    r"chromium|firefox|brave-bin|curl|libcurl|mesa|xorg|kwin|wayland|dbus|nftables|iptables|wireguard|"
    r"networkmanager|pacman|libarchive|zlib|zstd|xz|expat|libxml2|sqlite|python-orjson|python-cryptography|"
    r"python-urllib3|python-requests|chromium|electron|webkit2gtk|qt6-webengine|sudo-rs|pam|shadow|util-linux)",
    re.I,
)


_PENDING_UPDATES_CACHE_LOCK = threading.Lock()
_PENDING_UPDATES_CACHE: tuple[float, list[dict[str, str]]] = (0.0, [])
_PENDING_UPDATES_INFLIGHT = False
_PENDING_UPDATES_ANSWERED = False


def _broad_scan_done(scan: dict[str, Any]) -> bool:
    """A finished look at the usual places. A stopped scan or one chosen file says nothing about the computer."""
    looked = int(scan.get("scanned_files") or 0) + int(scan.get("cached_skipped") or 0)
    return bool(scan.get("scanned_at_tr")) and not scan.get("cancelled") and not scan.get("custom_paths") and looked > 0


def _pending_updates_known() -> bool:
    """Whether the package manager really answered: an empty list also stands for "could not be read"."""
    with _PENDING_UPDATES_CACHE_LOCK:
        return _PENDING_UPDATES_CACHE[0] > 0.0 and _PENDING_UPDATES_ANSWERED


_APT_LISTS = Path("/var/lib/apt/lists")


def _query_pending_updates() -> list[dict[str, str]] | None:
    """Ask the package manager from its local lists (zero network, zero root). None: it gave no answer."""
    if shutil.which("pacman"):
        cmd, codes, limit = ["pacman", "-Qu"], (0, 1), 2.5  # 1: nothing to update
    elif shutil.which("apt") and any(_APT_LISTS.glob("*_Packages*")):  # without the lists apt answers "nothing to update"
        cmd, codes, limit = ["apt", "list", "--upgradable"], (0,), 20.0
    else:
        return None
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=limit, check=False, env={**os.environ, "LC_ALL": "C"})
    except Exception:
        return None
    if r.returncode not in codes:
        return None
    rows: list[dict[str, str]] = []
    for ln in (r.stdout or "").splitlines():
        if m := re.match(r"^(\S+)\s+(\S+)\s*(?:->|→)\s*(\S+)", ln.strip()):
            rows.append({"name": m.group(1), "old_version": m.group(2), "new_version": m.group(3)})
        elif m := re.match(r"^([^/\s]+)/(\S+)\s+(\S+)\s+\S+\s+\[upgradable from: ([^\]]+)\]", ln.strip()):
            rows.append({"name": m.group(1), "old_version": m.group(4), "new_version": m.group(3), "suite": m.group(2)})
    return rows


def _read_local_pending_updates(*, nonblocking: bool = False, ttl_s: float = 60.0) -> list[dict[str, str]]:
    """Fast, read-only pending update reader with 60s TTL cache and non-blocking GUI mode (zero network, zero root)."""
    global _PENDING_UPDATES_CACHE, _PENDING_UPDATES_INFLIGHT, _PENDING_UPDATES_ANSWERED
    now = time.monotonic()

    def _store(rows: list[dict[str, str]] | None) -> None:
        global _PENDING_UPDATES_CACHE, _PENDING_UPDATES_INFLIGHT, _PENDING_UPDATES_ANSWERED
        with _PENDING_UPDATES_CACHE_LOCK:
            _PENDING_UPDATES_CACHE = (time.monotonic(), list(rows or []))
            _PENDING_UPDATES_ANSWERED = rows is not None
            _PENDING_UPDATES_INFLIGHT = False

    with _PENDING_UPDATES_CACHE_LOCK:
        cached_ts, cached_rows = _PENDING_UPDATES_CACHE
        if cached_ts > 0.0 and (now - cached_ts) < ttl_s:
            return list(cached_rows)
        if nonblocking:
            if not _PENDING_UPDATES_INFLIGHT:
                _PENDING_UPDATES_INFLIGHT = True
                threading.Thread(target=lambda: _store(_query_pending_updates()), name="yaver-pending-updates", daemon=True).start()
            return list(cached_rows)

    rows = _query_pending_updates()
    if rows is None:
        return []
    _store(rows)
    return rows


def classify_pending_security_updates(
    runtime_dir: Path,
    pending_rows: list[Any],
    *,
    running_kernel_pkg: str | None = None,
) -> dict[str, Any]:
    """Read-only cross-reference of pending package updates against local Arch/coverage/extended caches.

    Classifies each pending update into:
    - `confirmed_security_fix`: proven to close a known Arch Advisory, kernel.org/OSV package-coverage, or PyPI OSV fix.
    - `security_sensitive_unverified`: security-sensitive or coverage-gap package without a verified advisory match (never claimed safe or confirmed CVE fix).
    - `regular_update`: ordinary non-security update with no known open security advisory.
    """
    rt = Path(runtime_dir)
    search_dirs = [rt] if rt.name == "actions" else [rt / "actions", rt]

    def _load_first_json(fname: str) -> Any:
        for d in search_dirs:
            p = d / fname
            if p.is_file():
                try:
                    return json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
        return None

    advisories = _load_first_json("arch_advisories_cache.json")
    adv_by_pkg: dict[str, list[dict[str, Any]]] = {}
    if isinstance(advisories, list):
        for adv in advisories:
            if not isinstance(adv, dict):
                continue
            st = str(adv.get("status") or "").strip().lower()
            if st not in ("vulnerable", "fixed", "testing"):
                continue
            for p_name in adv.get("packages") or ():
                adv_by_pkg.setdefault(str(p_name), []).append(adv)

    pkg_cov_raw = _load_first_json("package-coverage.json")
    pkg_cov_map: dict[str, dict[str, Any]] = {}
    if isinstance(pkg_cov_raw, dict) and isinstance(pkg_cov_raw.get("packages"), dict):
        pkg_cov_map = {str(k): v for k, v in pkg_cov_raw["packages"].items() if isinstance(v, dict)}

    ext_cov_raw = _load_first_json("extended-coverage.json")
    py_by_pacman: dict[str, dict[str, Any]] = {}
    if isinstance(ext_cov_raw, dict):
        py_cat = (ext_cov_raw.get("categories") or {}).get("python_deps")
        if isinstance(py_cat, dict):
            for it in py_cat.get("items") or ():
                if not isinstance(it, dict):
                    continue
                pm_pkg = str(it.get("pacman_package") or "").strip()
                if pm_pkg:
                    py_by_pacman[pm_pkg] = it
                nm = str(it.get("name") or "").strip()
                if nm and f"python-{nm}" not in py_by_pacman:
                    py_by_pacman[f"python-{nm}"] = it

    if running_kernel_pkg is None:
        running_kernel_pkg, _ = _running_kernel_info()

    def _norm_row(raw: Any) -> tuple[str, str, str] | None:
        if isinstance(raw, str):
            m = re.match(r"^(\S+)\s+(\S+)\s*(?:->|→)\s*(\S+)", raw.strip())
            if m:
                return m.group(1), m.group(2), m.group(3)
            parts = raw.strip().split()
            return (parts[0], "", "") if parts else None
        if isinstance(raw, dict):
            name = str(raw.get("name") or raw.get("package") or "").strip()
            if not name:
                return None
            old_v = str(raw.get("old_version") or raw.get("old") or raw.get("installed") or raw.get("current") or "").strip()
            new_v = str(raw.get("new_version") or raw.get("new") or raw.get("target") or "").strip()
            return name, old_v, new_v
        return None

    def _strip_k(ver: str) -> str:
        base = str(ver or "").split("-", 1)[0]
        for marker in (".arch", ".cachyos", ".lqx", ".zen"):
            if marker in base:
                base = base.split(marker, 1)[0]
        return base

    confirmed: list[dict[str, Any]] = []
    sensitive: list[dict[str, Any]] = []
    regular: list[dict[str, Any]] = []
    all_items: list[dict[str, Any]] = []

    for raw in pending_rows or ():
        parsed = _norm_row(raw)
        if parsed is None:
            continue
        name, old_v, new_v = parsed
        is_kernel = name.startswith("linux-") and not name.endswith("-headers")
        is_standby_kernel = bool(is_kernel and running_kernel_pkg and name != running_kernel_pkg)
        impact_scope = "standby_kernel" if is_standby_kernel else "active_system"

        matched_ids: list[str] = []
        matched_sources: list[str] = []
        severity = ""
        suite = str(raw.get("suite") or "") if isinstance(raw, dict) else ""

        # 1. Arch Security Tracker cache check
        for adv in adv_by_pkg.get(name, ()):
            fixed_v = str(adv.get("fixed") or "").strip()
            if not fixed_v or not old_v or not new_v:
                continue
            if _vercmp(old_v, fixed_v) < 0 and _vercmp(new_v, fixed_v) >= 0:
                adv_id = str(adv.get("name") or "")
                issues = [str(i) for i in (adv.get("issues") or [])[:4]]
                for ident in ([adv_id] if adv_id else []) + issues:
                    if ident not in matched_ids:
                        matched_ids.append(ident)
                if "Arch Security Tracker" not in matched_sources:
                    matched_sources.append("Arch Security Tracker")
                sev = str(adv.get("severity") or "")
                if sev and (not severity or _SEV_RANK.get(sev.lower(), 0) > _SEV_RANK.get(severity.lower(), 0)):
                    severity = sev

        # 2. package-coverage.json (CachyOS kernel / OSV third-party)
        cov_row = pkg_cov_map.get(name)
        cov_status = str((cov_row or {}).get("status") or "")
        if cov_row and cov_status == "affected":
            fx = str(cov_row.get("fixed_version") or "").strip()
            fixable = list(cov_row.get("fixable") or cov_row.get("open") or [])
            if fixable and fx and new_v:
                cmp_old = _strip_k(old_v) if is_kernel else old_v
                cmp_new = _strip_k(new_v) if is_kernel else new_v
                cmp_fx = _strip_k(fx) if is_kernel else fx
                if (not cmp_old or _vercmp(cmp_old, cmp_fx) < 0) and _vercmp(cmp_new, cmp_fx) >= 0:
                    for ident in fixable[:6]:
                        if str(ident) not in matched_ids:
                            matched_ids.append(str(ident))
                    src = "kernel.org CVE (OSV)" if is_kernel else "OSV / paket kapsamı"
                    if src not in matched_sources:
                        matched_sources.append(src)

        # 3. extended-coverage.json (system-site-packages Python -> pacman_package)
        py_row = py_by_pacman.get(name)
        if py_row and py_row.get("status") == "affected":
            py_fx = str(py_row.get("fixed_version") or "").strip()
            if py_row.get("fix_available") and py_fx and new_v:
                new_up = _normalize_pacman_upstream_version(new_v)
                old_up = _normalize_pacman_upstream_version(old_v) if old_v else ""
                if (not old_up or _vercmp(old_up, py_fx) < 0) and _vercmp(new_up, py_fx) >= 0:
                    for ident in list(py_row.get("issues") or [])[:6]:
                        if str(ident) not in matched_ids:
                            matched_ids.append(str(ident))
                    if "OSV PyPI" not in matched_sources:
                        matched_sources.append("OSV PyPI")

        if matched_ids:
            cls = "confirmed_security_fix"
            label_tr = "Doğrulanmış güvenlik düzeltmesi"
            reason_tr = (
                f"{old_v} → {new_v} güncellemesi bilinen güvenlik kayıtlarını kapatıyor "
                f"({', '.join(matched_ids[:3])})."
                + (" (Yedek çekirdek; şu an çalışmıyor.)" if is_standby_kernel else "")
            )
        elif suite:  # apt names the archive each update comes from
            if any(part.endswith("-security") for part in suite.split(",")):
                cls = "confirmed_security_fix"
                label_tr = "Dağıtımın güvenlik deposundan gelen düzeltme"
                reason_tr = f"{old_v} → {new_v} güncellemesi dağıtımın güvenlik deposunda ({suite}) yayımlandı."
                matched_sources.append("Dağıtım güvenlik deposu")
            else:
                cls = "regular_update"
                label_tr = "Olağan güncelleme"
                reason_tr = f"Güncelleme {suite} deposundan geliyor; güvenlik deposunda yayımlanmamış."
        elif (
            _SECURITY_SENSITIVE_PKG_RE.match(name)
            or cov_status in ("unverified", "advisories_only", "needs_review")
            or (py_row is not None and py_row.get("status") == "affected")
        ):
            cls = "security_sensitive_unverified"
            label_tr = "Güvenlik açısından hassas (CVE düzeltmesi doğrulanmadı)"
            if py_row is not None and py_row.get("status") == "affected" and not py_row.get("fix_available"):
                reason_tr = (
                    f"`{name}` için açık Python OSV kaydı var ancak yeni sürümün ({new_v}) bu kayıtları "
                    "kapattığı doğrulanamadı (kararlı düzeltme sürümü doğrulanmadı)."
                )
            elif cov_status in ("unverified", "advisories_only", "needs_review"):
                reason_tr = (
                    f"`{name}` Arch güvenlik takipçisi dışında (`{cov_status}`); güvenlik düzeltmesi içerip "
                    "içermediği sürüm notlarından doğrulanmalıdır."
                )
            else:
                reason_tr = (
                    f"`{name}` güvenlik açısından hassas bir sistem/ağ/tarayıcı bileşeni; yerel önbellekte "
                    "doğrulanmış CVE eşleşmesi görünmese de öncelikli gözden geçirilmesi önerilir."
                )
        else:
            cls = "regular_update"
            label_tr = "Olağan güncelleme"
            reason_tr = "Yerel güvenlik önbelleklerinde bilinen güvenlik açığı eşleşmesi görünmüyor."

        entry = {
            "name": name,
            "old_version": old_v,
            "new_version": new_v,
            "classification": cls,
            "classification_tr": label_tr,
            "impact_scope": impact_scope,
            "is_standby_kernel": is_standby_kernel,
            "severity": severity,
            "issues": matched_ids[:8],
            "sources": matched_sources,
            "reason_tr": reason_tr,
        }
        all_items.append(entry)
        if cls == "confirmed_security_fix":
            confirmed.append(entry)
        elif cls == "security_sensitive_unverified":
            sensitive.append(entry)
        else:
            regular.append(entry)

    counts = {
        "confirmed_security_fix": len(confirmed),
        "security_sensitive_unverified": len(sensitive),
        "regular_update": len(regular),
    }
    if not all_items:
        summary_tr = "Yerel paket önbelleğinde bekleyen güncelleme görünmüyor."
    else:
        summary_tr = (
            f"{len(all_items)} bekleyen güncelleme sınıflandırıldı: "
            f"{counts['confirmed_security_fix']} doğrulanmış güvenlik düzeltmesi, "
            f"{counts['security_sensitive_unverified']} güvenlik açısından hassas (doğrulanmamış), "
            f"{counts['regular_update']} olağan güncelleme."
        )
    return {
        "available": True,
        "total_pending": len(all_items),
        "counts": counts,
        "confirmed_security_fixes": confirmed,
        "security_sensitive_unverified": sensitive,
        "regular_updates": regular,
        "items": all_items,
        "summary_tr": summary_tr,
    }


def verify_update_closed_vulnerabilities(cache_path: Path, changes: list[dict[str, Any]], *, allow_network: bool = True,
                                         advisories: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Compare the old and the installed versions of updated packages with the official advisories."""
    new = {str(c["name"]): str(c.get("observed") or c.get("new") or "") for c in changes if c.get("observed") or c.get("new")}
    old = {str(c["name"]): str(c["old"]) for c in changes if c.get("old")}
    after = check_arch_package_vulnerabilities(cache_path, allow_network=allow_network, installed_override=new, advisories_override=advisories)
    if not after.get("available") or not after.get("advisory_fresh"):
        return {"checked": False, "closed": [], "open": []}
    before = check_arch_package_vulnerabilities(cache_path, allow_network=False, installed_override=old, advisories_override=advisories)
    still = {(m["avg"], m["package"]) for m in after["matched"]}
    return {"checked": bool(before.get("available")), "open": sorted({m["package"] for m in after["matched"]}),
            "closed": sorted({m["package"] for m in before["matched"] if (m["avg"], m["package"]) not in still})}


def classify_vulnerability_status(vulns: dict[str, Any] | None) -> dict[str, Any]:
    """Distinguish affected, unaffected, and unknown security status honestly."""
    v = vulns if isinstance(vulns, dict) else {}
    available = bool(v.get("available"))
    fresh = bool(v.get("advisory_fresh", False))
    matched = [m for m in (v.get("matched") or []) if isinstance(m, dict)]
    unaffected_crit = [u for u in (v.get("unaffected_critical") or []) if isinstance(u, dict)]
    audited = "coverage_gap_count" in v
    cachy_cnt = int(v.get("coverage_gap_count" if audited else "cachyos_specific_count") or 0)
    age_h = v.get("advisory_age_hours")

    affected_crit = [m for m in matched if str(m.get("severity") or "").lower() == "critical"]
    affected_high = [m for m in matched if str(m.get("severity") or "").lower() == "high"]

    unknown_reasons: list[str] = []
    if not available:
        unknown_reasons.append(str(v.get("note_tr") or "Arch güvenlik duyurularına erişilemedi."))
    elif not fresh:
        age_txt = f" ({age_h:.1f} saat eski)" if isinstance(age_h, (int, float)) else ""
        unknown_reasons.append(f"Güvenlik duyuru önbelleği güncel değil{age_txt}.")
    if cachy_cnt > 0:
        pool = v.get("coverage_gap_packages" if audited else "untracked_packages") or []
        names = [str(n) for n in pool][:8]
        kernels = [n for n in pool if str(n).startswith("linux-")]
        unknown_reasons.append(
            f"{cachy_cnt} paketin güvenliği tam doğrulanamadı" + (f" (ör. {', '.join(names)})" if names else "") + "."
            if audited else
            f"Arch depolarında bulunmayan {cachy_cnt} paket (CachyOS'a özel, AUR veya yerel) Arch Security Tracker "
            f"kapsamında değil" + (f"; çekirdek dâhil: {', '.join(kernels[:3])}" if kernels else "")
            + (f" (ör. {', '.join(names)})" if names else "") + "."
        )

    if affected_crit or affected_high or matched:
        applicability = "affected"
    elif not available or not fresh:
        applicability = "unknown"
    else:
        applicability = "unaffected"

    return {
        "applicability": applicability,
        "available": available,
        "advisory_fresh": fresh,
        "coverage_complete": bool(available and fresh and cachy_cnt == 0),
        "affected_critical": affected_crit,
        "affected_high": affected_high,
        "affected_all": matched,
        "unaffected_critical": unaffected_crit,
        "unknown_reasons": unknown_reasons,
    }


def sample_jarvis_self_pss_mib() -> tuple[float, int]:
    """Measure Yaver's own process tree PSS (MiB) and descendant count."""
    total, count, _breakdown = sample_jarvis_tree_breakdown()
    return total, count


def sample_jarvis_tree_breakdown() -> tuple[float, int, dict[str, Any]]:
    """Yaver process tree PSS split into Yaver's own Python processes ("core") and the AI
    provider / helper processes it started (Codex, Gemini/AGY, Node MCP, browser)."""
    root_pid = os.getpid()
    children_map: dict[int, list[int]] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        try:
            st = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="ignore")
            rp = st.rfind(")")
            if rp == -1:
                continue
            ppid = int(st[rp + 2:].split()[1])
            children_map.setdefault(ppid, []).append(pid)
        except Exception:
            continue
    pids: list[int] = []
    stack = [root_pid]
    seen = set()
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        pids.append(cur)
        stack.extend(children_map.get(cur, []))
    total_kb = 0
    core_kb = 0
    by_name: dict[str, int] = {}
    for pid in pids:
        try:
            pss_kb = 0
            for ln in Path(f"/proc/{pid}/smaps_rollup").read_text(encoding="utf-8", errors="ignore").splitlines():
                if ln.startswith("Pss:"):
                    pss_kb = int(ln.split()[1])
                    break
            total_kb += pss_kb
            name = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="ignore").strip() or "?"
            if pid == root_pid:
                core_kb += pss_kb
            else:
                if name.startswith("python"):
                    from ..diagnostics import _worker_role_from_cmdline
                    name = _worker_role_from_cmdline(pid)
                by_name[name] = by_name.get(name, 0) + pss_kb
        except Exception:
            pass
    helpers = {k: round(v / 1024.0, 1) for k, v in sorted(by_name.items(), key=lambda kv: -kv[1]) if v >= 1024}
    return round(total_kb / 1024.0, 1), len(pids), {"core_mib": round(core_kb / 1024.0, 1), "helpers_mib": dict(list(helpers.items())[:6])}


class GuardianService:
    """Proactive, lightweight local system health & security monitor backed by `tasks.sqlite3`."""

    def __init__(
        self,
        runtime_dir: Path,
        *,
        on_alert: Callable[[dict[str, Any], bool], None] | None = None,
        on_changed: Callable[[], None] | None = None,
        dnd_getter: Callable[[], bool] | None = None,
    ) -> None:
        self.runtime_dir = Path(runtime_dir)
        self.db_path = self.runtime_dir / "tasks.sqlite3"
        self._invalid_thresholds: set[str] = set()
        self.cursor_path = self.runtime_dir / "guardian.cursor"
        self.advisory_cache = self.runtime_dir / "arch_advisories_cache.json"
        self._on_alert = on_alert
        self._on_changed = on_changed
        self._dnd_getter = dnd_getter or (lambda: False)
        self._lock = threading.RLock()
        self._closed = False
        self._last_scan: dict[str, Any] = {}
        self._last_snap: dict[str, Any] = {}
        self._last_alert_ts: dict[str, float] = {}
        self._prev_ssd_io: dict[str, Any] | None = None
        self._prev_cpu_times: tuple[float, float] | None = None
        self._authorized_smart_cache: dict[str, Any] | None = None
        self._smart_cache: dict[str, Any] | None = None
        self._smart_cache_ts: float = 0.0
        self._failed_svc_cache: dict[str, list[str]] | None = None
        self._failed_svc_cache_ts: float = 0.0
        self._config_cache: dict[str, Any] | None = None
        self._config_cache_sig: tuple[int, int, int, int] | None = None
        self._closed_issues: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}
        self._last_baseline_write_ts: float = 0.0
        self._last_baseline_sig: tuple[Any, ...] | None = None
        self._wal_initialized: bool = False
        self._privileged_smart_fn: Callable[[], dict[str, Any]] | None = None
        self._learning_profiler = None
        self._hw_profile_cache: dict[str, str] | None = None
        self._realtime_monitor = None
        self._last_security_investigation: dict[str, Any] = {}
        self._last_malware_scan: dict[str, Any] = {}
        self._scan_cancel_event: threading.Event | None = None
        self._scan_progress: dict[str, Any] = {"running": False, "mode": "", "scanned": 0, "total": 0, "current": ""}
        self._on_security_update_progress: Callable[[dict[str, Any]], None] | None = None
        self._security_update_progress: dict[str, Any] = {
            "running": False, "completed": 0, "total": 6, "stage_tr": "",
            "succeeded": [], "failed": [], "skipped": [], "status": "", "summary_tr": "", "finished_at_tr": "",
        }
        self._last_remediation: dict[str, Any] = {}
        self._remediations: list[dict[str, Any]] = []
        from .guardian_feeds import GuardianFeedManager
        from .guardian_notifications import GuardianNotificationTracker
        feed_base = self.runtime_dir.parent if self.runtime_dir.name == "actions" else self.runtime_dir
        self.feed_manager = GuardianFeedManager(feed_base)
        self.notification_tracker = GuardianNotificationTracker(self.runtime_dir)
        self.scan_cache_path = feed_base / "guardian-scan-cache.sqlite3"
        self._init_schema()

    def start_realtime(self, *, extra_watches: list[dict[str, Any]] | None = None, force_local: bool = False) -> bool:
        """Start lightweight unprivileged real-time inotify + /proc/network security monitor.

        Core security monitoring (password stores, system integrity, persistence, network, processes)
        runs independently of real-time antivirus file/download scanning (`antivirus_realtime_enabled`).
        """
        from .guardian_daemon import is_daemon_holding_lock
        from .realtime_guardian import RealtimeGuardianMonitor
        cfg = self.get_config()
        av_rt_on = bool(cfg.get("antivirus_realtime_enabled", False))
        with self._lock:
            if not force_local and extra_watches is None and is_daemon_holding_lock(self.runtime_dir):
                return True
            if self._realtime_monitor is not None and self._realtime_monitor.is_running():
                self._realtime_monitor.set_antivirus_realtime_enabled(av_rt_on)
                return True
            self._realtime_monitor = RealtimeGuardianMonitor(
                on_finding=self.ingest_realtime_finding,
                managed_ledger_fn=lambda: load_yaver_managed_files(self.runtime_dir),
                extra_watches=extra_watches,
                enable_antivirus_realtime=av_rt_on,
                scan_cache_path=self.scan_cache_path,
                access_state_file=self.runtime_dir / "guardian-access.last",
                permission_checker=self.has_active_permission,
                feed_manager=self.feed_manager,
            )
            ok = self._realtime_monitor.start()
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return ok

    def close(self) -> None:
        """Final shutdown: stop live monitoring; a scan still running in the background finishes without touching
        the profile again (no directory or database is re-created after the owner's process let it go)."""
        self._closed = True
        self.stop_realtime()

    def stop_realtime(self) -> None:
        with self._lock:
            mon = self._realtime_monitor
            self._realtime_monitor = None
        if mon is not None:
            mon.stop()
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass

    def realtime_status(self) -> dict[str, Any]:
        with self._lock:
            mon = self._realtime_monitor
        if mon is None:
            from .guardian_daemon import is_daemon_holding_lock, read_daemon_heartbeat
            cfg = self.get_config()
            if is_daemon_holding_lock(self.runtime_dir):
                hb = read_daemon_heartbeat(self.runtime_dir)
                av_on = bool(hb.get("antivirus_realtime_enabled", cfg.get("antivirus_realtime_enabled", False)))
                av_alive = bool(hb.get("antivirus_worker_alive", av_on))
                return {
                    "active": bool(hb.get("active", cfg.get("realtime_enabled", True))),
                    "via_daemon": True,
                    "engine": "Guardian arka plan hizmeti (kesintisiz inotify + fanotify)",
                    "antivirus_realtime_enabled": av_on,
                    "antivirus_worker_alive": av_alive,
                    "antivirus_watched_paths": int(hb.get("antivirus_watched_paths") or (3 if av_on else 0)),
                    "privileged_fanotify_available": False,
                    "access_monitor": {},
                    "watched_paths": int(hb.get("watched_paths") or 0),
                    "watched_categories": {
                        "password_store": 1, "browser_cookies": 1, "sensitive_system": 1, "persistence": 1,
                        "downloads": 1 if av_on else 0, "ransomware_watch": 1 if av_on else 0,
                    },
                    "events_seen": int(hb.get("events_seen") or 0),
                    "legitimate_ignored": 0,
                    "alerts_emitted": int(hb.get("alerts_emitted") or 0),
                    "error": "",
                }
            return {
                "active": False,
                "via_daemon": False,
                "engine": "Linux inotify + /proc süreç/ağ izleyicisi",
                "antivirus_realtime_enabled": bool(cfg.get("antivirus_realtime_enabled", False)),
                "antivirus_worker_alive": False,
                "antivirus_watched_paths": 0,
                "privileged_fanotify_available": False,
                "access_monitor": {},
                "watched_paths": 0,
                "watched_categories": {
                    "password_store": 0, "browser_cookies": 0, "sensitive_system": 0, "persistence": 0,
                    "downloads": 0, "ransomware_watch": 0,
                },
                "events_seen": 0,
                "legitimate_ignored": 0,
                "alerts_emitted": 0,
                "error": "",
            }
        return mon.status()

    def ingest_realtime_finding(self, finding: dict[str, Any]) -> dict[str, Any]:
        """Process a real-time security finding through lifecycle, persistence, KDE notification & optional voice."""
        if self._closed:
            return dict(finding)
        f = dict(finding)
        ev = f.get("evidence") if isinstance(f.get("evidence"), dict) else {}
        # Never trust arbitrary external filenames/cmdlines to skip alerts; only explicit internal test flag
        if ev.get("test_event") is True:
            return {**f, "ignored_test_artifact": True}
        # Respect active scoped user permissions (canonical path + verified SHA-256 + scope)
        from .guardian_alerts import extract_issue_actor_and_scope
        actor = extract_issue_actor_and_scope(f)
        if actor["exe_clean"] and self.has_active_permission(actor["exe_clean"], actor["scope"]):
            return {**f, "suppressed_by_permission": True}
        cfg = self.get_config()
        is_crit = f.get("severity") == "critical" or bool(f.get("immediate_action_needed"))
        if is_crit and cfg.get("notify_spoken_critical"):
            f["notify_spoken"] = True
        now_ts = _iso_to_ts(f.get("created_at"))
        in_game = bool(detect_active_workload().get("gaming"))
        in_dnd = bool(self._dnd_getter()) if callable(self._dnd_getter) else False
        notify, resolved = self._apply_lifecycle([f], {}, now_ts=now_ts, cfg=cfg, resolve_prefix="__realtime_never__")
        self._deliver(notify, resolved, now_ts=now_ts, in_game=in_game, in_dnd=in_dnd)
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return f

    def run_security_investigation(self) -> dict[str, Any]:
        """Run on-demand read-only process/network/persistence investigation and cache summary."""
        from .security_investigation import investigate
        res = investigate()
        self._last_security_investigation = res
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return res

    def bind_privileged_smart_inspector(self, fn: Callable[[], dict[str, Any]]) -> None:
        """Bind existing Polkit-gated `system_ops.inspect_privileged_hardware_info(target='smart_nvme')`."""
        self._privileged_smart_fn = fn

    def bind_learning_profiler(self, profiler: Any) -> None:
        """Bind Phase 6 GuardianBehaviorProfiler (read-only/passive workload baselines; NEVER weakens security)."""
        self._learning_profiler = profiler

    def request_authorized_smart_inspection(self) -> dict[str, Any]:
        """Explicit user-triggered optional SMART inspection via existing Polkit helper (NEVER unattended)."""
        if not callable(self._privileged_smart_fn):
            return {
                "ok": False,
                "error": "Yetkili Guardian SMART denetimi bu oturuma bağlı değil; salt okunur NVMe sıcaklık ve disk kapasitesi izlenmeye devam ediyor.",
            }
        res = self._privileged_smart_fn()
        if isinstance(res, dict) and res.get("ok"):
            cached = dict(res)
            cached["measured_at_epoch"] = int(time.time())
            if not cached.get("devices") and isinstance(cached.get("nvme_health"), dict):
                nv = cached["nvme_health"]
                cached["devices"] = [{
                    "device": str(cached.get("device") or "NVMe"),
                    "model": str(cached.get("model_name") or ""),
                    "passed": bool(cached.get("smart_passed", True)),
                    "critical_warning": nv.get("critical_warning", 0),
                    "percentage_used": nv.get("percentage_used"),
                    "available_spare": nv.get("available_spare"),
                    "available_spare_threshold": nv.get("available_spare_threshold"),
                    "temperature_c": nv.get("temperature"),
                    "power_on_hours": nv.get("power_on_hours"),
                    "power_cycles": nv.get("power_cycles"),
                    "media_errors": nv.get("media_errors", 0),
                    "num_err_log_entries": nv.get("num_err_log_entries"),
                    "warning_temp_time": nv.get("warning_temp_time"),
                    "critical_temp_time": nv.get("critical_temp_time"),
                    "unsafe_shutdowns": nv.get("unsafe_shutdowns"),
                    "data_units_written": nv.get("data_units_written"),
                    "measured_at_epoch": cached["measured_at_epoch"],
                    "source": "polkit_smartctl",
                }]
            self._authorized_smart_cache = cached
        return res if isinstance(res, dict) else {"ok": False, "error": "SMART yanıtı alınamadı."}

    def _db_file_sig(self) -> tuple[int, int, int, int]:
        try:
            st_db = self.db_path.stat()
            a, b = int(st_db.st_mtime_ns), int(st_db.st_size)
        except OSError:
            a, b = 0, 0
        wal = Path(f"{self.db_path}-wal")
        try:
            st_wal = wal.stat()
            c, d = int(st_wal.st_mtime_ns), int(st_wal.st_size)
        except OSError:
            c, d = 0, 0
        return (a, b, c, d)

    def _connect(self):
        if self._closed:
            raise RuntimeError("Guardian kapatıldı; veritabanı yeniden açılmaz.")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._keep_db_private()
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        if not self._wal_initialized:
            conn.execute("PRAGMA journal_mode=WAL")
            self._wal_initialized = True
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA busy_timeout=5000")
        return closing(conn)

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS guardian_config (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS guardian_findings (
                    id TEXT PRIMARY KEY,
                    rule_id TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    component TEXT NOT NULL,
                    title_tr TEXT NOT NULL,
                    measurements_tr TEXT NOT NULL,
                    evidence_json TEXT NOT NULL DEFAULT '{}',
                    possible_cause_tr TEXT NOT NULL DEFAULT '',
                    confidence TEXT NOT NULL DEFAULT 'yüksek',
                    recommended_action_tr TEXT NOT NULL DEFAULT '',
                    immediate_action_needed INTEGER NOT NULL DEFAULT 0,
                    notified INTEGER NOT NULL DEFAULT 0,
                    deferred_reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_guardian_findings_time ON guardian_findings(created_at DESC);

                CREATE TABLE IF NOT EXISTS guardian_issues (
                    key TEXT PRIMARY KEY,
                    rule_id TEXT NOT NULL,
                    domain TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    component TEXT NOT NULL DEFAULT '',
                    title_tr TEXT NOT NULL,
                    measurements_tr TEXT NOT NULL DEFAULT '',
                    evidence_json TEXT NOT NULL DEFAULT '{}',
                    possible_cause_tr TEXT NOT NULL DEFAULT '',
                    confidence TEXT NOT NULL DEFAULT '',
                    recommended_action_tr TEXT NOT NULL DEFAULT '',
                    finding_class TEXT NOT NULL DEFAULT 'suspected',
                    status TEXT NOT NULL DEFAULT 'active',
                    first_seen TEXT NOT NULL,
                    last_seen TEXT NOT NULL,
                    resolved_at TEXT NOT NULL DEFAULT '',
                    acknowledged_at TEXT NOT NULL DEFAULT '',
                    acknowledged_severity TEXT NOT NULL DEFAULT '',
                    occurrences INTEGER NOT NULL DEFAULT 1,
                    notified_severity TEXT NOT NULL DEFAULT '',
                    last_notified_at REAL NOT NULL DEFAULT 0,
                    deferred_reason TEXT NOT NULL DEFAULT '',
                    resolution_tr TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_guardian_issues_status ON guardian_issues(status, last_seen DESC);

                CREATE TABLE IF NOT EXISTS guardian_baselines (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    recorded_at TEXT NOT NULL,
                    cpu_pct REAL,
                    ram_avail_pct REAL,
                    cpu_temp_c REAL,
                    gpu_edge_c REAL,
                    jarvis_pss_mib REAL,
                    public_ports_json TEXT NOT NULL DEFAULT '[]',
                    persistence_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS guardian_permissions (
                    id TEXT PRIMARY KEY,
                    app_name TEXT NOT NULL,
                    exe_path TEXT NOT NULL,
                    exe_sha256 TEXT NOT NULL DEFAULT '',
                    package_name TEXT NOT NULL DEFAULT '',
                    scope TEXT NOT NULL,
                    grant_type TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL DEFAULT '',
                    revoked_at TEXT NOT NULL DEFAULT '',
                    reason_tr TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_guardian_permissions_lookup
                    ON guardian_permissions(status, exe_path, scope);

                CREATE TABLE IF NOT EXISTS guardian_deleted_history (
                    key TEXT PRIMARY KEY,
                    deleted_at TEXT NOT NULL
                );
            """)

    def get_state(self, key: str, default: Any = None) -> Any:
        """Read persistent JSON state from `guardian_config`."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT value_json FROM guardian_config WHERE key = ?",
                (str(key),),
            ).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value_json"])
        except Exception:
            return default

    def set_state(self, key: str, value: Any) -> None:
        """Persist JSON state into `guardian_config`."""
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO guardian_config(key, value_json) VALUES (?, ?)",
                (str(key), json.dumps(value, ensure_ascii=False)),
            )

    def get_config(self) -> dict[str, Any]:
        with self._lock:
            sig = self._db_file_sig()
            if self._config_cache is not None and self._config_cache_sig == sig:
                return json.loads(json.dumps(self._config_cache))
            cfg: dict[str, Any] = {
                "enabled": True,
                "realtime_enabled": True,
                # New installs default to OFF for realtime AV file/download scanning; existing installs preserve preference below.
                "antivirus_realtime_enabled": False,
                "notify_spoken_critical": False,
                "interval_seconds": 300,
                "quick_scan_schedule": dict(DEFAULT_QUICK_SCAN_SCHEDULE),
                "full_scan_schedule": dict(DEFAULT_FULL_SCAN_SCHEDULE),
                "thresholds": dict(DEFAULT_GUARDIAN_THRESHOLDS),
                "custom_thresholds": [],
                "custom_rules": [],
            }
            seen_keys: set[str] = set()
            invalid_thresholds: set[str] = set()
            with self._connect() as conn:
                for row in conn.execute("SELECT key, value_json FROM guardian_config").fetchall():
                    key = str(row["key"])
                    seen_keys.add(key)
                    try:
                        val = json.loads(row["value_json"])
                    except Exception:
                        continue
                    if key == "thresholds" and isinstance(val, dict):
                        # Eski sürümün kaydettiği geçersiz eşik (NaN, -5, 99999) uyarıyı susturmasın: varsayılan kalır.
                        checked = {k: valid_threshold(k, v) for k, v in val.items() if k in DEFAULT_GUARDIAN_THRESHOLDS}
                        cfg["thresholds"].update({k: v for k, v in checked.items() if v is not None})
                        invalid_thresholds = {k for k, v in checked.items() if v is None}
                    elif key == "custom_rules" and isinstance(val, list):
                        cfg["custom_rules"] = val
                    elif key == "custom_thresholds" and isinstance(val, list):
                        cfg["custom_thresholds"] = [str(x) for x in val]
                    elif key == "quick_scan_schedule":
                        cfg["quick_scan_schedule"] = _normalize_scan_schedule(
                            val, DEFAULT_QUICK_SCAN_SCHEDULE, set(_QUICK_FREQ_SECONDS.keys())
                        )
                    elif key == "full_scan_schedule":
                        cfg["full_scan_schedule"] = _normalize_scan_schedule(
                            val, DEFAULT_FULL_SCAN_SCHEDULE, set(_FULL_FREQ_SECONDS.keys())
                        )
                    else:
                        cfg[key] = val
            cfg["custom_thresholds"] = [k for k in cfg["custom_thresholds"] if k not in invalid_thresholds]
            self._invalid_thresholds = invalid_thresholds
            # Preserve existing owner preference on upgrade: if `realtime_enabled` was previously saved
            # before `antivirus_realtime_enabled` existed, inherit that existing preference; fresh installs stay False.
            if "antivirus_realtime_enabled" not in seen_keys and "realtime_enabled" in seen_keys:
                cfg["antivirus_realtime_enabled"] = bool(cfg.get("realtime_enabled", False))
            self._config_cache = cfg
            self._config_cache_sig = self._db_file_sig()
            return json.loads(json.dumps(cfg))

    def config_warnings(self) -> list[str]:
        """Eski sürümün kaydettiği geçersiz eşikler; kullanıcı uyarının neden değiştiğini bilsin."""
        try:
            cfg = self.get_config()
        except sqlite3.Error:
            return []
        out = [f"Muhafız: {THRESHOLD_LABELS_TR.get(k, k)} için kayıtlı değer geçersizdi, varsayılan "
               f"{DEFAULT_GUARDIAN_THRESHOLDS[k]:g} kullanılıyor." for k in sorted(self._invalid_thresholds)]
        out += [f"Muhafız: «{r.get('title') or 'adsız'}» kuralının eşiği geçersiz olduğu için kural çalışmıyor; "
                "kuralı düzenleyin ya da silip yeniden ekleyin."
                for r in cfg["custom_rules"] if isinstance(r, dict) and r.get("enabled", True)
                and (finite_number(r.get("threshold", 0.0)) is None
                     or (r.get("recovery_threshold") is not None and finite_number(r["recovery_threshold"]) is None))]
        return out

    def heal_thresholds(self) -> None:
        """Bildirilen geçersiz eşiğin yerine varsayılanı kaydeder; aynı uyarı her açılışta yinelenmesin."""
        if self._invalid_thresholds:
            try:
                self.update_config({"thresholds": {}})
            except sqlite3.Error:
                pass

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_config()
        changed_keys: list[str] = []
        if "enabled" in patch:
            nv = bool(patch["enabled"])
            if cur.get("enabled") != nv or "enabled" in patch:
                cur["enabled"] = nv
                changed_keys.append("enabled")
        if "realtime_enabled" in patch:
            nv = bool(patch["realtime_enabled"])
            cur["realtime_enabled"] = nv
            changed_keys.append("realtime_enabled")
        if "antivirus_realtime_enabled" in patch:
            nv = bool(patch["antivirus_realtime_enabled"])
            cur["antivirus_realtime_enabled"] = nv
            changed_keys.append("antivirus_realtime_enabled")
        if "notify_spoken_critical" in patch:
            cur["notify_spoken_critical"] = bool(patch["notify_spoken_critical"])
            changed_keys.append("notify_spoken_critical")
        if "interval_seconds" in patch:
            cur["interval_seconds"] = max(60, min(3600, int(patch["interval_seconds"])))
            changed_keys.append("interval_seconds")
        if "quick_scan_schedule" in patch and isinstance(patch["quick_scan_schedule"], dict):
            cur["quick_scan_schedule"] = _normalize_scan_schedule(
                {**cur.get("quick_scan_schedule", DEFAULT_QUICK_SCAN_SCHEDULE), **patch["quick_scan_schedule"]},
                DEFAULT_QUICK_SCAN_SCHEDULE,
                set(_QUICK_FREQ_SECONDS.keys()),
            )
            changed_keys.append("quick_scan_schedule")
        if "full_scan_schedule" in patch and isinstance(patch["full_scan_schedule"], dict):
            cur["full_scan_schedule"] = _normalize_scan_schedule(
                {**cur.get("full_scan_schedule", DEFAULT_FULL_SCAN_SCHEDULE), **patch["full_scan_schedule"]},
                DEFAULT_FULL_SCAN_SCHEDULE,
                set(_FULL_FREQ_SECONDS.keys()),
            )
            changed_keys.append("full_scan_schedule")
        if "thresholds" in patch and isinstance(patch["thresholds"], dict):
            custom_set = set(cur.get("custom_thresholds") or [])
            for k, v in patch["thresholds"].items():
                if k in DEFAULT_GUARDIAN_THRESHOLDS:
                    checked = valid_threshold(k, v)
                    if checked is None:
                        low, high = threshold_range(k)
                        raise ValueError(f"{THRESHOLD_LABELS_TR.get(k, k)} {low:g} ile {high:g} arasında bir sayı olmalı.")
                    cur["thresholds"][k] = checked
                    custom_set.add(k)
            cur["custom_thresholds"] = sorted(custom_set)
            changed_keys.extend(["thresholds", "custom_thresholds"])
        if "custom_rules" in patch and isinstance(patch["custom_rules"], list):
            cur["custom_rules"] = list(patch["custom_rules"])[:32]
            changed_keys.append("custom_rules")
        unique_keys = list(dict.fromkeys(changed_keys))
        if unique_keys:
            with self._lock, self._connect() as conn:
                conn.execute("BEGIN")
                try:
                    for k in unique_keys:
                        conn.execute(
                            "INSERT OR REPLACE INTO guardian_config(key, value_json) VALUES (?, ?)",
                            (k, json.dumps(cur[k], ensure_ascii=False)),
                        )
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
                self._config_cache = None
                self._config_cache_sig = None
        if "realtime_enabled" in patch or "enabled" in patch:
            if cur.get("enabled") and cur.get("realtime_enabled"):
                self.start_realtime()
            else:
                self.stop_realtime()
            try:
                self.feed_manager.record_self_integrity(config_snapshot=self._security_config_snapshot())
            except Exception:
                pass
        elif "antivirus_realtime_enabled" in patch:
            with self._lock:
                mon = self._realtime_monitor
            if mon is not None and mon.is_running():
                mon.set_antivirus_realtime_enabled(bool(cur.get("antivirus_realtime_enabled", False)))
            try:
                self.feed_manager.record_self_integrity(config_snapshot=self._security_config_snapshot())
            except Exception:
                pass
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return cur

    def add_custom_rule(
        self,
        *,
        title: str,
        metric: str,
        op: str = ">=",
        threshold: float,
        severity: str = "high",
        notify_desktop: bool = True,
        notify_spoken: bool = False,
        enable_guardian: bool = True,
        sustained_seconds: int = 0,
        sample_interval_seconds: int | None = None,
        recovery_threshold: float | None = None,
        cooldown_seconds: int = 600,
    ) -> dict[str, Any]:
        """Persist a custom proactive monitoring rule (with sustained duration, sampling, recovery, and cooldown) in Guardian config."""
        valid_metrics = CUSTOM_RULE_METRICS
        m_key = str(metric or "").strip().lower()
        if m_key == "gpu_temp_c":
            m_key = "gpu_edge_c"
        elif m_key == "disk_percent":
            m_key = "disk_root_pct"
        if m_key not in valid_metrics:
            raise ValueError(f"Desteklenmeyen izleme metriği: {metric}")
        clean_op = str(op or ">=").strip()
        if clean_op not in (">=", ">", "<=", "<", "=="):
            clean_op = ">="
        clean_sev = str(severity or "high").strip().lower()
        if clean_sev not in ("critical", "high", "medium", "low"):
            clean_sev = "high"
        sust_s = max(0, min(86400, int(sustained_seconds or 0)))
        if sample_interval_seconds is None:
            samp_s = 15 if sust_s >= 60 else 30
        else:
            samp_s = max(10, min(3600, int(sample_interval_seconds)))
        cd_s = max(30, min(86400, int(cooldown_seconds or 600)))
        limit = finite_number(threshold)
        rec_thr = finite_number(recovery_threshold) if recovery_threshold is not None else None
        if limit is None or (recovery_threshold is not None and rec_thr is None):
            raise ValueError("Kural eşiği bir sayı olmalı.")
        cur = self.get_config()
        rules = list(cur.get("custom_rules") or [])
        rule = {
            "id": f"rule-{uuid.uuid4().hex[:8]}",
            "title": " ".join(str(title or f"{valid_metrics[m_key][0]} {clean_op} {threshold}{valid_metrics[m_key][1]}").split())[:140],
            "metric": m_key,
            "metric_label_tr": valid_metrics[m_key][0],
            "unit": valid_metrics[m_key][1],
            "op": clean_op,
            "threshold": limit,
            "sustained_seconds": sust_s,
            "sample_interval_seconds": samp_s,
            "recovery_threshold": rec_thr,
            "cooldown_seconds": cd_s,
            "severity": clean_sev,
            "notify_desktop": bool(notify_desktop),
            "notify_spoken": bool(notify_spoken),
            "enabled": True,
            "created_at": _now_utc_iso(),
        }
        # Replace existing rule with same metric+op+title to avoid duplicates
        rules = [r for r in rules if not (r.get("metric") == m_key and r.get("op") == clean_op and r.get("title") == rule["title"])]
        rules.append(rule)
        patch: dict[str, Any] = {"custom_rules": rules}
        if enable_guardian:
            patch["enabled"] = True
        self.update_config(patch)
        return rule

    def _load_rule_state(self) -> dict[str, dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT value_json FROM guardian_config WHERE key = 'custom_rule_state'").fetchone()
            if not row:
                return {}
            try:
                parsed = json.loads(row["value_json"])
                return parsed if isinstance(parsed, dict) else {}
            except Exception:
                return {}

    def _save_rule_state(self, state: dict[str, dict[str, Any]]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO guardian_config(key, value_json) VALUES('custom_rule_state', ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                (json.dumps(state, ensure_ascii=False),),
            )
            conn.commit()

    def evaluate_custom_rules(
        self,
        metric_values: dict[str, float | None],
        *,
        now_ts: float | None = None,
    ) -> list[dict[str, Any]]:
        """Evaluate persisted custom rules with sustained duration, recovery hysteresis, and persisted cooldowns."""
        cur_ts = float(now_ts if now_ts is not None else time.time())
        cfg_rules = list((self.get_config().get("custom_rules") or []))
        if not cfg_rules:
            return []
        state = self._load_rule_state()
        state_dirty = False
        triggered_findings: list[dict[str, Any]] = []

        for rule in cfg_rules:
            if not isinstance(rule, dict) or not rule.get("enabled", True):
                continue
            rid = str(rule.get("id") or "")
            m_key = str(rule.get("metric") or "")
            obs = metric_values.get(m_key)
            if obs is None or not rid:
                continue
            obs_f = float(obs)
            thr_val = finite_number(rule.get("threshold", 0.0))
            if thr_val is None:
                continue  # config_warnings() kullanıcıya bildirir; tek bozuk kural öbürlerini durdurmasın
            op = str(rule.get("op") or ">=")
            sust_s = max(0, int(rule.get("sustained_seconds") or 0))
            cd_s = max(30, int(rule.get("cooldown_seconds") or 600))
            rec_thr_raw = rule.get("recovery_threshold")
            rec_thr = float(rec_thr_raw) if rec_thr_raw is not None else thr_val

            matched = (
                (obs_f >= thr_val) if op == ">=" else
                (obs_f > thr_val) if op == ">" else
                (obs_f <= thr_val) if op == "<=" else
                (obs_f < thr_val) if op == "<" else
                (abs(obs_f - thr_val) < 1e-6)
            )
            recovered = (
                (obs_f < rec_thr) if op in (">=", ">") else
                (obs_f > rec_thr) if op in ("<=", "<") else
                (not matched)
            )

            st = dict(state.get(rid) or {})
            breach_start = float(st.get("breach_started_at") or 0.0)
            last_notified = float(st.get("last_notified_at") or 0.0)
            consec = int(st.get("consecutive_breaches") or 0)
            active_alert = bool(st.get("active_alert", False))

            if matched:
                if breach_start <= 0.0:
                    breach_start = cur_ts
                    consec = 1
                else:
                    consec += 1
                elapsed = max(0.0, cur_ts - breach_start)
                st.update({
                    "breach_started_at": breach_start,
                    "last_sample_at": cur_ts,
                    "last_value": round(obs_f, 2),
                    "consecutive_breaches": consec,
                })
                state[rid] = st
                state_dirty = True

                if elapsed >= sust_s:
                    cooldown_ok = (last_notified <= 0.0) or ((cur_ts - last_notified) >= cd_s)
                    sev = str(rule.get("severity") or "high")
                    unit = str(rule.get("unit") or "")
                    lbl = str(rule.get("metric_label_tr") or m_key)
                    dur_note = f" ({int(elapsed)} sn kesintisiz)" if sust_s > 0 else ""
                    finding = {
                        "id": f"grd-{uuid.uuid4().hex[:10]}",
                        "rule_id": f"custom_{rid}",
                        "custom_rule_id": rid,
                        "domain": "health",
                        "severity": sev,
                        "component": "Özel İzleme Kuralı",
                        "category": "Özel İzleme Kuralı",
                        "possible_cause_tr": "Kullanıcı tarafından tanımlanan izleme kuralının eşiği aşıldı.",
                        "created_at": datetime.fromtimestamp(cur_ts, timezone.utc).isoformat(),
                        "title_tr": str(rule.get("title") or f"{lbl} eşiği aşıldı"),
                        "measurements_tr": f"{lbl}: {obs_f:.1f}{unit} (Kural: {op} {thr_val:g}{unit}{dur_note})",
                        "evidence": {
                            "metric": m_key,
                            "observed": round(obs_f, 2),
                            "op": op,
                            "threshold": thr_val,
                            "sustained_seconds": sust_s,
                            "elapsed_seconds": round(elapsed, 1),
                            "consecutive_breaches": consec,
                            "cooldown_seconds": cd_s,
                        },
                        "cause_tr": "Kullanıcı tarafından tanımlanan proaktif Guardian izleme kuralı tetiklendi.",
                        "confidence": "yüksek",
                        "recommended_action_tr": "İlgili donanım/sistem kaynağını kontrol edin.",
                        "immediate_action_needed": sev == "critical",
                        "finding_class": "confirmed",
                        "notify_spoken": bool(rule.get("notify_spoken", False)),
                        "notify_desktop": bool(rule.get("notify_desktop", True)),
                        "cooldown_seconds": cd_s,
                        "cooldown_ok": cooldown_ok,
                    }
                    triggered_findings.append(finding)
                    if cooldown_ok:
                        st["active_alert"] = True
                        st["last_notified_at"] = cur_ts
                        state[rid] = st
                        state_dirty = True
            elif recovered:
                if breach_start > 0.0 or active_alert or consec > 0:
                    st.update({
                        "breach_started_at": 0.0,
                        "last_sample_at": cur_ts,
                        "last_value": round(obs_f, 2),
                        "consecutive_breaches": 0,
                        "active_alert": False,
                    })
                    state[rid] = st
                    state_dirty = True
            else:
                # Hysteresis band between recovery_threshold and threshold: keep breach state without resetting
                st["last_sample_at"] = cur_ts
                st["last_value"] = round(obs_f, 2)
                state[rid] = st
                state_dirty = True

        if state_dirty:
            self._save_rule_state(state)
        return triggered_findings

    def run_quick_rule_check(
        self,
        *,
        metrics: dict[str, float | None] | None = None,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Lightweight local-only custom rule evaluation (zero AI calls, no full journal/vuln scan)."""
        cfg = self.get_config()
        if not cfg.get("enabled") or not (cfg.get("custom_rules") or []):
            return {"ok": True, "checked": 0, "triggered": []}
        if metrics is None:
            qm = self.collect_quick_metrics()
            metrics = {
                "cpu_temp_c": qm.get("cpu_temp_c"),
                "gpu_edge_c": qm.get("gpu_edge_c"),
                "nvme_temp_c": qm.get("nvme_temp_c"),
                "cpu_percent": qm.get("cpu_percent"),
                "ram_percent": qm.get("ram_percent"),
                "ram_avail_pct": qm.get("ram_avail_pct"),
                "disk_root_pct": qm.get("disk_percent"),
            }
        cur_ts = float(now_ts if now_ts is not None else time.time())
        self._metric_values = dict(metrics)
        triggered = self.evaluate_custom_rules(metrics, now_ts=cur_ts)
        in_game = bool(detect_active_workload().get("gaming"))
        in_dnd = bool(self._dnd_getter()) if callable(self._dnd_getter) else False
        notify, resolved = self._apply_lifecycle(triggered, {}, now_ts=cur_ts, cfg=cfg, resolve_prefix="custom_")
        self._deliver(notify, resolved, now_ts=cur_ts, in_game=in_game, in_dnd=in_dnd)
        if (notify or resolved) and callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return {
            "ok": True,
            "checked": len(cfg.get("custom_rules") or []),
            "triggered": triggered,
            "notified": [f for f, _kind in notify if f.get("notified")],
        }

    def remove_custom_rule(self, rule_id: str) -> bool:
        cur = self.get_config()
        rules = list(cur.get("custom_rules") or [])
        new_rules = [r for r in rules if str(r.get("id") or "") != str(rule_id or "")]
        if len(new_rules) == len(rules):
            return False
        self.update_config({"custom_rules": new_rules})
        return True

    def update_custom_rule(self, rule_id: str, changes: dict[str, Any]) -> bool:
        """Edit or enable/disable a custom rule. Unknown metrics/operators are refused."""
        rules = list(self.get_config().get("custom_rules") or [])
        idx = next((i for i, r in enumerate(rules) if str(r.get("id") or "") == str(rule_id or "")), -1)
        if idx < 0 or not isinstance(changes, dict):
            return False
        rule = dict(rules[idx])
        try:
            if "metric" in changes:
                m_key = str(changes["metric"] or "").strip().lower()
                m_key = {"gpu_temp_c": "gpu_edge_c", "disk_percent": "disk_root_pct"}.get(m_key, m_key)
                if m_key not in CUSTOM_RULE_METRICS:
                    return False
                rule["metric"] = m_key
                rule["metric_label_tr"], rule["unit"] = CUSTOM_RULE_METRICS[m_key]
            if "op" in changes:
                if str(changes["op"]) not in (">=", ">", "<=", "<", "=="):
                    return False
                rule["op"] = str(changes["op"])
            if "severity" in changes:
                if str(changes["severity"]).lower() not in _SEV_RANK:
                    return False
                rule["severity"] = str(changes["severity"]).lower()
            if "title" in changes:
                title = " ".join(str(changes["title"] or "").split())[:140]
                if not title:
                    return False
                rule["title"] = title
            if "threshold" in changes:
                rule["threshold"] = finite_number(changes["threshold"])
                if rule["threshold"] is None:
                    return False
            if "recovery_threshold" in changes:
                rv = changes["recovery_threshold"]
                rule["recovery_threshold"] = None if rv in (None, "") else finite_number(rv)
                if rv not in (None, "") and rule["recovery_threshold"] is None:
                    return False
            if "sustained_seconds" in changes:
                rule["sustained_seconds"] = max(0, min(86400, int(changes["sustained_seconds"])))
            if "sample_interval_seconds" in changes:
                rule["sample_interval_seconds"] = max(10, min(3600, int(changes["sample_interval_seconds"])))
            if "cooldown_seconds" in changes:
                rule["cooldown_seconds"] = max(30, min(86400, int(changes["cooldown_seconds"])))
            for flag in ("enabled", "notify_desktop", "notify_spoken"):
                if flag in changes:
                    rule[flag] = bool(changes[flag])
        except (TypeError, ValueError):
            return False
        rule["updated_at"] = _now_utc_iso()
        rules[idx] = rule
        self.update_config({"custom_rules": rules})
        if not rule.get("enabled", True):
            # A paused rule restarts its sustained-duration window when re-enabled.
            state = self._load_rule_state()
            if state.pop(str(rule_id), None) is not None:
                self._save_rule_state(state)
        return True

    def _cpu_percent_since_last_sample(self) -> float:
        """Average CPU use since the previous Guardian sample (quick check or full scan).

        A 50-100 ms point sample says little about a "sustained for N seconds" rule and reads
        0.0 on a briefly idle desktop. Without a previous sample one short real measurement is taken.
        """
        cur = psutil.cpu_times()
        idle = float(cur.idle) + float(getattr(cur, "iowait", 0.0) or 0.0)
        total = sum(float(getattr(cur, f, 0.0) or 0.0) for f in
                    ("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal"))
        with self._lock:
            prev = self._prev_cpu_times
            self._prev_cpu_times = (total, idle)
        if prev is not None:
            d_total = total - prev[0]
            d_idle = idle - prev[1]
            if d_total > 0:
                return round(max(0.0, min(100.0, (d_total - d_idle) * 100.0 / d_total)), 1)
        return round(float(psutil.cpu_percent(interval=0.25)), 1)

    def collect_quick_metrics(self) -> dict[str, float]:
        vm = psutil.virtual_memory()
        from ..telemetry import system_root
        disk = psutil.disk_usage(system_root())
        temps = read_sensors_temps()
        psi = read_linux_psi()
        out = {
            "cpu_percent": self._cpu_percent_since_last_sample(),
            "ram_percent": float(vm.percent),
            "ram_avail_pct": round((vm.available / vm.total) * 100.0, 1) if vm.total else 100.0,
            "disk_percent": float(disk.percent),
            "psi_cpu_some_avg60": float((psi.get("cpu") or {}).get("some_avg60", 0.0)),
            "psi_mem_full_avg60": float((psi.get("memory") or {}).get("full_avg60", 0.0)),
            "psi_io_full_avg60": float((psi.get("io") or {}).get("full_avg60", 0.0)),
        }
        if temps.get("cpu_c") is not None:
            out["cpu_temp_c"] = float(temps["cpu_c"])
        if temps.get("gpu_edge_c") is not None:
            out["gpu_temp_c"] = float(temps["gpu_edge_c"])
        return out

    def collect_snapshot(
        self,
        *,
        include_vulnerabilities: bool = True,
        allow_network: bool = True,
        force_smart: bool = False,
    ) -> dict[str, Any]:
        vm = psutil.virtual_memory()
        swap = psutil.swap_memory()
        from ..telemetry import system_root
        disk = psutil.disk_usage(system_root())
        psi = read_linux_psi()
        temps = read_sensors_temps()
        if self._hw_profile_cache is None:
            self._hw_profile_cache = read_hardware_profile()
        hw_profile = dict(self._hw_profile_cache)
        hw_thresholds = derive_hardware_thresholds(temps, hw_profile.get("cpu_model", ""))
        gpu = read_gpu_vram_usage()
        now_wall = time.time()
        if self._smart_cache is None and not force_smart:
            persisted = self.get_state("smart_cache")
            if isinstance(persisted, dict) and isinstance(persisted.get("data"), dict):
                self._smart_cache = dict(persisted["data"])
                self._smart_cache_ts = float(persisted.get("ts") or 0.0)
        if force_smart or self._smart_cache is None or (now_wall - self._smart_cache_ts) >= SMART_CHECK_INTERVAL_S:
            smart = read_smart_status()
            self._smart_cache = dict(smart)
            self._smart_cache_ts = now_wall
            try:
                self.set_state("smart_cache", {"ts": now_wall, "data": smart})
            except sqlite3.Error:
                pass
        else:
            smart = dict(self._smart_cache)
            if self._smart_cache_ts and not smart.get("measured_at_epoch"):
                smart["measured_at_epoch"] = int(self._smart_cache_ts)
        if not smart.get("available") and isinstance(self._authorized_smart_cache, dict):
            smart = {
                "available": True,
                "udisks_available": bool(smart.get("udisks_available")),
                "privileged_required": False,
                "authorized_via_helper": True,
                "measured_at_epoch": self._authorized_smart_cache.get("measured_at_epoch"),
                "devices": list(self._authorized_smart_cache.get("devices") or []),
                "udisks_drives": list(smart.get("udisks_drives") or []),
                "note_tr": "Yetkili Polkit Guardian SMART denetiminden alınan doğrulanmış özet aktif.",
            }
        ssd_io = read_ssd_io_stat()
        ssd_latency_ms: float | None = None
        # Latency is a delta between two scans: say why it is missing instead of a bare "unmeasured".
        ssd_latency_state = "unavailable"
        if ssd_io.get("available"):
            ssd_latency_state = "first_sample"
        if ssd_io.get("available") and self._prev_ssd_io and self._prev_ssd_io.get("device") == ssd_io.get("device"):
            d_ops = max(0, (ssd_io["reads"] - self._prev_ssd_io["reads"]) + (ssd_io["writes"] - self._prev_ssd_io["writes"]))
            d_ms = max(0, (ssd_io["read_ms"] - self._prev_ssd_io["read_ms"]) + (ssd_io["write_ms"] - self._prev_ssd_io["write_ms"]))
            if d_ops > 0:
                ssd_latency_ms = round(d_ms / float(d_ops), 2)
                ssd_latency_state = "measured"
            else:
                ssd_latency_state = "no_io"
        if ssd_io.get("available"):
            self._prev_ssd_io = ssd_io
        workload = detect_active_workload()
        failed_svc = read_failed_services()
        listeners = read_listening_ports()
        journal = read_incremental_journal(self.cursor_path)
        persistence = read_persistence_and_integrity_metadata()
        jarvis_pss, jarvis_procs, jarvis_breakdown = sample_jarvis_tree_breakdown()
        if include_vulnerabilities:
            vulns = check_arch_package_vulnerabilities(self.advisory_cache, allow_network=allow_network)
        elif isinstance(self._last_snap.get("vulnerabilities"), dict) and self._last_snap["vulnerabilities"].get("available"):
            vulns = dict(self._last_snap["vulnerabilities"])
        else:
            # After a restart there is no in-memory result yet: match against the local advisory cache only
            # (no network) instead of reporting the source as unreachable.
            vulns = check_arch_package_vulnerabilities(self.advisory_cache, allow_network=False)
            if not vulns.get("available") and not vulns.get("note_tr"):
                vulns["note_tr"] = "Hızlı taramada ağ kullanılmadı ve yerel duyuru önbelleği yok; tam taramada ölçülür."
        top_procs: list[dict[str, Any]] = []
        try:
            proc_rows: list[tuple[float, float, int, str]] = []
            for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info"]):
                try:
                    info = p.info
                    mem_mib = round((info["memory_info"].rss if info.get("memory_info") else 0) / (1024 * 1024), 1)
                    cpu_p = float(info.get("cpu_percent") or 0.0)
                    name = str(info.get("name") or "").strip()
                    if name and (mem_mib >= 20.0 or cpu_p >= 0.5):
                        proc_rows.append((cpu_p, mem_mib, int(info.get("pid") or 0), name))
                except (psutil.NoSuchProcess, psutil.AccessDenied, KeyError, TypeError):
                    continue
            proc_rows.sort(key=lambda r: (r[0] * 4.0 + r[1] / 64.0), reverse=True)
            for cpu_p, mem_mib, pid_v, pname in proc_rows[:6]:
                top_procs.append({"name": pname[:48], "pid": pid_v, "cpu_pct": round(cpu_p, 1), "ram_mib": mem_mib})
        except Exception:
            pass
        return {
            "collected_at": _now_utc_iso(),
            "cpu_percent": self._cpu_percent_since_last_sample(),
            "ram_total_gib": round(vm.total / (1024 ** 3), 2),
            "ram_used_gib": round((vm.total - vm.available) / (1024 ** 3), 2),
            "ram_available_gib": round(vm.available / (1024 ** 3), 2),
            "ram_avail_pct": round((vm.available / vm.total) * 100.0, 1) if vm.total else 100.0,
            "ram_cached_gib": round(getattr(vm, "cached", 0) / (1024 ** 3), 2),
            "swap_percent": round(float(swap.percent), 1),
            "disk_root_pct": round(float(disk.percent), 1),
            "disk_root_total_gib": round(disk.total / (1024 ** 3), 1),
            "disk_root_used_gib": round(disk.used / (1024 ** 3), 1),
            "disk_root_free_gib": round(disk.free / (1024 ** 3), 1),
            "top_processes": top_procs,
            "psi": psi,
            "temps": temps,
            "hw_profile": hw_profile,
            "hw_thresholds": hw_thresholds,
            "gpu": gpu,
            "smart": smart,
            "ssd_io": ssd_io,
            "ssd_latency_ms": ssd_latency_ms,
            "ssd_latency_state": ssd_latency_state,
            "workload": workload,
            "failed_services": failed_svc,
            "listeners": listeners,
            "journal": journal,
            "persistence": persistence,
            "jarvis_pss_mib": jarvis_pss,
            "jarvis_procs": jarvis_procs,
            "jarvis_pss_breakdown": jarvis_breakdown,
            "vulnerabilities": vulns,
        }

    def _read_recent_metric_history(self, limit: int = 24) -> dict[str, list[float]]:
        """Return ONLY genuine persisted telemetry samples from guardian_baselines (never fabricated)."""
        out: dict[str, list[float]] = {
            "cpu_temp_c": [],
            "gpu_edge_c": [],
            "cpu_pct": [],
            "ram_used_pct": [],
        }
        try:
            with self._lock, self._connect() as conn:
                rows = conn.execute(
                    "SELECT cpu_pct, ram_avail_pct, cpu_temp_c, gpu_edge_c FROM guardian_baselines ORDER BY id DESC LIMIT ?",
                    (max(2, min(60, int(limit))),),
                ).fetchall()
            for r in reversed(rows):
                if isinstance(r["cpu_temp_c"], (int, float)):
                    out["cpu_temp_c"].append(round(float(r["cpu_temp_c"]), 1))
                if isinstance(r["gpu_edge_c"], (int, float)):
                    out["gpu_edge_c"].append(round(float(r["gpu_edge_c"]), 1))
                if isinstance(r["cpu_pct"], (int, float)):
                    out["cpu_pct"].append(round(float(r["cpu_pct"]), 1))
                if isinstance(r["ram_avail_pct"], (int, float)):
                    out["ram_used_pct"].append(round(max(0.0, min(100.0, 100.0 - float(r["ram_avail_pct"]))), 1))
        except Exception:
            pass
        return out

    def _get_previous_baseline(self) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM guardian_baselines ORDER BY id DESC LIMIT 1").fetchone()
            if not row:
                return None
            d = dict(row)
            try:
                d["public_ports"] = json.loads(d.pop("public_ports_json") or "[]")
            except Exception:
                d["public_ports"] = []
            try:
                d["persistence"] = json.loads(d.pop("persistence_json") or "{}")
            except Exception:
                d["persistence"] = {}
            return d

    def _save_baseline(self, snap: dict[str, Any]) -> None:
        public_ports = sorted({int(x["port"]) for x in (snap.get("listeners") or []) if x.get("public")})
        pers_json = json.dumps(snap.get("persistence") or {}, ensure_ascii=False, sort_keys=True)
        ports_json = json.dumps(public_ports)
        now_m = time.monotonic()
        sig = (ports_json, hashlib.sha256(pers_json.encode("utf-8")).hexdigest()[:16])
        # Reduce SSD writes: skip writing a redundant baseline row if <15 min elapsed and security state unchanged
        if self._last_baseline_sig == sig and (now_m - self._last_baseline_write_ts) < 900.0:
            return
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN")
            try:
                conn.execute(
                    """
                    INSERT INTO guardian_baselines (
                        recorded_at, cpu_pct, ram_avail_pct, cpu_temp_c, gpu_edge_c,
                        jarvis_pss_mib, public_ports_json, persistence_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snap.get("collected_at") or _now_utc_iso(),
                        snap.get("cpu_percent"),
                        snap.get("ram_avail_pct"),
                        (snap.get("temps") or {}).get("cpu_c"),
                        (snap.get("temps") or {}).get("gpu_edge_c"),
                        snap.get("jarvis_pss_mib"),
                        ports_json,
                        pers_json,
                    ),
                )
                cnt = conn.execute("SELECT COUNT(*) FROM guardian_baselines").fetchone()[0]
                if cnt > 150:
                    conn.execute(
                        "DELETE FROM guardian_baselines WHERE id NOT IN (SELECT id FROM guardian_baselines ORDER BY id DESC LIMIT 120)"
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        self._last_baseline_write_ts = now_m
        self._last_baseline_sig = sig

    def _realtime_reported_persistence_paths(self) -> set[str]:
        """Exact targets of real-time start-up events recorded in the last 24 hours (any status)."""
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        out: set[str] = set()
        try:
            with self._lock, self._connect() as conn:
                rows = conn.execute(
                    "SELECT evidence_json FROM guardian_issues WHERE rule_id='realtime_persistence_event' AND last_seen>=?",
                    (cutoff,),
                ).fetchall()
            for (raw,) in rows:
                try:
                    target = str((json.loads(raw or "{}") or {}).get("target") or "")
                except (TypeError, ValueError):
                    continue
                if target:
                    out.add(target)
        except Exception:
            return set()
        return out

    def _evaluate_persistence(self, prev_pers: dict[str, Any], cur_pers: dict[str, Any], add: Callable[..., None]) -> None:
        """Persistence and sensitive-file changes against the previous baseline (names, digests of
        unit files and stat metadata only; secret contents are never read)."""
        def new_items(key: str) -> list[str]:
            if key not in prev_pers:  # older baseline without this list: no comparison yet
                return []
            return sorted(set(cur_pers.get(key) or []) - set(prev_pers.get(key) or []))

        ledger = load_yaver_managed_files(self.runtime_dir)
        prev_hashes = prev_pers.get("user_unit_hashes") or {}
        cur_hashes = cur_pers.get("user_unit_hashes") or {}
        unit_paths = cur_pers.get("user_unit_paths") or {}
        unit_dir = Path.home() / ".config" / "systemd" / "user"
        candidates = new_items("user_systemd_units") + sorted(
            n for n, h in cur_hashes.items() if h and prev_hashes.get(n) and prev_hashes[n] != h)
        own: list[str] = []
        tampered: list[str] = []
        foreign_units: list[str] = []
        for name in dict.fromkeys(candidates):
            path = str(unit_paths.get(name) or unit_dir / name)
            digest = str(cur_hashes.get(name) or "")
            recorded = ledger.get(path)
            if recorded and digest and recorded == digest:
                own.append(name)  # exactly the content Yaver wrote
            elif not recorded and _is_jarvis_rendered_unit(Path(path)):
                own.append(name)  # byte-identical to Yaver' own template for the profile it names (another profile wrote it)
            elif recorded:
                tampered.append(name)  # Yaver wrote this file; its content has since changed
            else:
                foreign_units.append(name)
        if tampered:
            add(
                "yaver_managed_file_modified", "high", "Oturum Kalıcılığı",
                "Yaver'in oluşturduğu başlangıç birimi dışarıdan değiştirilmiş",
                f"Değişen birim: {', '.join(tampered)} (içerik özeti Yaver'in yazdığıyla eşleşmiyor)",
                {"units": tampered},
                "Dosya elle düzenlenmiş veya başka bir program Yaver'in birimine komut eklemiş olabilir.",
                "orta",
                "`systemctl --user cat <birim>` ile içeriği inceleyin; tanımıyorsanız Yaver'de zamanlanmış görevleri kapatıp açarak birimi yeniden yazdırın.",
                False,
            )
        new_auto = new_items("autostart_files")
        auto_hashes = cur_pers.get("autostart_hashes") or {}
        auto_dir = Path.home() / ".config" / "autostart"
        new_auto = [n for n in new_auto if not (auto_hashes.get(n) and ledger.get(str(auto_dir / n)) == auto_hashes.get(n))]
        sys_auto = new_items("system_autostart_files")
        sys_units = new_items("system_units")
        try:
            from .guardian_access_client import UNIT_NAME as _ACCESS_UNIT, UNIT_PATH as _ACCESS_PATH, is_installed_access_unit
            if _ACCESS_UNIT in sys_units and is_installed_access_unit(_ACCESS_PATH):
                sys_units = [n for n in sys_units if n != _ACCESS_UNIT]
                own.append(_ACCESS_UNIT)  # Owner-approved helper, byte-identical to the installer's unit.
        except Exception:
            pass
        local_units = new_items("user_units_local")
        # The real-time monitor already raised (or the owner already handled) a card for these exact paths;
        # the periodic baseline diff must not open a second card for the same file.
        seen_rt = self._realtime_reported_persistence_paths()
        if seen_rt:
            def _not_seen(items: list[str], base: Path, paths: dict[str, Any] | None = None) -> list[str]:
                return [n for n in items if str((paths or {}).get(n) or base / n) not in seen_rt]
            new_auto = _not_seen(new_auto, auto_dir)
            foreign_units = _not_seen(foreign_units, unit_dir, unit_paths)
            local_units = _not_seen(local_units, Path.home() / ".local" / "share" / "systemd" / "user")
            sys_auto = _not_seen(sys_auto, Path("/etc/xdg/autostart"))
            sys_units = _not_seen(sys_units, Path("/etc/systemd/system"))
        if new_auto or foreign_units or sys_auto or sys_units or local_units:
            parts = []
            for label, items in (("Kullanıcı autostart", new_auto), ("Kullanıcı systemd birimi", foreign_units),
                                 ("Kullanıcı birimi (~/.local)", local_units), ("Sistem autostart", sys_auto),
                                 ("Sistem birimi (/etc)", sys_units)):
                if items:
                    parts.append(f"{label}: {', '.join(items[:6])}{' …' if len(items) > 6 else ''}")
            add(
                "persistence_changed", "medium", "Oturum Kalıcılığı",
                "Yeni veya değişmiş başlangıç öğesi",
                " · ".join(parts),
                {"new_autostart": new_auto, "user_units": foreign_units, "user_units_local": local_units,
                 "system_autostart": sys_auto, "system_units": sys_units, "jarvis_owned_ignored": own},
                "Yeni kurulan bir uygulama veya paket başlangıca kendini eklemiş olabilir; bilinmeyen bir öğe kalıcılık girişimi de olabilir.",
                "düşük",
                "Öğeyi siz veya kurduğunuz bir uygulama eklediyse 'Doğruladım' ile kapatın; tanımıyorsanız dosyanın içeriğini ve sahibini inceleyin.",
                False,
            )

        prev_meta = prev_pers.get("sensitive_metadata") or {}
        cur_meta = cur_pers.get("sensitive_metadata") or {}
        changes: list[dict[str, Any]] = []
        for key, cur in cur_meta.items():
            prev = prev_meta.get(key)
            if not isinstance(prev, dict) or not isinstance(cur, dict):
                continue
            if prev.get("privileged_required") or cur.get("privileged_required"):
                continue
            if prev.get("exists") is None or cur.get("exists") is None:
                continue
            # A field the previous baseline never recorded (older Yaver) is a schema addition, not a change.
            diff = {f: [prev.get(f), cur.get(f)] for f in ("exists", "size", "mtime", "mode", "uid")
                    if f in prev and prev.get(f) is not None and prev.get(f) != cur.get(f)}
            if diff:
                changes.append({"key": key, "label_tr": _SENSITIVE_LABELS_TR.get(key, key), "fields": diff,
                                "path": dict(_SENSITIVE_PATHS).get(key, "")})
        # System accounts appended by a pacman transaction (systemd-sysusers) are verified exactly and kept in the
        # event history only; anything that does not verify stays an alert below.
        from .package_account_verify import ACCOUNT_KEYS, verify_account_file_changes
        acct = [c for c in changes if c["key"] in ACCOUNT_KEYS]
        if acct:
            verdict = verify_account_file_changes(acct)
            if verdict.get("verified"):
                self._record_verified_normal(
                    "sensitive_file_changed:package_accounts", "sensitive_file_changed", "Hassas Dosyalar",
                    "Paket kurulumu sistem hesabı ekledi",
                    " · ".join(f"{c['label_tr']}: {c['fields']['size'][0]}→{c['fields']['size'][1]} bayt" for c in acct),
                    {"changes": acct, "packages": verdict["packages"], "accounts": verdict["accounts"], "content_read": False},
                    verdict["reason_tr"],
                )
                changes = [c for c in changes if c["key"] not in ACCOUNT_KEYS]
        if changes:
            high_keys = {"ssh_authorized_keys", "ssh_authorized_keys2", "etc_sudoers", "etc_sudoers_d", "etc_ld_so_preload"}
            # An account-file change that failed package verification is not a routine edit.
            high_keys |= set(ACCOUNT_KEYS)
            sev = "high" if any(c["key"] in high_keys for c in changes) else "medium"

            def _desc(c: dict[str, Any]) -> str:
                f = c["fields"]
                bits = []
                if "exists" in f:
                    bits.append("oluşturuldu" if f["exists"][1] else "silindi")
                if "size" in f and "exists" not in f:
                    bits.append(f"boyut {f['size'][0]}→{f['size'][1]} bayt")
                if "mode" in f and "exists" not in f:
                    bits.append(f"izin {f['mode'][0]}→{f['mode'][1]}")
                if "uid" in f and "exists" not in f:
                    bits.append("sahibi değişti")
                if "mtime" in f and len(bits) == 0:
                    bits.append("değiştirilme zamanı güncellendi")
                return f"{c['key']} ({c['label_tr']}): {', '.join(bits)}"

            add(
                "sensitive_file_changed", sev, "Hassas Dosyalar",
                "Hassas dosyalarda değişiklik algılandı",
                " · ".join(_desc(c) for c in changes[:6]),
                {"changes": changes[:12], "content_read": False},
                "Yalnız dosya metaverisi (boyut, zaman, izin, sahip) karşılaştırıldı; içerik okunmadı. Kendi düzenlemeniz, paket kurulumu (ör. yeni sistem kullanıcısı) veya yetkisiz bir değişiklik olabilir.",
                "düşük",
                "Değişikliği siz veya bir güncelleme yaptıysa 'Doğruladım' ile kapatın; tanımıyorsanız dosyayı kendiniz inceleyin.",
                sev == "high",
            )

    def evaluate_snapshot(
        self,
        snap: dict[str, Any],
        *,
        thresholds: dict[str, float] | None = None,
        prev_baseline: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Pure, deterministic evaluation of a host or simulated telemetry snapshot."""
        thr = dict(DEFAULT_GUARDIAN_THRESHOLDS)
        if thresholds:
            thr.update(thresholds)
        findings: list[dict[str, Any]] = []
        wl = snap.get("workload") or {}
        heavy_wl = bool(wl.get("heavy_legitimate"))
        wl_note = f" (aktif iş yükü: {', '.join(wl.get('processes') or [])})" if heavy_wl else ""

        def add(
            rule_id: str, severity: str, component: str, title: str,
            measurements: str, evidence: dict[str, Any], cause: str,
            confidence: str, action: str, immediate: bool,
        ) -> None:
            findings.append({
                "id": f"grd-{uuid.uuid4().hex[:10]}",
                "rule_id": rule_id,
                "domain": rule_domain(rule_id),
                "severity": severity,
                "component": component,
                "title_tr": title,
                "measurements_tr": measurements,
                "evidence": evidence,
                "possible_cause_tr": cause,
                "confidence": confidence,
                "recommended_action_tr": action,
                "immediate_action_needed": bool(immediate),
                "created_at": snap.get("collected_at") or _now_utc_iso(),
            })

        # 1. Linux PSI sustained pressure (distinguishes real stalls from normal caching/gaming)
        psi = snap.get("psi") or {}
        mem_full = float((psi.get("memory") or {}).get("full_avg60", 0.0))
        io_full = float((psi.get("io") or {}).get("full_avg60", 0.0))
        cpu_some = float((psi.get("cpu") or {}).get("some_avg60", 0.0))
        if mem_full >= thr["psi_mem_full_avg60_warn"]:
            sev = "critical" if mem_full >= thr["psi_mem_full_avg60_warn"] * 2.5 else "high"
            add(
                "psi_memory_pressure", sev, "Bellek (PSI)",
                "Sürekli bellek baskısı (Linux PSI) algılandı",
                f"memory full avg60={mem_full:.1f}%, kullanılabilir RAM=%{snap.get('ram_avail_pct', 0):.1f}",
                {"psi_memory": psi.get("memory"), "ram_avail_pct": snap.get("ram_avail_pct")},
                "Yüksek bellek tüketimi veya takas (swap) sıkışması nedeniyle görevler bellek bekliyor.",
                "yüksek",
                "En çok bellek tüketen uygulamaları kontrol edin; gerekirse kullanılmayan sekmeleri/süreçleri kapatın.",
                sev == "critical",
            )
        if io_full >= thr["psi_io_full_avg60_warn"] and not heavy_wl:
            add(
                "psi_io_pressure", "medium", "Disk G/Ç (PSI)",
                "Sürekli disk G/Ç gecikmesi (PSI)",
                f"io full avg60={io_full:.1f}%",
                {"psi_io": psi.get("io")},
                "Yoğun disk okuma/yazma veya yavaşlayan depolama tepkisi.",
                "orta",
                "Arka plan disk işlemlerini ve NVMe/disk sağlığını inceleyin.",
                False,
            )
        if cpu_some >= thr["psi_cpu_some_avg60_warn"] and not heavy_wl:
            add(
                "psi_cpu_pressure", "medium", "İşlemci (PSI)",
                "Sürekli işlemci kuyruk baskısı",
                f"cpu some avg60={cpu_some:.1f}%, CPU=%{snap.get('cpu_percent', 0):.1f}",
                {"psi_cpu": psi.get("cpu")},
                "Oyun/derleme/render dışı bir süreç işlemciyi sürekli doyuruyor olabilir.",
                "orta",
                "İşlem listesinde beklenmeyen yüksek CPU kullanan süreci kontrol edin.",
                False,
            )

        # 2. RAM availability (uses MemAvailable, never confuses Linux page cache with leak!)
        ram_avail_pct = float(snap.get("ram_avail_pct", 100.0))
        swap_pct = float(snap.get("swap_percent", 0.0))
        if ram_avail_pct <= thr["ram_avail_pct_crit"]:
            add(
                "ram_critical", "critical", "Bellek (RAM)",
                "Kullanılabilir RAM kritik seviyede düşük",
                f"Kullanılabilir RAM=%{ram_avail_pct:.1f} ({snap.get('ram_available_gib', 0)} GiB), Swap=%{swap_pct:.1f}",
                {"ram_avail_pct": ram_avail_pct, "swap_percent": swap_pct},
                "Bellek tükenmesi yakın; OOM Killer tetiklenebilir.",
                "yüksek",
                "Açık çalışmalarınızı kaydedin ve yoğun bellek kullanan uygulamaları azaltın.",
                True,
            )
        elif ram_avail_pct <= thr["ram_avail_pct_warn"] and swap_pct >= 40.0:
            add(
                "ram_low_with_swap", "high", "Bellek (RAM)",
                "Düşük kullanılabilir RAM ve yüksek swap kullanımı",
                f"Kullanılabilir RAM=%{ram_avail_pct:.1f}, Swap=%{swap_pct:.1f}{wl_note}",
                {"ram_avail_pct": ram_avail_pct, "swap_percent": swap_pct},
                "Aktif bellek talebi fiziksel RAM sınırına yaklaştı.",
                "yüksek",
                "Bellek tüketen uygulamaları gözden geçirin.",
                False,
            )

        # 3. Hardware-specific temperatures (CPU, GPU edge/junction, NVMe)
        temps = snap.get("temps") or {}
        cpu_c = temps.get("cpu_c")
        if isinstance(cpu_c, (int, float)):
            if cpu_c >= thr["cpu_temp_crit_c"]:
                add(
                    "cpu_temp_crit", "critical", "İşlemci Sıcaklığı",
                    "İşlemci sıcaklığı kritik eşikte",
                    f"CPU={cpu_c:.1f}°C (eşik {thr['cpu_temp_crit_c']:.0f}°C){wl_note}",
                    {"cpu_c": cpu_c},
                    "Termal kısma (thermal throttling) veya soğutma yetersizliği.",
                    "yüksek",
                    "Ağır yükü azaltın; fan eğrisini, soğutucu temasını ve kasa hava akışını kontrol edin.",
                    True,
                )
            elif cpu_c >= thr["cpu_temp_warn_c"]:
                # Dangerous heat under real load (compile, game, render) is exactly when it matters:
                # never suppressed by a workload and never deferred as "non-critical".
                load = snap.get("cpu_percent")
                loaded = isinstance(load, (int, float)) and load >= thr["thermal_trend_explained_cpu_pct"]
                add(
                    "cpu_temp_warn", "high" if loaded else "medium", "İşlemci Sıcaklığı",
                    "İşlemci yük altında tehlikeli sıcaklıkta" if loaded else "İşlemci sıcaklığı yüksek seyrediyor",
                    f"CPU={cpu_c:.1f}°C (uyarı {thr['cpu_temp_warn_c']:.0f}°C)"
                    + (f", yük=%{float(load):.0f}" if isinstance(load, (int, float)) else "") + wl_note,
                    {"cpu_c": cpu_c, "cpu_percent": load},
                    "Sürekli yüksek işlemci yükü, yetersiz soğutma veya tozlanma.",
                    "yüksek" if loaded else "orta",
                    "Ağır işi kısa süre duraklatın; fan eğrisini, soğutucu temasını ve kasa hava akışını kontrol edin.",
                    loaded,
                )

        gpu_edge = temps.get("gpu_edge_c")
        gpu_junc = temps.get("gpu_junction_c")
        if isinstance(gpu_edge, (int, float)) and gpu_edge >= thr["gpu_edge_crit_c"]:
            add(
                "gpu_edge_crit", "critical", "Ekran Kartı Sıcaklığı",
                "Ekran kartı sıcaklığı kritik seviyede",
                f"GPU edge={gpu_edge:.1f}°C (eşik {thr['gpu_edge_crit_c']:.0f}°C){wl_note}",
                {"gpu_edge_c": gpu_edge, "gpu_junction_c": gpu_junc},
                "GPU termal kısma veya fan durması riski.",
                "yüksek",
                "GPU fanlarının döndüğünü ve kasa hava akışını hemen kontrol edin.",
                True,
            )
        if isinstance(gpu_junc, (int, float)) and gpu_junc >= thr["gpu_junction_crit_c"]:
            add(
                "gpu_junc_crit", "critical", "Ekran Kartı Sıcaklığı",
                "GPU bağlantı noktası (junction) sıcaklığı kritik eşikte",
                f"GPU junction={gpu_junc:.1f}°C (eşik {thr['gpu_junction_crit_c']:.0f}°C)",
                {"gpu_junction_c": gpu_junc},
                "Yüksek GPU güç/ısı yoğunluğu.",
                "yüksek",
                "Oyun/render yükünü düşürün ve GPU soğutmasını kontrol edin.",
                True,
            )

        nvme_c = temps.get("nvme_c")
        if isinstance(nvme_c, (int, float)) and nvme_c >= thr["nvme_temp_warn_c"]:
            sev = "critical" if nvme_c >= thr["nvme_temp_crit_c"] else "medium"
            add(
                "nvme_temp", sev, "SSD / NVMe",
                "NVMe SSD sıcaklığı yüksek",
                f"NVMe Composite={nvme_c:.1f}°C (eşik {thr['nvme_temp_warn_c']:.0f}°C)",
                {"nvme_c": nvme_c},
                "Yoğun disk yazımı veya NVMe soğutucu eksikliği.",
                "yüksek",
                "NVMe ısı dağıtıcısını ve kasa hava akışını kontrol edin.",
                sev == "critical",
            )

        # 4. Disk capacity & SMART
        disk_pct = float(snap.get("disk_root_pct", 0.0))
        if disk_pct >= thr["disk_used_pct_warn"]:
            sev = "critical" if disk_pct >= thr["disk_used_pct_crit"] else "medium"
            add(
                "disk_capacity", sev, "Depolama",
                "Kök disk alanı kritik/düşük seviyede" if sev == "critical" else "Kök disk doluluk oranı yüksek",
                f"Doluluk=%{disk_pct:.1f} (boş: {snap.get('disk_root_free_gib', 0)} GiB)",
                {"disk_root_pct": disk_pct, "disk_root_free_gib": snap.get("disk_root_free_gib")},
                "Eski önbellekler, büyük medya dosyaları veya Btrfs snapshot birikimi.",
                "yüksek",
                "Disk kullanımını inceleyin ve onaylı paket/önbellek temizliği planlayın.",
                sev == "critical",
            )
        from ..ssd_health import (
            STATUS_ATTENTION as _SSD_ATTN,
            STATUS_CRITICAL as _SSD_CRIT,
            evaluate_ssd_device as _eval_ssd_dev,
        )
        smart_dict = snap.get("smart") or {}
        smart_fb_ts = smart_dict.get("measured_at_epoch")
        evaluated_dev_keys: set[str] = set()
        for dev in (smart_dict.get("devices") or []):
            if not isinstance(dev, dict):
                continue
            ev = _eval_ssd_dev(
                dev,
                fallback_measured_epoch=smart_fb_ts,
                temp_warn_c=thr["nvme_temp_warn_c"],
                temp_crit_c=thr["nvme_temp_crit_c"],
            )
            dev_lbl = str(dev.get("model") or dev.get("device") or "SSD")
            dev_slug = re.sub(r"[^a-z0-9]+", "_", str(dev.get("device") or dev_lbl).lower()).strip("_") or "ssd"
            evaluated_dev_keys.add(str(dev.get("model") or "").casefold())
            if ev["status"] == _SSD_CRIT:
                reason_txt = "; ".join(ev["critical_reasons_tr"]) or "Kritik SMART sağlık bulgusu"
                add(
                    f"smart_err_{dev_slug}", "critical", "SSD / NVMe SMART",
                    f"SSD sağlığı: Kritik ({dev_lbl})",
                    f"{reason_txt} · {ev['wear_text_tr']} · Medya hatası: {dev.get('media_errors', '?')}",
                    {**dev, "ssd_status_tr": ev["status_tr"], "reasons_tr": ev["reasons_tr"]},
                    "Depolama biriminde fiziksel blok, eşik veya denetleyici düzeyinde kritik SMART bulgusu.",
                    "yüksek",
                    "Önemli verilerinizi hemen harici bir ortama yedekleyin.",
                    True,
                )
            elif ev["status"] == _SSD_ATTN:
                reason_txt = "; ".join(ev["attention_reasons_tr"]) or "Dikkat gerektiren SMART bulgusu"
                add(
                    f"smart_warn_{dev_slug}", "high", "SSD / NVMe SMART",
                    f"SSD sağlığı: Dikkat Gerekiyor ({dev_lbl})",
                    f"{reason_txt} · {ev['wear_text_tr']} · Medya hatası: {dev.get('media_errors', '?')}",
                    {**dev, "ssd_status_tr": ev["status_tr"], "reasons_tr": ev["reasons_tr"]},
                    "SSD SMART göstergeleri uyarı eşiğine ulaştı.",
                    "yüksek",
                    "Yedeklerinizi güncel tutun ve SMART göstergelerini düzenli izleyin.",
                    False,
                )
        for udrv in (smart_dict.get("udisks_drives") or []):
            if not isinstance(udrv, dict):
                continue
            mdl = str(udrv.get("model") or "NVMe")
            if mdl.casefold() in evaluated_dev_keys:
                continue
            if udrv.get("critical_warning_clean") is False or udrv.get("failing") is True or udrv.get("smart_failing") is True:
                add(
                    f"smart_err_udisks_{re.sub(r'[^a-z0-9]+', '_', mdl.lower()).strip('_')}", "critical", "SSD / NVMe SMART",
                    f"SSD sağlığı: Kritik ({mdl})",
                    f"Kritik SMART uyarısı: {udrv.get('critical_warning') or 'arızalı'} · Sıcaklık: {udrv.get('temperature_c')} °C",
                    {**udrv, "ssd_status_tr": "Kritik"},
                    "Depolama denetleyicisi kritik donanım uyarısı bildirdi.",
                    "yüksek",
                    "Önemli verilerinizi hemen harici bir ortama yedekleyin.",
                    True,
                )

        # 5. Kernel / OOM / AMDGPU / KWin / Failed services
        j = snap.get("journal") or {}
        if j.get("oom_events"):
            add(
                "journal_oom", "critical", "Çekirdek / OOM",
                "Bellek yetersizliği (OOM Killer) olayı kaydedildi",
                f"{len(j['oom_events'])} OOM kaydı: {j['oom_events'][0][:120]}",
                {"events": j["oom_events"][:3]},
                "Bir süreç fiziksel bellek + swap sınırını aştığı için çekirdek tarafından sonlandırıldı.",
                "yüksek",
                "Sonlandırılan süreci ve bellek sızıntısı ihtimalini inceleyin.",
                True,
            )
        if j.get("amdgpu_errors"):
            add(
                "journal_amdgpu", "high", "AMDGPU / Grafik",
                "AMDGPU sürücü sıfırlama veya hata kaydı",
                f"{len(j['amdgpu_errors'])} kayıt: {j['amdgpu_errors'][0][:120]}",
                {"events": j["amdgpu_errors"][:3]},
                "GPU sürücü zaman aşımı, kararsız hız aşırtma veya çekirdek/Mesa regresyonu.",
                "yüksek",
                "Çekirdek ve Mesa sürüm notlarını inceleyin; tekrar ederse çekirdek günlüğünü kontrol edin.",
                False,
            )
        if j.get("kwin_errors"):
            add(
                "journal_kwin", "high", "KDE KWin / Wayland",
                "KWin pencere yöneticisi hata/çökme kaydı",
                f"{len(j['kwin_errors'])} kayıt: {j['kwin_errors'][0][:120]}",
                {"events": j["kwin_errors"][:3]},
                "Wayland kompozitörü veya grafik sürücüsü hatası.",
                "orta",
                "KDE/KWin güncellemelerini ve grafik günlüğünü inceleyin.",
                False,
            )
        fsvc = snap.get("failed_services") or {}
        all_failed = list(fsvc.get("system") or []) + list(fsvc.get("user") or [])
        if all_failed:
            add(
                "systemd_failed_services", "high", "Systemd Servisleri",
                f"Başarısız systemd servisi ({len(all_failed)} adet)",
                f"Birimler: {', '.join(all_failed[:5])}",
                {"failed_services": fsvc},
                "Bir sistem veya kullanıcı servisi başlatılamadı ya da çöktü.",
                "yüksek",
                "İlgili servisin `systemctl status` ve günlük kayıtlarını inceleyin.",
                False,
            )

        # 6. Security: auth failure bursts, unexpected public ports, persistence changes
        if len(j.get("auth_failures") or []) >= 3:
            add(
                "auth_failure_burst", "high", "Kimlik Doğrulama",
                f"Tekrarlayan kimlik doğrulama hataları ({len(j['auth_failures'])} adet)",
                f"Örnek: {j['auth_failures'][0][:120]}",
                {"count": len(j["auth_failures"]), "samples": j["auth_failures"][:3]},
                "Yanlış parola denemeleri veya yerel/uzak yetkisiz erişim denemesi.",
                "orta",
                "SSH/sudo/Polkit oturum kayıtlarını kontrol edin; beklenmeyen uzak erişim varsa SSH erişimini gözden geçirin.",
                True,
            )
        pub_listeners = [x for x in (snap.get("listeners") or []) if x.get("public")]
        cur_pub_ports = sorted({int(x["port"]) for x in pub_listeners})
        classified_pub: dict[int, dict[str, Any]] = {}
        for x in pub_listeners:
            p_num = int(x["port"])
            entry = x if "origin_class" in x else classify_listening_port(x)
            # Keep highest-risk classification if IPv4+IPv6 share the same port
            prev_e = classified_pub.get(p_num)
            if prev_e is None or (entry.get("suspicious") and not prev_e.get("suspicious")):
                classified_pub[p_num] = entry
        if prev_baseline is not None:
            prev_ports = set(int(p) for p in (prev_baseline.get("public_ports") or []))
            new_ports = sorted(set(cur_pub_ports) - prev_ports)
            flagged_ports: list[dict[str, Any]] = []
            for p_num in new_ports:
                info = classified_pub.get(p_num) or {}
                # Never raise false alarms for verified legitimate apps like Steam Remote Play (27036/27040)
                if info.get("legitimate") and not info.get("suspicious"):
                    continue
                flagged_ports.append(info or {"port": p_num, "risk": "high", "reason_tr": f"Doğrulanmayan dinleme portu {p_num}."})
            if flagged_ports:
                has_crit = any(f.get("risk") == "critical" for f in flagged_ports)
                has_high = any(f.get("risk") == "high" or f.get("suspicious") for f in flagged_ports)
                sev = "critical" if has_crit else ("high" if has_high else "medium")
                port_nums = [int(f["port"]) for f in flagged_ports]
                detail_bits = []
                for f in flagged_ports[:4]:
                    who = f.get("proc_name") or "sahibi görülemedi"
                    if f.get("pid"):
                        who = f"{who} (PID {f['pid']})"
                    detail_bits.append(f"port {f['port']} · {who}")
                add(
                    "new_listening_port", sev, "Ağ Portları",
                    f"Doğrulanmayan açık ağ portu algılandı: {', '.join(map(str, port_nums))}",
                    " · ".join(detail_bits),
                    {
                        "new_ports": port_nums,
                        "flagged": flagged_ports[:8],
                        "all_public_ports": cur_pub_ports,
                    },
                    flagged_ports[0].get("reason_tr") or "Doğrulanmayan bir süreç tüm ağ arayüzlerinde dinlemeye geçti.",
                    "yüksek" if has_crit or has_high else "orta",
                    "Portu açan sürecin kökenini ve yolunu doğrulayın; bilginiz dışındaysa 'Sorunu çöz' ile inceleyip kapatın.",
                    has_crit,
                )
            prev_pers = prev_baseline.get("persistence") or {}
            cur_pers = snap.get("persistence") or {}
            self._evaluate_persistence(prev_pers, cur_pers, add)

        # 7. Distro-specific package vulnerabilities (exact Arch vercmp match)
        vulns = (snap.get("vulnerabilities") or {}).get("matched") or []
        crit_high = [v for v in vulns if str(v.get("severity") or "").lower() in ("critical", "high")]
        if crit_high:
            has_crit = any(str(v.get("severity") or "").lower() == "critical" for v in crit_high)
            sample_txt = ", ".join(f"{v['package']} ({v['installed']} < {v['fixed']})" for v in crit_high[:4])
            fingerprints = [
                f"{v.get('avg') or v.get('package')}:{v.get('package')}:{v.get('installed')}:{v.get('fixed')}"
                for v in crit_high
                if str(v.get("severity") or "").lower() == "critical"
            ]
            top_remed = next((str(v.get("remediation_tr") or "") for v in crit_high if v.get("remediation_tr")), "")
            add(
                "arch_pkg_vulnerabilities", "critical" if has_crit else "high", "Paket Güvenliği (Arch/CachyOS)",
                (
                    f"Sistemi etkileyen kritik güvenlik açığı tespit edildi ({len(crit_high)} paket)"
                    if has_crit
                    else f"Yüksek/kritik güvenlik duyurusu eşleşen {len(crit_high)} paket var"
                ),
                f"Eşleşenler: {sample_txt}",
                {
                    "count": len(crit_high),
                    "total_matched": len(vulns),
                    "top": crit_high[:8],
                    "critical_fingerprints": fingerprints,
                    "applicability": "affected",
                },
                "Resmî Arch Linux Security Tracker kayıtlarına göre kurulu paket sürümü bilinen zafiyet aralığında.",
                "yüksek",
                top_remed or "Uygun zamanda Yaver'den onaylı sistem güncellemesi önizlemesi isteyin; otomatik kurulum yapılmadı.",
                has_crit,
            )

        # 8. SSD I/O latency & Thermal Trend (rolling baseline delta)
        ssd_lat = snap.get("ssd_latency_ms")
        slower_kind = str((snap.get("ssd_io") or {}).get("device") or "").startswith("mmcblk")  # eMMC: shown, but these limits are for an SSD
        if isinstance(ssd_lat, (int, float)) and not slower_kind and ssd_lat >= thr["ssd_io_latency_warn_ms"] and not heavy_wl:
            sev = "critical" if ssd_lat >= thr["ssd_io_latency_crit_ms"] else "high"
            add(
                "ssd_io_latency", sev, "SSD / NVMe G/Ç Gecikmesi",
                "SSD/NVMe okuma-yazma gecikmesi yüksek",
                f"Ortalama G/Ç gecikmesi={ssd_lat:.1f} ms/işlem (eşik {thr['ssd_io_latency_warn_ms']:.0f} ms)",
                {"ssd_latency_ms": ssd_lat, "ssd_io": snap.get("ssd_io")},
                "Depolama kuyruğu doygunluğu, termal kısma veya yıpranan NAND blokları.",
                "yüksek",
                "Yoğun disk yazan süreçleri ve NVMe sıcaklığını/SMART durumunu kontrol edin.",
                sev == "critical",
            )
        if prev_baseline is not None and not heavy_wl:
            prev_cpu_t = prev_baseline.get("cpu_temp_c")
            cur_cpu_t = (snap.get("temps") or {}).get("cpu_c")
            cpu_load = snap.get("cpu_percent")
            # A rise the current CPU load explains is normal heating, not an anomaly; dangerous heat
            # is still caught by the absolute cpu_temp rules. Only an unexplained rise is reported.
            load_explains = isinstance(cpu_load, (int, float)) and cpu_load >= thr["thermal_trend_explained_cpu_pct"]
            if isinstance(prev_cpu_t, (int, float)) and isinstance(cur_cpu_t, (int, float)) and not load_explains:
                delta_t = cur_cpu_t - prev_cpu_t
                if delta_t >= thr["thermal_trend_delta_c"] and cur_cpu_t >= 70.0:
                    add(
                        "thermal_trend_anomaly", "medium", "Termal Trend",
                        "İşlemci sıcaklığında anormal yükseliş eğilimi",
                        f"CPU={cur_cpu_t:.1f}°C (önceki taban: {prev_cpu_t:.1f}°C, +{delta_t:.1f}°C)",
                        {"cur_cpu_c": cur_cpu_t, "prev_cpu_c": prev_cpu_t, "delta_c": round(delta_t, 1), "cpu_percent": cpu_load},
                        f"İşlemci yükü düşükken (%{float(cpu_load or 0):.0f}) ısınma: soğutma performansı düşüşü veya fan/termal macun sorunu.",
                        "orta",
                        "Fan hızlarını ve arka plan CPU tüketicilerini kontrol edin.",
                        False,
                    )

        # 9. Classify each finding clearly as 'confirmed' vs 'suspected'
        _confirmed_rules = frozenset((
            "arch_pkg_vulnerabilities", "journal_oom", "systemd_failed_services",
            "cpu_temp_crit", "gpu_edge_crit", "gpu_junc_crit", "ram_critical",
            "disk_capacity", "psi_memory_pressure", "ssd_io_latency",
        ))
        for f in findings:
            r_id = str(f.get("rule_id") or "")
            f["finding_class"] = "confirmed" if (r_id in _confirmed_rules or r_id.startswith(("smart_err_", "smart_warn_"))) else "suspected"

        # 10. Yaver own abnormal resource consumption. The tree also holds AI provider processes
        # (Codex app-server, Gemini/AGY, Node MCP, browser) that are expected while a provider is
        # connected; severity follows Yaver's own processes, helpers are shown as evidence.
        j_pss = float(snap.get("jarvis_pss_mib") or 0.0)
        brk = snap.get("jarvis_pss_breakdown") or {}
        core = float(brk["core_mib"]) if isinstance(brk.get("core_mib"), (int, float)) else j_pss
        helpers = brk.get("helpers_mib") or {}
        mem_some = float((snap.get("psi") or {}).get("memory", {}).get("some_avg60", 0.0) or 0.0)
        real_pressure = (float(snap.get("ram_avail_pct", 100.0)) <= 2 * thr["ram_avail_pct_warn"]
                         or mem_some >= thr["psi_mem_full_avg60_warn"])
        # Preserve core anomaly measurements without turning an isolated high PSS into a RAM alert.
        # MemoryDiagnosticsMonitor tracks sustained idle growth independently of host pressure.
        if (j_pss >= thr["jarvis_pss_warn_mib"] and not wl.get("rendering")
                and (core >= thr["jarvis_pss_warn_mib"] or real_pressure)):
            if core >= thr["jarvis_pss_warn_mib"]:
                sev = "high" if core >= thr["jarvis_pss_crit_mib"] else "medium"
                cause = "Yaver'in kendi süreçlerinde uzun oturum sonrası model/önbellek belleği birikmiş olabilir."
                conf = "orta"
            else:
                sev = "low"
                cause = "Belleğin çoğu Yaver'in başlattığı yapay zekâ sağlayıcısı/yardımcı süreçlere ait; sağlayıcı bağlıyken beklenen bir durumdur."
                conf = "yüksek"
            if not real_pressure:
                sev = "low"
                cause = "Şu anda bellek baskısı yok. Boşta kullanımın artıp artmadığı izleniyor."
            helper_txt = ", ".join(f"{k} {v:.0f} MiB" for k, v in list(helpers.items())[:4])
            add(
                "jarvis_self_pss", sev, "Yaver Kendi Kaynağı",
                "Yaver bellek ölçümü" if not real_pressure else (
                    "Yaver bellek kullanımı yüksek" if sev != "low" else "Yaver ve yardımcılarının bellek kullanımı"),
                f"Toplam PSS={j_pss:.0f} MiB ({snap.get('jarvis_procs', 1)} süreç) · Yaver çekirdeği {core:.0f} MiB"
                + (f" · Yardımcılar: {helper_txt}" if helper_txt else ""),
                {"jarvis_pss_mib": j_pss, "jarvis_procs": snap.get("jarvis_procs"), "core_mib": core, "helpers_mib": helpers},
                cause,
                conf,
                "İşlem gerekmiyor." if not real_pressure else "Görev bittikten sonra boşta bellek kullanımını yeniden kontrol edin.",
                False,
            )

        # 11. User-configured custom proactive Guardian monitoring rules (sustained duration + recovery + cooldown)
        metric_values: dict[str, float | None] = {
            "cpu_temp_c": (snap.get("temps") or {}).get("cpu_c"),
            "gpu_edge_c": (snap.get("temps") or {}).get("gpu_edge_c"),
            "nvme_temp_c": (snap.get("temps") or {}).get("nvme_c"),
            "cpu_percent": snap.get("cpu_percent"),
            "ram_percent": (100.0 - float(snap["ram_avail_pct"])) if snap.get("ram_avail_pct") is not None else None,
            "ram_avail_pct": snap.get("ram_avail_pct"),
            "disk_root_pct": snap.get("disk_root_pct"),
            "jarvis_pss_mib": snap.get("jarvis_pss_mib"),
        }
        self._metric_values = dict(metric_values)
        for cf in self.evaluate_custom_rules(metric_values):
            findings.append(cf)

        return findings

    def _build_monitoring_coverage(self, snap: dict[str, Any], *, is_live_host: bool = True) -> list[dict[str, str]]:
        temps = snap.get("temps") or {}
        smart = snap.get("smart") or {}
        gpu = snap.get("gpu") or {}
        vulns = snap.get("vulnerabilities") or {}
        j = snap.get("journal") or {}
        j_full = bool(j.get("available")) and bool(j.get("system_visible", True))
        j_note = " · sistem günlüğü için adm veya systemd-journal grubu gerekir" if j.get("available") and not j_full else ""
        ssd_io = snap.get("ssd_io") or {}
        adv_age = vulns.get("advisory_age_hours")
        adv_fresh = bool(vulns.get("advisory_fresh", False))
        cachy_cnt = int(vulns.get("cachyos_specific_count") or 0)
        arch_cnt = int(vulns.get("arch_tracked_count") or 0)
        vuln_detail = (
            f"{vulns.get('installed_count', 0)} paket (Arch kapsamı: {arch_cnt}, CachyOS özel/derleme: {cachy_cnt}) · "
            f"security.archlinux.org + vercmp"
            + (f" · duyuru yaşı: {adv_age} sa ({'taze' if adv_fresh else 'eski'})" if adv_age is not None else "")
        )
        rt = self.realtime_status()
        rt_active = bool(rt.get("active"))
        rt_watched = int(rt.get("watched_paths") or 0)
        sens_meta = (snap.get("persistence") or {}).get("sensitive_metadata") or {}
        has_priv_sens = any(isinstance(v, dict) and v.get("privileged_required") for v in sens_meta.values())
        from ..ssd_health import evaluate_smart_payload as _eval_cov_smart
        _smart_has_devs = bool(smart.get("devices") or smart.get("udisks_drives"))
        _smart_cov_eval = _eval_cov_smart(smart) if _smart_has_devs else None
        _smart_stale = bool(_smart_cov_eval and _smart_cov_eval.get("stale"))
        _smart_avail = bool(smart.get("available")) and not _smart_stale
        _smart_cov_status = (
            "Kısmi (Ölçüm Eski — Doğrulanamadı)"
            if _smart_stale
            else (
                "Aktif (Yetkili SMART)" if smart.get("authorized_via_helper")
                else ("Aktif" if _smart_avail else ("Kısmi (UDisks2 Aktif · Polkit Gerekir)" if smart.get("udisks_available") else "Kısmi (Ayrıcalık Gerekir)"))
            )
        )
        rows: list[dict[str, Any]] = [
            {"area": "CPU / RAM / Swap / Linux PSI", "domain": "health", "status": "Aktif", "available": True, "detail": "psutil + /proc/pressure/{cpu,memory,io}"},
            {"area": "Sıcaklıklar & Donanıma Özgü Eşikler", "domain": "health", "status": "Aktif" if temps.get("available") else "Kısıtlı", "available": bool(temps.get("available")), "detail": "lm-sensors (sensors -j) + donanım termal sınırları"},
            {"area": "GPU / VRAM", "domain": "health", "status": "Aktif" if gpu.get("available") else "Kısıtlı", "available": bool(gpu.get("available")), "detail": "sysfs DRM telemetrisi"},
            {
                "area": "SSD / NVMe SMART & G/Ç Gecikmesi",
                "domain": "health",
                "status": _smart_cov_status,
                "available": _smart_avail,
                "detail": (
                    (smart.get("note_tr") or "smartctl salt okunur erişim aktif")
                    + (f" · G/Ç gecikme izleme aktif ({ssd_io.get('device')})" if ssd_io.get("available") else "")
                ),
            },
            {"area": "Çekirdek / KWin / AMDGPU / OOM günlükleri", "domain": "health", "status": "Aktif" if j_full else "Kısıtlı", "available": j_full, "detail": "Artımlı journalctl --after-cursor (sınırlı alanlar)" + j_note},
        ]
        if is_live_host or self._realtime_monitor is not None:
            rows.append({
                "area": "Gerçek Zamanlı Koruma (Parola, Çerez, Kalıcılık)",
                "domain": "security",
                "status": f"Etkin ({rt_watched} yol)" if rt_active else "Kapalı",
                "available": rt_active,
                "detail": (
                    f"Linux inotify + /proc süreç eşleştirmesi (içerik okunmaz · {rt.get('events_seen', 0)} olay, {rt.get('legitimate_ignored', 0)} meşru elendi)"
                    if rt_active else "Gerçek zamanlı koruma kapalı; açıldığında parola depoları, tarayıcı çerezleri ve kalıcılık yolları anlık izlenir."
                ),
            })
        rows.extend([
            {"area": "Oturum açma / yetki yükseltme günlükleri", "domain": "security", "status": "Aktif" if j_full else "Kısıtlı", "available": j_full, "detail": "journald (sshd, sudo, pkexec, polkit) artımlı okuma" + j_note},
            {
                "area": "Paket Güvenlik Açıkları (Arch/CachyOS)",
                "domain": "security",
                "status": "Aktif" if (vulns.get("available") and adv_fresh) else ("Kısmi (Eski Önbellek)" if vulns.get("available") else ("Bu dağıtımda yok" if vulns.get("unsupported") else "Erişilemez/Çevrimdışı")),
                "available": bool(vulns.get("available") and adv_fresh),
                "detail": VULN_UNSUPPORTED_TR if vulns.get("unsupported") else vuln_detail,
            },
            {"area": "Açık ağ portları ve bağlantılar", "domain": "security", "status": "Aktif", "available": "listeners" in snap, "detail": "/proc/net/tcp*, /proc/net/tcp6 ve olağandışı dış port denetimi"},
            {"area": "Başlangıç ve kalıcılık öğeleri", "domain": "security", "status": "Aktif", "available": bool(snap.get("persistence")), "detail": "autostart .desktop, systemd kullanıcı/sistem birimleri; Yaver'in yazdıkları içerik özetiyle ayrılır"},
            {"area": "Hassas dosya metaverisi", "domain": "security", "status": "Aktif (içerik okunmaz)", "available": bool(sens_meta), "detail": "SSH anahtarları, kabuk başlangıç dosyaları, passwd/group, ld.so.preload: yalnız boyut, zaman, izin ve sahip"},
        ])
        if is_live_host or has_priv_sens:
            from .guardian_access_client import monitor_status as _acc_status
            acc = _acc_status() if is_live_host else {"installed": False, "active": False, "outdated": False}
            if acc.get("active") and not acc.get("outdated"):
                rows.append({
                    "area": "Kısıtlı sistem dosyası izleme (/etc/shadow, sudoers)",
                    "domain": "security",
                    "status": "Etkin (Guardian çekirdek koruması)",
                    "available": True,
                    "detail": "Guardian çekirdek koruması /etc/shadow, /etc/sudoers ve parola depolarına erişen süreç kimliğini anlık izliyor (içerik okunmaz).",
                })
            elif acc.get("active") and acc.get("outdated"):
                rows.append({
                    "area": "Kısıtlı sistem dosyası izleme (/etc/shadow, sudoers)",
                    "domain": "security",
                    "status": "Etkin · Güncelleme gerekir",
                    "available": True,
                    "detail": "Guardian çekirdek koruması etkin ancak kurulu sürüm güncel değil; Koruma Ayarları'ndan yeniden kurabilirsiniz.",
                })
            else:
                rows.append({
                    "area": "Kısıtlı sistem dosyası izleme (/etc/shadow, sudoers)",
                    "domain": "security",
                    "status": "Kısmi (Polkit onayı gerekir)",
                    "available": False,
                    "detail": "Yaver normal kullanıcı yetkisiyle çalışır; kök sistem dosyalarının çekirdek düzeyi izlenmesi isteğe bağlı Guardian çekirdek koruması kurulumunu gerektirir.",
                })
        return rows

    def _keep_db_private(self) -> None:
        """TaskStore shares this file and refuses anything but 0600, which switches off every action in that profile.

        A file that others could only read is tightened; one that others could write is left for TaskStore to refuse.
        """
        try:
            fd = os.open(self.db_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        except OSError:
            return
        try:
            info = os.fstat(fd)
            mode = stat.S_IMODE(info.st_mode)
            if (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
                    and mode != 0o600 and not mode & 0o022):
                os.fchmod(fd, 0o600)
        finally:
            os.close(fd)

    def build_ui_cards(
        self,
        snap: dict[str, Any],
        active_issues: list[dict[str, Any]],
        effective_thr: dict[str, float],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Build honest, clickable Avast-style Health & Security card models backed by real telemetry."""
        temps = snap.get("temps") or {}
        gpu = snap.get("gpu") or {}
        smart = snap.get("smart") or {}
        psi = snap.get("psi") or {}
        fsvc = snap.get("failed_services") or {}
        j = snap.get("journal") or {}
        vulns = snap.get("vulnerabilities") or {}
        pers = snap.get("persistence") or {}
        hw = snap.get("hw_profile") or {}
        rt = self.realtime_status()
        inv = self._last_security_investigation or {}

        def _match_issues(prefixes: tuple[str, ...]) -> list[dict[str, Any]]:
            return [i for i in active_issues if any(str(i.get("rule_id") or "").startswith(p) for p in prefixes)]

        def _card_state(issues: list[dict[str, Any]], *, measured: bool = True, partial: bool = False, inactive: bool = False) -> tuple[str, str]:
            if any(i.get("severity") == "critical" for i in issues):
                return "critical", "Kritik"
            if issues:
                return "attention", f"{len(issues)} uyarı"
            if inactive:
                return "inactive", "Kapalı"
            if not measured:
                return "partial", "Ölçülemedi"
            if partial:
                return "partial", "Kısmi"
            return "ok", "Normal"

        from ..ssd_health import (
            STATUS_ATTENTION as _SSD_ATTN,
            STATUS_CRITICAL as _SSD_CRIT,
            STATUS_HEALTHY as _SSD_OK,
            STATUS_UNVERIFIED as _SSD_UNV,
            evaluate_smart_payload as _eval_smart_payload,
        )
        ssd_eval = _eval_smart_payload(
            smart,
            nvme_temp_c=temps.get("nvme_c"),
            temp_warn_c=effective_thr["nvme_temp_warn_c"],
            temp_crit_c=effective_thr["nvme_temp_crit_c"],
        )
        # ---- HEALTH CARDS (6 focused health cards — NO duplication of Donanım Bilgileri CPU/GPU/RAM usage!) ----
        # 1. SSD & Storage Health (unified SMART evaluation: Sağlıklı / Dikkat Gerekiyor / Kritik / Doğrulanamadı)
        sto_issues = _match_issues(("disk_capacity", "smart_err_", "smart_warn_", "ssd_io_latency", "psi_io", "nvme_temp"))
        full_smart = bool(smart.get("available")) and bool(ssd_eval.get("fresh"))
        disk_pct = snap.get("disk_root_pct")
        disk_free = snap.get("disk_root_free_gib")
        udisks_list = smart.get("udisks_drives") or []
        smart_devs = smart.get("devices") or []
        d0 = smart_devs[0] if smart_devs else (udisks_list[0] if udisks_list else {})

        # Combine SMART status with any non-SMART storage issues (disk capacity / I/O latency / NVMe temp)
        has_crit_issue = any(i.get("severity") == "critical" for i in sto_issues)
        has_warn_issue = bool(sto_issues) and not has_crit_issue
        if ssd_eval["status"] == _SSD_CRIT or has_crit_issue:
            sto_st, sto_status_tr = "critical", "Kritik"
        elif ssd_eval["status"] == _SSD_ATTN or has_warn_issue:
            sto_st, sto_status_tr = "attention", "Dikkat Gerekiyor"
        elif ssd_eval["status"] == _SSD_OK:
            sto_st, sto_status_tr = "ok", "Sağlıklı"
        else:
            sto_st, sto_status_tr = "partial", "Doğrulanamadı"

        sto_headline = sto_status_tr
        sto_subtitle = ssd_eval["subtitle_tr"]
        if has_warn_issue and ssd_eval["status"] == _SSD_OK:
            sto_subtitle = f"{ssd_eval['wear_text_tr']} · {sto_issues[0].get('title_tr') or 'Depolama uyarısı'}"
        elif has_crit_issue and ssd_eval["status"] != _SSD_CRIT:
            sto_subtitle = str(sto_issues[0].get("title_tr") or ssd_eval["subtitle_tr"])

        m_ssd = ssd_eval.get("metrics") or {}
        wear_val = m_ssd.get("percentage_used")
        spare_val = m_ssd.get("available_spare")
        spare_thr = m_ssd.get("available_spare_threshold")
        media_val = m_ssd.get("media_errors")
        err_log_val = m_ssd.get("num_err_log_entries")
        cw_val = m_ssd.get("critical_warning") or "Yok"
        st_val = m_ssd.get("selftest_status") or "—"
        meas_tr = ssd_eval.get("measured_at_tr") or ""
        age_tr = ssd_eval.get("age_tr") or ""
        fresh_tag = "güncel" if ssd_eval.get("fresh") else ("eski — yeniden doğrulanmalı" if ssd_eval.get("stale") else "doğrulanamadı")
        kind, noun = str(m_ssd.get("kind") or ""), str(ssd_eval.get("noun_tr") or "SSD")
        wear_range, no_smart = str(m_ssd.get("wear_range_tr") or ""), smart.get("smart_applies") is False
        sto_details = [
            {"label": f"{noun} sağlık durumu", "value": sto_status_tr + (f" ({'; '.join(ssd_eval['reasons_tr'][:2])})" if ssd_eval.get("reasons_tr") and sto_status_tr != "Sağlıklı" else "")},
            {"label": "Disk modeli", "value": hw.get("nvme_model") or m_ssd.get("model") or "Bilinmiyor"},
            {"label": "Tahmini aşınma", "value": f"%{wear_val} (NVMe Percentage Used)" if wear_val is not None else "Doğrulanamadı"},
            {"label": "Medya hatası / Hata günlüğü", "value": (
                f"{media_val} medya hatası" + (f" · {err_log_val} hata kaydı" if err_log_val is not None else "")
                if media_val is not None else "Doğrulanamadı"
            )},
            {"label": "Yedek blok / Kritik uyarı", "value": (
                (f"%{spare_val}" + (f" (eşik %{spare_thr})" if spare_thr is not None else "") if spare_val is not None else "Doğrulanamadı")
                + f" · Kritik uyarı: {cw_val}"
                + (f" · Self-test: {st_val}" if st_val != "—" else "")
            )},
            {"label": "Son SMART ölçümü", "value": f"{meas_tr} ({age_tr} · {fresh_tag})" if meas_tr else "Doğrulanamadı (ölçüm zamanı yok)"},
            {"label": "Kök dosya sistemi (/)", "value": (
                f"%{disk_pct:.1f} dolu · {disk_free:.1f} GiB boş"
                if isinstance(disk_pct, (int, float)) and isinstance(disk_free, (int, float))
                else (f"%{disk_pct:.1f} dolu" if isinstance(disk_pct, (int, float)) else "ölçülemedi")
            )},
            {"label": "NVMe sıcaklık", "value": f"{temps['nvme_c']:.1f} °C" if temps.get("nvme_c") is not None else (f"{m_ssd['temperature_c']:.1f} °C" if isinstance(m_ssd.get("temperature_c"), (int, float)) else "ölçülemedi")},
            {"label": "G/Ç gecikmesi", "value": f"{snap['ssd_latency_ms']:.2f} ms" if snap.get("ssd_latency_ms") is not None else ("aralıkta G/Ç yok" if snap.get("ssd_latency_state") == "no_io" else "bu disk bildirmiyor" if snap.get("ssd_latency_state") == "unavailable" else "sonraki ölçümde hesaplanır")},
        ]
        if no_smart:
            unknown = "Bu disk türü bildirmez"
            sto_details = [d for d in sto_details if not d["label"].startswith(("Medya hatası", "NVMe sıcaklık"))]
            for d in sto_details:
                if d["label"] == "Tahmini aşınma":
                    d["value"] = f"{wear_range} (diskin kendi kaydı)" if wear_range else unknown
                elif d["label"].startswith("Yedek blok"):
                    d.update(label="Yedek blok", value=m_ssd.get("spare_tr") or unknown)
                elif d["label"] == "Son SMART ölçümü":
                    d["label"] = "Son ölçüm"
        elif kind == "hdd":
            sto_details = [d for d in sto_details if d["label"] != "Tahmini aşınma"]  # a disk that turns has no such counter
        if m_ssd.get("power_on_hours") is not None or m_ssd.get("total_data_written_tb") is not None:
            poh_s = f"{m_ssd['power_on_hours']} saat" if m_ssd.get("power_on_hours") is not None else "—"
            wtb_s = f"{m_ssd['total_data_written_tb']:.2f} TB yazıldı" if isinstance(m_ssd.get("total_data_written_tb"), (int, float)) else ""
            usd_s = f"{m_ssd['unsafe_shutdowns']} beklenmedik kapanma" if m_ssd.get("unsafe_shutdowns") is not None else ""
            sto_details.append({"label": "Çalışma süresi / Yazım", "value": " · ".join(p for p in (poh_s, wtb_s, usd_s) if p)})
        src_note = (
            "Tam SMART (UDisks2)" if m_ssd.get("source") == "udisks2_nvme_smart"
            else ("Tam SMART (Polkit)" if m_ssd.get("source") == "polkit_smartctl"
                  else (smart.get("note_tr") or "Ayrıntılı SMART için yönetici onayı gerekir"))
        )
        sto_details.append({"label": "Kaynak", "value": smart.get("note_tr") or "sysfs"} if no_smart else
                           {"label": "SMART kaynağı / Sıklık", "value": f"{src_note} · Ayrıntılı SMART günde bir güncellenir"})
        sto_card = {
            "id": "storage", "title": f"{noun} ve Depolama Sağlığı" if m_ssd else "Depolama Sağlığı", "icon": "disk",
            "status": sto_st, "status_tr": sto_status_tr,
            "measured": full_smart,
            "headline": sto_headline,
            "subtitle": sto_subtitle,
            "summary_tr": smart.get("note_tr") or "Disk sağlığı, tahmini aşınma, doluluk ve disk gecikmesi.",
            "spoken_tr": ssd_eval["spoken_tr"],
            "ssd_health": ssd_eval,
            "details": sto_details,
            "action_key": "" if full_smart or no_smart else "smart_polkit",
            "action_label": "" if full_smart or no_smart else "Tam SMART Oku (Polkit)",
            "issue_count": len(sto_issues),
            "issue_keys": [str(i.get("key") or "") for i in sto_issues],
        }

        # 2. Overheating & Thermal Health
        thm_issues = _match_issues(("cpu_temp", "gpu_edge", "gpu_junc", "nvme_temp", "thermal_trend"))
        thm_st, thm_lbl = _card_state(thm_issues, measured=bool(temps.get("available")))
        sensor_pairs = [
            ("İşlemci", temps.get("cpu_c")),
            ("GPU", temps.get("gpu_edge_c")),
            ("SSD", temps.get("nvme_c")),
        ]
        valid_pairs = [(lbl, float(val)) for lbl, val in sensor_pairs if isinstance(val, (int, float))]
        hot_lbl, max_temp = max(valid_pairs, key=lambda kv: kv[1]) if valid_pairs else ("", None)
        from ..system_info import sensor_gap
        thm_card = {
            "id": "thermal", "title": "Sıcaklık ve Soğutma", "icon": "thermometer",
            "status": thm_st, "status_tr": "Sıcak" if thm_issues else ("Normal" if max_temp is not None else "Ölçülemedi"),
            "measured": bool(temps.get("available")),
            "headline": f"{max_temp:.0f} °C" if isinstance(max_temp, (int, float)) else "—",
            "subtitle": f"En sıcak: {hot_lbl} · Aşırı ısınma yok" if (max_temp is not None and not thm_issues) else ("Aşırı sıcaklık algılandı" if thm_issues else "İşlemci sensörü okunamadı: " + sensor_gap("cpu")),
            "summary_tr": "Aşırı ısınma, anormal sıcaklık artışı ve soğutma durumu (donanım eşikleriyle).",
            "details": [
                {"label": "İşlemci", "value": f"{temps['cpu_c']:.1f} °C (uyarı {effective_thr['cpu_temp_warn_c']:.0f} / kritik {effective_thr['cpu_temp_crit_c']:.0f} °C)" if temps.get("cpu_c") is not None else "ölçülemedi: " + sensor_gap("cpu")},
                {"label": "GPU Edge", "value": f"{temps['gpu_edge_c']:.1f} °C (uyarı {effective_thr['gpu_edge_warn_c']:.0f} / kritik {effective_thr['gpu_edge_crit_c']:.0f} °C)" if temps.get("gpu_edge_c") is not None else "ölçülemedi: " + sensor_gap("gpu")},
                {"label": "GPU Junction", "value": f"{temps['gpu_junction_c']:.1f} °C (kritik {effective_thr['gpu_junction_crit_c']:.0f} °C)" if temps.get("gpu_junction_c") is not None else "ölçülemedi: " + sensor_gap("gpu")},
                {"label": "NVMe SSD", "value": f"{temps['nvme_c']:.1f} °C (uyarı {effective_thr['nvme_temp_warn_c']:.0f} / kritik {effective_thr['nvme_temp_crit_c']:.0f} °C)" if temps.get("nvme_c") is not None else "ölçülemedi: " + sensor_gap("nvme")},
                {"label": "DDR5 RAM", "value": f"{temps['ddr_ram_c']:.1f} °C" if temps.get("ddr_ram_c") is not None else "sensör yok"},
                {"label": "GPU Fan / Güç", "value": (f"{temps['gpu_fan_rpm']} RPM" if temps.get("gpu_fan_rpm") is not None else "—") + (f" · {temps['gpu_power_w']:.0f} W" if temps.get("gpu_power_w") is not None else "")},
            ],
            "issue_count": len(thm_issues),
            "issue_keys": [str(i.get("key") or "") for i in thm_issues],
        }

        # 3. Hardware & Driver Errors (GPU resets, KWin crashes, hardware faults)
        hw_err_issues = _match_issues(("journal_amdgpu", "journal_kwin"))
        amd_errs = len(j.get("amdgpu_errors") or [])
        kwin_errs = len(j.get("kwin_errors") or [])
        drv_total = amd_errs + kwin_errs
        # Only the user's own messages are visible without the journal groups: found events count, silence does not.
        j_full = bool(j.get("available")) and bool(j.get("system_visible", True))
        j_gap_tr = "Sistem günlüğünü okuma izni yok" if j.get("available") else "Sistem günlüğü okunamadı"
        hw_err_st, hw_err_lbl = _card_state(hw_err_issues, measured=j_full)
        if drv_total > 0 and hw_err_st in ("ok", "partial"):
            hw_err_st, hw_err_lbl = "attention", f"{drv_total} kayıt"
        hw_err_card = {
            "id": "hardware_errors", "title": "Donanım ve Sürücü Hataları", "icon": "driver",
            "status": hw_err_st, "status_tr": hw_err_lbl if (hw_err_issues or drv_total) else ("Temiz" if j_full else "Ölçülemedi"),
            "measured": j_full,
            "headline": f"{max(drv_total, len(hw_err_issues))} sürücü hatası" if (drv_total or hw_err_issues) else ("Hata yok" if j_full else "Ölçülemedi"),
            "subtitle": ("Grafik sürücüsü ve ekran yöneticisi" if j_full else j_gap_tr) if drv_total == 0 else "Son günlüklerde sürücü hatası görüldü",
            "summary_tr": "Ekran kartı sıfırlamaları, Wayland/KWin hataları ve donanım arıza kayıtları.",
            "details": [
                {"label": "Grafik sürücüsü (AMDGPU) hatası", "value": str(amd_errs) if (j_full or amd_errs) else "ölçülemedi"},
                {"label": "Masaüstü / KWin hatası", "value": str(kwin_errs)},
                {"label": "İşlemci modeli", "value": hw.get("cpu_model") or "Bilinmiyor"},
                {"label": "Ekran kartı", "value": hw.get("gpu_model") or "Bilinmiyor"},
                {"label": "Günlük kaynağı", "value": "Artımlı sistem günlüğü (journald)" if j_full else (
                    "Yalnız kullanıcı günlüğü; sistem günlüğü için systemd-journal grubu gerekir" if j.get("available") else "Okunamadı")},
            ],
            "issue_count": len(hw_err_issues),
            "issue_keys": [str(i.get("key") or "") for i in hw_err_issues],
        }

        # 4. System Stability (OOM, crashes, Yaver stability — no contradictory Normal + "2 olay"!)
        stab_issues = _match_issues(("journal_oom", "jarvis_self_pss"))
        oom_errs = len(j.get("oom_events") or [])
        crash_errs = len(j.get("crashes") or [])
        crash_apps = Counter(str(r.get("app") or "") for r in (j.get("crash_records") or []) if r.get("app"))
        crash_apps_tr = ", ".join(f"{app} ({n})" for app, n in crash_apps.most_common(3))
        stab_st, stab_lbl = _card_state(stab_issues, measured=j_full)
        if (oom_errs > 0 or crash_errs > 0) and stab_st in ("ok", "partial"):
            stab_st, stab_lbl = "attention", f"{oom_errs + crash_errs} çökme"
        stab_card = {
            "id": "stability", "title": "Sistem Kararlılığı", "icon": "pulse",
            "status": stab_st, "status_tr": stab_lbl if (stab_issues or oom_errs or crash_errs) else ("Kararlı" if j_full else "Ölçülemedi"),
            "measured": j_full,
            "headline": f"{max(oom_errs + crash_errs, len(stab_issues))} olay" if (oom_errs or crash_errs or stab_issues) else ("Kararlı" if j_full else "Ölçülemedi"),
            "subtitle": ("Çökme veya bellek taşması yok" if j_full else j_gap_tr) if (oom_errs == 0 and crash_errs == 0 and not stab_issues) else (
                f"Çöken: {crash_apps_tr}" if crash_apps_tr else "Uygulama çökmesi veya bellek baskısı saptandı"),
            "summary_tr": "Bellek taşması (OOM), beklenmeyen uygulama çökmeleri ve Yaver kararlılığı.",
            "details": [
                {"label": "Bellek taşması (OOM Killer)", "value": str(oom_errs) if (j_full or oom_errs) else "ölçülemedi"},
                {"label": "Uygulama çökmesi (coredump)", "value": (str(crash_errs) if (j_full or crash_errs) else "ölçülemedi") + (f" · {crash_apps_tr}" if crash_apps_tr else "")},
                {"label": "Diğer sistem hata kayıtları", "value": str(j.get("other_errors", 0)) if (j_full or j.get("other_errors")) else "ölçülemedi"},
                {"label": "Yaver bellek kullanımı (PSS)", "value": f"{snap.get('jarvis_pss_mib', 0):.0f} MiB ({snap.get('jarvis_procs', 1)} süreç)"},
            ],
            "issue_count": len(stab_issues),
            "issue_keys": [str(i.get("key") or "") for i in stab_issues],
        }

        # 5. Performance & Responsiveness (PSI stalls, memory pressure, I/O bottlenecks — NOT raw usage duplication)
        perf_issues = _match_issues(("psi_cpu", "psi_memory", "psi_io", "ram_", "ssd_io_latency"))
        cpu_psi = float((psi.get("cpu") or {}).get("some_avg60", 0.0))
        mem_psi = float((psi.get("memory") or {}).get("full_avg60", 0.0))
        io_psi = float((psi.get("io") or {}).get("full_avg60", 0.0))
        max_psi = max(cpu_psi, mem_psi, io_psi)
        perf_avail = bool(psi) or snap.get("ram_avail_pct") is not None
        perf_st, perf_lbl = _card_state(perf_issues, measured=perf_avail)
        perf_card = {
            "id": "performance", "title": "Performans ve Tepki", "icon": "gauge",
            "status": perf_st, "status_tr": perf_lbl if perf_issues else ("Akıcı" if perf_avail else "Ölçülemedi"),
            "measured": perf_avail,
            "headline": "Darboğaz yok" if (perf_avail and not perf_issues) else (f"{len(perf_issues)} darboğaz" if perf_issues else "Ölçülemedi"),
            "subtitle": "Sistem yanıt süresi normal" if not perf_issues else "İşlemci, bellek veya disk beklemesi yüksek",
            "summary_tr": "Çekirdek bekleme baskısı (PSI), bellek daralması ve disk gecikmesi darboğazları.",
            "details": [
                {"label": "İşlemci beklemesi (PSI 60 sn)", "value": f"%{cpu_psi:.1f}"},
                {"label": "Bellek sıkışması (PSI 60 sn)", "value": f"%{mem_psi:.1f}"},
                {"label": "Disk G/Ç beklemesi (PSI 60 sn)", "value": f"%{io_psi:.1f}"},
                {"label": "Kullanılabilir bellek", "value": f"%{snap['ram_avail_pct']:.1f} ({snap.get('ram_available_gib', 0):.1f} GiB)" if snap.get("ram_avail_pct") is not None else "ölçülemedi"},
                {"label": "Swap / ZRAM baskısı", "value": f"%{float(snap.get('swap_percent') or 0):.1f}"},
                {"label": "En yüksek bekleme oranı", "value": f"%{max_psi:.1f}"},
            ],
            "issue_count": len(perf_issues),
            "issue_keys": [str(i.get("key") or "") for i in perf_issues],
        }

        # 6. Failed Services
        svc_issues = _match_issues(("systemd_failed_services",))
        sys_f = list(fsvc.get("system") or [])
        usr_f = list(fsvc.get("user") or [])
        all_f = sys_f + usr_f
        svc_unread = list(fsvc.get("unread") or []) if fsvc else ["system", "user"]
        svc_read = len(svc_unread) < 2
        svc_st, svc_lbl = _card_state(svc_issues, measured=svc_read, partial=bool(svc_unread))
        if all_f and svc_st in ("ok", "partial"):
            svc_st, svc_lbl = "attention", f"{len(all_f)} hatalı"

        def _unit_row(scope: str, units: list[str]) -> str:
            return "ölçülemedi (systemd yanıt vermedi)" if scope in svc_unread else (", ".join(units[:5]) if units else "yok")
        svc_card = {
            "id": "services", "title": "Sistem Servisleri", "icon": "server",
            "status": svc_st, "status_tr": "Çalışıyor" if svc_st == "ok" else svc_lbl,
            "measured": svc_read,
            "headline": f"{len(all_f)} hatalı" if all_f else ("Tümü çalışıyor" if not svc_unread else ("Kısmen ölçüldü" if svc_read else "Ölçülemedi")),
            "subtitle": f"Hatalı: {', '.join(all_f[:2])}" if all_f else ("Başarısız arka plan servisi yok" if not svc_unread else "Servis yöneticisine (systemd) ulaşılamadı"),
            "summary_tr": "Başlatılamayan veya çöken sistem ve kullanıcı servislerinin denetimi.",
            "details": [
                {"label": "Hatalı sistem birimi", "value": _unit_row("system", sys_f)},
                {"label": "Hatalı kullanıcı birimi", "value": _unit_row("user", usr_f)},
            ],
            "issue_count": len(svc_issues),
            "issue_keys": [str(i.get("key") or "") for i in svc_issues],
        }

        health_cards = [sto_card, thm_card, hw_err_card, stab_card, perf_card, svc_card]

        # ---- SECURITY CARDS (6 clean modern cards; zero 'yardımcı' jargon, consistent active counts) ----
        from .guardian_access_client import monitor_status as _access_monitor_status
        _acc = _access_monitor_status()
        rt_issues = _match_issues(("realtime_", "malware_", "ransomware_", "suspicious_desktop_launcher"))
        rt_active = bool(rt.get("active"))
        rt_st, rt_lbl = _card_state(rt_issues, measured=rt_active, inactive=not rt_active)
        if rt_active and not rt_issues:
            rt_lbl = "Etkin"
        _acc_active = bool(_acc.get("active"))
        _kernel_prot_detail = (
            "Etkin (Guardian çekirdek koruması · /etc/shadow, /etc/sudoers ve parola depoları izleniyor)"
            if _acc.get("active") and not _acc.get("outdated") else
            "Etkin ama sürüm güncel değil (Koruma Ayarları'ndan yenileyin)"
            if _acc.get("active") and _acc.get("outdated") else
            "Kurulu ancak çalışmıyor" if _acc.get("installed") else
            "Kurulu değil · Koruma Ayarları'ndan Polkit onayıyla etkinleştirilebilir"
        )
        av_rt_active = bool(rt.get("antivirus_realtime_enabled")) and bool(rt.get("antivirus_worker_alive", True)) and rt_active
        rt_card = {
            "id": "realtime", "title": "Gerçek Zamanlı Koruma", "icon": "radar",
            "status": rt_st, "status_tr": rt_lbl, "measured": rt_active,
            "headline": f"{len(rt_issues)} uyarı" if rt_issues else ("Etkin" if rt_active else "Kapalı"),
            "subtitle": (
                "Parola, bütünlük, ağ ve anlık antivirüs açık"
                if (rt_active and av_rt_active) else
                "Parola, bütünlük ve ağ açık · anlık antivirüs kapalı"
                if rt_active else "Koruma ayarlarından açılabilir"
            ),
            "summary_tr": "Parola depoları, sistem bütünlüğü, ağ ve süreçler anlık izlenir; antivirüs anlık dosya/indirme taraması bağımsız olarak açılıp kapatılabilir.",
            "details": [
                {"label": "Motor", "value": str(rt.get("engine") or "Linux inotify + yerel tehdit tarayıcı")},
                {"label": "Anlık antivirüs (dosya/indirme)", "value": "Etkin (işçi çalışıyor)" if av_rt_active else "Kapalı (tarama işçisi durduruldu)"},
                {"label": "İzlenen yol sayısı", "value": str(rt.get("watched_paths", 0))},
                {"label": "İncelenen olay", "value": str(rt.get("events_seen", 0))},
                {"label": "Meşru uygulama elenen", "value": str(rt.get("legitimate_ignored", 0))},
                {"label": "Üretilen uyarı", "value": str(rt.get("alerts_emitted", 0))},
                {"label": "Yapay zekâ kotası", "value": "0 (tamamen yerel izleme)"},
                {"label": "Guardian çekirdek koruması (/etc/shadow)", "value": _kernel_prot_detail},
            ],
            "action_key": "toggle_realtime",
            "action_label": "Korumayı Duraklat" if rt_active else "Gerçek Zamanlı Korumayı Aç",
            "issue_count": len(rt_issues),
            "issue_keys": [str(i.get("key") or "") for i in rt_issues],
        }

        priv_issues = _match_issues(("realtime_password_access", "realtime_cookie_access"))
        wcats = rt.get("watched_categories") or {}
        priv_watched = int(wcats.get("password_store", 0)) + int(wcats.get("browser_cookies", 0))
        priv_st, priv_lbl = _card_state(priv_issues, measured=rt_active and priv_watched > 0, inactive=not rt_active)
        if rt_active and priv_watched > 0 and not priv_issues:
            priv_lbl = "Korunuyor"
        priv_card = {
            "id": "privacy", "title": "Gizlilik ve Parola Koruması", "icon": "lock",
            "status": priv_st, "status_tr": priv_lbl, "measured": rt_active and priv_watched > 0,
            "headline": "Korunuyor" if (rt_active and priv_watched > 0 and not priv_issues) else ("Kapalı" if not rt_active else f"{len(priv_issues)} uyarı"),
            "subtitle": (
                (f"{priv_watched} kasa izleniyor · erişen uygulama tanınır" if _acc_active
                 else f"{priv_watched} kasa izleniyor · erişen uygulama tanınmıyor")
                if rt_active else "Gerçek zamanlı koruma kapalı"
            ),
            "summary_tr": "Parola kasaları, SSH/GPG anahtarları ve tarayıcı çerezleri yetkisiz erişime karşı izlenir.",
            "details": [
                {"label": "Parola ve anahtar depoları", "value": f"{wcats.get('password_store', 0)} dizin izleniyor (KWallet, SSH, GnuPG, keyrings)"},
                {"label": "Tarayıcı çerez/giriş veritabanları", "value": f"{wcats.get('browser_cookies', 0)} profil izleniyor (Brave, Firefox, Chromium)"},
                {"label": "Erişen uygulamanın kimliği", "value": (
                    "Tanınır (Guardian çekirdek koruması etkin)" if _acc_active else
                    "Tanınmaz: yalnız dosya değişikliği görülür, okuma erişimi görülmez. "
                    "Koruma Ayarları'ndan çekirdek korumasını Polkit onayıyla açabilirsiniz")},
                {"label": "Dosya taramasında", "value": "Bu dosyalar içerik taramasına alınmaz (gizlilik); kötü amaçlı yazılım "
                    "yine de bu dosyaları açan programdan veya indirilen dosyadan yakalanır"},
                {"label": "Gizlilik garantisi", "value": "Parola, çerez ve belirteç içerikleri asla açılmaz veya okunmaz"},
                {"label": "Meşru ayrım", "value": "Doğrulanmış tarayıcı ve anahtarlık işlemlerinin kendi dosyalarına erişimi yanlış alarm üretmez"},
            ],
            "issue_count": len(priv_issues),
            "issue_keys": [str(i.get("key") or "") for i in priv_issues],
        }

        app_issues = _match_issues(("realtime_suspicious_process", "realtime_ransomware_behavior", "malware_", "suspicious_desktop_launcher", "ransomware_note_detected"))
        inv_sus = len((inv.get("suspicious") or [])) if isinstance(inv, dict) else 0
        last_scan = dict(self._last_malware_scan or self.get_state("last_malware_scan", {}) or {})
        app_measured = rt_active or bool(inv) or _broad_scan_done(last_scan)
        app_st, app_lbl = _card_state(app_issues, measured=app_measured)
        if inv_sus > 0 and app_st == "ok":
            app_st, app_lbl = "attention", f"{inv_sus} inceleme bulgusu"
        app_card = {
            "id": "suspicious_apps", "title": "Zararlı ve Şüpheli Etkinlik", "icon": "app_scan",
            "status": app_st, "status_tr": app_lbl if (app_issues or inv_sus) else ("Bulgu yok" if app_measured else "Bekliyor"),
            "measured": app_measured,
            "headline": f"{len(app_issues)} aktif uyarı" if app_issues else (f"{inv_sus} inceleme bulgusu" if inv_sus else "Tehdit saptanmadı" if app_measured else "Henüz denetlenmedi"),
            "subtitle": (
                "İncelenmesi gereken dosya veya süreç etkinliği" if (app_issues or inv_sus)
                else "Denetlenen dosya ve süreçlerde bulgu yok" if app_measured
                else "Anlık koruma kapalı, dosya taraması yapılmadı"
            ),
            "summary_tr": "İndirilen dosyalar, EICAR/IOC imzaları, fidye yazılımı davranışı ve çalışan süreç kökeni yerel olarak denetlenir.",
            "details": [
                {"label": "Gerçek zamanlı indirme ve süreç koruması", "value": "Etkin" if rt_active else "Kapalı"},
                {"label": "Son dosya taraması", "value": str(last_scan.get("summary_tr") or "Henüz çalıştırılmadı")},
                {"label": "Son derin süreç incelemesi", "value": f"{len((inv.get('legitimate') or []))} paketli · {len((inv.get('unknown') or []))} paketsiz · {inv_sus} şüpheli" if inv else "Henüz çalıştırılmadı"},
                {"label": "Görünürlük sınırı", "value": "Normal kullanıcı yetkisiyle görülebilen süreçler ve dosyalar incelenir; çekirdek içi gizlenmeler bu yöntemle dışlanamaz"},
            ],
            "action_key": "investigate_security",
            "action_label": "Süreç ve Bağlantı İncelemesi Çalıştır",
            "issue_count": len(app_issues),
            "issue_keys": [str(i.get("key") or "") for i in app_issues],
        }

        net_issues = _match_issues(("new_listening_port", "realtime_suspicious_network"))
        pub_entries = [x if "origin_class" in x else classify_listening_port(x) for x in (snap.get("listeners") or []) if x.get("public")]
        seen_p: dict[int, dict[str, Any]] = {}
        for x in pub_entries:
            pn = int(x["port"])
            if pn not in seen_p or (x.get("suspicious") and not seen_p[pn].get("suspicious")):
                seen_p[pn] = x
        verified_ports = [x for x in seen_p.values() if x.get("legitimate")]
        unverified_ports = [x for x in seen_p.values() if not x.get("legitimate")]
        net_st, net_lbl = _card_state(net_issues, measured="listeners" in snap)
        port_lines = []
        for pn in sorted(seen_p):
            e = seen_p[pn]
            tag = e.get("known_service") or e.get("proc_name") or "sahibi görülemedi"
            state_txt = "doğrulandı" if e.get("legitimate") else ("şüpheli" if e.get("suspicious") else "incelenmeli")
            port_lines.append(f"{pn} ({tag} · {state_txt})")
        net_card = {
            "id": "network", "title": "Ağ Güvenliği", "icon": "network",
            "status": net_st, "status_tr": net_lbl if net_issues else ("Normal" if "listeners" in snap else "Ölçülemedi"),
            "measured": "listeners" in snap,
            "headline": f"{len(net_issues)} ağ uyarısı" if net_issues else (f"{len(seen_p)} açık port" if seen_p else "Açık port yok"),
            "subtitle": (
                f"{len(verified_ports)} tanınan · {len(unverified_ports)} doğrulanmamış"
                if seen_p else "Dışa açık dinleyen bağlantı yok"
            ),
            "summary_tr": "Açık portlar ve dış bağlantılar süreç kökeni doğrulanarak değerlendirilir; Steam gibi meşru uygulamalar yanlış alarm üretmez.",
            "details": [
                {"label": "Dışa açık portlar ve sahiplik", "value": ", ".join(port_lines[:10]) if port_lines else "yok"},
                {"label": "Toplam yerel dinleyici", "value": str(len(snap.get("listeners") or []))},
                {"label": "Olağandışı dış port denetimi", "value": "Etkin" if rt_active else "Yalnız taramada"},
                {"label": "Görünürlük sınırı", "value": "Başka kullanıcı/root süreçlerinin soket sahipleri normal yetkiyle doğrulanamaz"},
            ],
            "issue_count": len(net_issues),
            "issue_keys": [str(i.get("key") or "") for i in net_issues],
        }

        int_issues = _match_issues(("persistence_changed", "sensitive_file_changed", "yaver_managed_file_modified", "auth_failure_burst", "realtime_persistence_event", "realtime_sensitive_file_event", "realtime_privilege_escalation", "rootkit_"))
        int_partial = not bool(_acc.get("active"))
        int_st, int_lbl = _card_state(int_issues, measured=bool(pers), partial=int_partial)
        root_file_note = (
            "/etc/shadow, /etc/sudoers ve parola/çerez depolarını açan süreç, Guardian çekirdek korumasıyla anlık "
            "kimliğiyle izleniyor; dosya içerikleri okunmaz. İzin reddiyle biten başarısız erişimler bu yöntemle görülmez."
            if _acc["active"] else
            "Guardian çekirdek koruması kurulu ancak şu an çalışmıyor; /etc/shadow ve /etc/sudoers erişimleri izlenemiyor (kapsam kısmi)."
            if _acc["installed"] else
            "/etc/shadow ve /etc/sudoers normal yetkiyle ölçülemiyor; çekirdek erişim kimliği için "
            "Koruma Ayarları'ndan isteğe bağlı Guardian çekirdek korumasını (Polkit onayı) etkinleştirebilirsiniz."
        )
        int_card = {
            "id": "integrity", "title": "Sistem Bütünlüğü", "icon": "file_shield",
            "status": int_st, "status_tr": int_lbl if int_issues else ("Korunuyor" if _acc.get("active") else "Kısmi"),
            "measured": bool(pers),
            "headline": f"{len(int_issues)} değişiklik" if int_issues else ("Korunuyor" if _acc.get("active") else "Kısmi izleme"),
            "subtitle": (
                "Başlangıç öğeleri ve kritik sistem dosyaları izleniyor"
                if (not int_issues and _acc.get("active")) else
                ("Kullanıcı başlangıç dosyaları normal · Kök dosyaları kısıtlı" if not int_issues else "Beklenmeyen dosya veya başlangıç olayı")
            ),
            "summary_tr": "Otomatik başlatma, systemd birimleri, kabuk profilleri, rootkit göstergeleri ve yetki hataları izlenir.",
            "details": [
                {"label": "Kullanıcı autostart / systemd", "value": f"{len(pers.get('autostart_files') or [])} autostart · {len(pers.get('user_systemd_units') or [])} birim"},
                {"label": "Kimlik doğrulama hataları (son tarama)", "value": str(len(j.get("auth_failures") or []))},
                {"label": "İzlenen hassas dosya metaverisi", "value": f"{len(pers.get('sensitive_metadata') or {})} hedef (içerik okunmaz)"},
                {"label": "Guardian çekirdek koruması", "value": root_file_note},
            ],
            "issue_count": len(int_issues),
            "issue_keys": [str(i.get("key") or "") for i in int_issues],
        }

        vuln_issues = _match_issues(("arch_pkg_vulnerabilities",))
        vuln_avail = bool(vulns.get("available"))
        vuln_fresh = bool(vulns.get("advisory_fresh", False))
        vuln_matched = vulns.get("matched") or []
        kev_matched = sum(1 for m in vuln_matched if m.get("actively_exploited"))
        cov_known = "coverage_gap_count" in vulns
        untracked = [str(n) for n in (vulns.get("coverage_gap_packages" if cov_known else "untracked_packages") or [])]
        untracked_n = int(vulns.get("coverage_gap_count" if cov_known else "cachyos_specific_count") or 0)
        audited_n = int(vulns.get("arch_tracked_count") or 0) + int(vulns.get("extra_audited_count") or 0)
        unseen_tr = "doğrulanamadı" if cov_known else "kapsam dışı"
        vuln_gap = vuln_avail and vuln_fresh and untracked_n > 0 and not vuln_issues
        vuln_st, vuln_lbl = _card_state(vuln_issues, measured=vuln_avail and vuln_fresh,
                                        partial=vuln_avail and (not vuln_fresh or untracked_n > 0))
        kernels = [n for n in untracked if n.startswith("linux-")]
        feed_st = self.feed_manager.get_state()
        kev_total = int(((feed_st.get("feeds") or {}).get("cisa_kev") or {}).get("count") or 0)
        # Python bağımlılık açıkları (OSV PyPI) da bu kartın kapsamındadır; özet bloklarıyla aynı sayıyı göster.
        _ext_raw = self._read_raw_extended_coverage()
        _py_cat = (_ext_raw.get("categories") or {}).get("python_deps") if isinstance(_ext_raw.get("categories"), dict) else {}
        py_vuln_n = len([x for x in ((_py_cat or {}).get("items") or []) if isinstance(x, dict)]) if isinstance(_py_cat, dict) else 0
        active_matched = [m for m in vuln_matched if isinstance(m, dict) and m.get("impact_scope") != "standby_kernel"]
        total_vuln_n = len(active_matched) + py_vuln_n
        ext_unv_n = sum(
            int(c.get("count") or 0)
            for c in (load_extended_coverage_summary(self.runtime_dir).get("categories") or [])
            if c.get("status") in ("unverified", "outdated_unknown") and int(c.get("count") or 0) > 0
        )
        if total_vuln_n and vuln_st in ("ok", "partial"):
            vuln_st = "attention"
        vuln_card = {
            "id": "vulnerabilities", "title": "Güvenlik Açıkları", "icon": "bug_shield",
            "status": vuln_st,
            "status_tr": (
                ("Kısmi · açık kaydı var" if untracked_n > 0 else "Açık kaydı var")
                if (vuln_avail and total_vuln_n and not vuln_issues)
                else ("Kısmi" if vuln_gap else (vuln_lbl if (vuln_issues or not vuln_avail or not vuln_fresh) else "Bilinen açık kaydı yok"))
            ),
            "measured": vuln_avail and vuln_fresh,
            "headline": (
                f"{total_vuln_n} doğrulanmış açık" + (f" ({kev_matched} KEV)" if kev_matched else "")
                if total_vuln_n else "Bilinen açık kaydı yok"
            ) if vuln_avail else ("Bu dağıtımda denetlenemiyor" if vulns.get("unsupported") else "Ölçülemedi"),
            "subtitle": ((f"{audited_n} paket denetlendi · {untracked_n + ext_unv_n} {unseen_tr}"
                          + (f" ({untracked_n} paket + {ext_unv_n} bileşen)" if ext_unv_n else "")
                          + (" (çekirdek dâhil)" if kernels else "")) if (untracked_n or ext_unv_n)
                         else f"{vulns.get('installed_count', 0)} paket tarandı") if vuln_avail else ("Karşılaştırma yalnız Arch paketleri için var" if vulns.get("unsupported") else "Duyuru kaynağına ulaşılamadı"),
            "summary_tr": "Paketler Arch, kernel.org, OSV, üretici duyuruları ve CISA KEV kayıtlarıyla karşılaştırılır.",
            "details": [
                {"label": "Eşleşen zafiyetli paket", "value": str(len(vuln_matched)) if vuln_avail else "ölçülemedi"},
                {"label": "CISA KEV aktif istismar eşleşmesi", "value": f"{kev_matched} eşleşme (yerel KEV kataloğu: {kev_total} CVE)"},
                {"label": "Denetlenen / doğrulanamayan", "value": f"{audited_n} / {untracked_n}"},
                *([{"label": "Çalışan kod içermeyen (tema, ayar, liste)", "value": str(vulns.get("data_only_count", 0))}] if cov_known else []),
                {"label": "Güvenliği doğrulanamayan paketler" if cov_known else "Kapsam dışı paketler (CachyOS'a özel, AUR, yerel)",
                 "value": (", ".join((kernels + [n for n in untracked if n not in kernels])[:10]) + (" …" if untracked_n > 10 else ""))
                 if untracked else "yok"},
                {"label": "Duyuru güncelliği", "value": f"Taze ({vulns.get('advisory_age_hours', 0)} sa önce)" if vuln_fresh else (vulns.get("note_tr") or "Güncel değil / çevrimdışı")},
                {"label": "Güncelleme kuralı", "value": "Kısmi sistem güncellemesi yapılmaz; tam güncelleme onaylı yürütülür"},
            ],
            "issue_count": len(vuln_issues),
            "issue_keys": [str(i.get("key") or "") for i in vuln_issues],
        }

        # Keep structured real-telemetry `view` payloads for every card without turning
        # counts (crashes, events, watched directories, open ports, packages) into meaningless bars.
        hist = self._read_recent_metric_history(limit=24)

        def _temp_state(val: float | None, warn_k: str, crit_k: str) -> tuple[str, str]:
            if not isinstance(val, (int, float)):
                return "partial", "Sensör yok"
            crit = effective_thr.get(crit_k)
            warn = effective_thr.get(warn_k)
            if isinstance(crit, (int, float)) and val >= crit:
                return "critical", "Kritik"
            if isinstance(warn, (int, float)) and val >= warn:
                return "attention", "Uyarı"
            return "ok", "Normal"

        cpu_ts, cpu_tl = _temp_state(temps.get("cpu_c"), "cpu_temp_warn_c", "cpu_temp_crit_c")
        gpu_ts, gpu_tl = _temp_state(temps.get("gpu_edge_c"), "gpu_edge_warn_c", "gpu_edge_crit_c")
        ssd_ts, ssd_tl = _temp_state(temps.get("nvme_c"), "nvme_temp_warn_c", "nvme_temp_crit_c")
        ram_t = temps.get("ddr_ram_c")
        ram_ts, ram_tl = ("ok", "Normal") if isinstance(ram_t, (int, float)) else ("partial", "Sensör yok")
        if isinstance(ram_t, (int, float)) and ram_t >= 75:
            ram_ts, ram_tl = "critical", "Kritik"
        elif isinstance(ram_t, (int, float)) and ram_t >= 60:
            ram_ts, ram_tl = "attention", "Uyarı"

        thm_card["view"] = {
            "kind": "thermal",
            "tiles": [
                {"icon": "chip", "name": "İşlemci", "value": f"{temps['cpu_c']:.1f} °C" if isinstance(temps.get("cpu_c"), (int, float)) else "—", "status": cpu_ts, "status_tr": cpu_tl},
                {"icon": "driver", "name": "GPU", "value": f"{temps['gpu_edge_c']:.1f} °C" if isinstance(temps.get("gpu_edge_c"), (int, float)) else "—", "status": gpu_ts, "status_tr": gpu_tl},
                {"icon": "disk", "name": "SSD", "value": f"{temps['nvme_c']:.1f} °C" if isinstance(temps.get("nvme_c"), (int, float)) else "—", "status": ssd_ts, "status_tr": ssd_tl},
                {"icon": "pulse", "name": "RAM", "value": f"{ram_t:.1f} °C" if isinstance(ram_t, (int, float)) else "—", "status": ram_ts, "status_tr": ram_tl},
            ],
            "extra_rows": [
                {"label": "GPU sıcak noktası (Junction)", "value": f"{temps['gpu_junction_c']:.1f} °C" if isinstance(temps.get("gpu_junction_c"), (int, float)) else "Ölçülemedi"},
                {"label": "Fan devri", "value": f"{temps['gpu_fan_rpm']} RPM" if temps.get("gpu_fan_rpm") is not None else "Ölçülemedi"},
                {"label": "GPU güç tüketimi", "value": f"{temps['gpu_power_w']:.0f} W" if isinstance(temps.get("gpu_power_w"), (int, float)) else "Ölçülemedi"},
            ],
            "history_cpu": hist["cpu_temp_c"] if len(hist["cpu_temp_c"]) >= 2 else [],
            "history_gpu": hist["gpu_edge_c"] if len(hist["gpu_edge_c"]) >= 2 else [],
        }

        # Stability: structured crashes (active vs resolved) + clean rows (no progress bars)
        resolved_stab = [
            {
                "app": str(i.get("component") or i.get("title_tr") or "Sistem olayı")[:60],
                "time_tr": _fmt_tr(i.get("resolved_at") or i.get("last_seen") or ""),
                "reason": str(i.get("possible_cause_tr") or i.get("measurements_tr") or "Neden bilinmiyor")[:110],
                "status_tr": "Çözüldü",
                "resolved": True,
            }
            for i in self.list_issues("resolved", limit=20)
            if str(i.get("rule_id") or "").startswith(("journal_oom", "jarvis_self_pss", "journal_crash"))
        ][:5]
        active_crashes = list(j.get("crash_records") or [])
        if not active_crashes and j.get("crashes"):
            for raw_c in (j.get("crashes") or [])[:5]:
                active_crashes.append({
                    "app": str(raw_c).split(":", 1)[0].strip()[:60] or "Bilinmeyen uygulama",
                    "time_tr": "Son tarama",
                    "reason": str(raw_c).split(":", 1)[1].strip()[:110] if ":" in str(raw_c) else "Neden bilinmiyor",
                    "status_tr": "Aktif inceleme",
                    "resolved": False,
                })
        stab_card["view"] = {
            "kind": "stability",
            "rows": [
                {"label": "Uygulama çökmesi", "value": f"{crash_errs} olay" if (j_full or crash_errs) else "Ölçülemedi"},
                {"label": "Bellek taşması (OOM)", "value": f"{oom_errs} olay" if (j_full or oom_errs) else "Ölçülemedi"},
                {"label": "Yaver bellek kullanımı (PSS)", "value": f"{snap.get('jarvis_pss_mib', 0):.0f} MiB ({snap.get('jarvis_procs', 1)} süreç)"},
                {"label": "Diğer sistem hataları", "value": f"{int(j.get('other_errors') or 0)} kayıt" if (j_full or j.get("other_errors")) else "Ölçülemedi"},
            ],
            "active_events": active_crashes[:6],
            "resolved_events": resolved_stab,
            "investigate_card_id": "stability",
        }

        # Storage: single meaningful disk fullness bar + separated SSD wear vs SMART health
        disk_total = snap.get("disk_root_total_gib")
        disk_used = snap.get("disk_root_used_gib")
        nvme_t = temps.get("nvme_c") if isinstance(temps.get("nvme_c"), (int, float)) else m_ssd.get("temperature_c")
        sto_card["view"] = {
            "kind": "storage",
            "disk_name": hw.get("nvme_model") or m_ssd.get("model") or "Ana Disk (/)",
            "disk_percent": float(disk_pct) if isinstance(disk_pct, (int, float)) else None,
            "capacity_tr": f"{disk_total:.1f} GiB" if isinstance(disk_total, (int, float)) else "Ölçülemedi",
            "used_free_tr": (
                f"{disk_used:.1f} GiB kullanılıyor · {disk_free:.1f} GiB boş"
                if isinstance(disk_used, (int, float)) and isinstance(disk_free, (int, float))
                else (f"{disk_free:.1f} GiB boş" if isinstance(disk_free, (int, float)) else "Ölçülemedi")
            ),
            "temp_tr": f"{float(nvme_t):.1f} °C" if isinstance(nvme_t, (int, float)) else "Bu disk türünde sensör yok" if no_smart else "Ölçülemedi",
            "status_label_tr": f"{noun} sağlık durumu" if no_smart else "SMART sağlık durumu",
            "wear_label_tr": "" if kind == "hdd" else f"{noun} aşınma sayacı",
            "spare_label_tr": "Yedek blok" if no_smart else "Medya hatası / Yedek blok",
            "smart_status_tr": sto_status_tr,
            "wear_tr": (
                f"%{wear_val} aşınma (üretici NVMe/SMART aşınma sayacı)"
                if wear_val is not None else f"{wear_range} (diskin kendi kaydı)" if wear_range else "Ölçülemedi"
            ),
            "spare_tr": f"%{spare_val}" if spare_val is not None else str(m_ssd.get("spare_tr") or "Ölçülemedi"),
            "media_errors_tr": "" if no_smart else f"{media_val} medya hatası" if media_val is not None else "Ölçülemedi",
            "investigate_card_id": "storage" if sto_issues else "",
        }

        # Performance: CPU/GPU/RAM/Disk live usage + top apps + real history sparklines (never fake!)
        cpu_now = snap.get("cpu_percent")
        gpu_dict = snap.get("gpu") or {}
        gpu_now = gpu_dict.get("gpu_busy_pct") if gpu_dict.get("gpu_busy_pct") is not None else gpu_dict.get("busy_percent")
        vram_pct = gpu_dict.get("vram_pct")
        gpu_sub = f"VRAM %{float(vram_pct):.0f}" if isinstance(vram_pct, (int, float)) else "Anlık kullanım"
        ram_used_pct = round(max(0.0, min(100.0, 100.0 - float(snap["ram_avail_pct"]))), 1) if isinstance(snap.get("ram_avail_pct"), (int, float)) else None
        perf_card["view"] = {
            "kind": "performance",
            "metrics": [
                {"icon": "chip", "name": "İşlemci", "value": f"%{cpu_now:.0f}" if isinstance(cpu_now, (int, float)) else "—", "sub": f"Bekleme %{cpu_psi:.1f}"},
                {"icon": "driver", "name": "GPU", "value": f"%{float(gpu_now):.0f}" if isinstance(gpu_now, (int, float)) else "—", "sub": gpu_sub},
                {"icon": "pulse", "name": "Bellek", "value": f"%{ram_used_pct:.0f}" if isinstance(ram_used_pct, (int, float)) else "—", "sub": f"{snap.get('ram_available_gib', 0):.1f} GiB boş"},
                {"icon": "disk", "name": "Disk", "value": f"%{disk_pct:.0f}" if isinstance(disk_pct, (int, float)) else "—", "sub": f"G/Ç bekleme %{io_psi:.1f}"},
            ],
            "top_processes": list(snap.get("top_processes") or [])[:5],
            "history_cpu": hist["cpu_pct"] if len(hist["cpu_pct"]) >= 2 else [],
            "history_ram": hist["ram_used_pct"] if len(hist["ram_used_pct"]) >= 2 else [],
        }

        hw_err_card["view"] = {
            "kind": "rows",
            "rows": [
                {"label": "Grafik sürücüsü (AMDGPU) hatası", "value": f"{amd_errs} kayıt" if (j_full or amd_errs) else "Ölçülemedi"},
                {"label": "Masaüstü / KWin hatası", "value": f"{kwin_errs} kayıt" if j.get("available") else "Ölçülemedi"},
                {"label": "Ekran kartı", "value": hw.get("gpu_model") or "Bilinmiyor"},
                {"label": "İşlemci", "value": hw.get("cpu_model") or "Bilinmiyor"},
            ],
            "investigate_card_id": "hardware_errors",
        }

        svc_card["view"] = {
            "kind": "rows",
            "rows": [
                {"label": "Hatalı sistem servisi", "value": ", ".join(sys_f[:5]) if sys_f else "Yok (tümü çalışıyor)"},
                {"label": "Hatalı kullanıcı servisi", "value": ", ".join(usr_f[:5]) if usr_f else "Yok (tümü çalışıyor)"},
            ],
            "investigate_card_id": "services" if all_f else "",
        }

        # Realtime protection: 4 separate module rows + 3 plain counters (NO progress bars!)
        priv_mod_state = "ok" if (rt_active and _acc_active) else ("partial" if rt_active else "inactive")
        priv_mod_tr = "Etkin" if (rt_active and _acc_active) else ("Kısıtlı" if rt_active else "Devre dışı")
        priv_mod_note = (
            "Parola depoları ve erişen uygulama kimliği izleniyor" if (rt_active and _acc_active)
            else ("Yalnız dosya değişikliği izleniyor · çekirdek koruması kapalı" if rt_active else "Gerçek zamanlı izleme kapalı")
        )
        int_mod_state = "ok" if (rt_active and _acc_active) else ("partial" if rt_active else "inactive")
        int_mod_tr = "Etkin" if (rt_active and _acc_active) else ("Kısıtlı" if rt_active else "Devre dışı")
        int_mod_note = (
            "Başlangıç dosyaları ve /etc/shadow, /etc/sudoers izleniyor" if (rt_active and _acc_active)
            else ("Kullanıcı başlangıç dosyaları izleniyor · kök dosyaları kısıtlı" if rt_active else "Gerçek zamanlı izleme kapalı")
        )
        rt_card["view"] = {
            "kind": "realtime",
            "modules": [
                {
                    "icon": "shield", "name": "Anlık antivirüs (dosya ve indirme)",
                    "status": "ok" if av_rt_active else "inactive",
                    "status_tr": "Etkin" if av_rt_active else "Devre dışı",
                    "note": "İndirilen ve değişen dosyalar yerel imzalarla taranır" if av_rt_active else "Tarama işçisi kapalı · Koruma Ayarları'ndan açılabilir",
                },
                {
                    "icon": "lock", "name": "Parola ve gizlilik izleme",
                    "status": priv_mod_state, "status_tr": priv_mod_tr, "note": priv_mod_note,
                },
                {
                    "icon": "file_shield", "name": "Sistem bütünlüğü",
                    "status": int_mod_state, "status_tr": int_mod_tr, "note": int_mod_note,
                },
                {
                    "icon": "network", "name": "Ağ izleme",
                    "status": "ok" if rt_active else "inactive",
                    "status_tr": "Etkin" if rt_active else "Devre dışı",
                    "note": "Açık portlar ve sıra dışı dış bağlantılar izleniyor" if rt_active else "Yalnız elle taramada denetlenir",
                },
            ],
            "counters": [
                {"label": "İncelenen olay", "value": str(int(rt.get("events_seen") or 0))},
                {"label": "İzlenen yol", "value": str(int(rt.get("watched_paths") or 0))},
                {"label": "Aktif uyarı", "value": str(len(rt_issues))},
            ],
            "investigate_card_id": "realtime",
        }

        # Privacy: monitored vaults & browser profiles list (no progress bars!) + monitoring vs blocking note
        watched_priv = list(rt.get("watched_privacy_items") or [])
        vaults = [x for x in watched_priv if x.get("category") == "password_store"]
        browsers = [x for x in watched_priv if x.get("category") == "browser_cookies"]
        priv_card["view"] = {
            "kind": "privacy",
            "vaults": vaults,
            "browsers": browsers,
            "vault_count": int(wcats.get("password_store") or len(vaults)),
            "browser_count": int(wcats.get("browser_cookies") or len(browsers)),
            "monitoring_note": (
                "İzleme ile engelleme farkı: Guardian bu dizinlere erişimi izler ve yetkisiz etkinlikte uyarı üretir; "
                "tarayıcı veya anahtarlık dosyalarını kilitlemez ve parola/anahtar içeriklerini kesinlikle okumaz."
            ),
            "identity_mode": (
                "Erişen uygulama kimliği çekirdek korumasıyla doğrulanır." if _acc_active
                else "Normal kullanıcı kipinde yalnız dosya değişikliği görülür; erişen uygulama kimliği için çekirdek koruması gerekir."
            ),
            "investigate_card_id": "privacy",
        }

        # Network: structured port rows (normal connections are NOT threats!)
        port_rows = []
        for pn in sorted(seen_p):
            e = seen_p[pn]
            app_lbl = str(e.get("known_service") or e.get("proc_name") or "Sahibi görülemedi")
            is_legit = bool(e.get("legitimate"))
            is_sus = bool(e.get("suspicious"))
            port_rows.append({
                "port": str(pn),
                "app": app_lbl,
                "scope": "Dışa açık (0.0.0.0/::)" if e.get("public") else "Yerel",
                "status": "critical" if is_sus else ("ok" if is_legit else "attention"),
                "status_tr": "Şüpheli" if is_sus else ("Normal · Tanınan" if is_legit else "İnceleme gerekli"),
            })
        net_card["view"] = {
            "kind": "network",
            "ports": port_rows[:12],
            "total_listeners": len(snap.get("listeners") or []),
            "unverified_count": len(unverified_ports),
            "investigate_card_id": "network",
        }

        # Vulnerabilities: tracked vs untracked split + matched CVEs + standby kernels + needs_review + honest partial-coverage note
        from .guardian_alerts import build_vulnerability_plain_card, resolve_verification_status
        vuln_rows = []
        for m in vuln_matched[:10]:
            m_enriched = dict(m)
            if not isinstance(m_enriched.get("simple_card"), dict):
                m_enriched.update(build_vulnerability_plain_card(m_enriched))
            sc_m = dict(m_enriched.get("simple_card") or {})
            v_st, v_lbl = resolve_verification_status(m_enriched)
            vuln_rows.append({
                "package": str(m_enriched.get("package") or ""),
                "installed": str(m_enriched.get("installed") or m_enriched.get("version") or ""),
                "fixed": str(m_enriched.get("fixed") or m_enriched.get("fixed_version") or ""),
                "fix_available": bool(m_enriched.get("fix_available")) if m_enriched.get("fix_available") is not None else (sc_m.get("recommended_action") == "update_system"),
                "risk": "Kritik · KEV" if m_enriched.get("actively_exploited") else {"Unknown": "Belirtilmemiş"}.get(str(m_enriched.get("severity") or "Orta"), str(m_enriched.get("severity") or "Orta")),
                "source": str(m_enriched.get("source") or "Arch Security Tracker") + (" + CISA KEV" if m_enriched.get("actively_exploited") else ""),
                "fix": str(m_enriched["remediation_tr"]) if m_enriched.get("remediation_tr") else "Root modunda onaylı tam sistem güncellemesi (pacman -Syu)",
                "impact_scope": str(m_enriched.get("impact_scope") or "active_system"),
                "card_key": str(sc_m.get("card_key") or f"vuln:{m_enriched.get('package') or ''}"),
                "short_title": str(sc_m.get("short_title") or ""),
                "severity_label": str(sc_m.get("severity_label") or m_enriched.get("severity_label") or ""),
                "severity_tier": str(sc_m.get("severity_tier") or m_enriched.get("severity_tier") or "attention"),
                "verification_status": str(sc_m.get("verification_status") or v_st),
                "verification_label_tr": str(sc_m.get("verification_label_tr") or v_lbl),
                "affects_summary_tr": str(sc_m.get("affects_summary_tr") or ""),
                "what_to_do_tr": str(sc_m.get("what_to_do_tr") or ""),
                "urgency_reason_tr": str(sc_m.get("urgency_reason_tr") or m_enriched.get("urgency_reason_tr") or ""),
                "recommended_action": str(sc_m.get("recommended_action") or ""),
                "primary_action": str(sc_m.get("primary_action") or ""),
                "primary_action_short_tr": str(sc_m.get("primary_action_short_tr") or ""),
                "primary_action_label_tr": str(sc_m.get("primary_action_label_tr") or ""),
                "removal_impact": sc_m.get("removal_impact"),
                "plain_what": str(m_enriched.get("plain_what") or ""),
                "plain_affects_me": str(m_enriched.get("plain_affects_me") or ""),
                "plain_risk": str(m_enriched.get("plain_risk") or m_enriched.get("plain_severity") or ""),
                "plain_severity": str(m_enriched.get("plain_severity") or ""),
                "plain_how_to_fix": str(m_enriched.get("plain_how_to_fix") or ""),
                "plain_fix_available": str(m_enriched.get("plain_fix_available") or ""),
                "simple_card": sc_m,
                "technical_details": m_enriched.get("technical_details") or sc_m.get("technical_details") or {},
            })
        ext_cov = load_extended_coverage_summary(self.runtime_dir)
        standby_view = list(vulns.get("standby_kernel_vulnerabilities") or [])[:10]
        needs_review_view = [
            x for x in (vulns.get("needs_review") or [])
            if isinstance(x, dict) and str(x.get("impact_scope") or "") != "standby_kernel"
        ][:10]
        vuln_card["view"] = {
            "kind": "vulnerabilities",
            "tracked_count": audited_n if vuln_avail else None,
            "data_only_count": int(vulns.get("data_only_count") or 0) if cov_known else None,
            "untracked_count": untracked_n if vuln_avail else None,
            "untracked_sample": (kernels + [n for n in untracked if n not in kernels])[:8],
            "running_kernel_package": str(vulns.get("running_kernel_package") or ""),
            "running_kernel_release": str(vulns.get("running_kernel_release") or ""),
            "matched": vuln_rows,
            "standby_kernel_vulnerabilities": standby_view,
            "needs_review": needs_review_view,
            "extended_coverage": ext_cov,
            "partial_note": (
                f"{untracked_n} paket (CachyOS'a özel/AUR/yerel) Arch güvenlik takipçisinin kapsamı dışındadır; tam güvenlik garantisi verilmez."
                if untracked_n > 0 else ("" if (vuln_avail and vuln_fresh) else (vulns.get("note_tr") or "Duyuru kaynağı güncel değil; tam kapsam garanti edilmez."))
            ),
            "investigate_card_id": "vulnerabilities",
        }

        app_card["view"] = {
            "kind": "rows",
            "rows": [
                {"label": "Gerçek zamanlı indirme ve süreç izleme", "value": "Etkin" if rt_active else "Devre dışı"},
                {"label": "Son dosya taraması", "value": str(last_scan.get("summary_tr") or "Henüz çalıştırılmadı")},
                {"label": "Son süreç incelemesi", "value": f"{len(inv.get('legitimate') or [])} paketli · {len(inv.get('unknown') or [])} paketsiz · {inv_sus} şüpheli" if inv else "Henüz çalıştırılmadı"},
            ],
            "investigate_card_id": "suspicious_apps",
        }

        int_card["view"] = {
            "kind": "rows",
            "rows": [
                {"label": "Başlangıç öğeleri", "value": f"{len(pers.get('autostart_files') or [])} autostart · {len(pers.get('user_systemd_units') or [])} kullanıcı birimi"},
                {"label": "Hassas dosya metaverisi", "value": f"{len(pers.get('sensitive_metadata') or {})} hedef (içerik okunmaz)"},
                {"label": "Kimlik doğrulama hatası", "value": f"{len(j.get('auth_failures') or [])} kayıt" if (j_full or j.get("auth_failures")) else "Ölçülemedi"},
                {"label": "Çekirdek koruması (/etc/shadow)", "value": "Etkin" if _acc_active else ("Kurulu ama kapalı" if _acc.get("installed") else "Kısıtlı (kurulu değil)")},
            ],
            "investigate_card_id": "integrity",
        }

        security_cards = [rt_card, priv_card, app_card, net_card, int_card, vuln_card]
        return health_cards, security_cards

    def run_scan(
        self,
        *,
        manual: bool = False,
        include_vulnerabilities: bool = True,
        allow_network: bool = True,
        snapshot_override: dict[str, Any] | None = None,
        record_baseline: bool | None = None,
    ) -> dict[str, Any]:
        if self._closed:
            return {}
        cfg = self.get_config()
        thr = dict(cfg["thresholds"])
        prev_base = self._get_previous_baseline()
        snap = snapshot_override if snapshot_override is not None else self.collect_snapshot(
            include_vulnerabilities=include_vulnerabilities,
            allow_network=allow_network,
            force_smart=bool(manual),
        )
        self._last_snap = dict(snap)
        # Cross-reference Arch vulnerability matches with local CISA KEV catalog (zero network, offline-safe)
        vulns = snap.get("vulnerabilities")
        if isinstance(vulns, dict) and isinstance(vulns.get("matched"), list):
            kev_map = self.feed_manager.load_kev_map()
            if kev_map:
                kev_hits = 0
                for item in vulns["matched"]:
                    if not isinstance(item, dict):
                        continue
                    cves = [str(c).strip().upper() for c in (item.get("issues") or [])]
                    hit_cves = [c for c in cves if c in kev_map]
                    if hit_cves:
                        item["actively_exploited"] = True
                        item["kev_cves"] = hit_cves
                        if str(item.get("severity") or "").lower() not in ("critical",):
                            item["severity"] = "Critical"
                        kev_hits += 1
                vulns["kev_count"] = kev_hits
        # Opportunistically purge expired 24h+ Computer Use trashed captures on live runs (strictly manifest-scoped)
        if snapshot_override is None:
            try:
                from ..desktop_notifications import desktop_side_effects_allowed
                if desktop_side_effects_allowed():
                    from ..computer_use_mcp import purge_expired_trashed_captures
                    purge_expired_trashed_captures()
            except Exception:
                pass
        # Apply hardware-specific thermal thresholds automatically for keys the user did not manually override
        custom_thr_keys = set(cfg.get("custom_thresholds") or [])
        for k, v in (snap.get("hw_thresholds") or {}).items():
            if k in thr and k not in custom_thr_keys:
                thr[k] = float(v)
        # Evidence-based re-evaluation of existing active issues (clears provable old false alarms!)
        if self.reevaluate_active_issues(snap):
            self._reconcile_notifications(self.list_issues("active"), snap=snap)
        findings = self.evaluate_snapshot(snap, thresholds=thr, prev_baseline=prev_base)
        # Phase 6.4 Guardian Workload Behavior Learning: passively observe clean baselines & reduce non-critical
        # workload false alarms WITHOUT ever relaxing critical ceilings or security rules.
        if self._learning_profiler is not None:
            try:
                from ..learning.guardian_profiler import detect_active_workload as _detect_wl_mode
                wl_raw = snap.get("workload") if isinstance(snap.get("workload"), dict) else {}
                wl_mode = (
                    "gaming" if wl_raw.get("gaming") else
                    "compile" if wl_raw.get("compiling") else
                    "render" if wl_raw.get("rendering") else
                    _detect_wl_mode(cpu_pct=snap.get("cpu_percent"))
                )
                sec_alert_active = any(
                    rule_domain(str(f.get("rule_id") or "")) == "security" for f in findings
                ) or bool([i for i in self.list_issues("active") if i.get("domain") == "security"])
                temps = snap.get("temps") if isinstance(snap.get("temps"), dict) else {}
                for mkey, mval in (
                    ("cpu_temp_c", temps.get("cpu_c")),
                    ("gpu_temp_c", temps.get("gpu_edge_c")),
                    ("cpu_pct", snap.get("cpu_percent")),
                    ("ram_pct", (100.0 - float(snap["ram_avail_pct"])) if isinstance(snap.get("ram_avail_pct"), (int, float)) else None),
                ):
                    if isinstance(mval, (int, float)):
                        self._learning_profiler.observe_sample(
                            workload_mode=wl_mode,
                            metric_key=mkey,
                            value=float(mval),
                            security_alert_active=sec_alert_active,
                        )
                # Filter ONLY non-critical health warnings that fall within learned heavy-workload norms
                filtered_findings = []
                for f in findings:
                    rid = str(f.get("rule_id") or "")
                    sev = str(f.get("severity") or "")
                    if rule_domain(rid) == "health" and sev not in ("critical",) and rid == "cpu_temp_warn":
                        cpu_val = (f.get("evidence") or {}).get("cpu_c")
                        if isinstance(cpu_val, (int, float)):
                            ev_res = self._learning_profiler.evaluate_metric(
                                workload_mode=wl_mode,
                                metric_key="cpu_temp_c",
                                value=float(cpu_val),
                                base_warn_threshold=float(thr.get("cpu_temp_warn_c", 85.0)),
                                rule_id=rid,
                            )
                            if ev_res.get("suppress_warning"):
                                continue
                    filtered_findings.append(f)
                findings = filtered_findings
            except Exception:
                pass
        if record_baseline if record_baseline is not None else snapshot_override is None:
            self._save_baseline(snap)

        in_game = bool((snap.get("workload") or {}).get("gaming"))
        in_dnd = bool(self._dnd_getter())

        now_ts = _iso_to_ts(snap.get("collected_at"))
        notify, resolved = self._apply_lifecycle(findings, snap, now_ts=now_ts, cfg=cfg)
        if cfg.get("notify_spoken_critical"):
            for f, _kind in notify:
                if f.get("severity") == "critical" or f.get("immediate_action_needed"):
                    f["notify_spoken"] = True
        self._deliver(notify, resolved, now_ts=now_ts, in_game=in_game, in_dnd=in_dnd)
        for f in findings:
            f.setdefault("notified", False)
            f.setdefault("deferred_reason", "")

        coverage = self._build_monitoring_coverage(snap, is_live_host=snapshot_override is None)
        cov_total = len(coverage)
        cov_active = sum(1 for c in coverage if c.get("available"))
        cov_pct = int(round((cov_active / max(1, cov_total)) * 100))
        unavailable_checks = [
            {"area": c["area"], "status": c["status"], "detail": c["detail"], "domain": c.get("domain", "health"),
             "finding_class": "unavailable"}
            for c in coverage if not c.get("available")
        ]
        coverage_label = (
            "Tam Kapsam" if cov_active == cov_total else
            ("Kısmi Kapsam" if cov_pct >= 70 else "Kısıtlı Kapsam")
        )
        confirmed_findings = [f for f in findings if f.get("finding_class") == "confirmed"]
        suspected_findings = [f for f in findings if f.get("finding_class") != "confirmed"]
        active_issues = self.list_issues("active")
        health = self._domain_status("health", active_issues, coverage)
        security = self._domain_status("security", active_issues, coverage)
        health_cards, security_cards = self.build_ui_cards(snap, active_issues, thr)
        status_label = f"Sağlık: {health['label_tr']} · Güvenlik: {security['label_tr']}"
        if unavailable_checks:
            status_label += f" · Kısmi kapsam: {len(unavailable_checks)} alan ölçülemedi"

        health_issues = [i for i in active_issues if i.get("domain") == "health"]
        security_issues = [i for i in active_issues if i.get("domain") == "security"]
        health_recs = [str(i.get("recommended_action_tr") or "") for i in health_issues[:5] if i.get("recommended_action_tr")]
        security_recs = [str(i.get("recommended_action_tr") or "") for i in security_issues[:5] if i.get("recommended_action_tr")]
        health_unavail = [u for u in unavailable_checks if u.get("domain") == "health"]
        if not health_recs:
            health_recs = (
                ["Ölçülen sağlık alanlarında sorun saptanmadı; ölçülemeyen alanlar için yetkili tarama gerekir."]
                if health_unavail else ["Ölçülen tüm sağlık alanları normal."]
            )
        recommendations = list(health_recs)
        summary_tr = (
            f"Sistem Sağlığı ve Güvenlik taraması — {status_label}. "
            f"Aktif bulgu: {len(active_issues)} · Bu taramada: {len(confirmed_findings)} kesin, "
            f"{len(suspected_findings)} şüpheli · İzleme kapsamı {cov_active}/{cov_total}."
        )
        ext_cov = load_extended_coverage_summary(self.runtime_dir)
        dash_summary = self.build_dashboard_summary(snap=snap, active_issues=active_issues)
        manifest = self.build_report_manifest(snap=snap, active_issues=active_issues)
        result = {
            "ok": True,
            "verified": True,
            "scanned_at": snap.get("collected_at") or _now_utc_iso(),
            "scanned_at_tr": _fmt_tr(snap.get("collected_at") or _now_utc_iso()),
            "live_updated_tr": datetime.now(TZ_ISTANBUL).strftime("%H:%M:%S"),
            "status_label": status_label,
            "health": health,
            "security": security,
            "card_schema": 3,
            "health_cards": health_cards,
            "security_cards": security_cards,
            "dashboard_summary": dash_summary,
            "six_blocks": dash_summary["blocks"],
            "report_manifest": manifest,
            "hw_profile": snap.get("hw_profile") or {},
            "effective_thresholds": thr,
            "realtime": self.realtime_status(),
            "active_issue_count": len(active_issues),
            "coverage_active": cov_active,
            "coverage_total": cov_total,
            "coverage_pct": cov_pct,
            "coverage_label": coverage_label,
            "confirmed_count": len(confirmed_findings),
            "suspected_count": len(suspected_findings),
            "unavailable_checks": unavailable_checks,
            "findings": findings,
            "recommendations_tr": recommendations,
            "health_recommendations_tr": health_recs,
            "security_recommendations_tr": security_recs,
            "coverage": coverage,
            "extended_coverage": ext_cov,
            "vulnerabilities": snap.get("vulnerabilities") or {},
            "metrics": {
                "cpu_percent": snap.get("cpu_percent"),
                "ram_avail_pct": snap.get("ram_avail_pct"),
                "disk_root_pct": snap.get("disk_root_pct"),
                "cpu_temp_c": (snap.get("temps") or {}).get("cpu_c"),
                "gpu_edge_c": (snap.get("temps") or {}).get("gpu_edge_c"),
                "nvme_temp_c": (snap.get("temps") or {}).get("nvme_c"),
                "ssd_latency_ms": snap.get("ssd_latency_ms"),
                "ssd_latency_state": snap.get("ssd_latency_state") or "",
                "jarvis_pss_mib": snap.get("jarvis_pss_mib"),
                "vuln_matched_count": len((snap.get("vulnerabilities") or {}).get("matched") or []),
                "standby_kernel_vuln_count": len((snap.get("vulnerabilities") or {}).get("standby_kernel_vulnerabilities") or []),
                "cachyos_specific_count": (snap.get("vulnerabilities") or {}).get("cachyos_specific_count", 0),
                "advisory_fresh": bool((snap.get("vulnerabilities") or {}).get("advisory_fresh", False)),
            },
            "summary_tr": summary_tr,
        }
        self._last_scan = result
        compact = {k: v for k, v in result.items() if k not in ("findings", "vulnerabilities")}
        try:
            self.set_state("last_scan", compact)
        except sqlite3.Error:
            pass
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        if snapshot_override is None and cfg.get("enabled", True):
            try:
                self.evaluate_security_notifications(snap=snap, active_issues=active_issues)
            except Exception:
                pass
        return result

    # ---- Evidence-Based Re-evaluation, Live 3s Refresh & Guided Remediation ----

    def _resolve_issue_with_reason(
        self,
        key: str,
        reason_tr: str,
        *,
        now_iso: str | None = None,
        include_acknowledged: bool = False,
    ) -> bool:
        ts = now_iso or _now_utc_iso()
        with self._lock, self._connect() as conn:
            if include_acknowledged:
                cur = conn.execute(
                    "UPDATE guardian_issues SET status='resolved', resolved_at=?, resolution_tr=? "
                    "WHERE key=? AND status IN ('active', 'acknowledged')",
                    (ts, reason_tr, str(key)),
                )
            else:
                cur = conn.execute(
                    "UPDATE guardian_issues SET status='resolved', resolved_at=?, last_seen=?, resolution_tr=? "
                    "WHERE key=? AND status='active'",
                    (ts, ts, reason_tr, str(key)),
                )
            conn.commit()
            return cur.rowcount > 0

    def _record_verified_normal(self, key: str, rule_id: str, component: str, title_tr: str, measurements_tr: str,
                                evidence: dict[str, Any], reason_tr: str) -> None:
        """Write a verified normal system change straight into the event history (never active, never notified)."""
        ts = _now_utc_iso()
        stamped_key = f"{key}:{ts}"
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO guardian_issues (
                       key, rule_id, domain, severity, component, title_tr, measurements_tr, evidence_json,
                       possible_cause_tr, confidence, recommended_action_tr, finding_class, status,
                       first_seen, last_seen, resolved_at, acknowledged_at, acknowledged_severity,
                       occurrences, notified_severity, last_notified_at, deferred_reason, resolution_tr
                   ) VALUES (?, ?, 'security', 'low', ?, ?, ?, ?, ?, 'yüksek', '', 'verified_normal', 'resolved',
                             ?, ?, ?, '', '', 1, '', 0, '', ?)""",
                (stamped_key, rule_id, component, title_tr, measurements_tr,
                 json.dumps(evidence, ensure_ascii=False)[:4000], reason_tr, ts, ts, ts, reason_tr),
            )
            conn.commit()

    def _reopen_issue(self, key: str) -> bool:
        ts = _now_utc_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE guardian_issues SET status='active', resolved_at='', acknowledged_at='', last_seen=?, resolution_tr='' "
                "WHERE key=? AND status IN ('resolved', 'acknowledged')",
                (ts, str(key)),
            )
            conn.commit()
            return cur.rowcount > 0

    def _close_removed_test_files(self) -> list[dict[str, Any]]:
        """Close alerts of the harmless EICAR test file once it is removed. Real malware is never closed for being
        absent: it can run and delete itself."""
        from .guardian_alerts import extract_issue_actor_and_scope, file_is_gone
        closed: list[dict[str, Any]] = []
        with self._lock, self._connect() as conn:  # asked with every summary; nearly always there is none
            if not conn.execute("SELECT 1 FROM guardian_issues WHERE status='active' AND rule_id='malware_eicar_test' LIMIT 1").fetchone():
                return closed
        for issue in self.list_issues("active"):
            if (issue.get("rule_id") == "malware_eicar_test"
                    and file_is_gone(extract_issue_actor_and_scope(issue)["target_path"])):
                reason = "Zararsız EICAR sınama dosyası artık yerinde değil."
                if self._resolve_issue_with_reason(str(issue["key"]), reason):
                    closed.append({"key": issue["key"], "rule_id": "malware_eicar_test", "reason_tr": reason})
        return closed

    def reevaluate_active_issues(self, snap: dict[str, Any]) -> list[dict[str, Any]]:
        """Re-evaluate existing active issues against fresh live evidence to clear provable old false alarms
        without ever hiding genuine active threats."""
        from .realtime_guardian import _legit_store_daemon_running, is_transient_store_temp_file

        resolved_list: list[dict[str, Any]] = self._close_removed_test_files()
        now_iso = _now_utc_iso()
        active = self.list_issues("active")
        # Also upgrade previously-acknowledged browser/store package-upgrade false alarms to `resolved`
        # with an explicit audit trail (history & occurrence counts preserved; never resolves genuine threats).
        try:
            from .realtime_guardian import reconcile_superseded_deleted_accessor
            for ack_issue in self.list_issues("acknowledged"):
                ack_rid = str(ack_issue.get("rule_id") or "")
                if ack_rid not in ("realtime_cookie_access", "realtime_password_access"):
                    continue
                rec_ok, rec_reason = reconcile_superseded_deleted_accessor(ack_issue)
                if rec_ok:
                    ack_key = str(ack_issue.get("key") or "")
                    if self._resolve_issue_with_reason(ack_key, rec_reason, now_iso=now_iso, include_acknowledged=True):
                        resolved_list.append({"key": ack_key, "rule_id": ack_rid, "reason_tr": rec_reason})
        except Exception:
            pass
        if not active:
            return resolved_list

        # Index current classified public listeners by port
        cur_listeners: dict[int, dict[str, Any]] = {}
        for x in (snap.get("listeners") or []):
            if not x.get("public"):
                continue
            entry = x if "origin_class" in x else classify_listening_port(x)
            pn = int(entry["port"])
            if pn not in cur_listeners or (entry.get("suspicious") and not cur_listeners[pn].get("suspicious")):
                cur_listeners[pn] = entry

        verified_account_mtimes: set[int] = set(self._recent_verified_account_mtimes())
        deferred_realtime: list[tuple[str, str]] = []
        # Metadata comparisons first: they carry the before/after sizes the realtime events lack.
        active.sort(key=lambda i: 0 if str(i.get("rule_id") or "") == "sensitive_file_changed" else 1)
        for issue in active:
            rid = str(issue.get("rule_id") or "")
            key = str(issue.get("key") or "")
            ev = issue.get("evidence") or {}

            # 1. Old `sensitive_file_changed` caused purely by `uid: null -> value` schema migration
            if rid == "sensitive_file_changed":
                changes = ev.get("changes") or []
                if changes and all(
                    isinstance(c, dict)
                    and isinstance(c.get("fields"), dict)
                    and bool(c["fields"])
                    and all(
                        isinstance(vals, (list, tuple)) and len(vals) == 2 and vals[0] is None
                        for vals in c["fields"].values()
                    )
                    for c in changes
                ):
                    reason = "Eski şema farkı (boş→değer) güncel kanıtla yeniden değerlendirildi; gerçek yetkisiz dosya değişikliği yok."
                    if self._resolve_issue_with_reason(key, reason, now_iso=now_iso):
                        resolved_list.append({"key": key, "rule_id": rid, "reason_tr": reason})
                    continue
                from .package_account_verify import ACCOUNT_KEYS, verify_account_file_changes
                if changes and all(isinstance(c, dict) and c.get("key") in ACCOUNT_KEYS for c in changes):
                    verdict = verify_account_file_changes(changes)
                    if verdict.get("verified"):
                        reason = f"Yanlış alarm değil, normal sistem değişikliği. {verdict['reason_tr']}"
                        if self._resolve_issue_with_reason(key, reason, now_iso=now_iso):
                            resolved_list.append({"key": key, "rule_id": rid, "reason_tr": reason})
                            verified_account_mtimes.update(int(c["fields"]["mtime"][1]) for c in changes)
                continue

            # 1a. Realtime write on an account file with no attributable process: the same package transaction the
            # metadata comparison verified above (the file has not been written since: identical mtime).
            if rid == "realtime_sensitive_file_event" and not (ev.get("accessors") or []):
                from .package_account_verify import ACCOUNT_KEYS
                tgt = str(ev.get("target") or "")
                if tgt in ACCOUNT_KEYS.values():
                    deferred_realtime.append((key, tgt))
                continue

            # 1b. "Deleted executable" alarm that was really a package upgrade of a running program (pacman -Syu
            # while the app stayed open). Same evidence rule as live detection; never decided by process name.
            if rid == "realtime_suspicious_process" and str(ev.get("exe") or "").endswith(" (deleted)"):
                from .realtime_guardian import (
                    _last_package_change_ts, _package_owner, deleted_exe_explained_by_package_upgrade,
                )
                exe = str(ev.get("exe"))
                pid = int(ev.get("pid") or 0)
                explained = False
                if pid > 0 and os.path.exists(f"/proc/{pid}"):
                    explained = deleted_exe_explained_by_package_upgrade(pid, exe)
                else:
                    path = exe[: -len(" (deleted)")]
                    pkg = _package_owner(path) if path.startswith("/") and os.path.isfile(path) else None
                    changed = _last_package_change_ts(pkg) if pkg else None
                    try:
                        first = datetime.fromisoformat(str(issue.get("first_seen") or "")).timestamp()
                    except ValueError:
                        first = None
                    explained = bool(changed and first and changed <= first)
                if explained:
                    reason = ("Yanlış alarm: program çalışırken paket güncellemesiyle dosyası yenilendi "
                              "(pacman kaydı doğruladı). Tehdit değil; programı yeniden başlatmanız yeterli.")
                    if self._resolve_issue_with_reason(key, reason, now_iso=now_iso):
                        resolved_list.append({"key": key, "rule_id": rid, "reason_tr": reason})
                continue

            # 1c. Realtime cookie/password access caused by an authorized browser/store upgraded while running
            # (strict fail-closed: requires root-owned non-writable realpath, package owner, dead PID,
            # proc_start_epoch < upgrade_ts <= first_seen, never GnuPG, never single missing evidence).
            if rid in ("realtime_cookie_access", "realtime_password_access"):
                from .realtime_guardian import reconcile_superseded_deleted_accessor
                rec_ok, rec_reason = reconcile_superseded_deleted_accessor(issue)
                if rec_ok:
                    if self._resolve_issue_with_reason(key, rec_reason, now_iso=now_iso):
                        resolved_list.append({"key": key, "rule_id": rid, "reason_tr": rec_reason})
                    continue

            # 2b. Persistence alarm for Guardian kernel protection unit or its atomic-write temp file
            if rid == "realtime_persistence_event":
                from .guardian_access_client import UNIT_NAME, is_access_unit_installer_temp, is_installed_access_unit
                tgt = str(ev.get("target") or "")
                if Path(tgt).name.startswith(f".{UNIT_NAME}-") and is_access_unit_installer_temp(tgt, wait_s=0):
                    reason = ("Yanlış alarm: Guardian çekirdek koruması kurucusunun geçici dosyasıydı; doğrulanan "
                              "birim dosyasına taşındı.")
                    if self._resolve_issue_with_reason(key, reason, now_iso=now_iso):
                        resolved_list.append({"key": key, "rule_id": rid, "reason_tr": reason})
                    continue
                if tgt and is_installed_access_unit(tgt):
                    reason = "Yanlış alarm: doğrulanmış Yaver Guardian çekirdek koruması birim dosyası."
                    if self._resolve_issue_with_reason(key, reason, now_iso=now_iso):
                        resolved_list.append({"key": key, "rule_id": rid, "reason_tr": reason})
                    continue
                # A system start-up file written by a package transaction: package-owned, byte-identical to the
                # package's mtree digest, and that package changed around the alarm (pacman.log).
                if tgt and not (ev.get("accessors") or []):
                    from .realtime_guardian import _is_system_package_path, package_explains_change
                    try:
                        first_ts = datetime.fromisoformat(str(issue.get("first_seen") or "")).timestamp()
                    except ValueError:
                        first_ts = None
                    if first_ts and _is_system_package_path(tgt):
                        explained, pkg = package_explains_change(tgt, first_ts)
                        if explained:
                            reason = (f"Yanlış alarm: dosya {pkg} paketinin güncellemesiyle yazıldı. Paket kaydı ve "
                                      "SHA-256 özeti dosyayla birebir eşleşiyor; tehdit değil.")
                            if self._resolve_issue_with_reason(key, reason, now_iso=now_iso):
                                resolved_list.append({"key": key, "rule_id": rid, "reason_tr": reason})
                            continue

            # 2c. Persistence scan alarm solely for verified Yaver Guardian kernel protection unit
            if rid == "persistence_changed":
                from .guardian_access_client import UNIT_NAME, UNIT_PATH, is_installed_access_unit
                sys_units = [str(u) for u in (ev.get("system_units") or [])]
                others = any(ev.get(k) for k in ("new_autostart", "user_units", "system_autostart"))
                if not others and sys_units and all(u == UNIT_NAME for u in sys_units) and is_installed_access_unit(UNIT_PATH):
                    reason = "Yanlış alarm: doğrulanmış Yaver Guardian çekirdek koruması birim dosyası."
                    if self._resolve_issue_with_reason(key, reason, now_iso=now_iso):
                        resolved_list.append({"key": key, "rule_id": rid, "reason_tr": reason})
                    continue

            # 2e. Self-integrity "HMAC downgraded" alarm: an older/locked-keyring Guardian writer used to rewrite its own
            # signed manifest unsigned. Closed only when the manifest now verifies with the KWallet key AND every
            # protected file matches; any other tamper reason stays active.
            if rid == "guardian_self_tampered":
                reasons = [str(t.get("reason") or "") for t in (ev.get("tampered_files") or []) if isinstance(t, dict)]
                if reasons and all("düşürülmüş" in r for r in reasons):
                    cur = self.feed_manager.check_self_integrity(config_snapshot=self._security_config_snapshot())
                    if cur.get("ok") and cur.get("hmac_protected") and not cur.get("tampered"):
                        reason = ("Güncel denetim: bütünlük kaydı KWallet imzasıyla doğrulandı ve tüm koruma dosyaları "
                                  "eşleşiyor. Eski uyarı, Guardian'ın kendi kaydını imzasız yeniden yazmasından kaynaklıydı.")
                        if self._resolve_issue_with_reason(key, reason, now_iso=now_iso):
                            resolved_list.append({"key": key, "rule_id": rid, "reason_tr": reason})
                continue

            # 2d. User unit alarm where every unit is byte-identical to Yaver' own rendered unit (e.g. the Guardian
            # daemon unit, whose ledger entry an earlier installer bug failed to write).
            if rid == "persistence_changed":
                units = [str(u) for u in (ev.get("user_units") or [])]
                others = any(ev.get(k) for k in ("new_autostart", "system_autostart", "system_units", "user_units_local"))
                unit_dir = Path.home() / ".config" / "systemd" / "user"
                if units and not others and all(_is_jarvis_rendered_unit(unit_dir / u) for u in units):
                    reason = ("Normal sistem değişikliği: Yaver'in kendi oluşturduğu birim "
                              f"({', '.join(units)}); içerik Yaver şablonuyla birebir aynı.")
                    if self._resolve_issue_with_reason(key, reason, now_iso=now_iso):
                        resolved_list.append({"key": key, "rule_id": rid, "reason_tr": reason})
                    continue

            # 1c. A start-up item alarm whose every reported file now sits in Yaver' quarantine vault (e.g. the
            # sibling alarm of the same file was remediated). A file merely missing is NOT auto-closed.
            if rid in ("persistence_changed", "realtime_persistence_event"):
                home_auto = Path.home() / ".config" / "autostart"
                if rid == "realtime_persistence_event":
                    paths = [str(ev.get("target") or "")] if ev.get("target") else []
                else:
                    extra = [ev.get(k) for k in ("user_units", "system_autostart", "system_units")]
                    paths = [] if any(extra) else [str(home_auto / str(fn)) for fn in (ev.get("new_autostart") or [])]
                if paths and all(p and not Path(p).exists() for p in paths):
                    vaulted = {str(it.get("original_path") or "") for it in self.list_quarantine_items()
                               if it.get("status") == "quarantined"}
                    for it in self.list_quarantine_items():
                        if it.get("status") == "quarantined":
                            vaulted.update(str(f.get("original") or "") for f in (it.get("files") or []))
                    if all(p in vaulted for p in paths):
                        reason = "Bildirilen başlangıç öğesi Yaver karantina kasasında; oturum açılışında çalışmaz."
                        if self._resolve_issue_with_reason(key, reason, now_iso=now_iso):
                            resolved_list.append({"key": key, "rule_id": rid, "reason_tr": reason})
                continue

            # 2. Old `new_listening_port` where every flagged port is now verified legitimate (e.g. Steam 27036) or closed
            if rid == "new_listening_port":
                ports = [int(p) for p in (ev.get("new_ports") or []) if str(p).isdigit()]
                if not ports:
                    continue
                all_safe = True
                notes: list[str] = []
                for pn in ports:
                    live = cur_listeners.get(pn)
                    if live is None:
                        notes.append(f"port {pn} artık dinlemiyor")
                    elif live.get("legitimate") and not live.get("suspicious"):
                        notes.append(f"port {pn} doğrulandı ({live.get('known_service') or live.get('proc_name')})")
                    else:
                        all_safe = False
                        break
                if all_safe:
                    reason = f"Kanıta dayalı yeniden değerlendirme: {', '.join(notes)}; yanlış alarm düzeltildi."
                    if self._resolve_issue_with_reason(key, reason, now_iso=now_iso):
                        resolved_list.append({"key": key, "rule_id": rid, "reason_tr": reason})
                continue

            # 2c. Fanotify access alarm whose every reader is now a recognised legitimate reader of that store (e.g.
            # the login manager unlocking KWallet via PAM). Package ownership is re-resolved; names are never trusted.
            if rid in ("realtime_password_access", "realtime_cookie_access") and ev.get("source") == "fanotify":
                from .guardian_access_client import expected_packages, package_owner
                accessors = [a for a in (ev.get("accessors") or []) if isinstance(a, dict)]
                expected = expected_packages(str(ev.get("tag") or ""), package_owner)
                legit = bool(accessors) and bool(expected) and all(
                    (exe := str(a.get("exe") or "")) and not exe.endswith(" (deleted)")
                    and package_owner(exe) in expected for a in accessors)
                if legit:
                    names = ", ".join(sorted({str(a.get("exe")) for a in accessors}))
                    reason = (f"Yanlış alarm: açan program ({names}) bu deponun meşru okuyucusu olarak doğrulandı "
                              "(paket sahipliğiyle).")
                    if self._resolve_issue_with_reason(key, reason, now_iso=now_iso):
                        resolved_list.append({"key": key, "rule_id": rid, "reason_tr": reason})
                    continue

            # 2d. Inotify access alarm whose only event was a read-only open of the store *directory* (IN_ISDIR, no write
            # bit): a file search or backup walking the folder, not a read of cookies or passwords. New events of this
            # kind are no longer raised; this clears the ones recorded before that fix, from their own event mask.
            if rid in ("realtime_password_access", "realtime_cookie_access") and ev.get("source") != "fanotify":
                from .guardian_alerts import _directory_listing_only
                # The issue is per store and keeps the latest event; any other actor seen on it keeps it open.
                if _directory_listing_only(ev) and len(set(ev.get("seen_actors") or [])) <= 1:
                    reason = ("Yanlış alarm: yalnız depo klasörünün içeriği listelendi (ör. dosya araması); çerez veya "
                              "parola dosyası açılmadı ve içerik okunmadı.")
                    if self._resolve_issue_with_reason(key, reason, now_iso=now_iso):
                        resolved_list.append({"key": key, "rule_id": rid, "reason_tr": reason})
                    continue

            # 3. Old `realtime_password_access` for transient `.temp-*` atomic keyring write with no suspicious process
            if rid == "realtime_password_access":
                tname = str(ev.get("target_name") or "")
                tag = str(ev.get("tag") or "")
                accessors = ev.get("accessors") or []
                if (
                    not accessors
                    and tag != "synthetic_test"
                    and is_transient_store_temp_file(tname)
                    and _legit_store_daemon_running(tag)
                ):
                    reason = f"Kısa ömürlü anahtarlık geçici dosyası ({tname}) doğrulanan sistem anahtarlığı işlemi olarak yeniden değerlendirildi."
                    if self._resolve_issue_with_reason(key, reason, now_iso=now_iso):
                        resolved_list.append({"key": key, "rule_id": rid, "reason_tr": reason})
                continue

        for key, tgt in deferred_realtime:
            try:
                mtime = int(os.stat(tgt).st_mtime)
            except OSError:
                continue
            if mtime in verified_account_mtimes:
                reason = ("Normal sistem değişikliği: bu yazma, doğrulanmış paket kurulumunun sistem hesabı eklemesiydi "
                          "(dosya o andan beri değişmedi).")
                if self._resolve_issue_with_reason(key, reason, now_iso=now_iso):
                    resolved_list.append({"key": key, "rule_id": "realtime_sensitive_file_event", "reason_tr": reason})

        return resolved_list

    def _recent_verified_account_mtimes(self, days: float = 7.0) -> list[int]:
        """mtimes of account-file changes already verified as package operations (event history)."""
        cutoff = datetime.fromtimestamp(time.time() - days * 86400, tz=timezone.utc).isoformat()
        out: list[int] = []
        try:
            with self._lock, self._connect() as conn:
                rows = conn.execute(
                    "SELECT evidence_json FROM guardian_issues WHERE finding_class='verified_normal' "
                    "AND key LIKE 'sensitive_file_changed:package_accounts:%' AND last_seen >= ?", (cutoff,)).fetchall()
        except Exception:
            return out
        for r in rows:
            try:
                for c in (json.loads(r[0] or "{}").get("changes") or []):
                    out.append(int(c["fields"]["mtime"][1]))
            except (ValueError, KeyError, TypeError, IndexError):
                continue
        return out

    def refresh_live_metrics(self) -> dict[str, Any]:
        """Fast (~15-30ms), zero-network, zero-AI live refresh for Health & Security pages (runs every 3s while visible)."""
        if not self._last_snap:
            return self.run_scan(manual=False, include_vulnerabilities=False, allow_network=False)
        vm = psutil.virtual_memory()
        swap = psutil.swap_memory()
        from ..telemetry import system_root
        disk = psutil.disk_usage(system_root())
        psi = read_linux_psi()
        temps = read_sensors_temps()
        ssd_io = read_ssd_io_stat()
        ssd_latency_ms = self._last_snap.get("ssd_latency_ms")
        ssd_latency_state = self._last_snap.get("ssd_latency_state") or "unavailable"
        if ssd_io.get("available") and self._prev_ssd_io and self._prev_ssd_io.get("device") == ssd_io.get("device"):
            d_ops = max(0, (ssd_io["reads"] - self._prev_ssd_io["reads"]) + (ssd_io["writes"] - self._prev_ssd_io["writes"]))
            d_ms = max(0, (ssd_io["read_ms"] - self._prev_ssd_io["read_ms"]) + (ssd_io["write_ms"] - self._prev_ssd_io["write_ms"]))
            if d_ops > 0:
                ssd_latency_ms = round(d_ms / float(d_ops), 2)
                ssd_latency_state = "measured"
            else:
                ssd_latency_state = "no_io"
            self._prev_ssd_io = ssd_io
        now_m = time.monotonic()
        if self._failed_svc_cache is None or (now_m - self._failed_svc_cache_ts) >= 30.0:
            failed_svc = read_failed_services()
            self._failed_svc_cache = failed_svc
            self._failed_svc_cache_ts = now_m
        else:
            failed_svc = self._failed_svc_cache
        cpu_pct = self._cpu_percent_since_last_sample()

        snap = dict(self._last_snap)
        snap.update({
            "cpu_percent": cpu_pct,
            "ram_available_gib": round(vm.available / (1024 ** 3), 2),
            "ram_avail_pct": round((vm.available / vm.total) * 100.0, 1) if vm.total else 100.0,
            "swap_percent": round(float(swap.percent), 1),
            "disk_root_pct": round(float(disk.percent), 1),
            "disk_root_free_gib": round(disk.free / (1024 ** 3), 1),
            "psi": psi,
            "temps": temps,
            "ssd_io": ssd_io,
            "ssd_latency_ms": ssd_latency_ms,
            "ssd_latency_state": ssd_latency_state,
            "failed_services": failed_svc,
        })
        self._last_snap = snap

        # Immediately catch critical thermal or failed-service events without waiting 5 minutes
        cfg = self.get_config()
        thr = dict(self._last_scan.get("effective_thresholds") or cfg["thresholds"])
        crit_alerts: list[dict[str, Any]] = []
        cpu_c = temps.get("cpu_c")
        if isinstance(cpu_c, (int, float)) and cpu_c >= thr["cpu_temp_crit_c"]:
            crit_alerts.append({
                "id": f"live-{uuid.uuid4().hex[:8]}", "rule_id": "cpu_temp_crit", "domain": "health",
                "severity": "critical", "component": "Sıcaklık ve Soğutma",
                "title_tr": "İşlemci sıcaklığı kritik sınırda",
                "measurements_tr": f"İşlemci={cpu_c:.1f} °C (kritik eşik {thr['cpu_temp_crit_c']:.0f} °C)",
                "evidence": {"cpu_c": cpu_c, "threshold": thr["cpu_temp_crit_c"], "live": True},
                "possible_cause_tr": "Yoğun yük altında soğutma yetersizliği veya fan sorunu.",
                "confidence": "yüksek", "recommended_action_tr": "Ağır işlemi durdurun ve soğutma fanlarını kontrol edin.",
                "immediate_action_needed": True, "finding_class": "confirmed", "created_at": _now_utc_iso(),
            })
        if crit_alerts:
            now_ts = time.time()
            notify, resolved = self._apply_lifecycle(crit_alerts, snap, now_ts=now_ts, cfg=cfg)
            self._deliver(notify, resolved, now_ts=now_ts, in_game=False, in_dnd=bool(self._dnd_getter()))

        active = self.list_issues("active")
        h_cards, s_cards = self.build_ui_cards(snap, active, thr)
        if self._last_scan:
            self._last_scan["health_cards"] = h_cards
            self._last_scan["security_cards"] = s_cards
            self._last_scan["live_updated_tr"] = datetime.now(TZ_ISTANBUL).strftime("%H:%M:%S")
            self._last_scan["realtime"] = self.realtime_status()
            m = dict(self._last_scan.get("metrics") or {})
            m.update({
                "cpu_percent": cpu_pct,
                "ram_avail_pct": snap["ram_avail_pct"],
                "disk_root_pct": snap["disk_root_pct"],
                "cpu_temp_c": temps.get("cpu_c"),
                "gpu_edge_c": temps.get("gpu_edge_c"),
                "nvme_temp_c": temps.get("nvme_c"),
                "ssd_latency_ms": ssd_latency_ms,
                "ssd_latency_state": ssd_latency_state,
            })
            self._last_scan["metrics"] = m
        return dict(self._last_scan)

    def remediate_issue(self, key: str, *, approved: bool = False) -> dict[str, Any]:
        """'Sorunu çöz' engine: re-verify -> identify root cause -> apply safe fix or request approval -> verify -> support rollback."""
        issue = next((i for i in self.list_issues("active", limit=200) if str(i.get("key") or "") == str(key)), None)
        if issue is None:
            return {"ok": False, "status": "not_found", "key": key, "summary_tr": "Aktif uyarı bulunamadı veya zaten çözüldü."}

        rid = str(issue.get("rule_id") or "")
        ev = issue.get("evidence") or {}
        rem_id = f"rem-{uuid.uuid4().hex[:10]}"

        def _store(rec: dict[str, Any]) -> dict[str, Any]:
            self._last_remediation = dict(rec)
            self._remediations = [dict(rec), *self._remediations][:30]
            if callable(self._on_changed):
                try:
                    self._on_changed()
                except Exception:
                    pass
            return rec

        # Case 1: Listening port alert — re-verify live port & process origin!
        if rid == "new_listening_port":
            live_listeners = read_listening_ports(resolve_owners=True)
            by_port: dict[int, dict[str, Any]] = {}
            for x in live_listeners:
                if x.get("public"):
                    pn = int(x["port"])
                    if pn not in by_port or (x.get("suspicious") and not by_port[pn].get("suspicious")):
                        by_port[pn] = x
            ports = [int(p) for p in (ev.get("new_ports") or []) if str(p).isdigit()]
            safe_notes, closed_unverified, risky = [], [], []
            for pn in ports:
                info = by_port.get(pn)
                if info is None:
                    closed_unverified.append(pn)
                elif info.get("legitimate") and not info.get("suspicious"):
                    safe_notes.append(f"Port {pn}: {info.get('reason_tr')}")
                else:
                    risky.append(info)
            if not risky and safe_notes and not closed_unverified:
                reason = f"Yeniden doğrulandı: {' · '.join(safe_notes)}. Yanlış alarm düzeltildi (meşru uygulama/port kapatılmadı)."
                self._resolve_issue_with_reason(key, reason)
                self.run_scan(manual=False, include_vulnerabilities=False, allow_network=False)
                return _store({
                    "id": rem_id, "ok": True, "status": "resolved", "key": key, "rule_id": rid,
                    "title_tr": "Yanlış alarm düzeltildi",
                    "root_cause_tr": " · ".join(safe_notes),
                    "action_taken_tr": "Meşru uygulama bağlantısı kapatılmadı; uyarı kanıta dayanarak çözüldü ve yeniden tarandı.",
                    "verified": True, "can_rollback": True, "rollback_kind": "reopen_issue",
                    "rollback_data": {"key": key},
                })
            if not risky and closed_unverified:
                # NEVER mark resolved merely because the port/process exited without proving benign provenance!
                plist = ", ".join(str(p) for p in closed_unverified[:6])
                return _store({
                    "id": rem_id, "ok": True, "status": "guided", "key": key, "rule_id": rid,
                    "title_tr": "Port kapandı — inceleme gerekiyor (çözüldü sayılmadı)",
                    "root_cause_tr": f"Port {plist} şu an dinlemiyor, ancak açan uygulamanın güvenilir olduğu kanıtlanmadı.",
                    "action_taken_tr": "Süreç kapandığı için uyarı otomatik 'çözüldü' işaretlenmedi. Bu portu siz başlattıysanız 'Doğruladım' ile inceleme kaydına alabilirsiniz; aksi halde son çalıştırdığınız programları kontrol edin.",
                    "verified": False, "can_rollback": False,
                })
            # Genuine risky user-owned process listening on a public port -> require explicit approval before SIGTERM!
            own_uid = os.getuid()
            target = risky[0]
            t_pid = target.get("pid")
            can_terminate = False
            if isinstance(t_pid, int) and t_pid > 1 and t_pid != os.getpid():
                try:
                    st_uid = Path(f"/proc/{t_pid}").stat().st_uid
                    can_terminate = (st_uid == own_uid)
                except OSError:
                    can_terminate = False
            if can_terminate and not approved:
                return _store({
                    "id": rem_id, "ok": True, "status": "needs_approval", "key": key, "rule_id": rid,
                    "title_tr": "Onay gerekli: Doğrulanmayan dinleyen süreci durdur",
                    "root_cause_tr": target.get("reason_tr") or f"Port {target['port']} doğrulanmayan süreçle açık.",
                    "proposed_action_tr": f"Süreç {target.get('proc_name') or '?'} (PID {t_pid} · {target.get('exe') or 'yol yok'}) güvenli biçimde sonlandırılacak (SIGTERM) ve portun kapandığı yeniden taranarak doğrulanacak.",
                    "risk_tr": "Süreç durdurulur; bu programı siz başlattıysanız kaydedilmemiş veri kapanabilir.",
                    "verified": False, "can_rollback": False,
                })
            if can_terminate and approved:
                import signal as _sig
                try:
                    os.kill(int(t_pid), _sig.SIGTERM)
                    time.sleep(0.35)
                except ProcessLookupError:
                    pass
                except PermissionError as exc:
                    return _store({
                        "id": rem_id, "ok": False, "status": "error", "key": key, "rule_id": rid,
                        "title_tr": "Yetki yetersiz", "root_cause_tr": str(exc),
                        "action_taken_tr": "Süreç sonlandırılamadı.", "verified": False, "can_rollback": False,
                    })
                # Re-verify port is closed
                after_ports = {int(x["port"]) for x in read_listening_ports(resolve_owners=False) if x.get("public")}
                still_open = int(target["port"]) in after_ports
                if not still_open:
                    self._resolve_issue_with_reason(key, f"Doğrulanmayan süreç (PID {t_pid}) kullanıcı onayıyla sonlandırıldı; port {target['port']} kapandığı doğrulandı.")
                    self.run_scan(manual=False, include_vulnerabilities=False, allow_network=False)
                    return _store({
                        "id": rem_id, "ok": True, "status": "resolved", "key": key, "rule_id": rid,
                        "title_tr": "Riskli port kapatıldı ve doğrulandı",
                        "root_cause_tr": target.get("reason_tr") or "",
                        "action_taken_tr": f"PID {t_pid} sonlandırıldı; port {target['port']} artık dinlemiyor.",
                        "verified": True, "can_rollback": False,
                    })
                return _store({
                    "id": rem_id, "ok": False, "status": "guided", "key": key, "rule_id": rid,
                    "title_tr": "Port hâlâ açık",
                    "root_cause_tr": f"SIGTERM sonrası port {target['port']} açık kaldı.",
                    "action_taken_tr": "Süreci başlatan servisi (`systemctl status`) kontrol edin.",
                    "verified": False, "can_rollback": False,
                })
            return _store({
                "id": rem_id, "ok": True, "status": "guided", "key": key, "rule_id": rid,
                "title_tr": "Yönetici yetkisi gerektiren açık port",
                "root_cause_tr": target.get("reason_tr") or f"Port {target['port']} başka kullanıcı/sistem yetkisinde.",
                "action_taken_tr": "Yaver normal kullanıcı yetkisiyle sistem servisini kapatmaz. Terminalde `ss -tulpn` ile inceleyip gerekirse ilgili servisi durdurun.",
                "verified": False, "can_rollback": False,
            })

        # Case 2: Sensitive file changed — re-evaluate schema false alarm vs real change
        if rid == "sensitive_file_changed":
            changes = ev.get("changes") or []
            only_schema = bool(changes) and all(
                isinstance(c, dict) and isinstance(c.get("fields"), dict) and bool(c["fields"])
                and all(isinstance(v, (list, tuple)) and len(v) == 2 and v[0] is None for v in c["fields"].values())
                for c in changes
            )
            if only_schema:
                reason = "Yeniden doğrulandı: Eski şema güncellemesi kaynaklı uid farkıydı; gerçek dosya değişikliği yok."
                self._resolve_issue_with_reason(key, reason)
                self.run_scan(manual=False, include_vulnerabilities=False, allow_network=False)
                return _store({
                    "id": rem_id, "ok": True, "status": "resolved", "key": key, "rule_id": rid,
                    "title_tr": "Yanlış alarm düzeltildi",
                    "root_cause_tr": "Eski sürüm temel kaydında `uid` alanı yoktu (boş→mevcut sahip).",
                    "action_taken_tr": "Dosyalara dokunulmadı; yanlış alarm çözüldü ve temel kayıt güncellendi.",
                    "verified": True, "can_rollback": True, "rollback_kind": "reopen_issue",
                    "rollback_data": {"key": key},
                })
            return _store({
                "id": rem_id, "ok": True, "status": "guided", "key": key, "rule_id": rid,
                "title_tr": "İnceleme gerekli: Hassas dosya metaverisi değişti",
                "root_cause_tr": str(issue.get("measurements_tr") or "Dosya boyutu, izni veya zaman damgası değişti."),
                "action_taken_tr": "Yaver hassas dosya içeriğini okumaz ve otomatik değiştirmez. Değişiklik size aitse 'Doğruladım' ile kapatın; değilse dosyayı inceleyin.",
                "verified": False, "can_rollback": False,
            })

        # Case 3: Realtime password/cookie access — check transient keyring temp file vs real process
        if rid in ("realtime_password_access", "realtime_cookie_access"):
            from .realtime_guardian import _legit_store_daemon_running, is_transient_store_temp_file
            tname = str(ev.get("target_name") or "")
            tag = str(ev.get("tag") or "")
            accessors = ev.get("accessors") or []
            if not accessors and tag != "synthetic_test" and is_transient_store_temp_file(tname) and _legit_store_daemon_running(tag):
                reason = f"Yeniden doğrulandı: {tname} geçici anahtarlık dosyası normal sistem anahtarlığı işlemi; yanlış alarm düzeltildi."
                self._resolve_issue_with_reason(key, reason)
                self.run_scan(manual=False, include_vulnerabilities=False, allow_network=False)
                return _store({
                    "id": rem_id, "ok": True, "status": "resolved", "key": key, "rule_id": rid,
                    "title_tr": "Yanlış alarm düzeltildi",
                    "root_cause_tr": f"Doğrulanan sistem anahtarlığı geçici dosya ({tname}) yazdı.",
                    "action_taken_tr": "Anahtarlık dosyasına dokunulmadı; uyarı çözüldü ve yeniden tarandı.",
                    "verified": True, "can_rollback": True, "rollback_kind": "reopen_issue",
                    "rollback_data": {"key": key},
                })
            # Check if accessing PID is still alive — NEVER mark resolved merely because the process exited!
            alive = [a for a in accessors if isinstance(a.get("pid"), int) and Path(f"/proc/{a['pid']}").exists()]
            if not alive:
                return _store({
                    "id": rem_id, "ok": True, "status": "guided", "key": key, "rule_id": rid,
                    "title_tr": "Erişen süreç sonlandı — inceleme gerekli (çözüldü sayılmadı)",
                    "root_cause_tr": str(issue.get("measurements_tr") or "Parola veya çerez deposuna erişen süreç artık çalışmıyor."),
                    "action_taken_tr": (
                        "Süreç kapandığı için olay zararsız varsayılmadı ve 'çözüldü' olarak kapatılmadı. "
                        "Bu erişimin size ait olduğundan eminseniz 'Doğruladım' ile işaretleyin; şüpheniz varsa ilgili hesap parolalarınızı değiştirin."
                    ),
                    "risk_tr": "Süreç kapansa bile erişim sırasında veri okunmuş olabilir.",
                    "verified": False, "can_rollback": False,
                })
            return _store({
                "id": rem_id, "ok": True, "status": "guided", "key": key, "rule_id": rid,
                "title_tr": "Aktif erişim sürüyor",
                "root_cause_tr": f"Aktif süreç: {alive[0].get('name')} (PID {alive[0].get('pid')})",
                "action_taken_tr": "Sürecin kaynağını doğrulayın ve yetkisizse sonlandırıp ilgili parolaları değiştirin.",
                "verified": False, "can_rollback": False,
            })

        # Case 4: User autostart persistence change — quarantine user .desktop entry with full 1-click rollback!
        if rid in ("persistence_changed", "realtime_persistence_event"):
            home_auto = Path.home() / ".config" / "autostart"
            targets: list[Path] = []
            if rid == "realtime_persistence_event" and ev.get("target"):
                p = Path(str(ev["target"]))
                if p.is_file() and (p.parent == home_auto or str(p).startswith(str(self.runtime_dir))):
                    targets.append(p)
            else:
                for fn in (ev.get("new_autostart") or []):
                    p = home_auto / str(fn)
                    if p.is_file():
                        targets.append(p)
            if not targets:
                return _store({
                    "id": rem_id, "ok": True, "status": "guided", "key": key, "rule_id": rid,
                    "title_tr": "Dosya konumunda bulunamadı — karantina uygulanmadı",
                    "root_cause_tr": "Bildirilen başlangıç öğesi şu an o konumda yok; karantina işlemi yapılmadı.",
                    "action_taken_tr": "Dosya silinmiş veya taşınmış olabilir. Başka bir yere taşınıp taşınmadığını kontrol edin; kendiniz kaldırdıysanız 'Doğruladım' ile işaretleyin.",
                    "verified": False, "can_rollback": False,
                })
            if not approved:
                names = ", ".join(p.name for p in targets[:4])
                return _store({
                    "id": rem_id, "ok": True, "status": "needs_approval", "key": key, "rule_id": rid,
                    "title_tr": "Onay gerekli: Başlangıç öğesini karantinaya al",
                    "root_cause_tr": f"Oturum başlangıcına eklenen dosya: {names}",
                    "proposed_action_tr": f"Dosya silinmez; Yaver karantina kasasına taşınır ({names}). Karantina sekmesinden istediğinizde geri yükleyebilir veya onaylayarak kalıcı silebilirsiniz.",
                    "risk_tr": "İlgili uygulama oturum açılışında otomatik başlamaz; geri yükleme ile eski yerine döner.",
                    "verified": False, "can_rollback": True,
                })
            qdir = self.runtime_dir / "quarantine" / rem_id
            qdir.mkdir(parents=True, mode=0o700, exist_ok=True)
            moved: list[dict[str, Any]] = []
            for p in targets:
                if p.is_symlink() or not p.is_file():
                    continue
                raw_bytes = p.read_bytes()
                sha = hashlib.sha256(raw_bytes).hexdigest()
                size_b = len(raw_bytes)
                orig_mode = stat.S_IMODE(p.stat().st_mode)
                # Neutral name: no extension a launcher/file manager could act on (.desktop, .sh, ...).
                dst = qdir / f"{sha[:16]}.quarantined"
                shutil.move(str(p), str(dst))
                os.chmod(dst, 0o400)  # not executable, not readable by other users; vault dir is 0700
                # Strictly verify isolation before claiming quarantine.
                if (not dst.is_file() or p.exists() or stat.S_IMODE(dst.stat().st_mode) & 0o177
                        or hashlib.sha256(dst.read_bytes()).hexdigest() != sha):
                    raise RuntimeError(f"Karantina doğrulaması başarısız: {p.name}")
                moved.append({
                    "name": p.name,
                    "original": str(p),
                    "quarantined": str(dst),
                    "sha256": sha,
                    "size_bytes": size_b,
                    "original_mode": oct(orig_mode),
                    "isolation_tr": "Çalıştırma izni kaldırıldı (0400), uzantısız adla 0700 kasada saklanıyor; SHA-256 kayıtlı.",
                })
            if not moved:
                shutil.rmtree(qdir, ignore_errors=True)
                return _store({
                    "id": rem_id, "ok": False, "status": "guided", "key": key, "rule_id": rid,
                    "title_tr": "Karantina uygulanamadı",
                    "root_cause_tr": "Karantinaya alınabilir düzenli dosya doğrulanamadı (simgesel bağlantılar taşınmaz).",
                    "action_taken_tr": "Dosyayı elle inceleyin.",
                    "verified": False, "can_rollback": False,
                })
            manifest_doc = {
                "id": rem_id,
                "key": key,
                "rule_id": rid,
                "status": "quarantined",
                "quarantined_at": _now_utc_iso(),
                "reason_tr": str(issue.get("measurements_tr") or issue.get("title_tr") or "Doğrulanmayan oturum başlangıç öğesi"),
                "evidence": ev,
                "files": moved,
            }
            (qdir / "manifest.json").write_text(json.dumps(manifest_doc, ensure_ascii=False, indent=2), encoding="utf-8")
            self._resolve_issue_with_reason(key, f"Başlangıç öğesi karantinaya alındı ve doğrulandı ({', '.join(m['name'] for m in moved)}).")
            self.run_scan(manual=False, include_vulnerabilities=False, allow_network=False)
            return _store({
                "id": rem_id, "ok": True, "status": "resolved", "key": key, "rule_id": rid,
                "title_tr": "Başlangıç öğesi karantinaya alındı ve doğrulandı",
                "root_cause_tr": "Doğrulanmayan otomatik başlatma kaydı kullanıcı oturumundan yalıtıldı.",
                "action_taken_tr": f"Karantinaya alınan dosya: {', '.join(m['name'] for m in moved)}. Karantina sekmesinden geri yükleyebilir veya kalıcı silebilirsiniz.",
                "verified": True, "can_rollback": True, "rollback_kind": "restore_quarantine",
                "rollback_data": {"key": key, "files": moved, "qdir": str(qdir), "quarantine_id": rem_id},
            })

        # Case 5: Failed systemd services — re-verify; safely restart/reset user units on approval; guide for system units
        if rid == "systemd_failed_services":
            live_f = read_failed_services()
            sys_f = list(live_f.get("system") or [])
            usr_f = list(live_f.get("user") or [])
            if live_f.get("unread") and not sys_f and not usr_f:
                return _store({
                    "id": rem_id, "ok": False, "status": "guided", "key": key, "rule_id": rid,
                    "title_tr": "Servis durumu okunamadı",
                    "root_cause_tr": "Servis yöneticisi (systemd) yanıt vermedi; servislerin düzelip düzelmediği bilinmiyor.",
                    "action_taken_tr": "Hiçbir şey değiştirilmedi. `systemctl --failed` ile elle denetleyebilirsiniz.",
                    "verified": False, "can_rollback": False,
                })
            if not sys_f and not usr_f:
                reason = "Yeniden doğrulandı: Başarısız systemd servisi kalmadı."
                self._resolve_issue_with_reason(key, reason)
                self.run_scan(manual=False, include_vulnerabilities=False, allow_network=False)
                return _store({
                    "id": rem_id, "ok": True, "status": "resolved", "key": key, "rule_id": rid,
                    "title_tr": "Servisler normale dönmüş",
                    "root_cause_tr": reason,
                    "action_taken_tr": "Yeniden tarama temiz; uyarı kapatıldı.",
                    "verified": True, "can_rollback": True, "rollback_kind": "reopen_issue",
                    "rollback_data": {"key": key},
                })
            if usr_f and not sys_f:
                if not approved:
                    return _store({
                        "id": rem_id, "ok": True, "status": "needs_approval", "key": key, "rule_id": rid,
                        "title_tr": "Onay gerekli: Hatalı kullanıcı servisini yeniden başlat",
                        "root_cause_tr": f"Hatalı kullanıcı birimleri: {', '.join(usr_f[:5])}",
                        "proposed_action_tr": f"`systemctl --user reset-failed` ve yeniden başlatma denenip durum doğrulanacak.",
                        "risk_tr": "Yalnız kullanıcı kapsamındaki servisler etkilenir; yönetici yetkisi gerekmez.",
                        "verified": False, "can_rollback": False,
                    })
                for unit in usr_f[:5]:
                    subprocess.run(["systemctl", "--user", "reset-failed", unit], capture_output=True, text=True, timeout=5.0, check=False)
                    subprocess.run(["systemctl", "--user", "restart", unit], capture_output=True, text=True, timeout=8.0, check=False)
                after_f = read_failed_services()
                if not after_f.get("user") and not after_f.get("system") and not after_f.get("unread"):
                    self._resolve_issue_with_reason(key, f"Kullanıcı servisleri yeniden başlatıldı ve sağlıklı olduğu doğrulandı: {', '.join(usr_f[:5])}.")
                    self.run_scan(manual=False, include_vulnerabilities=False, allow_network=False)
                    return _store({
                        "id": rem_id, "ok": True, "status": "resolved", "key": key, "rule_id": rid,
                        "title_tr": "Kullanıcı servisi kurtarıldı",
                        "root_cause_tr": f"Durmuş birim: {', '.join(usr_f[:5])}",
                        "action_taken_tr": "Servis yeniden başlatıldı ve başarısız listesinin boşaldığı doğrulandı.",
                        "verified": True, "can_rollback": False,
                    })
                return _store({
                    "id": rem_id, "ok": False, "status": "guided", "key": key, "rule_id": rid,
                    "title_tr": "Servis yeniden başlatılamadı",
                    "root_cause_tr": f"Hâlâ hatalı: {', '.join(after_f.get('user') or [])}",
                    "action_taken_tr": f"`systemctl --user status {usr_f[0]}` ile günlük hatasını inceleyin.",
                    "verified": False, "can_rollback": False,
                })
            return _store({
                "id": rem_id, "ok": True, "status": "guided", "key": key, "rule_id": rid,
                "title_tr": "Sistem servisi yönetici yetkisi gerektirir",
                "root_cause_tr": f"Hatalı sistem birimi: {', '.join(sys_f[:5])}",
                "action_taken_tr": f"Yaver sistem servislerini izinsiz değiştirmez. `systemctl status {sys_f[0]}` ile inceleyip gerekirse yönetici yetkisiyle yeniden başlatın.",
                "verified": False, "can_rollback": False,
            })

        # Case 6: Arch/CachyOS package vulnerabilities — NEVER partial upgrade!
        if rid == "arch_pkg_vulnerabilities":
            return _store({
                "id": rem_id, "ok": True, "status": "guided", "key": key, "rule_id": rid,
                "title_tr": "Tam sistem güncellemesi gerekir (Arch/CachyOS)",
                "root_cause_tr": str(issue.get("measurements_tr") or "Bilinen güvenlik açığı bulunan sistem paketleri var."),
                "action_taken_tr": "CachyOS/Arch kurallarına göre kısmi paket güncellemesi yapılmaz. Tüm sistem paketlerini uyumlu biçimde güncellemek için onaylı tam sistem güncellemesi (`sudo pacman -Syu`) uygulayın.",
                "verified": False, "can_rollback": False,
            })

        # Case 7: Health transient/metric alerts & custom rules — re-measure live right now!
        snap = self.collect_snapshot(include_vulnerabilities=False, allow_network=False)
        cfg = self.get_config()
        thr = dict(cfg["thresholds"])
        for k_t, v_t in (snap.get("hw_thresholds") or {}).items():
            if k_t in thr and k_t not in set(cfg.get("custom_thresholds") or []):
                thr[k_t] = float(v_t)
        fresh = self.evaluate_snapshot(snap, thresholds=thr, prev_baseline=self._get_previous_baseline())
        still_present = any(str(f.get("rule_id") or "") == rid for f in fresh)
        if not still_present:
            reason = "Yeniden ölçüm yapıldı; değer normal aralığa döndüğü için uyarı çözüldü."
            self._resolve_issue_with_reason(key, reason)
            self.run_scan(manual=False, include_vulnerabilities=False, allow_network=False)
            return _store({
                "id": rem_id, "ok": True, "status": "resolved", "key": key, "rule_id": rid,
                "title_tr": "Durum normale döndü ve doğrulandı",
                "root_cause_tr": "Canlı yeniden ölçümde eşik aşımı kalmadı.",
                "action_taken_tr": "Uyarı çözüldü olarak kapatıldı ve güncel tarama doğrulandı.",
                "verified": True, "can_rollback": True, "rollback_kind": "reopen_issue",
                "rollback_data": {"key": key},
            })

        return _store({
            "id": rem_id, "ok": True, "status": "guided", "key": key, "rule_id": rid,
            "title_tr": "Sorun canlı ölçümde devam ediyor",
            "root_cause_tr": str(issue.get("possible_cause_tr") or issue.get("measurements_tr") or ""),
            "action_taken_tr": str(issue.get("recommended_action_tr") or "İlgili bileşen veya süreci inceleyin."),
            "verified": False, "can_rollback": False,
        })

    def rollback_remediation(self, remediation_id: str) -> dict[str, Any]:
        """Reverse a previously applied reversible remediation (e.g. restore quarantined file or reopen dismissed alert)."""
        rec = next((r for r in self._remediations if r.get("id") == remediation_id), None)
        if rec is None and self._last_remediation.get("id") == remediation_id:
            rec = self._last_remediation
        if not rec or not rec.get("can_rollback"):
            return {"ok": False, "summary_tr": "Bu işlem için geri alma kaydı bulunamadı."}
        kind = str(rec.get("rollback_kind") or "")
        data = rec.get("rollback_data") or {}
        if kind == "restore_quarantine":
            qid = str(data.get("quarantine_id") or Path(str(data.get("qdir") or "")).name)
            if qid:
                res_q = self.restore_quarantine_item(qid)
                if res_q.get("ok"):
                    rec["can_rollback"] = False
                    rec["rolled_back"] = True
                return res_q
            restored = []
            for item in (data.get("files") or []):
                src = Path(str(item["quarantined"]))
                dst = Path(str(item["original"]))
                if src.is_file():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(src), str(dst))
                    restored.append(dst.name)
            self._reopen_issue(str(data.get("key") or ""))
            rec["can_rollback"] = False
            rec["rolled_back"] = True
            self.run_scan(manual=False, include_vulnerabilities=False, allow_network=False)
            return {"ok": True, "summary_tr": f"Karantinadaki dosya geri yüklendi ({', '.join(restored) or 'tamam'}) ve uyarı yeniden açıldı."}
        if kind == "reopen_issue":
            self._reopen_issue(str(data.get("key") or ""))
            rec["can_rollback"] = False
            rec["rolled_back"] = True
            if callable(self._on_changed):
                try:
                    self._on_changed()
                except Exception:
                    pass
            return {"ok": True, "summary_tr": "İşlem geri alındı; uyarı yeniden aktif listeye taşındı."}
        return {"ok": False, "summary_tr": "Desteklenmeyen geri alma türü."}

    # ---- Dedicated Quarantine Management -----------------------------------------------

    def _quarantine_dir_for(self, item_id: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9._-]+", "", str(item_id or ""))
        if not safe or safe in (".", ".."):
            raise ValueError("Geçersiz karantina kimliği.")
        base = (self.runtime_dir / "quarantine").resolve()
        target = (base / safe).resolve()
        if target.parent != base:
            raise ValueError("Karantina dizini sınırı dışına çıkılamaz.")
        return target

    def list_quarantine_items(self) -> list[dict[str, Any]]:
        """List all isolated quarantine entries with metadata, evidence, verification status, and actions."""
        qroot = self.runtime_dir / "quarantine"
        if not qroot.is_dir():
            return []
        status_map = {
            "quarantined": "Karantinada",
            "restored": "Geri yüklendi",
            "deleted": "Kalıcı silindi",
        }
        items: list[dict[str, Any]] = []
        for sub in sorted(qroot.iterdir(), reverse=True):
            if sub.is_symlink() or not sub.is_dir():
                continue
            mf = sub / "manifest.json"
            if not mf.is_file() or mf.is_symlink():
                continue
            try:
                doc = json.loads(mf.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            files = [f for f in (doc.get("files") or []) if isinstance(f, dict)]
            st = str(doc.get("status") or "quarantined")
            first = files[0] if files else {}
            q_exists = any(
                Path(str(f.get("quarantined") or "")).is_file()
                and not Path(str(f.get("quarantined") or "")).is_symlink()
                for f in files
            )
            if st == "quarantined" and not q_exists:
                st = "missing"
            q_iso = str(doc.get("quarantined_at") or "")
            items.append({
                "id": str(doc.get("id") or sub.name),
                "key": str(doc.get("key") or ""),
                "rule_id": str(doc.get("rule_id") or ""),
                "name": ", ".join(str(f.get("name") or Path(str(f.get("original") or "")).name) for f in files) or sub.name,
                "original_path": str(first.get("original") or ""),
                "isolation_tr": str(first.get("isolation_tr") or
                                    "Yalnız taşındı (eski kayıt): çalıştırma izni korunuyor; geri yükleyip yeniden karantinaya alın."),
                "next_step_tr": ("Dosyayı tanıyorsanız geri yükleyin; tanımıyorsanız kalıcı silin." if st == "quarantined"
                                 else "İşlem tamamlandı; başka adım gerekmiyor."),
                "event_tr": str((doc.get("evidence") or {}).get("accessor_tr") or doc.get("rule_id") or ""),
                "quarantined_path": str(first.get("quarantined") or ""),
                "sha256": str(first.get("sha256") or ""),
                "size_bytes": sum(int(f.get("size_bytes") or 0) for f in files),
                "reason_tr": str(doc.get("reason_tr") or "Doğrulanmayan dosya karantinaya alındı"),
                "evidence": doc.get("evidence") or {},
                "quarantined_at": q_iso,
                "quarantined_at_tr": _fmt_tr(q_iso) if q_iso else "",
                "restored_at_tr": _fmt_tr(str(doc.get("restored_at") or "")) if doc.get("restored_at") else "",
                "deleted_at_tr": _fmt_tr(str(doc.get("deleted_at") or "")) if doc.get("deleted_at") else "",
                "status": st,
                "status_tr": status_map.get(st, "Dosya bulunamadı" if st == "missing" else st),
                "file_exists": q_exists,
                "can_restore": st == "quarantined" and q_exists,
                "can_delete": st == "quarantined" and q_exists,
                "files": files,
            })
        items.sort(key=lambda x: str(x.get("quarantined_at") or x.get("id") or ""), reverse=True)
        return items

    def restore_quarantine_item(self, item_id: str) -> dict[str, Any]:
        """Safely restore quarantined file(s) back to their original location and verify on disk."""
        qdir = self._quarantine_dir_for(item_id)
        mf = qdir / "manifest.json"
        if not mf.is_file():
            return {"ok": False, "summary_tr": "Karantina kaydı bulunamadı."}
        doc = json.loads(mf.read_text(encoding="utf-8"))
        if doc.get("status") not in (None, "quarantined"):
            return {"ok": False, "summary_tr": "Bu öğe artık karantinada değil."}
        restored: list[str] = []
        blocked: list[str] = []
        for item in (doc.get("files") or []):
            src = Path(str(item.get("quarantined") or "")).resolve()
            if src.parent != qdir.resolve() or src.is_symlink() or not src.is_file():
                continue
            dst = Path(str(item.get("original") or ""))
            if dst.exists() or dst.is_symlink():
                blocked.append(dst.name)  # never overwrite a file created after quarantine
                continue
            # Harden destination parent against symlink traversal outside user home / tmp
            dst.parent.mkdir(parents=True, exist_ok=True)
            parent_real = str(dst.parent.resolve())
            home_real = str(Path.home().resolve())
            if not (parent_real == home_real or parent_real.startswith(home_real + os.sep) or parent_real == "/tmp" or parent_real.startswith("/tmp/")):
                blocked.append(f"{dst.name} (izin verilmeyen konum)")
                continue
            src_bytes = src.read_bytes()
            want = str(item.get("sha256") or "")
            if want and hashlib.sha256(src_bytes).hexdigest() != want:
                raise RuntimeError(f"Karantina dosyası değişmiş, geri yükleme durduruldu: {dst.name}")
            # Atomic O_CREAT|O_EXCL|O_NOFOLLOW write (no symlink/overwrite TOCTOU!)
            safe_mode = 0o600
            if item.get("original_mode"):
                try:
                    # Strip SUID/SGID/sticky bits on restore
                    safe_mode = int(str(item["original_mode"]), 8) & 0o0777
                except ValueError:
                    safe_mode = 0o600
            out_fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, safe_mode)
            try:
                with os.fdopen(out_fd, "wb") as fh:
                    out_fd = -1
                    fh.write(src_bytes)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.chmod(dst, safe_mode)
            finally:
                if out_fd >= 0:
                    os.close(out_fd)
            src.unlink()
            if not dst.is_file() or src.exists():
                raise RuntimeError(f"Geri yükleme doğrulanamadı: {dst.name}")
            restored.append(dst.name)
        if blocked and not restored:
            return {"ok": False, "summary_tr": "Özgün konumda artık başka bir dosya var; üzerine yazılmadı: "
                                               + ", ".join(blocked) + ". Önce o dosyayı taşıyın veya inceleyin."}
        if not restored:
            return {"ok": False, "summary_tr": "Karantinada geri yüklenecek dosya bulunamadı."}
        doc["status"] = "restored"
        doc["restored_at"] = _now_utc_iso()
        mf.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        if doc.get("key"):
            self._reopen_issue(str(doc["key"]))
        self.run_scan(manual=False, include_vulnerabilities=False, allow_network=False)
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return {
            "ok": True,
            "verified": True,
            "id": str(item_id),
            "restored": restored,
            "summary_tr": f"Karantinadaki dosya geri yüklendi ve doğrulandı: {', '.join(restored)}.",
        }

    def delete_quarantine_item(self, item_id: str, *, confirmed: bool = False) -> dict[str, Any]:
        """Permanently delete a quarantined file ONLY after explicit user confirmation (`confirmed=True`)."""
        if not confirmed:
            return {
                "ok": False,
                "needs_confirmation": True,
                "summary_tr": "Kalıcı silme için açık kullanıcı onayı gereklidir.",
            }
        qdir = self._quarantine_dir_for(item_id)
        mf = qdir / "manifest.json"
        if not mf.is_file():
            return {"ok": False, "summary_tr": "Karantina kaydı bulunamadı."}
        doc = json.loads(mf.read_text(encoding="utf-8"))
        if doc.get("status") not in (None, "quarantined"):
            return {"ok": False, "summary_tr": "Bu öğe artık karantinada değil."}
        deleted: list[str] = []
        qdir_resolved = qdir.resolve()
        for item in (doc.get("files") or []):
            src = Path(str(item.get("quarantined") or "")).resolve()
            if src.parent != qdir_resolved or src.is_symlink():
                continue
            if src.is_file():
                src.unlink()
                if src.exists():
                    raise RuntimeError(f"Kalıcı silme doğrulanamadı: {src.name}")
                deleted.append(str(item.get("name") or src.name))
        if not deleted:
            return {"ok": False, "summary_tr": "Kalıcı silinecek karantina dosyası bulunamadı."}
        doc["status"] = "deleted"
        doc["deleted_at"] = _now_utc_iso()
        mf.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return {
            "ok": True,
            "verified": True,
            "id": str(item_id),
            "deleted": deleted,
            "summary_tr": f"Karantinadaki dosya kalıcı olarak silindi ve doğrulandı: {', '.join(deleted)}.",
        }

    # ---- Finding lifecycle -------------------------------------------------------------

    def _rule_measured(self, rule_id: str, snap: dict[str, Any], cfg: dict[str, Any]) -> tuple[bool, str]:
        """Whether this scan measured the rule's area, so an absent finding means "back to normal".
        An unmeasured area never resolves an issue."""
        temps = snap.get("temps") or {}
        r = str(rule_id or "")
        if r.startswith("custom_"):
            rid = r[len("custom_"):]
            rule = next((x for x in cfg.get("custom_rules") or [] if str(x.get("id") or "") == rid), None)
            if rule is None:
                return True, "Kural kaldırıldı."
            if not rule.get("enabled", True):
                return True, "Kural duraklatıldı."
            value = (getattr(self, "_metric_values", None) or {}).get(str(rule.get("metric") or ""))
            st = self._load_rule_state().get(rid) or {}
            ok = value is not None and float(st.get("breach_started_at") or 0.0) <= 0.0
            return ok, f"Ölçüm normale döndü: {float(value):.1f}{rule.get('unit', '')}" if ok else ""
        probes: tuple[tuple[str, Any], ...] = (
            ("psi_", snap.get("psi")),
            ("ram_", snap.get("ram_avail_pct")),
            ("cpu_temp", temps.get("cpu_c")),
            ("thermal_trend", temps.get("cpu_c")),
            ("gpu_edge", temps.get("gpu_edge_c")),
            ("gpu_junc", temps.get("gpu_junction_c")),
            ("nvme_temp", temps.get("nvme_c")),
            ("disk_capacity", snap.get("disk_root_pct")),
            ("smart_err_", (snap.get("smart") or {}).get("available") or None),
            ("systemd_failed_services", None if (snap.get("failed_services") or {}).get("unread") else snap.get("failed_services")),
            ("arch_pkg_vulnerabilities", (snap.get("vulnerabilities") or {}).get("available") or None),
            ("ssd_io_latency", snap.get("ssd_latency_ms")),
            ("jarvis_self_pss", snap.get("jarvis_pss_mib")),
        )
        for prefix, value in probes:
            if r.startswith(prefix):
                ok = value is not None and value != {}
                return ok, "Son taramada ölçüm normal aralıkta." if ok else ""
        return True, "Son taramada koşul tekrar görülmedi."

    def _apply_lifecycle(
        self,
        findings: list[dict[str, Any]],
        snap: dict[str, Any],
        *,
        now_ts: float,
        cfg: dict[str, Any],
        resolve_prefix: str | None = None,
    ) -> tuple[list[tuple[dict[str, Any], str]], list[dict[str, Any]]]:
        """Merge this scan's findings into tracked issues. Returns (alerts to send, resolved issues).
        Notification state is persisted with wall-clock times, so a restart does not repeat alerts."""
        thr = cfg["thresholds"]
        now_iso = datetime.fromtimestamp(now_ts, timezone.utc).isoformat()
        notify: list[tuple[dict[str, Any], str]] = []
        resolved: list[dict[str, Any]] = []
        seen: set[str] = set()
        seen_crit_vulns = self.get_state("seen_critical_vulns", {})
        if not isinstance(seen_crit_vulns, dict):
            seen_crit_vulns = {}
        vulns_dirty = False
        with self._lock, self._connect() as conn:
            for f in findings:
                rid = str(f.get("rule_id") or "")
                key = _issue_key_for(rid, dict(f.get("evidence") or {})) if rid else ""
                if not key or key in seen:
                    continue
                seen.add(key)
                f["_issue_key"] = key
                f.setdefault("domain", rule_domain(rid))
                new_actor = False
                if rid in _PER_ACTOR_RULES:
                    # One issue per rule, but each distinct accessor (store + program) is remembered and alerts once.
                    ev = dict(f.get("evidence") or {})
                    fp = _actor_fingerprint(rid, ev)
                    prev = conn.execute(
                        "SELECT status, evidence_json, last_seen, notified_severity FROM guardian_issues WHERE key = ?",
                        (key,),
                    ).fetchone()
                    seen_fps: list[str] = []
                    if prev is not None and prev["status"] == "active":
                        try:
                            prior = json.loads(prev["evidence_json"] or "{}") or {}
                        except ValueError:
                            prior = {}
                        seen_fps = list(prior.get("seen_actors") or [])
                        # A writer normally disappears from /proc before CLOSE_WRITE.
                        # Keep that observation separate, without inventing a new
                        # actor or replacing the notified write's process evidence.
                        if rid == "realtime_password_access" and not ev.get("accessors"):
                            from .realtime_guardian import IN_CLOSE_WRITE, IN_CREATE, IN_MODIFY
                            if (ev.get("event_mask") == IN_CLOSE_WRITE
                                    and prev["notified_severity"] == "critical"
                                    and prior.get("accessors") and not prior.get("anonymous_close_at")
                                    and (prior.get("event_mask") or 0) & (IN_CREATE | IN_MODIFY)
                                    and all(ev.get(k) and ev[k] == prior.get(k) for k in ("tag", "target_dir", "target_name"))
                                    and 0 <= now_ts - _iso_to_ts(prev["last_seen"]) <= 5):
                                prior["anonymous_close_at"] = now_iso
                                conn.execute(
                                    "UPDATE guardian_issues SET evidence_json=?, last_seen=?, occurrences=occurrences+1 WHERE key=?",
                                    (json.dumps(prior, ensure_ascii=False), now_iso, key),
                                )
                                continue
                        new_actor = bool(fp) and fp not in seen_fps
                    if fp and fp not in seen_fps:
                        seen_fps.append(fp)
                    ev["seen_actors"] = seen_fps[-20:]
                    f["evidence"] = ev
                sev = str(f.get("severity") or "medium")
                rank = _SEV_RANK.get(sev, 1)
                sticky = rid in _STICKY_RULES
                values = (
                    key, f["domain"], sev, str(f.get("component") or ""), str(f.get("title_tr") or ""),
                    str(f.get("measurements_tr") or ""), json.dumps(f.get("evidence") or {}, ensure_ascii=False)[:4000],
                    str(f.get("possible_cause_tr") or f.get("cause_tr") or ""), str(f.get("confidence") or ""),
                    str(f.get("recommended_action_tr") or ""), str(f.get("finding_class") or "suspected"),
                )
                row = conn.execute("SELECT * FROM guardian_issues WHERE key = ?", (key,)).fetchone()
                kind: str | None = None
                if row is None or row["status"] == "resolved" or (sticky and row["status"] == "acknowledged"):
                    is_crit = sev == "critical" or bool(f.get("immediate_action_needed"))
                    cd = float(thr["cooldown_critical_s"] if is_crit else thr["cooldown_noncritical_s"])
                    last_n = float(row["last_notified_at"] or 0.0) if row is not None else 0.0
                    flapping = row is not None and last_n > 0 and now_ts - last_n < cd and not sticky
                    conn.execute(
                        """INSERT OR REPLACE INTO guardian_issues (
                               key, rule_id, domain, severity, component, title_tr, measurements_tr, evidence_json,
                               possible_cause_tr, confidence, recommended_action_tr, finding_class, status,
                               first_seen, last_seen, resolved_at, acknowledged_at, acknowledged_severity,
                               occurrences, notified_severity, last_notified_at, deferred_reason, resolution_tr
                           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, '', '', '', 1, ?, ?, '', '')""",
                        values[:1] + (rid,) + values[1:] + (now_iso, now_iso,
                                                            row["notified_severity"] if flapping else "",
                                                            last_n if flapping else 0.0),
                    )
                    kind = None if flapping else "new"
                else:
                    status = row["status"]
                    if status == "acknowledged" and rank > _SEV_RANK.get(row["acknowledged_severity"], 0):
                        status, kind = "active", "escalated"
                    elif status == "active":
                        ns = row["notified_severity"]
                        if not ns:
                            kind = "new"  # never delivered (deferred during a game / DND)
                        elif rank > _SEV_RANK.get(ns, 0):
                            # A different program is news in itself; "kötüleşti" is for the same accessor getting worse.
                            kind = "new_actor" if new_actor else "escalated"
                            if (rid in _PER_ACTOR_RULES and not new_actor
                                    and now_ts - float(row["last_notified_at"] or 0.0) < _ACTOR_BURST_S):
                                # Same accessor, same burst: the card shows the higher severity; no second toast.
                                kind = None
                                conn.execute("UPDATE guardian_issues SET notified_severity=? WHERE key=?", (sev, key))
                        elif sev == "critical" and now_ts - float(row["last_notified_at"] or 0.0) >= _CRITICAL_REMINDER_S:
                            kind = "reminder"
                        elif new_actor:
                            kind = "new_actor"
                    conn.execute(
                        """UPDATE guardian_issues SET domain=?, severity=?, component=?, title_tr=?, measurements_tr=?,
                               evidence_json=?, possible_cause_tr=?, confidence=?, recommended_action_tr=?, finding_class=?,
                               status=?, last_seen=?, occurrences=occurrences+1 WHERE key=?""",
                        values[1:] + (status, now_iso, key),
                    )
                if rid.startswith("custom_"):
                    # The rule's own sustained-duration/cooldown state decides (shared with the quick check).
                    kind = (kind or "reminder") if f.get("cooldown_ok") else None
                if rid == "arch_pkg_vulnerabilities" and sev == "critical":
                    fps = list((f.get("evidence") or {}).get("critical_fingerprints") or [])
                    new_fps = [fp for fp in fps if fp not in seen_crit_vulns]
                    if new_fps:
                        f["evidence"]["newly_discovered_fingerprints"] = new_fps
                        for fp in new_fps:
                            seen_crit_vulns[fp] = now_iso
                        vulns_dirty = True
                        # A brand-new critical CVE/KEV must re-open even if an earlier critical CVE was dismissed.
                        conn.execute(
                            "UPDATE guardian_issues SET status='active', resolved_at='', resolution_tr='', last_seen=? WHERE key=?",
                            (now_iso, key),
                        )
                        kind = kind or "new"
                    elif kind == "new":
                        kind = None  # these advisories were already announced
                if kind:
                    notify.append((f, kind))

            for row in conn.execute(
                "SELECT * FROM guardian_issues WHERE status IN ('active', 'acknowledged')"
            ).fetchall():
                key = row["key"]
                if key in seen or row["rule_id"] in _STICKY_RULES or str(row["rule_id"] or "").startswith("rootkit_"):
                    continue
                if resolve_prefix and not key.startswith(resolve_prefix):
                    continue
                ok, note = self._rule_measured(row["rule_id"], snap, cfg)
                if not ok:
                    continue
                conn.execute(
                    "UPDATE guardian_issues SET status='resolved', resolved_at=?, resolution_tr=? WHERE key=?",
                    (now_iso, note, key),
                )
                if row["status"] == "active" and row["notified_severity"]:
                    item = self._issue_row(row)
                    item.update({"measurements_tr": note or "Ölçüm normale döndü.", "_issue_key": key})
                    resolved.append(item)
            if vulns_dirty:
                conn.execute(
                    "INSERT OR REPLACE INTO guardian_config(key, value_json) VALUES (?, ?)",
                    ("seen_critical_vulns", json.dumps(dict(list(seen_crit_vulns.items())[-200:]), ensure_ascii=False)),
                )
        return notify, resolved

    def _reconcile_notifications(
        self,
        active_issues: list[dict[str, Any]],
        *,
        snap: dict[str, Any] | None = None,
    ) -> list[str]:
        """Reconcile desktop notifications across issue, vulnerability, and fix prefixes."""
        vuln_pkgs: set[str] = set()
        fix_pkgs: set[str] = set()
        try:
            vulns = self._current_vulnerabilities_view(snap)
            for row in (vulns.get("matched") or ()):
                if isinstance(row, dict) and str(row.get("impact_scope") or "") != "standby_kernel":
                    p = str(row.get("package") or row.get("name") or "").strip().casefold()
                    if p:
                        vuln_pkgs.add(p)
                        if row.get("fix_available"):
                            fix_pkgs.add(p)
            ext_raw = self._read_raw_extended_coverage()
            py_cat = (ext_raw.get("categories") or {}).get("python_deps") if isinstance(ext_raw.get("categories"), dict) else {}
            for row in ((py_cat or {}).get("items") or ()):
                if isinstance(row, dict) and str(row.get("status") or "affected").casefold() == "affected":
                    p = str(row.get("package") or row.get("name") or "").strip().casefold()
                    if p:
                        vuln_pkgs.add(p)
                        if row.get("fix_available"):
                            fix_pkgs.add(p)
        except Exception:
            pass
        return reconcile_guardian_notifications(
            active_issues,
            active_vuln_packages=vuln_pkgs,
            active_fix_packages=fix_pkgs,
        )

    def _deliver(self, notify: list[tuple[dict[str, Any], str]], resolved: list[dict[str, Any]], *, now_ts: float,
                 in_game: bool, in_dnd: bool) -> None:
        if resolved:
            self._reconcile_notifications(self.list_issues("active"))
        for f, kind in notify + [(r, "resolved") for r in resolved]:
            is_crit = kind != "resolved" and (f.get("severity") == "critical" or bool(f.get("immediate_action_needed")))
            if kind != "resolved" and f.get("severity") == "low" and not str(f.get("rule_id", "")).startswith("custom_"):
                continue  # informational: listed on screen, no desktop notification
            if not is_crit and (in_game or in_dnd):
                f["deferred_reason"] = "Oyun/Rahatsız Etme modu nedeniyle kritik olmayan bildirim ertelendi."
                f["notified"] = False
                if kind != "resolved":
                    self._mark_issue(f["_issue_key"], deferred_reason=f["deferred_reason"])
                continue
            f["alert_kind"] = kind
            f["notified"] = self._dispatch_alert(f, is_crit)
            if kind != "resolved" and f["notified"]:
                self._mark_issue(f["_issue_key"], notified_severity=str(f.get("severity") or ""),
                                 last_notified_at=now_ts, deferred_reason="")
                self._log_event(f)

    def _dispatch_alert(self, f: dict[str, Any], is_crit: bool) -> bool:
        sec = rule_domain(f.get("rule_id", "")) == "security"
        kind = str(f.get("alert_kind") or "new")
        # Prevent duplicate notifications between realtime/scan `_dispatch_alert` and `GuardianNotificationTracker`
        if sec and kind == "new" and hasattr(self, "notification_tracker"):
            try:
                if self.notification_tracker.is_issue_notified(f):
                    return False
            except Exception:
                pass
        rkey = str(f.get("replace_key") or guardian_notification_key(f))
        if rkey:
            f["replace_key"] = rkey
        if callable(self._on_alert):
            try:
                self._on_alert(f, is_crit)
                if sec and kind != "resolved" and hasattr(self, "notification_tracker"):
                    try:
                        self.notification_tracker.mark_issue_notified(f)
                    except Exception:
                        pass
                return True
            except Exception:
                return False
        title_txt, body_txt = format_alert_tr(f)
        notified = False
        if f.get("notify_desktop", True):
            notified = send_kde_notification(title_txt, body_txt, urgency="critical" if is_crit else "normal",
                                             replace_key=rkey,
                                             category="jarvis.security" if sec else "jarvis.guardian",
                                             route_page="security" if sec else "health",
                                             detail_id=str(f.get("_issue_key") or f.get("key") or f.get("issue_key")
                                                           or f.get("rule_id") or ""))
        if f.get("notify_spoken") and kind != "resolved":
            try:
                from ..audio.configured_tts import speak_notification_headless
                from .guardian_alerts import format_guardian_spoken_text
                sp_text = format_guardian_spoken_text(f)
                res_sp = speak_notification_headless(sp_text, kind="security")
                notified = bool(notified or res_sp.get("played"))
            except Exception:
                pass
        if notified and sec and kind != "resolved" and hasattr(self, "notification_tracker"):
            try:
                self.notification_tracker.mark_issue_notified(f)
            except Exception:
                pass
        return bool(notified)

    def _mark_issue(self, key: str, **cols: Any) -> None:
        allowed = {"notified_severity", "last_notified_at", "deferred_reason"}
        sets = {k: v for k, v in cols.items() if k in allowed}
        if not sets:
            return
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE guardian_issues SET {', '.join(f'{k}=?' for k in sets)} WHERE key=?",
                (*sets.values(), key),
            )

    def _log_event(self, f: dict[str, Any]) -> None:
        """Append a delivered alert to the bounded notification log (one row per alert, not per scan)."""
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO guardian_findings (
                       id, rule_id, severity, component, title_tr, measurements_tr, evidence_json,
                       possible_cause_tr, confidence, recommended_action_tr, immediate_action_needed,
                       notified, deferred_reason, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                (
                    str(f.get("id") or f"grd-{uuid.uuid4().hex[:10]}"), str(f.get("rule_id") or ""),
                    str(f.get("severity") or ""), str(f.get("component") or ""), str(f.get("title_tr") or ""),
                    str(f.get("measurements_tr") or ""), json.dumps(f.get("evidence") or {}, ensure_ascii=False)[:4000],
                    str(f.get("possible_cause_tr") or ""), str(f.get("confidence") or ""),
                    str(f.get("recommended_action_tr") or ""), int(bool(f.get("immediate_action_needed"))),
                    {"escalated": "Önem güncellendi", "reminder": "Hatırlatma"}.get(str(f.get("alert_kind") or ""), ""),
                    str(f.get("created_at") or _now_utc_iso()),
                ),
            )
            conn.execute(
                "DELETE FROM guardian_findings WHERE id NOT IN (SELECT id FROM guardian_findings ORDER BY created_at DESC LIMIT 300)"
            )

    @staticmethod
    def _issue_row(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["evidence"] = json.loads(d.pop("evidence_json") or "{}")
        except ValueError:
            d["evidence"] = {}
        d["status_tr"] = {"active": "Aktif", "acknowledged": "Kullanıcı doğruladı", "resolved": "Çözüldü"}.get(
            d.get("status", ""), d.get("status", ""))
        d["domain_tr"] = "Güvenlik" if d.get("domain") == "security" else "Sistem Sağlığı"
        d["severity_tr"] = {"critical": "Kritik", "high": "Yüksek", "medium": "Orta", "low": "Düşük"}.get(
            d.get("severity", ""), d.get("severity", ""))
        d["confidence_tr"] = str(d.get("confidence") or "")
        d["class_tr"] = "Kesin" if d.get("finding_class") == "confirmed" else "Şüpheli"
        for k in ("first_seen", "last_seen", "resolved_at", "acknowledged_at"):
            d[k + "_tr"] = _fmt_tr(d[k]) if d.get(k) else ""
        d["sticky"] = d.get("rule_id") in _STICKY_RULES
        # Closed after evidence showed no threat: never keep presenting it as a confirmed threat.
        d["false_positive"] = d.get("status") == "resolved" and str(d.get("resolution_tr") or "").startswith("Yanlış alarm")
        if d["false_positive"]:
            d["class_tr"] = "Yanlış alarm"
            d["status_tr"] = "Kapatıldı"
        from .guardian_alerts import enrich_issue_for_ui
        return enrich_issue_for_ui(d)

    def _closed_issue_row(self, row: sqlite3.Row) -> dict[str, Any]:
        """What a closed or acknowledged alert says follows from its record alone, so an unchanged record is explained once:
        every switch on the page explained up to 110 of them again. Active alerts look at live files and processes each time."""
        record = tuple(row)
        kept = self._closed_issues.get(row["key"])
        if kept is None or kept[0] != record:
            kept = self._closed_issues[row["key"]] = (record, self._issue_row(row))
            while len(self._closed_issues) > 1000:
                self._closed_issues.pop(next(iter(self._closed_issues)))
        return copy.deepcopy(kept[1])

    def list_issues(self, status: str = "active", *, limit: int = 100) -> list[dict[str, Any]]:
        """status: active | acknowledged | resolved | all."""
        where = "" if status == "all" else "WHERE status = ?"
        args: tuple[Any, ...] = () if status == "all" else (status,)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM guardian_issues {where} ORDER BY last_seen DESC LIMIT ?",
                (*args, max(1, min(500, int(limit)))),
            ).fetchall()
        items = [self._issue_row(r) if r["status"] == "active" else self._closed_issue_row(r) for r in rows]
        if status == "active":
            items.sort(key=lambda i: (-_SEV_RANK.get(i.get("severity", ""), 0), i.get("last_seen", "")), reverse=False)
        return items

    def acknowledge_issue(self, key: str) -> bool:
        """Owner verified an active issue: it stays recorded but stops alerting unless it worsens
        (or, for event findings, until a new event of that kind)."""
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE guardian_issues SET status='acknowledged', acknowledged_at=?, acknowledged_severity=severity "
                "WHERE key=? AND status='active'",
                (_now_utc_iso(), str(key or "")),
            )
            changed = cur.rowcount > 0
        if changed and callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return changed

    @staticmethod
    def _domain_status(domain: str, active_issues: list[dict[str, Any]], coverage: list[dict[str, Any]]) -> dict[str, Any]:
        issues = [i for i in active_issues if i.get("domain") == domain]
        areas = [c for c in coverage if c.get("domain", "health") == domain]
        unmeasured = [{"area": c["area"], "status": c["status"], "detail": c["detail"]} for c in areas if not c.get("available")]
        critical = sum(1 for i in issues if i.get("severity") == "critical")
        if critical:
            state = "critical"
        elif issues:
            state = "attention"
        elif unmeasured:
            state = "partial"
        elif areas:
            state = "ok"
        else:
            state = "unknown"
        label = _STATE_LABEL_TR[state]
        if state == "partial":
            label += f" ({len(unmeasured)} alan ölçülemedi)"
        return {
            "state": state, "label_tr": label, "active_count": len(issues), "critical_count": critical,
            "measured_count": len(areas) - len(unmeasured), "total_count": len(areas), "unmeasured": unmeasured,
        }

    def list_history(self, *, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM guardian_findings ORDER BY created_at DESC LIMIT ?",
                (max(1, min(100, int(limit))),),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["evidence"] = json.loads(d.pop("evidence_json") or "{}")
                except Exception:
                    d["evidence"] = {}
                d["immediate_action_needed"] = bool(d.get("immediate_action_needed"))
                d["notified"] = bool(d.get("notified"))
                d["created_tr"] = _fmt_tr(d.get("created_at") or "")
                out.append(d)
            return out

    def delete_history_issue(self, key: str) -> dict[str, Any]:
        """Delete a single resolved/acknowledged historical issue ONLY (NEVER touches active threats, quarantine, or permissions)."""
        clean_key = str(key or "").strip()
        if not clean_key:
            return {"ok": False, "summary_tr": "Geçersiz kayıt anahtarı."}
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT status FROM guardian_issues WHERE key = ?", (clean_key,)).fetchone()
            if row is None:
                return {"ok": False, "summary_tr": "Silinecek geçmiş kaydı bulunamadı."}
            if str(row["status"]) == "active":
                return {"ok": False, "summary_tr": "Aktif tehdit veya sorun olay geçmişinden silinemez."}
            cur = conn.execute(
                "DELETE FROM guardian_issues WHERE key = ? AND status IN ('resolved', 'acknowledged')",
                (clean_key,),
            )
            if cur.rowcount > 0:
                conn.execute(
                    "INSERT OR REPLACE INTO guardian_deleted_history(key, deleted_at) VALUES (?, ?)",
                    (clean_key, _now_utc_iso()),
                )
            deleted = cur.rowcount > 0
        if deleted and callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return {
            "ok": deleted,
            "deleted": int(deleted),
            "summary_tr": "Olay geçmişi kaydı kalıcı olarak silindi." if deleted else "Kayıt silinemedi.",
        }

    def delete_history_log(self, finding_id: str) -> dict[str, Any]:
        """Delete a single notification log row from `guardian_findings` (never touches active threats, quarantine, or permissions)."""
        fid = str(finding_id or "").strip()
        if not fid:
            return {"ok": False, "summary_tr": "Geçersiz günlük kaydı."}
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM guardian_findings WHERE id = ?", (fid,))
            deleted = cur.rowcount > 0
        if deleted and callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return {
            "ok": deleted,
            "deleted": int(deleted),
            "summary_tr": "Olay kaydı silindi." if deleted else "Olay kaydı bulunamadı.",
        }

    def clear_history(self, domain: str = "all") -> dict[str, Any]:
        """Confirmed bulk clear of resolved/acknowledged history & logs for `domain` (NEVER affects active threats, quarantine, or permissions)."""
        dom = str(domain or "all").strip().lower()
        if dom not in ("all", "security", "health"):
            dom = "all"
        now_iso = _now_utc_iso()
        deleted_issues = 0
        deleted_logs = 0
        with self._lock, self._connect() as conn:
            if dom == "all":
                keys = [
                    str(r["key"])
                    for r in conn.execute("SELECT key FROM guardian_issues WHERE status IN ('resolved', 'acknowledged')").fetchall()
                ]
                cur_i = conn.execute("DELETE FROM guardian_issues WHERE status IN ('resolved', 'acknowledged')")
                deleted_issues = int(cur_i.rowcount or 0)
                cur_l = conn.execute("DELETE FROM guardian_findings")
                deleted_logs = int(cur_l.rowcount or 0)
            else:
                keys = [
                    str(r["key"])
                    for r in conn.execute(
                        "SELECT key FROM guardian_issues WHERE domain = ? AND status IN ('resolved', 'acknowledged')",
                        (dom,),
                    ).fetchall()
                ]
                cur_i = conn.execute(
                    "DELETE FROM guardian_issues WHERE domain = ? AND status IN ('resolved', 'acknowledged')",
                    (dom,),
                )
                deleted_issues = int(cur_i.rowcount or 0)
                rows_l = conn.execute("SELECT id, rule_id FROM guardian_findings").fetchall()
                ids_to_del = [str(r["id"]) for r in rows_l if rule_domain(str(r["rule_id"] or "")) == dom]
                for fid in ids_to_del:
                    conn.execute("DELETE FROM guardian_findings WHERE id = ?", (fid,))
                deleted_logs = len(ids_to_del)
            for k in keys:
                conn.execute(
                    "INSERT OR REPLACE INTO guardian_deleted_history(key, deleted_at) VALUES (?, ?)",
                    (k, now_iso),
                )
        from ..retention import RecordArchive, profile_of
        try:
            RecordArchive(profile_of(self.runtime_dir)).forget("guardian_issues", lambda row: dom == "all" or row.get("domain") == dom)
        except (OSError, sqlite3.Error):
            pass  # the archive is asked again at the next clearing
        if (deleted_issues or deleted_logs) and callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        total = deleted_issues + deleted_logs
        return {
            "ok": True,
            "deleted_issues": deleted_issues,
            "deleted_logs": deleted_logs,
            "deleted_total": total,
            "summary_tr": (
                f"Olay geçmişinden {total} kayıt temizlendi (aktif uyarılar, karantina ve izinler korundu)."
                if total else "Temizlenecek geçmiş kaydı yok."
            ),
        }

    def _live_last_scan(self, active_issues: list[dict[str, Any]]) -> dict[str, Any]:
        """Last full scan with its health/security state recomputed from the issues active now.

        Quick custom-rule checks open and resolve issues between full scans; the domain cards must
        follow them instead of showing the stale state of the last full scan.
        """
        last = dict(self._last_scan or self.get_state("last_scan", {}) or {})
        coverage = last.get("coverage")
        if not isinstance(coverage, list) or not coverage:
            return last
        health = self._domain_status("health", active_issues, coverage)
        security = self._domain_status("security", active_issues, coverage)
        label = f"Sağlık: {health['label_tr']} · Güvenlik: {security['label_tr']}"
        unmeasured = sum(1 for c in coverage if not c.get("available"))
        if unmeasured:
            label += f" · Kısmi kapsam: {unmeasured} alan ölçülemedi"
        dash_summary = self.build_dashboard_summary(snap=self._last_snap or None, active_issues=active_issues)
        last.update({"health": health, "security": security, "status_label": label,
                     "active_issue_count": len(active_issues),
                     "dashboard_summary": dash_summary,
                     "six_blocks": dash_summary["blocks"],
                     "report_manifest": self.build_report_manifest(snap=self._last_snap or None, active_issues=active_issues),
                     "extended_coverage": load_extended_coverage_summary(self.runtime_dir)})
        if self._last_snap:
            thr = dict(last.get("effective_thresholds") or self.get_config()["thresholds"])
            h_cards, s_cards = self.build_ui_cards(self._last_snap, active_issues, thr)
            last["health_cards"] = h_cards
            last["security_cards"] = s_cards
            health_issues = [i for i in active_issues if i.get("domain") == "health"]
            security_issues = [i for i in active_issues if i.get("domain") == "security"]
            h_recs = [str(i.get("recommended_action_tr") or "") for i in health_issues[:5] if i.get("recommended_action_tr")]
            s_recs = [str(i.get("recommended_action_tr") or "") for i in security_issues[:5] if i.get("recommended_action_tr")]
            if not h_recs:
                h_unavail = any(not c.get("available") and c.get("domain") == "health" for c in coverage)
                h_recs = ["Ölçülen sağlık alanlarında sorun saptanmadı; ölçülemeyen alanlar için yetkili tarama gerekir."] if h_unavail else ["Ölçülen tüm sağlık alanları normal."]
            last["health_recommendations_tr"] = h_recs
            last["security_recommendations_tr"] = s_recs
            last["recommendations_tr"] = list(h_recs)
        else:
            # Reconcile cached card issue lists against live active_issues before first full scan completes
            active_keys = {str(i.get("key") or "") for i in active_issues}
            for card_list_key in ("health_cards", "security_cards"):
                cards = last.get(card_list_key)
                if not isinstance(cards, list):
                    continue
                updated_cards = []
                for c in cards:
                    if not isinstance(c, dict):
                        continue
                    cc = dict(c)
                    kept = [k for k in (cc.get("issue_keys") or []) if str(k) in active_keys]
                    cc["issue_keys"] = kept
                    cc["issue_count"] = len(kept)
                    updated_cards.append(cc)
                last[card_list_key] = updated_cards
        return last

    # ---- Scoped Permission Management (App + Scope, NEVER blanket interpreter trust) ----

    def list_permissions(self, *, include_revoked: bool = False) -> list[dict[str, Any]]:
        from .guardian_alerts import friendly_scope_label
        now_iso = _now_utc_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE guardian_permissions SET status='expired' "
                "WHERE status='active' AND expires_at != '' AND expires_at <= ?",
                (now_iso,),
            )
            where = "" if include_revoked else "WHERE status = 'active'"
            rows = conn.execute(
                f"SELECT * FROM guardian_permissions {where} ORDER BY created_at DESC LIMIT 100"
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["scope_tr"] = friendly_scope_label(d.get("scope") or "")
            d["grant_type_tr"] = "Kalıcı (her zaman)" if d.get("grant_type") == "always" else "Tek seferlik"
            d["created_at_tr"] = _fmt_tr(d.get("created_at") or "")
            d["expires_at_tr"] = _fmt_tr(d.get("expires_at") or "") if d.get("expires_at") else "Süresiz (geri alınabilir)"
            out.append(d)
        return out

    def has_active_permission(self, exe_path: str, scope: str) -> bool:
        raw_exe = str(exe_path or "").replace(" (deleted)", "").strip()
        sc = str(scope or "").strip().casefold()
        if not raw_exe or not sc:
            return False
        exe_clean = os.path.realpath(raw_exe) if os.path.exists(raw_exe) else raw_exe
        from .guardian_alerts import is_generic_interpreter
        if is_generic_interpreter(exe_clean):
            # Never auto-suppress generic interpreters globally; only short-lived 'once' entries if exact match
            allow_types = ("once",)
        else:
            allow_types = ("always", "once")
        now_iso = _now_utc_iso()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, exe_sha256, grant_type, expires_at FROM guardian_permissions "
                "WHERE status='active' AND (exe_path=? OR exe_path=?) AND scope=?",
                (exe_clean, raw_exe, sc),
            ).fetchall()
        for r in rows:
            if r["grant_type"] not in allow_types:
                continue
            exp = str(r["expires_at"] or "")
            if exp and exp <= now_iso:
                continue
            want_sha = str(r["exe_sha256"] or "")
            if r["grant_type"] == "always":
                # Mandatory SHA-256 verification on permanent permissions (invalidates immediately if binary altered!)
                if not want_sha or not os.path.isfile(exe_clean):
                    continue
                try:
                    st_f = os.lstat(exe_clean)
                    if not stat.S_ISREG(st_f.st_mode) or (st_f.st_mode & 0o002):
                        continue
                    if hashlib.sha256(Path(exe_clean).read_bytes()).hexdigest() != want_sha:
                        continue
                except OSError:
                    continue
            elif want_sha and os.path.isfile(exe_clean):
                try:
                    if hashlib.sha256(Path(exe_clean).read_bytes()).hexdigest() != want_sha:
                        continue
                except OSError:
                    continue
            return True
        return False

    def grant_permission_for_issue(self, key: str, *, grant_type: str = "once") -> dict[str, Any]:
        """Grant a scoped permission ('once' or 'always') for an alert's verified app + scope."""
        from .guardian_alerts import extract_issue_actor_and_scope, friendly_scope_label, is_generic_interpreter
        gtype = "always" if str(grant_type).strip().casefold() == "always" else "once"
        issue = next((i for i in self.list_issues("all", limit=200) if i.get("key") == key), None)
        if not issue:
            return {"ok": False, "summary_tr": "İlgili uyarı bulunamadı."}
        info = extract_issue_actor_and_scope(issue)
        raw_exe = info["exe_clean"]
        exe = os.path.realpath(raw_exe) if (raw_exe and os.path.exists(raw_exe)) else raw_exe
        app_name = info["app_name"] or "Bilinmeyen uygulama"
        scope = info["scope"]
        if gtype == "always":
            if not exe or info["exe_deleted"] or not os.path.isfile(exe):
                return {
                    "ok": False,
                    "summary_tr": "Doğrulanabilir program dosyası olmayan bir erişime kalıcı izin verilemez.",
                }
            if is_generic_interpreter(exe, app_name):
                return {
                    "ok": False,
                    "summary_tr": (
                        "Python, bash veya node gibi genel yorumlayıcılara toplu kalıcı izin verilemez; "
                        "yalnızca bu erişim için 'Bir kez izin ver' seçebilirsiniz."
                    ),
                }
            low_exe = exe.casefold()
            if any(low_exe.startswith(p) for p in ("/tmp/", "/var/tmp/", "/dev/shm/")) or "/downloads/" in low_exe or "/i̇ndirilenler/" in low_exe or "/indirilenler/" in low_exe:
                return {
                    "ok": False,
                    "summary_tr": "Geçici dizin veya İndirilenler içindeki doğrulanmamış ikililere kalıcı izin verilemez.",
                }
            try:
                st_exe = os.lstat(exe)
                if not stat.S_ISREG(st_exe.st_mode) or (st_exe.st_mode & 0o002):
                    return {"ok": False, "summary_tr": "Herkese yazılabilir veya normal olmayan dosyaya kalıcı izin verilemez."}
            except OSError:
                return {"ok": False, "summary_tr": "Program dosyası doğrulanamadı."}
        exe_sha = ""
        if exe and os.path.isfile(exe):
            try:
                if os.path.getsize(exe) <= 64 * 1024 * 1024:
                    exe_sha = hashlib.sha256(Path(exe).read_bytes()).hexdigest()
            except OSError:
                pass
        if gtype == "always" and not exe_sha:
            return {"ok": False, "summary_tr": "Program dosyasının SHA-256 özeti hesaplanamadığı için kalıcı izin verilmedi."}
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        exp_iso = "" if gtype == "always" else datetime.fromtimestamp(now_dt.timestamp() + 900, timezone.utc).isoformat()
        perm_id = f"perm-{uuid.uuid4().hex[:10]}"
        scope_tr = friendly_scope_label(scope)
        reason = (
            f"{app_name} uygulamasına '{scope_tr}' kapsamı için kalıcı izin verildi."
            if gtype == "always" else
            f"{app_name} uygulamasına '{scope_tr}' kapsamı için tek seferlik (15 dk) izin verildi."
        )
        with self._lock, self._connect() as conn:
            if exe:
                conn.execute(
                    "UPDATE guardian_permissions SET status='revoked', revoked_at=? "
                    "WHERE status='active' AND exe_path=? AND scope=?",
                    (now_iso, exe, scope),
                )
            conn.execute(
                "INSERT INTO guardian_permissions "
                "(id, app_name, exe_path, exe_sha256, package_name, scope, grant_type, status, created_at, expires_at, reason_tr) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)",
                (perm_id, app_name, exe or f"unknown:{app_name}", exe_sha, info["package"], scope, gtype, now_iso, exp_iso, reason),
            )
            conn.execute(
                "UPDATE guardian_issues SET status='acknowledged', acknowledged_at=?, acknowledged_severity=severity, resolution_tr=? "
                "WHERE key=? AND status='active'",
                (now_iso, reason, str(key)),
            )
            conn.commit()
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return {"ok": True, "id": perm_id, "grant_type": gtype, "summary_tr": reason}

    def revoke_permission(self, perm_id: str) -> dict[str, Any]:
        now_iso = _now_utc_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE guardian_permissions SET status='revoked', revoked_at=? WHERE id=? AND status='active'",
                (now_iso, str(perm_id or "")),
            )
            changed = cur.rowcount > 0
            conn.commit()
        if changed and callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return {
            "ok": changed,
            "summary_tr": "Kalıcı izin geri alındı; uygulama tekrar erişirse Guardian yeniden uyarır." if changed else "İzin kaydı bulunamadı.",
        }

    # ---- Explicit Security Alert Actions (Block, Quarantine, Dismiss, Investigate, Scan, Feeds) ----

    def dismiss_issue(self, key: str) -> dict[str, Any]:
        """Close an active alert cleanly without granting any permission."""
        now_iso = _now_utc_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE guardian_issues SET status='acknowledged', acknowledged_at=?, acknowledged_severity=severity, "
                "resolution_tr='Kullanıcı uyarıyı izin vermeden kapattı.' WHERE key=? AND status='active'",
                (now_iso, str(key or "")),
            )
            changed = cur.rowcount > 0
            conn.commit()
        if changed:
            self._reconcile_notifications(self.list_issues("active"))
        if changed and callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return {"ok": changed, "summary_tr": "Uyarı kapatıldı (kalıcı izin verilmedi)." if changed else "Aktif uyarı bulunamadı."}

    def dismiss_all_issues(self, domain: str, confirmed_critical: dict[str, str] | None = None) -> dict[str, Any]:
        """Close every active alert of one domain ("security" / "health") without granting any permission,
        deleting files or marking anything safe. Each closed alert re-opens on its own if it worsens.

        Critical alerts need the user's explicit confirmation: `confirmed_critical` holds the alerts the user was shown, as
        key -> `seen_mark`. Without it nothing is closed while one is active. One that appeared or got a new event after the
        question stays open: a second program reading the same password store shares the key of the first."""
        dom = "health" if str(domain or "") == "health" else "security"
        confirmed = {str(k): str(v) for k, v in dict(confirmed_critical or {}).items()}
        active = [i for i in self.list_issues("active", limit=1000) if i.get("domain") == dom]
        waiting = [i for i in active if i.get("critical_alert") and confirmed.get(i["key"]) != i["seen_mark"]]
        asked = [{"key": i["key"], "mark": i["seen_mark"], "title": str(i.get("short_title") or i.get("title_tr") or "Kritik uyarı")} for i in waiting]
        if waiting and not confirmed:
            return {"ok": False, "count": 0, "needs_confirmation": True, "critical": asked, "total": len(active),
                    "summary_tr": f"{len(waiting)} kritik uyarı var; onayınız olmadan hiçbir kayıt kapatılmadı."}
        left_open = {i["key"] for i in waiting}
        closing = [(i["key"], i["severity"], i["last_seen"], i["occurrences"]) for i in active if i["key"] not in left_open]
        now_iso = _now_utc_iso()
        count = 0
        with self._lock, self._connect() as conn:
            for row in closing:
                cur = conn.execute(
                    "UPDATE guardian_issues SET status='acknowledged', acknowledged_at=?, acknowledged_severity=severity, "
                    "resolution_tr='Kullanıcı uyarıyı izin vermeden kapattı.' "
                    "WHERE key=? AND status='active' AND severity=? AND last_seen=? AND occurrences=?",
                    (now_iso, *row),
                )
                count += cur.rowcount
            conn.commit()
        if count:
            self._reconcile_notifications(self.list_issues("active"))
        if count and callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        label = "uyarı" if dom == "security" else "sorun kaydı"
        left = f" Siz onaylarken gelen veya değişen {len(waiting)} kritik uyarı açık bırakıldı." if waiting else ""
        return {"ok": count > 0, "count": count, "needs_confirmation": bool(waiting), "critical": asked, "total": len(active) - count,
                "summary_tr": (f"{count} {label} kapatıldı (izin verilmedi, dosya silinmedi)." if count
                               else "Kapatılacak aktif kayıt yok.") + left}

    def block_issue(self, key: str) -> dict[str, Any]:
        """Execute a genuinely supported blocking action (terminate user-owned suspicious PID or quarantine autostart)."""
        from .guardian_alerts import extract_issue_actor_and_scope
        issue = next((i for i in self.list_issues("active", limit=200) if i.get("key") == key), None)
        if not issue:
            return {"ok": False, "summary_tr": "Aktif uyarı bulunamadı."}
        if not issue.get("can_block"):
            return {"ok": False, "summary_tr": "Bu olay türü için engelleme desteklenmiyor."}
        rid = str(issue.get("rule_id") or "")
        info = extract_issue_actor_and_scope(issue)
        if rid in ("persistence_changed", "realtime_persistence_event"):
            return self.quarantine_issue_file(key)
        pid = int(info.get("pid") or 0)
        if pid <= 1 or pid == os.getpid():
            return {"ok": False, "summary_tr": "Engellenecek geçerli kullanıcı süreci bulunamadı."}
        try:
            st = os.stat(f"/proc/{pid}")
            if st.st_uid != os.getuid():
                return {"ok": False, "summary_tr": "Başka kullanıcıya/sisteme ait süreç engellenemez."}
            os.kill(pid, signal.SIGTERM)
            reason = f"Kullanıcıya ait şüpheli süreç ({info['app_name'] or pid}) sonlandırılarak engellendi."
            self._resolve_issue_with_reason(key, reason)
            if callable(self._on_changed):
                try:
                    self._on_changed()
                except Exception:
                    pass
            return {"ok": True, "summary_tr": reason}
        except OSError as exc:
            from ..plain_turkish import humanize_error
            return {"ok": False, "summary_tr": f"Süreç sonlandırılamadı: {humanize_error(exc, fallback='Süreç zaten kapanmış veya izin yetersiz olabilir.')}"}

    def quarantine_issue_file(self, key: str) -> dict[str, Any]:
        """Isolate a detected local file into Guardian's hardened 0400 neutral-name quarantine vault."""
        from .guardian_alerts import extract_issue_actor_and_scope, validate_quarantine_target
        issue = next((i for i in self.list_issues("active", limit=200) if i.get("key") == key), None)
        if not issue:
            return {"ok": False, "summary_tr": "Aktif uyarı bulunamadı."}
        info = extract_issue_actor_and_scope(issue)
        allowed, deny_reason = validate_quarantine_target(
            issue,
            str(info.get("target_path") or ""),
            uid=os.getuid(),
            runtime_dir=self.runtime_dir,
        )
        if not allowed:
            return {"ok": False, "summary_tr": deny_reason or "Bu uyarı için karantinaya alınabilir güvenli bir yerel dosya bulunamadı."}
        p = Path(info["target_path"])
        _MAX_QUARANTINE_BYTES = 256 * 1024 * 1024  # 256 MiB hard cap against OOM
        try:
            src_fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            return {"ok": False, "summary_tr": "Dosya artık konumunda değil veya sembolik bağlantı."}
        rem_id = f"q-{uuid.uuid4().hex[:8]}"
        qdir = self.runtime_dir / "quarantine" / rem_id
        qdir.mkdir(parents=True, mode=0o700, exist_ok=True)
        tmp_dst = qdir / f".staging-{rem_id}"
        hasher = hashlib.sha256()
        size_b = 0
        try:
            st_src = os.fstat(src_fd)
            if not stat.S_ISREG(st_src.st_mode):
                return {"ok": False, "summary_tr": "Yalnız normal dosyalar karantinaya alınabilir."}
            if st_src.st_uid != os.getuid():
                return {"ok": False, "summary_tr": "Başka kullanıcıya veya sisteme ait dosyalar karantinaya alınamaz."}
            if st_src.st_size > _MAX_QUARANTINE_BYTES:
                return {"ok": False, "summary_tr": "Dosya karantina boyut sınırını (256 MiB) aşıyor."}
            orig_mode = stat.S_IMODE(st_src.st_mode) & 0o0777
            src_dev_ino = (st_src.st_dev, st_src.st_ino)
            tmp_fd = os.open(tmp_dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400)
            try:
                with os.fdopen(src_fd, "rb") as fh, os.fdopen(tmp_fd, "wb") as out_fh:
                    src_fd = -1
                    tmp_fd = -1
                    while True:
                        chunk = fh.read(65536)
                        if not chunk:
                            break
                        size_b += len(chunk)
                        if size_b > _MAX_QUARANTINE_BYTES:
                            raise RuntimeError("Dosya karantina boyut sınırını (256 MiB) aşıyor.")
                        hasher.update(chunk)
                        out_fh.write(chunk)
                    out_fh.flush()
                    os.fsync(out_fh.fileno())
            finally:
                if tmp_fd >= 0:
                    os.close(tmp_fd)
        except Exception:
            tmp_dst.unlink(missing_ok=True)
            raise
        finally:
            if src_fd >= 0:
                os.close(src_fd)
        sha = hasher.hexdigest()
        dst = qdir / f"{sha[:16]}.quarantined"
        os.replace(tmp_dst, dst)
        os.chmod(dst, 0o400)
        # Verify staged quarantine file via streaming hash & permissions
        verify_hasher = hashlib.sha256()
        with dst.open("rb") as vfh:
            while True:
                buf = vfh.read(65536)
                if not buf:
                    break
                verify_hasher.update(buf)
        if (not dst.is_file() or stat.S_IMODE(dst.stat().st_mode) & 0o177
                or verify_hasher.hexdigest() != sha):
            dst.unlink(missing_ok=True)
            raise RuntimeError(f"Karantina doğrulaması başarısız: {p.name}")
        # Verify same (st_dev, st_ino) before unlinking to prevent TOCTOU swap
        try:
            st_now = os.lstat(p)
        except OSError:
            st_now = None
        if st_now is None or (st_now.st_dev, st_now.st_ino) != src_dev_ino:
            dst.unlink(missing_ok=True)
            raise RuntimeError(f"Karantina sırasında kaynak dosya değişti: {p.name}")
        p.unlink()
        if p.exists():
            raise RuntimeError(f"Karantina kaynak dosyası kaldırılamadı: {p.name}")
        now_iso = _now_utc_iso()
        manifest = {
            "id": rem_id,
            "key": key,
            "rule_id": str(issue.get("rule_id") or ""),
            "status": "quarantined",
            "quarantined_at": now_iso,
            "reason_tr": str(issue.get("title_tr") or "Şüpheli/zararlı dosya karantinaya alındı"),
            "evidence": issue.get("evidence") or {},
            "files": [{
                "name": p.name,
                "original": str(p),
                "quarantined": str(dst),
                "sha256": sha,
                "size_bytes": size_b,
                "original_mode": oct(orig_mode),
                "isolation_tr": "Çalıştırma izni kaldırıldı (0400), uzantısız adla 0700 kasada saklanıyor; SHA-256 kayıtlı.",
            }],
        }
        (qdir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(qdir / "manifest.json", 0o600)
        reason = f"'{p.name}' dosyası karantinaya alındı (çalıştırma izni kaldırıldı, SHA-256 doğrulandı)."
        self._resolve_issue_with_reason(key, reason, now_iso=now_iso)
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return {"ok": True, "id": rem_id, "summary_tr": reason}

    def build_investigation_prompt_for_issue(self, key: str) -> str:
        from .guardian_alerts import build_jarvis_investigation_prompt
        issue = next((i for i in self.list_issues("all", limit=1000) if i.get("key") == key), None)
        if not issue:
            return ""
        return build_jarvis_investigation_prompt(issue)

    def build_investigation_prompt_for_quarantine(self, item_id: str) -> str:
        item = next((q for q in self.list_quarantine_items() if str(q.get("id") or "") == str(item_id or "")), None)
        if not item:
            return ""
        name = str(item.get("name") or item.get("id") or "karantina öğesi")
        reason = str(item.get("reason_tr") or "Şüpheli dosya")
        sha = str(item.get("sha256") or "")[:16]
        rule_id = str(item.get("rule_id") or "")
        return (
            f"Muhafız karantinasındaki «{name}» dosyasını salt okunur incele ve kök nedenini açıkla. "
            f"Karantina nedeni: {reason}"
            + (f" (kural: {rule_id})" if rule_id else "")
            + (f", SHA-256 özeti: {sha}…" if sha else "")
            + ". Dosyayı çalıştırmadan veya karantinadan çıkarmadan güvenli mi yoksa zararlı mı olabileceğini değerlendir, "
            "geri yükleme veya kalıcı silme kararında yol göster."
        )

    def build_investigation_prompt_for_card(self, card_id: str) -> str:
        prompts = {
            "stability": "Sistem kararlılığını (çökmeler, bellek yetersizliği) salt okunur incele ve doğrula; sonucu, riski ve yapmam gerekeni kısaca söyle.",
            "hardware_errors": "Son sürücü ve donanım hata kayıtlarını salt okunur incele ve doğrula; gerçek bir sorun var mı, ne yapmalıyım, kısaca söyle.",
            "storage": "Disk sağlığını ve doluluğunu salt okunur incele ve doğrula; gerçek bir risk var mı, ne yapmalıyım, kısaca söyle.",
            "services": "Başarısız servisleri salt okunur incele ve doğrula; nedenini, etkisini ve güvenli çözümü kısaca söyle.",
            "network": "Açık portları ve tanınmayan bağlantıları salt okunur incele ve doğrula; gerçek bir risk var mı, ne yapmalıyım, kısaca söyle.",
            "suspicious_apps": "Çalışan uygulamaları ve son güvenlik bulgularını salt okunur incele ve doğrula; şüpheli bir şey var mı, kısaca söyle.",
            "integrity": "Sistem bütünlüğünü ve başlangıç öğelerini salt okunur incele ve doğrula; olağandışı bir değişiklik var mı, kısaca söyle.",
            "vulnerabilities": "Güvenlik açığı durumunu salt okunur incele ve doğrula; beni etkileyen bir risk var mı ve ne yapmalıyım, kısaca söyle.",
            "realtime": "Gerçek zamanlı koruma durumunu salt okunur incele ve doğrula; eksik veya dikkat gereken bir şey var mı, kısaca söyle.",
            "privacy": "Parola ve tarayıcı gizlilik korumasını içerik okumadan incele ve doğrula; bir risk var mı, kısaca söyle.",
        }
        return prompts.get(str(card_id or "").strip(), "")

    def _security_config_snapshot(self) -> dict[str, Any]:
        cfg = self.get_config()
        return {
            "enabled": bool(cfg.get("enabled", False)),
            "realtime_enabled": bool(cfg.get("realtime_enabled", True)),
        }

    def check_self_integrity_and_alert(self) -> dict[str, Any]:
        """Verify Guardian's own rules, feed state, integrity HMAC, and service files have not been tampered with."""
        res = self.feed_manager.check_self_integrity(config_snapshot=self._security_config_snapshot())
        if not res.get("ok") and res.get("tampered"):
            first = res["tampered"][0]
            self.ingest_realtime_finding({
                "id": f"tamper-{uuid.uuid4().hex[:8]}",
                "rule_id": "guardian_self_tampered",
                "domain": "security",
                "severity": "critical",
                "finding_class": "suspected",
                "component": "Guardian Öz-Koruma",
                "title_tr": "Guardian koruma dosyalarına izinsiz müdahale saptandı",
                "measurements_tr": f"Guardian dosyasının bütünlüğü bozuldu: {Path(str(first.get('path') or '')).name} ({first.get('reason')})",
                "possible_cause_tr": "Guardian kuralları, veritabanı veya arka plan hizmet dosyası Guardian dışında değiştirilmiş olabilir.",
                "recommended_action_tr": "Değişikliği siz yapmadıysanız tehdit veritabanını yeniden güncelleyin veya önceki sağlam sürüme dönüp Yaver ile inceleyin.",
                "confidence": "yüksek",
                "immediate_action_needed": True,
                "evidence": {"tampered_files": res["tampered"], "source": "guardian-self-integrity"},
            })
        return res

    def stop_malware_scan(self) -> bool:
        ev = self._scan_cancel_event
        if ev is not None:
            ev.set()
            return True
        return False

    def run_malware_scan(
        self,
        mode: str = "quick",
        *,
        custom_paths: list[str | Path] | None = None,
        max_files: int | None = None,
        use_worker: bool = True,
        background: bool = False,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        """Run local quick, full, custom, or scheduled file threat scan (0 AI quota) with live progress, cache & thermal throttle."""
        from .guardian_scanner import run_targeted_file_scan
        cancel_ev = threading.Event()
        self._scan_cancel_event = cancel_ev
        self._scan_progress = {"running": True, "mode": mode, "scanned": 0, "total": 0, "current": "Dosyalar hazırlanıyor…"}
        _prog_cb = getattr(self, "_on_scan_progress", None)
        if callable(_prog_cb):
            try:
                _prog_cb(dict(self._scan_progress))
            except Exception:
                pass
        elif callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass

        last_emit = [0.0]

        def _on_prog(scanned: int, total: int, cur_name: str) -> None:
            self._scan_progress = {"running": True, "mode": mode, "scanned": scanned, "total": total, "current": cur_name}
            now_m = time.monotonic()
            if (now_m - last_emit[0]) < 0.2 and scanned < total:
                return
            last_emit[0] = now_m
            cb = getattr(self, "_on_scan_progress", None)
            if callable(cb):
                try:
                    cb(dict(self._scan_progress))
                except Exception:
                    pass
            elif callable(self._on_changed):
                try:
                    self._on_changed()
                except Exception:
                    pass

        try:
            res = run_targeted_file_scan(
                mode,
                custom_paths=custom_paths,
                feed_manager=self.feed_manager,
                quarantine_root=self.runtime_dir / "quarantine",
                cache_path=self.scan_cache_path,
                use_cache=use_cache,
                background=background,
                max_files=max_files,
                on_progress=_on_prog,
                cancel_event=cancel_ev,
                use_worker=use_worker,
            )
        finally:
            self._scan_progress = {
                "running": False, "mode": mode,
                "scanned": int(self._scan_progress.get("scanned") or 0),
                "total": int(self._scan_progress.get("total") or 0),
                "current": "",
            }
            self._scan_cancel_event = None
            cb_done = getattr(self, "_on_scan_progress", None)
            if callable(cb_done):
                try:
                    cb_done(dict(self._scan_progress))
                except Exception:
                    pass
        if res.get("deferred"):
            self.set_state("deferred_scan_status", {
                "mode": res["mode"],
                "mode_tr": res["mode_tr"],
                "reason_tr": res.get("deferred_reason_tr") or "",
                "at": res["scanned_at"],
                "at_tr": _fmt_tr(res["scanned_at"]),
            })
            if callable(self._on_changed):
                try:
                    self._on_changed()
                except Exception:
                    pass
            return res
        for finding in (res.get("findings") or []):
            self.ingest_realtime_finding(finding)
        summary_entry = {
            "mode": res["mode"],
            "mode_tr": res["mode_tr"],
            "cancelled": bool(res.get("cancelled")),
            "deferred": False,
            "scanned_at": res["scanned_at"],
            "scanned_at_tr": _fmt_tr(res["scanned_at"]),
            "scanned_files": res["scanned_files"],
            "total_files": res.get("total_files", res["scanned_files"]),
            "cached_skipped": int(res.get("cached_skipped") or 0),
            "throttled_ms": int(res.get("throttled_ms") or 0),
            "duration_ms": res["duration_ms"],
            "confirmed_count": res["confirmed_count"],
            "suspected_count": res["suspected_count"],
            "engines": res["engines"],
            "engines_used": res.get("engines_used") or [],
            "rootkit_scope_note_tr": res["rootkit_scope_note_tr"],
            "summary_tr": res["summary_tr"],
            "limit_reached": bool(res.get("limit_reached")),
            "skipped_credential_stores": int(res.get("skipped_credential_stores") or 0),
            "custom_paths": [str(p) for p in (custom_paths or [])][:5],
            "findings": [
                {"title_tr": str(f.get("title_tr") or ""), "severity": str(f.get("severity") or ""),
                 "finding_class": str(f.get("finding_class") or ""),
                 "path": str((f.get("evidence") or {}).get("path") or "")}
                for f in (res.get("findings") or [])[:20]
            ],
        }
        self._last_malware_scan = summary_entry
        try:
            self.set_state("last_malware_scan", summary_entry)
            if not res.get("cancelled") and mode in ("quick", "full"):
                self.set_state(f"last_{mode}_scan_at", res["scanned_at"])
                self.set_state("deferred_scan_status", {})
        except sqlite3.Error:
            pass
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return res

    def is_scheduled_scan_due(self, kind: str, *, now_ts: float | None = None) -> bool:
        """Return True if the user's configured quick (daily) or full (weekly) file scan is due."""
        k = "full" if str(kind).strip().casefold() == "full" else "quick"
        cfg = self.get_config()
        if not cfg.get("enabled", True):
            return False
        sched = cfg.get(f"{k}_scan_schedule") or (DEFAULT_FULL_SCAN_SCHEDULE if k == "full" else DEFAULT_QUICK_SCAN_SCHEDULE)
        if not sched.get("enabled", True) or sched.get("frequency") == "off":
            return False
        freq_map = _FULL_FREQ_SECONDS if k == "full" else _QUICK_FREQ_SECONDS
        interval_s = freq_map.get(str(sched.get("frequency") or ""), 7 * 86400.0 if k == "full" else 86400.0)
        now = time.time() if now_ts is None else float(now_ts)
        last_iso = str(self.get_state(f"last_{k}_scan_at", "") or "")
        if not last_iso:
            # Wait for scheduled clock window on the current day/weekday before first auto-run
            dt_tr = datetime.fromtimestamp(now, TZ_ISTANBUL)
            target_h = int(sched.get("hour", 21 if k == "full" else 13))
            target_m = int(sched.get("minute", 0))
            if k == "full" and dt_tr.weekday() != int(sched.get("weekday", 6)):
                return False
            return (dt_tr.hour, dt_tr.minute) >= (target_h, target_m)
        prev_ts = _iso_to_ts(last_iso)
        if (now - prev_ts) < (interval_s - 300.0):
            return False
        # Catch up immediately if overdue by >= 12h; otherwise wait for configured hour
        if (now - prev_ts) >= (interval_s + 12 * 3600.0):
            return True
        dt_tr = datetime.fromtimestamp(now, TZ_ISTANBUL)
        target_h = int(sched.get("hour", 21 if k == "full" else 13))
        target_m = int(sched.get("minute", 0))
        return (dt_tr.hour, dt_tr.minute) >= (target_h, target_m)

    def run_due_scheduled_scans(self, *, now_ts: float | None = None, use_worker: bool = True) -> dict[str, Any]:
        """Run due scheduled quick/full scans unless deferred by gaming, high load, or high temperatures."""
        for kind in ("full", "quick"):
            if self.is_scheduled_scan_due(kind, now_ts=now_ts):
                return self.run_malware_scan(kind, background=True, use_worker=use_worker)
        return {"ok": True, "skipped": True, "reason": "not_due"}

    def update_threat_feeds(self, *, force: bool = True, allow_network: bool = True) -> dict[str, Any]:
        res = self.feed_manager.update_feeds(force=force, allow_network=allow_network)
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return res

    def refresh_stale_coverage_caches(self, *, allow_network: bool = True) -> dict[str, Any]:
        """Refresh stale or package-version-changed `package-coverage.json` and `extended-coverage.json` safely.

        Never corrupts existing caches when offline or when a network call fails.
        """
        result: dict[str, Any] = {
            "package_coverage": {"skipped": True},
            "extended_coverage": {"skipped": True},
        }
        if not allow_network or os.environ.get("YAVER_SIMULATE_OFFLINE") == "1":
            result["offline"] = True
            return result

        freshness = self._build_cache_freshness()
        pac_changed = bool(freshness.get("pacman_changed_since_cache"))

        # 1. package-coverage.json (non-Arch / CachyOS / Brave / kernel)
        try:
            from . import package_coverage as pc
            cov_path = Path(self.runtime_dir) / pc.FILE_NAME
            installed = installed_outside_arch()
            if installed and (pac_changed or pc.is_due(cov_path, installed)):
                result["package_coverage"] = refresh_package_coverage(self.runtime_dir, force=pac_changed)
        except Exception as exc:
            result["package_coverage"] = {"ok": False, "skipped": True, "error": type(exc).__name__}

        # 2. extended-coverage.json (Python deps, AUR, Flatpak, AppImage, local tools)
        try:
            from .coverage_scanner import EXTENDED_COVERAGE_FILE, EXTENDED_REFRESH_S, refresh_extended_coverage_cache
            base = Path(self.runtime_dir)
            ext_path = (base / EXTENDED_COVERAGE_FILE) if base.name == "actions" else (base / "actions" / EXTENDED_COVERAGE_FILE)
            ext_stale = pac_changed or not ext_path.is_file()
            prev_raw = ""
            prev_py_valid = False
            if ext_path.is_file():
                try:
                    prev_raw = ext_path.read_text(encoding="utf-8")
                    prev_obj = json.loads(prev_raw)
                    if isinstance(prev_obj, dict):
                        checked_ts = float(prev_obj.get("checked_at") or 0.0)
                        if checked_ts <= 0.0 or (time.time() - checked_ts) >= EXTENDED_REFRESH_S:
                            ext_stale = True
                        prev_py = (prev_obj.get("categories") or {}).get("python_deps") or {}
                        prev_py_valid = str(prev_py.get("status") or "") in ("audited", "affected")
                    else:
                        ext_stale = True
                except (OSError, ValueError):
                    ext_stale = True
            if ext_stale:
                ext_res = refresh_extended_coverage_cache(self.runtime_dir, force=True, allow_network=True)
                # Protect previously valid cache if network failed during extended refresh
                new_py = ((ext_res.get("payload") or {}).get("categories") or {}).get("python_deps") or {}
                if prev_py_valid and prev_raw and str(new_py.get("status") or "") == "unverified":
                    tmp_restore = ext_path.with_name(ext_path.name + ".restore.tmp")
                    fd = os.open(tmp_restore, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        fh.write(prev_raw)
                    os.replace(tmp_restore, ext_path)
                    result["extended_coverage"] = {"ok": False, "skipped": True, "preserved_previous": True}
                else:
                    result["extended_coverage"] = {"ok": bool(ext_res.get("ok")), "skipped": bool(ext_res.get("skipped"))}
        except Exception as exc:
            result["extended_coverage"] = {"ok": False, "skipped": True, "error": type(exc).__name__}

        return result

    def update_all_security(self, *, force: bool = True, allow_network: bool = True) -> dict[str, Any]:
        """Run unified verified bulk security update (ClamAV, YARA, IOC, CVE DBs & Guardian YARA-X engine)."""
        def _on_prog(prog: dict[str, Any]) -> None:
            self._security_update_progress = dict(prog)
            cb = getattr(self, "_on_security_update_progress", None)
            if callable(cb):
                try:
                    cb(dict(prog))
                except Exception:
                    pass

        res = self.feed_manager.update_all_security(
            force=force,
            allow_network=allow_network,
            on_progress=_on_prog,
        )
        net_ok = bool(
            allow_network
            and os.environ.get("YAVER_SIMULATE_OFFLINE") != "1"
            and str(res.get("status") or "") not in ("offline", "error")
        )
        res["coverage_refresh"] = self.refresh_stale_coverage_caches(allow_network=net_ok)
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return res

    def rollback_threat_feeds(self) -> dict[str, Any]:
        res = self.feed_manager.rollback()
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return res

    def configure_threat_feeds(self, patch: dict[str, Any]) -> dict[str, Any]:
        st = self.feed_manager.update_config(patch)
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return st

    # ---- 6-Block Dashboard Summary, Paginated Report Inspection & Full Investigation Context ----

    def _read_raw_extended_coverage(self) -> dict[str, Any]:
        base = Path(self.runtime_dir)
        candidates = [
            base / "extended-coverage.json" if base.name == "actions" else base / "actions" / "extended-coverage.json",
            base / "actions" / "extended-coverage.json",
        ]
        for cand in candidates:
            if cand.is_file():
                try:
                    data = json.loads(cand.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and isinstance(data.get("categories"), dict):
                        return data
                except (OSError, ValueError):
                    continue
        return {}

    def _current_vulnerabilities_view(self, snap: dict[str, Any] | None = None) -> dict[str, Any]:
        """Return current vulnerability view from snapshot or local stored package-coverage cache (zero network)."""
        if isinstance(snap, dict) and isinstance(snap.get("vulnerabilities"), dict) and snap["vulnerabilities"]:
            return dict(snap["vulnerabilities"])
        if isinstance(self._last_snap, dict) and isinstance(self._last_snap.get("vulnerabilities"), dict) and self._last_snap["vulnerabilities"]:
            return dict(self._last_snap["vulnerabilities"])
        from . import package_coverage as pc
        running_pkg, running_rel = _running_kernel_info()
        out: dict[str, Any] = {
            "available": False,
            "matched": [],
            "standby_kernel_vulnerabilities": [],
            "needs_review": [],
            "untracked_package_details": [],
            "coverage_gap_count": 0,
            "coverage_gap_packages": [],
            "running_kernel_package": running_pkg,
            "running_kernel_release": running_rel,
        }
        if not shutil.which("pacman"):
            out["unsupported"] = True
        cov_path = Path(self.runtime_dir) / pc.FILE_NAME
        stored = pc.load(cov_path)
        pkgs = stored.get("packages") if isinstance(stored, dict) else None
        if isinstance(pkgs, dict) and pkgs:
            out["available"] = True
            _apply_package_coverage(out, pkgs, running_kernel_pkg=running_pkg, running_kernel_release=running_rel)
        return out

    def _pending_security_summary(self, pending_rows: list[Any] | None = None, *, nonblocking: bool = False) -> dict[str, Any]:
        rows = list(pending_rows) if pending_rows is not None else _read_local_pending_updates(nonblocking=nonblocking)
        return classify_pending_security_updates(self.runtime_dir, rows)

    def _build_cache_freshness(
        self,
        *,
        snap: dict[str, Any] | None = None,
        now_ts: float | None = None,
        pacman_local_mtime: float | None = None,
    ) -> dict[str, Any]:
        """Compute honest local cache age and live-system diff warning (stat-only, zero network)."""
        from . import package_coverage as pc

        now = float(now_ts) if now_ts is not None else time.time()
        base = Path(self.runtime_dir)
        cov_path = base / pc.FILE_NAME
        ext_path = base / "extended-coverage.json" if base.name == "actions" else base / "actions" / "extended-coverage.json"
        adv_path = self.advisory_cache

        def _json_checked_at(path: Path) -> tuple[float, bool]:
            if not path.is_file():
                return 0.0, False
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                ts = float(data.get("checked_at") or 0.0) if isinstance(data, dict) else 0.0
                if ts <= 0.0:
                    ts = float(path.stat().st_mtime)
                return ts, True
            except (OSError, ValueError):
                try:
                    return float(path.stat().st_mtime), True
                except OSError:
                    return 0.0, False

        cov_ts, cov_exists = _json_checked_at(cov_path)
        ext_ts, ext_exists = _json_checked_at(ext_path)
        try:
            adv_ts = float(adv_path.stat().st_mtime) if adv_path.is_file() else 0.0
            adv_exists = adv_path.is_file()
        except OSError:
            adv_ts, adv_exists = 0.0, False

        if pacman_local_mtime is not None:
            pac_mtime = float(pacman_local_mtime)
        else:
            try:
                pac_mtime = float(Path("/var/lib/pacman/local").stat().st_mtime)
            except OSError:
                pac_mtime = 0.0

        def _age_min(ts: float) -> int | None:
            if ts <= 0.0:
                return None
            return max(0, int(round((now - ts) / 60.0)))

        cov_age_min = _age_min(cov_ts)
        ext_age_min = _age_min(ext_ts)
        adv_age_min = _age_min(adv_ts)
        stale_limit_min = 12 * 60

        pacman_changed_since_cache = bool(
            pac_mtime > 0.0
            and (
                (cov_exists and cov_ts > 0.0 and pac_mtime > cov_ts + 5.0)
                or (adv_exists and adv_ts > 0.0 and pac_mtime > adv_ts + 5.0)
            )
        )
        stale_reasons: list[str] = []
        if pacman_changed_since_cache:
            stale_reasons.append("Son taramadan sonra kurulu sistem paketleri değişmiş; güncel sonuç için yeniden tarama önerilir.")
        if not cov_exists:
            stale_reasons.append("Paket kapsam önbelleği henüz oluşturulmadı.")
        elif cov_age_min is not None and cov_age_min > stale_limit_min:
            stale_reasons.append(f"Paket kapsam önbelleği eski ({cov_age_min // 60} saat önce).")
        if not ext_exists:
            stale_reasons.append("Genişletilmiş kapsam (Python/AUR/yerel) önbelleği henüz oluşturulmadı.")
        elif ext_age_min is not None and ext_age_min > stale_limit_min:
            stale_reasons.append(f"Genişletilmiş kapsam önbelleği eski ({ext_age_min // 60} saat önce).")
        if adv_exists and adv_age_min is not None and adv_age_min > stale_limit_min:
            stale_reasons.append(f"Arch güvenlik duyuru önbelleği eski ({adv_age_min // 60} saat önce).")

        is_stale = bool(stale_reasons)
        newest_age = min((x for x in (cov_age_min, ext_age_min, adv_age_min) if x is not None), default=None)
        if not is_stale:
            summary_tr = (
                f"Önbellek güncel ({newest_age} dk önce güncellendi)."
                if newest_age is not None else "Önbellek güncel."
            )
        else:
            summary_tr = stale_reasons[0]

        return {
            "is_stale": is_stale,
            "pacman_changed_since_cache": pacman_changed_since_cache,
            "package_coverage_age_min": cov_age_min,
            "extended_coverage_age_min": ext_age_min,
            "arch_advisories_age_min": adv_age_min,
            "stale_reasons_tr": stale_reasons[:3],
            "summary_tr": summary_tr,
        }

    def evaluate_security_notifications(
        self,
        *,
        snap: dict[str, Any] | None = None,
        active_issues: list[dict[str, Any]] | None = None,
        pending_rows: list[Any] | None = None,
        deliver: bool = True,
        send_fn: Callable[[dict[str, Any]], bool] | None = None,
        now: datetime | None = None,
        workload_state: dict[str, Any] | None = None,
        defer_critical_in_quiet_hours: bool = False,
    ) -> dict[str, Any]:
        """Evaluate verified security findings & published fixes and emit deduplicated KDE notifications."""
        vulns = self._current_vulnerabilities_view(snap)
        ext_raw = self._read_raw_extended_coverage()
        issues = list(active_issues) if active_issues is not None else self.list_issues("active")
        pending_sec = self._pending_security_summary(pending_rows=pending_rows)
        return self.notification_tracker.evaluate(
            vulnerabilities=vulns,
            extended_coverage=ext_raw,
            active_issues=issues,
            pending_updates=pending_sec,
            deliver=deliver,
            send_fn=send_fn,
            now=now,
            workload_state=workload_state,
            defer_critical_in_quiet_hours=defer_critical_in_quiet_hours,
        )

    def follow_security_update(
        self,
        package: str,
        *,
        card_key: str = "",
        issues: list[str] | None = None,
        managed_by: str = "",
        pacman_package: str = "",
    ) -> dict[str, Any]:
        """Subscribe to real-time notification when a security fix is published for `package`."""
        res = self.notification_tracker.follow_package(
            package,
            card_key=card_key,
            issues=issues,
            managed_by=managed_by,
            pacman_package=pacman_package,
        )
        if res.get("ok") and callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return res

    def unfollow_security_update(self, package: str) -> dict[str, Any]:
        res = self.notification_tracker.unfollow_package(package)
        if res.get("ok") and callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
        return res

    def security_notification_status(self) -> dict[str, Any]:
        return self.notification_tracker.get_status()

    def build_dashboard_summary(
        self,
        *,
        snap: dict[str, Any] | None = None,
        active_issues: list[dict[str, Any]] | None = None,
        pending_rows: list[Any] | None = None,
        nonblocking_pending: bool = False,
    ) -> dict[str, Any]:
        """Build the 6-block plain-Turkish Guardian dashboard summary for UI, MCP, and investigation bundles."""
        from .guardian_alerts import build_vulnerability_plain_card, is_confirmed_threat, mask_user_paths

        issues = list(active_issues) if active_issues is not None else self.list_issues("active")
        sec_issues = [i for i in issues if i.get("domain") == "security"]
        vulns = self._current_vulnerabilities_view(snap)
        ext_raw = self._read_raw_extended_coverage()
        py_cat = (ext_raw.get("categories") or {}).get("python_deps") if isinstance(ext_raw.get("categories"), dict) else {}
        if not isinstance(py_cat, dict):
            py_cat = {}
        py_items = [dict(x) for x in (py_cat.get("items") or []) if isinstance(x, dict)]
        py_total = int(py_cat.get("total_count") or 0)
        py_affected = int(py_cat.get("affected_count") if py_cat.get("affected_count") is not None else len(py_items))
        py_clean = int(py_cat.get("clean_count") if py_cat.get("clean_count") is not None else max(0, py_total - py_affected))

        # 1. Zararlı yazılım durumu
        malware_issues = [
            i for i in sec_issues
            if str(i.get("rule_id") or "").startswith(("malware_", "realtime_ransomware"))
            or str(i.get("rule_id") or "") in ("suspicious_desktop_launcher", "ransomware_note_detected")
        ]
        confirmed_malware = [i for i in malware_issues if is_confirmed_threat(i)]
        last_file_scan = dict(self._last_malware_scan or self.get_state("last_malware_scan", {}) or {})
        quarantine_items = self.list_quarantine_items()
        active_quarantine = [q for q in quarantine_items if q.get("status") == "quarantined"]
        if confirmed_malware:
            b1_tier = "critical"
            b1_headline = f"{len(confirmed_malware)} doğrulanmış zararlı dosya uyarısı var"
            b1_detail = "Dosyayı açmadan karantinaya alın veya Yaver ile inceleyin."
        elif malware_issues:
            b1_tier = "attention"
            b1_headline = f"{len(malware_issues)} şüpheli dosya inceleme bekliyor"
            b1_detail = "Kesin zararlı olduğu kanıtlanmadı; karantina veya Yaver incelemesi önerilir."
        else:
            b1_tier = "clean"
            b1_headline = "Aktif zararlı yazılım bulgusu yok"
            q_tail = (
                f"Karantinada {len(active_quarantine)} öğe var."
                if active_quarantine
                else "Karantinada dosya bulunmuyor."
            )
            if _broad_scan_done(last_file_scan):
                b1_detail = f"Son dosya taraması: {last_file_scan.get('scanned_at_tr')} ({last_file_scan.get('scanned_files', 0)} dosya). {q_tail}"
                known = int((last_file_scan.get("engines") or {}).get("total_signatures") or 0)
                if 0 < known < 1000:
                    b1_detail += f" Tarama yalnız {known} yerleşik kuralla yapıldı; yaygın zararlıların çoğunu tanımaz."
            elif self.realtime_status().get("antivirus_worker_alive"):
                b1_detail = f"Anlık antivirüs izlemede; henüz tam dosya taraması yapılmadı. {q_tail}"
            else:
                # Nothing has ever looked at a file, so "no finding" must not be shown as a clean result.
                b1_tier = "unverified"
                b1_headline = "Dosya taraması tamamlanmadı" if last_file_scan.get("scanned_at_tr") else "Henüz dosya taraması yapılmadı"
                b1_detail = f"Anlık antivirüs çalışmıyor; Tarama sekmesinden tarama başlatabilirsiniz. {q_tail}"

        # 2. Doğrulanmış açıklar (yalnız aktif sistem + etkilenen Python paketleri; yedek çekirdek HARİÇ!)
        active_vulns = [m for m in (vulns.get("matched") or []) if isinstance(m, dict) and m.get("impact_scope") != "standby_kernel"]
        verified_vuln_cards: list[dict[str, Any]] = []
        for m in active_vulns:
            card = dict(m)
            if "plain_what" not in card or "simple_card" not in card:
                card.update(build_vulnerability_plain_card(card, check_removal_impact=(not bool(card.get("fix_available", True)))))
            verified_vuln_cards.append(card)
        for pit in py_items:
            pcard = dict(pit)
            pcard.setdefault("package", pcard.get("name", ""))
            pcard.setdefault("source", "OSV PyPI")
            pcard.update(build_vulnerability_plain_card(pcard, check_removal_impact=(not bool(pcard.get("fix_available", False)))))
            verified_vuln_cards.append(pcard)
        has_kev_or_crit = any(
            v.get("actively_exploited") or str(v.get("severity_tier") or "") == "critical"
            for v in verified_vuln_cards
        )
        b2_count = len(verified_vuln_cards)
        vulns_checked = bool(vulns.get("available") and vulns.get("advisory_fresh"))
        if b2_count == 0 and not vulns_checked and vulns.get("available") and vulns.get("advisory_age_hours") is not None:
            b2_tier = "unverified"
            b2_headline = "Güvenlik duyuruları güncel değil"
            b2_detail = "Eski duyuru listesinde eşleşme yok; yeni açıklar için güvenlik veritabanını güncelleyin."
        elif b2_count == 0 and not vulns_checked and vulns.get("unsupported"):
            b2_tier = "unverified"
            b2_headline = "Paket açıkları bu dağıtımda denetlenemiyor"
            b2_detail = VULN_UNSUPPORTED_TR + " Dağıtımın yayımladığı güvenlik güncellemeleri aşağıda ayrıca izlenir."
        elif b2_count == 0 and not vulns_checked:
            # No package was compared with any advisory: zero matches proves nothing.
            b2_tier = "unverified"
            b2_headline = "Sistem paketleri henüz denetlenmedi"
            b2_detail = "Paketler güvenlik duyurularıyla karşılaştırılmadı; bilinen açık olup olmadığı doğrulanamadı."
        elif b2_count == 0:
            b2_tier = "clean"
            b2_headline = "Aktif sistemde doğrulanmış açık yok"
            b2_detail = (
                f"{py_total} Python bağımlılığında ve aktif sistem paketlerinde bilinen açık kaydı eşleşmedi."
                if py_total else "Aktif sistem paketlerinde doğrulanmış güvenlik açığı eşleşmedi."
            )
        else:
            b2_tier = "critical" if has_kev_or_crit else "attention"
            parts_b2: list[str] = []
            if active_vulns:
                parts_b2.append(f"{len(active_vulns)} sistem paketi")
            if py_items:
                py_names = ", ".join(str(x.get("pacman_package") or x.get("name") or "") for x in py_items[:2])
                parts_b2.append(f"{py_total} Python paketinden {py_affected} tanesi ({py_names}); {py_clean} tanesinde bilinen açık kaydı yok")
            b2_headline = f"{b2_count} doğrulanmış güvenlik açığı kaydı"
            b2_detail = " · ".join(parts_b2)
        # Önem derecesi (kaynağın verdiği), mevcut sistem riski ve güncelleme durumu ayrı gösterilir.
        b2_facts: list[str] = []
        if verified_vuln_cards:
            sev_labels = sorted({str(v.get("severity_label_tr") or "Belirtilmemiş") for v in verified_vuln_cards})
            kev_n = sum(1 for v in verified_vuln_cards if v.get("actively_exploited"))
            fix_n = sum(1 for v in verified_vuln_cards if v.get("fix_available"))
            b2_facts = [
                "Önem derecesi: " + ", ".join(sev_labels),
                "Sistem riski: " + (
                    f"{kev_n} açık için etkin istismar bildirildi" if kev_n
                    else "etkilenen sürüm kurulu; etkin istismar bildirilmedi"
                ),
                "Güncelleme: " + (
                    "düzeltilmiş sürüm mevcut" if fix_n == len(verified_vuln_cards)
                    else ("düzeltilmiş sürüm henüz yok; Muhafız takip ediyor" if fix_n == 0
                          else f"{fix_n}/{len(verified_vuln_cards)} açık için düzeltme mevcut")
                ),
            ]

        # 3. İncelenmesi gereken kayıtlar (yedek LTS çekirdek + belirsiz olaylar + needs_review CVE)
        standby_vulns = [dict(x) for x in (vulns.get("standby_kernel_vulnerabilities") or []) if isinstance(x, dict)]
        needs_review_vulns = [
            dict(x) for x in (vulns.get("needs_review") or [])
            if isinstance(x, dict) and x.get("impact_scope") != "standby_kernel"
        ]
        uncertain_events = [
            i for i in sec_issues
            if not is_confirmed_threat(i) and i not in malware_issues
        ]
        b3_count = len(standby_vulns) + len(needs_review_vulns) + len(uncertain_events)
        if b3_count == 0:
            b3_tier = "clean"
            b3_headline = "İncelenmesi gereken belirsiz kayıt yok"
            b3_detail = "Yedek çekirdek veya belirsiz güvenlik olayı görünmüyor."
        else:
            b3_tier = "attention"
            bits_b3: list[str] = []
            if standby_vulns:
                names = ", ".join(str(x.get("package") or "") for x in standby_vulns[:2])
                bits_b3.append(f"{len(standby_vulns)} yedek çekirdek ({names}; şu an aktif çalışmıyor)")
            if uncertain_events:
                bits_b3.append(f"{len(uncertain_events)} belirsiz güvenlik olayı")
            if needs_review_vulns:
                bits_b3.append(f"{len(needs_review_vulns)} düzeltmesi belirsiz CVE kaydı")
            b3_headline = f"{b3_count} kayıt ek inceleme bekliyor"
            b3_detail = " · ".join(bits_b3)

        # 4. Doğrulanamayan paketler (asla güvenli ilan edilmez)
        gap_pkgs = list(vulns.get("coverage_gap_packages") or [])
        ext_unverified_cats = [
            c for c in (load_extended_coverage_summary(self.runtime_dir).get("categories") or [])
            if c.get("status") in ("unverified", "outdated_unknown") and int(c.get("count") or 0) > 0
        ]
        ext_unverified_count = sum(int(c.get("count") or 0) for c in ext_unverified_cats)
        b4_count = len(gap_pkgs) + ext_unverified_count
        if b4_count == 0 and vulns.get("available"):
            b4_tier = "clean"
            b4_headline = "Kapsam dışı paket yok"
            b4_detail = "Tüm kurulu bileşenler güvenilir veritabanlarıyla eşleştirildi."
        elif b4_count == 0:
            b4_tier = "unverified"
            b4_headline = "Paket kapsamı bu dağıtımda ölçülemiyor" if vulns.get("unsupported") else "Paket kapsamı henüz ölçülmedi"
            b4_detail = "Hangi paketin güvenlik veritabanlarında bulunmadığı bilinmiyor; sayı verilemiyor."
        else:
            b4_tier = "unverified"
            b4_headline = f"{b4_count} paket/bileşen otomatik doğrulanamadı"
            b4_detail = (
                f"Toplam {b4_count} = {len(gap_pkgs)} sistem paketi (resmî veritabanında yok)"
                + (f" + {ext_unverified_count} diğer bileşen (AppImage, yerel araç, AI)" if ext_unverified_count else "")
                + ". Bunlar için açık olup olmadığı bilinmiyor."
            )

        # 5. Bekleyen güvenlik güncellemeleri
        pending_sec = self._pending_security_summary(pending_rows=pending_rows, nonblocking=nonblocking_pending)
        p_counts = pending_sec.get("counts") or {}
        p_conf = int(p_counts.get("confirmed_security_fix") or 0)
        p_sens = int(p_counts.get("security_sensitive_unverified") or 0)
        p_reg = int(p_counts.get("regular_update") or 0)
        if p_conf > 0:
            b5_tier = "attention"
            b5_headline = f"{p_conf} doğrulanmış güvenlik güncellemesi bekliyor"
        elif p_sens > 0:
            b5_tier = "unverified"
            b5_headline = f"{p_sens} güvenlik-hassas güncelleme bekliyor"
        elif p_reg > 0:
            b5_tier = "clean"
            b5_headline = f"{p_reg} olağan güncelleme var (açık güvenlik düzeltmesi yok)"
        elif pending_rows is None and not _pending_updates_known():
            b5_tier = "unverified"
            b5_headline = "Bekleyen güncellemeler okunamadı"
        else:
            b5_tier = "clean"
            b5_headline = "Bekleyen güvenlik güncellemesi yok"
        b5_detail = str(pending_sec.get("summary_tr") or "") if b5_headline != "Bekleyen güncellemeler okunamadı" else "Paket yöneticisinden yanıt alınamadı; bekleyen güvenlik düzeltmesi olup olmadığı bilinmiyor."

        # 6. Önerilen güvenli işlemler
        actions: list[dict[str, str]] = []
        if confirmed_malware:
            actions.append({"id": "quarantine_malware", "label_tr": "Doğrulanmış zararlı dosyayı karantinaya al", "risk": "safe"})
        if p_conf > 0 or any(v.get("fix_available") for v in verified_vuln_cards):
            actions.append({"id": "preview_system_update", "label_tr": "Root modunda onaylı tam sistem güncellemesi önizlemesini incele", "risk": "approval"})
        if uncertain_events:
            actions.append({"id": "investigate_events", "label_tr": "Belirsiz güvenlik olaylarını Yaver ile salt-okunur incele", "risk": "read_only"})
        if standby_vulns:
            actions.append({"id": "review_standby_kernel", "label_tr": "Yedek LTS çekirdeği bir sonraki sistem güncellemesinde yükselt (acil değil)", "risk": "approval"})
        if any((it.get("managed_by") == "pacman" or it.get("origin") == "system-site-packages") and not it.get("fix_available") for it in py_items):
            wait_names = ", ".join(dict.fromkeys(
                str(it.get("pacman_package") or it.get("name") or "") for it in py_items
                if (it.get("managed_by") == "pacman" or it.get("origin") == "system-site-packages") and not it.get("fix_available")
            ))
            actions.append({"id": "wait_pacman_python", "label_tr": f"{wait_names}: düzeltilmiş paket henüz yok. pip ile değiştirme; Muhafız güncellemeyi izliyor, gelince onaylı sistem güncellemesiyle kur", "risk": "read_only"})
        elif py_items and not any(a["id"] == "preview_system_update" for a in actions):
            actions.append({"id": "review_python_deps", "label_tr": "Etkilenen Python paketlerinin üst kaynak düzeltme durumunu Yaver ile incele", "risk": "read_only"})
        if not actions:
            actions.append({"id": "keep_monitoring", "label_tr": "Şu an acil bir işlem gerekmiyor; Muhafız arka planda izlemeye devam ediyor", "risk": "read_only"})
        if len(actions) == 1 and actions[0]["id"] == "keep_monitoring":
            b6_tier = "clean"
        else:
            b6_tier = "critical" if b1_tier == "critical" or b2_tier == "critical" else ("attention" if len(actions) > 1 or b2_count or b3_count else "clean")
        b6_headline = actions[0]["label_tr"]
        b6_detail = f"{len(actions)} önerilen güvenli adım hazır."

        def _badge(tier: str, count: int, clean_tr: str) -> str:
            if tier == "clean":
                return clean_tr
            if tier == "unverified":
                return f"{count} · Doğrulanamadı" if count else "Doğrulanamadı"
            lbl = "Kritik" if tier == "critical" else "İncelenmeli"
            return f"{count} · {lbl}" if count else lbl

        blocks = [
            {
                "id": "malware_status",
                "title_tr": "Zararlı Yazılım Durumu",
                "tier": b1_tier,
                "badge_tr": _badge(b1_tier, len(malware_issues), "Bulgu yok"),
                "count": len(malware_issues),
                "headline_tr": b1_headline,
                "detail_tr": b1_detail,
                "items_preview": [{"title_tr": str(i.get("title_tr") or ""), "key": str(i.get("key") or "")} for i in malware_issues[:3]],
            },
            {
                "id": "verified_vulnerabilities",
                "title_tr": "Doğrulanmış Açıklar",
                "tier": b2_tier,
                "badge_tr": _badge(b2_tier, b2_count, "Bilinen açık kaydı yok"),
                "facts_tr": b2_facts,
                "count": b2_count,
                "headline_tr": b2_headline,
                "detail_tr": b2_detail,
                "items_preview": [
                    {
                        "package": str(v.get("package") or v.get("name") or ""),
                        "plain_what": str(v.get("plain_what") or ""),
                        "severity_tier": str(v.get("severity_tier") or "attention"),
                        "plain_fix_available": str(v.get("plain_fix_available") or ""),
                        "simple_card": dict(v.get("simple_card") or {}),
                    }
                    for v in verified_vuln_cards[:4]
                ],
            },
            {
                "id": "needs_review",
                "title_tr": "İncelenmesi Gereken Kayıtlar",
                "tier": b3_tier,
                "badge_tr": _badge(b3_tier, b3_count, "Kayıt yok"),
                "count": b3_count,
                "headline_tr": b3_headline,
                "detail_tr": b3_detail,
                "items_preview": (
                    [{"kind": "standby_kernel", "title_tr": f"{x.get('package')} ({x.get('installed')}) — yedek çekirdek"} for x in standby_vulns[:2]]
                    + [{"kind": "event", "title_tr": str(i.get("title_tr") or ""), "key": str(i.get("key") or "")} for i in uncertain_events[:2]]
                    + [{"kind": "cve_review", "title_tr": f"{x.get('package')} — belirsiz kayıt"} for x in needs_review_vulns[:2]]
                )[:4],
            },
            {
                "id": "unverified_packages",
                "title_tr": "Doğrulanamayan Paketler",
                "tier": b4_tier,
                "badge_tr": _badge(b4_tier, b4_count, "Kapsam tam"),
                "count": b4_count,
                "headline_tr": b4_headline,
                "detail_tr": b4_detail,
                "items_preview": [{"name": n} for n in gap_pkgs[:5]],
            },
            {
                "id": "pending_security_updates",
                "title_tr": "Bekleyen Güvenlik Güncellemeleri",
                "tier": b5_tier,
                "badge_tr": _badge(b5_tier, p_conf + p_sens, "Bekleyen yok"),
                "count": p_conf + p_sens,
                "confirmed_count": p_conf,
                "sensitive_unverified_count": p_sens,
                "regular_count": p_reg,
                "headline_tr": b5_headline,
                "detail_tr": b5_detail,
                "items_preview": [
                    {"name": x["name"], "old_version": x["old_version"], "new_version": x["new_version"], "classification": x["classification"]}
                    for x in (pending_sec.get("confirmed_security_fixes") or [])[:3] + (pending_sec.get("security_sensitive_unverified") or [])[:2]
                ][:4],
            },
            {
                "id": "recommended_safe_actions",
                "title_tr": "Önerilen Güvenli İşlemler",
                "tier": b6_tier,
                "badge_tr": "Acil işlem yok" if b6_tier == "clean" else f"{len(actions)} adım",
                "count": len(actions),
                "headline_tr": b6_headline,
                "detail_tr": b6_detail,
                "items_preview": actions[:4],
            },
        ]
        tier_rank = {"critical": 3, "attention": 2, "unverified": 1, "clean": 0}
        worst_tier = max((b["tier"] for b in blocks[:3]), key=lambda t: tier_rank.get(t, 0), default="clean")
        overall_labels = {
            "critical": "Kritik dikkat gerekiyor",
            "attention_vuln": f"{b2_count} doğrulanmış açık takip ediliyor",
            "attention": "İncelenmesi gereken kayıtlar var",
            "unverified": (
                "Kısmi doğrulama (kapsam dışı paketler var)" if vulns_checked and b1_tier != "unverified"
                else "Denetim henüz tamamlanmadı"
            ),
            "clean": "Aktif doğrulanmış tehdit yok",
        }
        simple_cards: list[dict[str, Any]] = []
        for mi in malware_issues:
            if isinstance(mi.get("simple_card"), dict):
                simple_cards.append(dict(mi["simple_card"]))
        for vc in verified_vuln_cards:
            if isinstance(vc.get("simple_card"), dict):
                simple_cards.append(dict(vc["simple_card"]))
        for sv in standby_vulns:
            if "simple_card" not in sv:
                sv.update(build_vulnerability_plain_card(sv))
            if isinstance(sv.get("simple_card"), dict):
                simple_cards.append(dict(sv["simple_card"]))
        for nr in needs_review_vulns:
            if "simple_card" not in nr:
                nr.update(build_vulnerability_plain_card(nr))
            if isinstance(nr.get("simple_card"), dict):
                simple_cards.append(dict(nr["simple_card"]))
        for ue in uncertain_events:
            if isinstance(ue.get("simple_card"), dict):
                simple_cards.append(dict(ue["simple_card"]))

        unified_counts = {
            "active_issues": len(issues),
            "active_security_issues": len(sec_issues),
            "confirmed_vulnerabilities": len(active_vulns),
            "verified_vulnerabilities": b2_count,
            "standby_kernel_vulnerabilities": len(standby_vulns),
            "needs_review": len(standby_vulns) + len(needs_review_vulns),
            "python_deps_total": py_total,
            "python_deps_clean": py_clean,
            "python_deps_affected": py_affected,
            "unverified_packages": len(gap_pkgs),
            "extended_unverified_count": ext_unverified_count,
            "unverified_total": b4_count,
            "pending_security_updates": p_conf + p_sens,
            "pending_total": int(pending_sec.get("total_pending") or 0),
            "quarantine": len(active_quarantine),
        }
        freshness = self._build_cache_freshness(snap=snap)
        return mask_user_paths({
            "schema": 2,
            "updated_at": _now_utc_iso(),
            "updated_at_tr": _fmt_tr(_now_utc_iso()),
            "overall_tier": worst_tier,
            "overall_label_tr": overall_labels.get(
                "attention_vuln" if (worst_tier == "attention" and b2_tier == "attention" and b2_count) else worst_tier,
                "Durum hazır",
            ),
            "running_kernel": {
                "package": str(vulns.get("running_kernel_package") or ""),
                "release": str(vulns.get("running_kernel_release") or ""),
            },
            "counts": unified_counts,
            "cache_freshness": freshness,
            "simple_cards": simple_cards[:30],
            "blocks": blocks,
            "by_id": {b["id"]: b for b in blocks},
        })

    def build_report_manifest(
        self,
        *,
        snap: dict[str, Any] | None = None,
        active_issues: list[dict[str, Any]] | None = None,
        pending_rows: list[Any] | None = None,
        nonblocking_pending: bool = False,
    ) -> dict[str, Any]:
        """Lightweight manifest of all Guardian report sections and counts for lossless paginated reading."""
        issues = list(active_issues) if active_issues is not None else self.list_issues("active")
        sec_issues = [i for i in issues if i.get("domain") == "security"]
        vulns = self._current_vulnerabilities_view(snap)
        ext_raw = self._read_raw_extended_coverage()
        cats = ext_raw.get("categories") if isinstance(ext_raw.get("categories"), dict) else {}
        py_cat = cats.get("python_deps") if isinstance(cats.get("python_deps"), dict) else {}
        py_total = int(py_cat.get("total_count") or 0)
        py_affected = int(py_cat.get("affected_count") if py_cat.get("affected_count") is not None else len(py_cat.get("items") or []))
        py_clean = int(py_cat.get("clean_count") if py_cat.get("clean_count") is not None else max(0, py_total - py_affected))
        active_vulns = [m for m in (vulns.get("matched") or []) if isinstance(m, dict) and m.get("impact_scope") != "standby_kernel"]
        gap_cnt = int(vulns.get("coverage_gap_count") or len(vulns.get("coverage_gap_packages") or []))
        ext_unverified_cnt = sum(
            int(c.get("count") or 0)
            for c in (load_extended_coverage_summary(self.runtime_dir).get("categories") or [])
            if c.get("status") in ("unverified", "outdated_unknown") and int(c.get("count") or 0) > 0
        )
        pending_sec = self._pending_security_summary(pending_rows=pending_rows, nonblocking=nonblocking_pending)
        p_counts = pending_sec.get("counts") or {}
        listeners = (snap or self._last_snap or {}).get("listeners") or []
        return {
            "report_generated_at": _now_utc_iso(),
            "cache_freshness": self._build_cache_freshness(snap=snap),
            "available_sections": [
                "overview",
                "vulnerabilities",
                "python_deps",
                "extended_coverage",
                "unverified_packages",
                "pending_security_updates",
                "active_issues",
                "issue_detail",
                "quarantine",
                "network",
                "history",
            ],
            "counts": {
                "active_issues": len(issues),
                "active_security_issues": len(sec_issues),
                "confirmed_vulnerabilities": len(active_vulns),
                "verified_vulnerabilities": len(active_vulns) + py_affected,
                "standby_kernel_vulnerabilities": len(vulns.get("standby_kernel_vulnerabilities") or []),
                "needs_review": len(vulns.get("needs_review") or []),
                "python_deps_total": py_total,
                "python_deps_clean": py_clean,
                "python_deps_affected": py_affected,
                "unverified_packages": gap_cnt,
                "extended_unverified_count": ext_unverified_cnt,
                "unverified_total": gap_cnt + ext_unverified_cnt,
                "pending_security_updates": int(p_counts.get("confirmed_security_fix") or 0) + int(p_counts.get("security_sensitive_unverified") or 0),
                "pending_total": int(pending_sec.get("total_pending") or 0),
                "quarantine": sum(1 for q in self.list_quarantine_items() if q.get("status") == "quarantined"),
                "network_ports": len(listeners),
                "history": len(self.list_history(limit=40)),
            },
            "hint_tr": "Kesilmeden tam ayrıntı okumak için `guardian.inspect_report(section=..., offset=0, limit=10)` veya `auto_collect_all=True` aracını çağır.",
        }

    def inspect_report(
        self,
        section: str = "overview",
        *,
        package: str = "",
        issue_key: str = "",
        offset: int = 0,
        limit: int = 10,
        include_technical: bool = False,
        auto_collect_all: bool = False,
        pending_rows: list[Any] | None = None,
    ) -> dict[str, Any]:
        """Paginated (<4500 char) or bounded auto-collected (<6000 char), secret-free reader for every Guardian report section."""
        from .guardian_alerts import build_vulnerability_plain_card, mask_user_paths

        valid_sections = {
            "overview", "vulnerabilities", "python_deps", "extended_coverage",
            "unverified_packages", "pending_security_updates", "active_issues",
            "issue_detail", "quarantine", "network", "history",
        }
        sec = str(section or "overview").strip().casefold()
        if sec not in valid_sections:
            return {
                "ok": False,
                "verified": False,
                "error": f"Geçersiz bölüm: {sec}. Desteklenen bölümler: {', '.join(sorted(valid_sections))}",
                "available_sections": sorted(valid_sections),
            }

        off = max(0, int(offset or 0))
        auto_all = bool(auto_collect_all)
        lim = max(1, min(25, int(limit or 10)))
        pkg_filter = str(package or "").strip().casefold()
        tech_flag = bool(include_technical)

        active_issues = self.list_issues("active")
        vulns = self._current_vulnerabilities_view()
        ext_raw = self._read_raw_extended_coverage()
        ext_cats = ext_raw.get("categories") if isinstance(ext_raw.get("categories"), dict) else {}
        manifest = self.build_report_manifest(active_issues=active_issues, pending_rows=pending_rows)
        counts = dict(manifest["counts"])
        freshness = dict(manifest.get("cache_freshness") or {})
        generated_at = manifest["report_generated_at"]

        def _compact_simple_card(sc: Any) -> dict[str, Any]:
            if not isinstance(sc, dict):
                return {}
            keep = (
                "card_key", "short_title", "severity_label", "severity_tier",
                "verification_status", "verification_label_tr",
                "affects_summary_tr", "what_to_do_tr", "urgency_reason_tr",
                "recommended_action", "primary_action", "primary_action_short_tr",
                "primary_action_label_tr", "removal_impact",
            )
            out_sc = {
                k: sc.get(k)
                for k in keep
                if k in sc and sc.get(k) is not None and not (k == "urgency_reason_tr" and sc.get(k) == "")
            }
            if tech_flag and isinstance(sc.get("technical_details"), dict):
                td = {k: v for k, v in sc["technical_details"].items() if k != "summary_text"}
                out_sc["technical_details"] = td
            return mask_user_paths(out_sc)

        def _strip_tech(row: dict[str, Any]) -> dict[str, Any]:
            out_r = dict(row)
            if isinstance(out_r.get("simple_card"), dict):
                out_r["simple_card"] = _compact_simple_card(out_r["simple_card"])
            if tech_flag:
                if isinstance(out_r.get("technical_details"), dict):
                    out_r["technical_details"] = {
                        k: v for k, v in out_r["technical_details"].items() if k != "summary_text"
                    }
                return mask_user_paths(out_r)
            out_r = {k: v for k, v in out_r.items() if k not in ("technical_details", "technical_details_tr", "evidence", "issue_details")}
            return mask_user_paths(out_r)

        def _compact_auto_item(row: dict[str, Any]) -> dict[str, Any]:
            """Compact lossless summary entry used in `auto_collect_all=True` mode."""
            if not isinstance(row, dict):
                return {}
            if sec == "unverified_packages":
                return mask_user_paths({
                    "name": row.get("name") or "",
                    "version": row.get("version") or "",
                    "coverage_status": row.get("coverage_status") or "unverified",
                })
            if sec in ("vulnerabilities", "python_deps", "active_issues", "issue_detail"):
                sc = _compact_simple_card(row.get("simple_card"))
                out_c: dict[str, Any] = {}
                for k in ("bucket", "package", "name", "pacman_package", "key", "rule_id", "installed", "version", "fixed", "fixed_version", "fix_available", "impact_scope", "status"):
                    if k in row and row.get(k) not in (None, ""):
                        out_c[k] = row.get(k)
                if sc:
                    out_c["simple_card"] = sc
                return mask_user_paths(out_c)
            if sec == "overview":
                return mask_user_paths({
                    "id": row.get("id"),
                    "title_tr": row.get("title_tr"),
                    "tier": row.get("tier"),
                    "count": row.get("count"),
                    "headline_tr": row.get("headline_tr"),
                    "detail_tr": row.get("detail_tr"),
                })
            return mask_user_paths(row)

        raw_items: list[dict[str, Any]] = []
        extra_meta: dict[str, Any] = {
            "cache_freshness": {
                "is_stale": bool(freshness.get("is_stale")),
                "pacman_changed_since_cache": bool(freshness.get("pacman_changed_since_cache")),
                "package_coverage_age_min": freshness.get("package_coverage_age_min"),
                "extended_coverage_age_min": freshness.get("extended_coverage_age_min"),
                "summary_tr": str(freshness.get("summary_tr") or ""),
            }
        }

        if sec == "overview":
            dash = self.build_dashboard_summary(active_issues=active_issues, pending_rows=pending_rows)
            raw_items = [dict(b) for b in dash.get("blocks") or ()]
            extra_meta["overall_tier"] = dash.get("overall_tier")
            extra_meta["overall_label_tr"] = dash.get("overall_label_tr")
            extra_meta["running_kernel"] = dash.get("running_kernel")
            if auto_all:
                extra_meta["simple_cards"] = [_compact_simple_card(sc) for sc in (dash.get("simple_cards") or [])[:8]]
        elif sec == "vulnerabilities":
            combined: list[dict[str, Any]] = []
            for bucket, src_list in (
                ("active_system", vulns.get("matched") or []),
                ("standby_kernel", vulns.get("standby_kernel_vulnerabilities") or []),
                ("needs_review", [x for x in (vulns.get("needs_review") or []) if x.get("impact_scope") != "standby_kernel"]),
            ):
                for row in src_list:
                    if not isinstance(row, dict):
                        continue
                    item = dict(row)
                    if "plain_what" not in item or "simple_card" not in item:
                        item.update(build_vulnerability_plain_card(item, check_removal_impact=(bucket == "active_system" and not bool(item.get("fix_available", True)))))
                    item["bucket"] = bucket
                    if pkg_filter and pkg_filter not in str(item.get("package") or "").casefold():
                        continue
                    combined.append(_strip_tech(item))
            raw_items = combined
            extra_meta["running_kernel"] = {
                "package": str(vulns.get("running_kernel_package") or ""),
                "release": str(vulns.get("running_kernel_release") or ""),
            }
        elif sec == "python_deps":
            py_cat = ext_cats.get("python_deps") if isinstance(ext_cats.get("python_deps"), dict) else {}
            py_total = int(py_cat.get("total_count") or 0)
            py_affected = int(py_cat.get("affected_count") if py_cat.get("affected_count") is not None else len(py_cat.get("items") or []))
            py_clean = int(py_cat.get("clean_count") if py_cat.get("clean_count") is not None else max(0, py_total - py_affected))
            extra_meta["python_summary"] = {
                "status": str(py_cat.get("status") or "unverified"),
                "total_count": py_total,
                "clean_count": py_clean,
                "affected_count": py_affected,
                "note_tr": str(py_cat.get("note_tr") or "Genişletilmiş Python kapsamı henüz üretilmedi."),
            }
            for it in py_cat.get("items") or ():
                if not isinstance(it, dict):
                    continue
                nm = str(it.get("name") or "")
                pm = str(it.get("pacman_package") or "")
                if pkg_filter and pkg_filter not in nm.casefold() and pkg_filter not in pm.casefold():
                    continue
                row = dict(it)
                row.setdefault("package", nm)
                row.setdefault("source", "OSV PyPI")
                row.update(build_vulnerability_plain_card(row, check_removal_impact=(not bool(row.get("fix_available", False)))))
                raw_items.append(_strip_tech(row))
        elif sec == "extended_coverage":
            ext_sum = load_extended_coverage_summary(self.runtime_dir)
            extra_meta["badge_counts"] = ext_sum.get("badge_counts") or {}
            extra_meta["checked_at_tr"] = ext_sum.get("checked_at_tr") or ""
            for cat in ext_sum.get("categories") or ():
                if pkg_filter and pkg_filter not in str(cat.get("id") or "").casefold() and pkg_filter not in str(cat.get("title_tr") or "").casefold():
                    continue
                raw_items.append(mask_user_paths(dict(cat)))
        elif sec == "unverified_packages":
            details = [d for d in (vulns.get("untracked_package_details") or []) if isinstance(d, dict)]
            for d in details:
                st = str(d.get("coverage_status") or "")
                if st not in ("unverified", "advisories_only", "needs_review", "vendor_or_osv_needed", "uncertain_third_party", "distro_config_uncovered"):
                    continue
                if pkg_filter and pkg_filter not in str(d.get("name") or "").casefold():
                    continue
                raw_items.append(mask_user_paths(dict(d)))
            if not raw_items and vulns.get("coverage_gap_packages"):
                for name in vulns["coverage_gap_packages"]:
                    if pkg_filter and pkg_filter not in str(name).casefold():
                        continue
                    raw_items.append({"name": str(name), "coverage_status": "unverified", "reason_tr": "Otomatik doğrulanamadı."})
        elif sec == "pending_security_updates":
            pending_sec = self._pending_security_summary(pending_rows=pending_rows)
            extra_meta["pending_counts"] = pending_sec.get("counts") or {}
            extra_meta["pending_summary_tr"] = pending_sec.get("summary_tr") or ""
            for it in pending_sec.get("items") or ():
                if pkg_filter and pkg_filter not in str(it.get("name") or "").casefold():
                    continue
                raw_items.append(mask_user_paths(dict(it)))
        elif sec == "active_issues":
            for iss in active_issues:
                if pkg_filter and pkg_filter not in str(iss.get("title_tr") or "").casefold() and pkg_filter not in str(iss.get("key") or "").casefold():
                    continue
                keep_cols = (
                    "key", "rule_id", "domain", "domain_tr", "severity", "severity_tr", "severity_tier",
                    "threat_badge_tr", "title_tr", "plain_what", "plain_affects_me", "plain_severity",
                    "plain_how_to_fix", "plain_fix_available", "first_seen_tr", "last_seen_tr", "occurrences",
                )
                row = {k: iss.get(k) for k in keep_cols if k in iss}
                if isinstance(iss.get("simple_card"), dict):
                    row["simple_card"] = _compact_simple_card(iss["simple_card"])
                if tech_flag:
                    row["technical_details"] = {
                        k: v for k, v in (iss.get("technical_details") or {}).items() if k != "summary_text"
                    }
                raw_items.append(mask_user_paths(row))
        elif sec == "issue_detail":
            target_key = str(issue_key or "").strip()
            all_iss = self.list_issues("all", limit=500)
            chosen = None
            if target_key:
                chosen = next((i for i in all_iss if str(i.get("key") or "") == target_key), None)
                if chosen is None:
                    chosen = next((i for i in all_iss if target_key.casefold() in str(i.get("key") or "").casefold() or target_key.casefold() in str(i.get("title_tr") or "").casefold()), None)
            elif active_issues:
                chosen = active_issues[0]
            if chosen is not None:
                row = {
                    "key": chosen.get("key"),
                    "rule_id": chosen.get("rule_id"),
                    "status": chosen.get("status"),
                    "domain": chosen.get("domain"),
                    "severity": chosen.get("severity"),
                    "severity_tier": chosen.get("severity_tier"),
                    "threat_badge_tr": chosen.get("threat_badge_tr"),
                    "title_tr": chosen.get("title_tr"),
                    "plain_what": chosen.get("plain_what"),
                    "plain_affects_me": chosen.get("plain_affects_me"),
                    "plain_severity": chosen.get("plain_severity"),
                    "plain_how_to_fix": chosen.get("plain_how_to_fix"),
                    "plain_fix_available": chosen.get("plain_fix_available"),
                    "first_seen_tr": chosen.get("first_seen_tr"),
                    "last_seen_tr": chosen.get("last_seen_tr"),
                    "occurrences": chosen.get("occurrences"),
                    "target_path_tr": chosen.get("target_path_tr"),
                    "actor_name": chosen.get("actor_name"),
                }
                if isinstance(chosen.get("simple_card"), dict):
                    row["simple_card"] = _compact_simple_card(chosen["simple_card"])
                if tech_flag:
                    row["technical_details"] = {
                        k: v for k, v in (chosen.get("technical_details") or {}).items() if k != "summary_text"
                    }
                raw_items.append(mask_user_paths(row))
        elif sec == "quarantine":
            for q in self.list_quarantine_items():
                if pkg_filter and pkg_filter not in str(q.get("name") or "").casefold():
                    continue
                raw_items.append(mask_user_paths({
                    "id": q.get("id"), "name": q.get("name"), "rule_id": q.get("rule_id"),
                    "reason_tr": q.get("reason_tr"), "quarantined_at_tr": q.get("quarantined_at_tr"),
                    "original_path": q.get("original_path"), "sha256": str(q.get("sha256") or "")[:16],
                }))
        elif sec == "network":
            listeners = (self._last_snap or {}).get("listeners") or []
            for ln in listeners:
                if not isinstance(ln, dict):
                    continue
                if pkg_filter and pkg_filter not in str(ln.get("proc_name") or "").casefold() and pkg_filter not in str(ln.get("known_service") or "").casefold():
                    continue
                raw_items.append(mask_user_paths({
                    "port": ln.get("port"), "ip": ln.get("ip"), "public": bool(ln.get("public")),
                    "proc_name": ln.get("proc_name"), "known_service": ln.get("known_service"),
                    "legitimate": bool(ln.get("legitimate")), "suspicious": bool(ln.get("suspicious")),
                    "risk": ln.get("risk"), "reason_tr": ln.get("reason_tr"),
                }))
        elif sec == "history":
            for h in self.list_history(limit=60):
                if pkg_filter and pkg_filter not in str(h.get("title_tr") or "").casefold():
                    continue
                raw_items.append(mask_user_paths({
                    "id": h.get("id"), "rule_id": h.get("rule_id"), "severity": h.get("severity"),
                    "title_tr": h.get("title_tr"), "measurements_tr": str(h.get("measurements_tr") or "")[:180],
                    "created_at_tr": h.get("created_at_tr"),
                }))

        total = len(raw_items)
        if auto_all:
            source_slice = [_compact_auto_item(x) for x in raw_items[off:]]
            eff_limit = len(source_slice)
            max_chars = 5850
        else:
            source_slice = list(raw_items[off:off + lim])
            eff_limit = lim
            max_chars = 4400

        def _assemble(items_slice: list[dict[str, Any]], more: bool, nxt: int | None) -> dict[str, Any]:
            doc = {
                "ok": True,
                "verified": True,
                "section": sec,
                "report_generated_at": generated_at,
                "auto_collected": auto_all,
                "complete": not more,
                "total": total,
                "offset": off,
                "limit": eff_limit,
                "returned": len(items_slice),
                "has_more": more,
                "next_offset": nxt,
                "counts": counts,
                **extra_meta,
                "items": items_slice,
                "summary": (
                    f"Muhafız raporu [{sec}]: {len(items_slice)}/{total} kayıt gösteriliyor"
                    + (f" (sonraki sayfa offset={nxt})." if more else " (tamamı okundu).")
                ),
            }
            return doc

        # Pack items safely within the strict char budget (4400 paginated / 5850 auto_collect_all)
        if auto_all:
            page_items: list[dict[str, Any]] = []
            for cand_item in source_slice:
                trial_items = page_items + [cand_item]
                trial_more = (off + len(trial_items)) < total
                trial_nxt = (off + len(trial_items)) if trial_more else None
                trial_doc = _assemble(trial_items, trial_more, trial_nxt)
                if len(json.dumps(trial_doc, ensure_ascii=False, separators=(",", ":"))) <= max_chars:
                    page_items = trial_items
                else:
                    break
            if not page_items and source_slice:
                page_items = [source_slice[0]]
            has_more = (off + len(page_items)) < total
            next_offset = (off + len(page_items)) if has_more else None
            result = _assemble(page_items, has_more, next_offset)
        else:
            page_items = list(source_slice)
            has_more = (off + len(page_items)) < total
            next_offset = (off + len(page_items)) if has_more else None
            result = _assemble(page_items, has_more, next_offset)
            while len(page_items) > 1 and len(json.dumps(result, ensure_ascii=False, separators=(",", ":"))) > max_chars:
                page_items.pop()
                has_more = (off + len(page_items)) < total
                next_offset = (off + len(page_items)) if has_more else None
                result = _assemble(page_items, has_more, next_offset)

        if len(json.dumps(result, ensure_ascii=False, separators=(",", ":"))) > max_chars and page_items:
            # Trim long string fields inside single oversized item while preserving schema & keys
            def _trim_strings(node: Any, cap: int = 240) -> Any:
                if isinstance(node, str):
                    return node if len(node) <= cap else (node[:cap - 1] + "…")
                if isinstance(node, dict):
                    return {k: _trim_strings(v, cap) for k, v in node.items()}
                if isinstance(node, list):
                    return [_trim_strings(x, cap) for x in node[:10]]
                return node
            page_items = [_trim_strings(page_items[0], 220)]
            result = _assemble(page_items, has_more, next_offset)
            if len(json.dumps(result, ensure_ascii=False, separators=(",", ":"))) > max_chars:
                page_items = [_trim_strings(page_items[0], 110)]
                result = _assemble(page_items, has_more, next_offset)

        return result

    def _inspect_reported_tmp_executable(self, issue: dict[str, Any]) -> dict[str, Any]:
        """Inspect only the regular executable named by a stored process warning."""
        from contextlib import ExitStack
        from .guardian_alerts import extract_issue_actor_and_scope
        from .guardian_scanner import scan_single_file

        actor = extract_issue_actor_and_scope(issue)
        exe = Path(actor["exe_clean"])
        if issue.get("rule_id") != "realtime_suspicious_process" or not exe.is_relative_to("/tmp"):
            return {}
        parts = exe.relative_to("/tmp").parts
        unavailable = {"durum": "Dosya doğrulanamadı. Süreç uyarısı geçmişteki gözlemi kaydeder."}
        if (actor["exe_deleted"] or not parts or any(part.startswith(".") for part in parts)
                or actor["uid"] not in (None, os.getuid())):
            return unavailable
        limit = 24 * 1024 * 1024
        try:
            with ExitStack() as stack:
                directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                parent = os.open("/tmp", directory_flags)
                stack.callback(os.close, parent)
                for part in parts[:-1]:
                    parent = os.open(part, directory_flags, dir_fd=parent)
                    stack.callback(os.close, parent)
                target = os.open(parts[-1], os.O_PATH | os.O_NOFOLLOW, dir_fd=parent)
                stack.callback(os.close, target)
                before = os.fstat(target)
                if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid()
                        or before.st_nlink != 1 or not before.st_mode & stat.S_IXUSR
                        or not 4 <= before.st_size <= limit):
                    return unavailable
                with open(f"/proc/self/fd/{target}", "rb") as stream:
                    if stream.read(4) != b"\x7fELF":
                        return unavailable
                    stream.seek(0)
                    data = stream.read(limit + 1)
                    after = os.fstat(stream.fileno())
                    if len(data) != before.st_size or (before.st_mtime_ns, before.st_ctime_ns) != (after.st_mtime_ns, after.st_ctime_ns):
                        return unavailable
                    active = False
                    if actor["pid"] > 0:
                        try:
                            live = os.stat(f"/proc/{actor['pid']}/exe")
                            active = (live.st_dev, live.st_ino) == (before.st_dev, before.st_ino)
                        except OSError:
                            pass
            finding = scan_single_file(exe, feed_manager=self.feed_manager, context="investigation", opened_content=data)
        except (OSError, ValueError):
            return unavailable

        return {
            "boyut_bayt": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "kaynak": actor["package"] or "Paket kökeni doğrulanamadı",
            "surec": ("Aynı dosyayı kullanan süreç görüldü." if active else
                      "Kayıt geçmiş bir gözleme ait. Aynı sürecin hâlâ çalıştığı doğrulanamadı."),
            "tarama": (finding.get("title_tr") or "Yerel taramada eşleşme bulundu.") if finding else
                      "Yerel imza ve kural eşleşmesi bulunmadı. Dosyanın güvenli olduğu doğrulanmadı.",
        }

    def build_investigation_bundle(
        self,
        kind: str = "overview",
        *,
        target_id: str = "",
        pending_rows: list[Any] | None = None,
    ) -> dict[str, Any]:
        """Build visible short Turkish prompt + complete, ~-masked, secret-free structured context for 'Yaver ile incele'."""
        from .guardian_alerts import mask_user_paths

        k = str(kind or "overview").strip().casefold()
        tid = str(target_id or "").strip()
        active_issues = self.list_issues("active")
        vulns = self._current_vulnerabilities_view()
        ext_raw = self._read_raw_extended_coverage()
        py_cat = (ext_raw.get("categories") or {}).get("python_deps") if isinstance(ext_raw.get("categories"), dict) else {}
        if not isinstance(py_cat, dict):
            py_cat = {}
        py_items = [dict(x) for x in (py_cat.get("items") or []) if isinstance(x, dict)]
        py_total = int(py_cat.get("total_count") or 0)
        py_affected = int(py_cat.get("affected_count") if py_cat.get("affected_count") is not None else len(py_items))
        py_clean = int(py_cat.get("clean_count") if py_cat.get("clean_count") is not None else max(0, py_total - py_affected))
        pending_sec = self._pending_security_summary(pending_rows=pending_rows)
        dash = self.build_dashboard_summary(active_issues=active_issues, pending_rows=pending_rows)

        visible_prompt = ""
        target_detail: dict[str, Any] = {}
        if k == "issue":
            visible_prompt = self.build_investigation_prompt_for_issue(tid)
            chosen = next((i for i in self.list_issues("all", limit=500) if str(i.get("key") or "") == tid), None)
            if chosen:
                target_detail = {
                    "key": chosen.get("key"), "rule_id": chosen.get("rule_id"),
                    "title_tr": chosen.get("title_tr"), "severity_tier": chosen.get("severity_tier"),
                    "plain_what": chosen.get("plain_what"), "plain_affects_me": chosen.get("plain_affects_me"),
                    "plain_how_to_fix": chosen.get("plain_how_to_fix"),
                    "target_path_tr": chosen.get("target_path_tr"), "actor_name": chosen.get("actor_name"),
                    "first_seen_tr": chosen.get("first_seen_tr"), "last_seen_tr": chosen.get("last_seen_tr"),
                }
                if inspection := self._inspect_reported_tmp_executable(chosen):
                    target_detail["yerel_dosya_incelemesi"] = inspection
        elif k == "quarantine":
            visible_prompt = self.build_investigation_prompt_for_quarantine(tid)
            q_item = next((q for q in self.list_quarantine_items() if str(q.get("id") or "") == tid), None)
            if q_item:
                target_detail = {
                    "id": q_item.get("id"), "name": q_item.get("name"),
                    "rule_id": q_item.get("rule_id"), "reason_tr": q_item.get("reason_tr"),
                    "original_path": q_item.get("original_path"), "sha256": str(q_item.get("sha256") or "")[:16],
                }
        elif k == "card":
            visible_prompt = self.build_investigation_prompt_for_card(tid)
            target_detail = {"card_id": tid}
        elif k == "block":
            blk = (dash.get("by_id") or {}).get(tid)
            if blk:
                visible_prompt = (
                    f"Muhafız «{blk['title_tr']}» bölümünü salt okunur incele ve doğrula; beni etkiliyor mu ve ne yapmalıyım, kısaca söyle."
                )
                target_detail = dict(blk)
        if not visible_prompt:
            if k in ("issue", "quarantine", "card", "block") and tid:
                return {}
            visible_prompt = (
                "Muhafız güvenlik raporunu salt okunur incele ve doğrula; beni etkileyen bir risk var mı ve ne yapmalıyım, kısaca söyle."
            )

        context_payload = mask_user_paths({
            "schema": 1,
            "generated_at": _now_utc_iso(),
            "kind": k,
            "target_id": tid,
            # Kesin hüküm öncesi okunmalı: önbellek eskiyse sonuç "son taramaya göre"dir.
            "freshness": {
                "is_stale": bool((dash.get("cache_freshness") or {}).get("is_stale")),
                "summary_tr": str((dash.get("cache_freshness") or {}).get("summary_tr") or ""),
            },
            "overall_tr": str(dash.get("overall_label_tr") or ""),
            "recommended_actions": [
                {"id": str(a.get("id") or ""), "label_tr": str(a.get("label_tr") or ""), "risk": str(a.get("risk") or "")}
                for a in (((dash.get("by_id") or {}).get("recommended_safe_actions") or {}).get("items_preview") or [])[:4]
            ],
            "running_kernel": {
                "package": str(vulns.get("running_kernel_package") or ""),
                "release": str(vulns.get("running_kernel_release") or ""),
            },
            "verified_vulnerabilities": [
                {
                    "package": str(m.get("package") or ""),
                    "installed": str(m.get("installed") or ""),
                    "fixed": str(m.get("fixed") or ""),
                    "severity_tier": str(m.get("severity_tier") or "attention"),
                    "issues": list(m.get("issues") or [])[:6],
                    "impact_scope": str(m.get("impact_scope") or "active_system"),
                    "plain_fix_available": str(m.get("plain_fix_available") or ""),
                }
                for m in (vulns.get("matched") or [])[:10] if isinstance(m, dict)
            ],
            "standby_kernel_vulnerabilities": [
                {
                    "package": str(m.get("package") or ""),
                    "installed": str(m.get("installed") or ""),
                    "fixed": str(m.get("fixed") or ""),
                    "impact_scope": "standby_kernel",
                    "is_running_kernel": False,
                    "fixable_count": len(m.get("issues") or []),
                    "issues_sample": list(m.get("issues") or [])[:4],
                }
                for m in (vulns.get("standby_kernel_vulnerabilities") or [])[:6] if isinstance(m, dict)
            ],
            "python_deps": {
                "status": str(py_cat.get("status") or "unverified"),
                "total_count": py_total,
                "clean_count": py_clean,
                "affected_count": py_affected,
                "items": [
                    {
                        "name": str(x.get("name") or ""),
                        "version": str(x.get("version") or ""),
                        "managed_by": str(x.get("managed_by") or ""),
                        "pacman_package": str(x.get("pacman_package") or ""),
                        "issues": list(x.get("issues") or [])[:6],
                        "cve_aliases": list(x.get("cve_aliases") or [])[:6],
                        "fix_available": bool(x.get("fix_available", False)),
                        "fixed_version": str(x.get("fixed_version") or ""),
                        "upstream_fix_commit": str(x.get("upstream_fix_commit") or "")[:12],
                        "remediation_tr": str(x.get("remediation_tr") or ""),
                    }
                    for x in py_items[:5]
                ],
            },
            "needs_review": [
                {
                    "package": str(x.get("package") or ""),
                    "status": str(x.get("status") or "needs_review"),
                    "issues": list(x.get("issues") or [])[:6],
                }
                for x in (vulns.get("needs_review") or [])
                if isinstance(x, dict) and x.get("impact_scope") != "standby_kernel"
            ][:8],
            "active_issues": [
                {
                    "key": str(i.get("key") or ""),
                    "rule_id": str(i.get("rule_id") or ""),
                    "severity_tier": str(i.get("severity_tier") or "attention"),
                    "threat_badge_tr": str(i.get("threat_badge_tr") or ""),
                    "title_tr": str(i.get("title_tr") or ""),
                    "plain_what": str(i.get("plain_what") or ""),
                    "plain_affects_me": str(i.get("plain_affects_me") or ""),
                    "target_path_tr": str(i.get("target_path_tr") or ""),
                }
                for i in active_issues[:8]
            ],
            "unverified_packages": {
                "count": int(vulns.get("coverage_gap_count") or len(vulns.get("coverage_gap_packages") or [])),
                "sample": list(vulns.get("coverage_gap_packages") or [])[:8],
            },
            "pending_security_updates": {
                "total_pending": int(pending_sec.get("total_pending") or 0),
                "counts": dict(pending_sec.get("counts") or {}),
                "confirmed_sample": [
                    {"name": x["name"], "old": x["old_version"], "new": x["new_version"], "issues": x["issues"][:3]}
                    for x in (pending_sec.get("confirmed_security_fixes") or [])[:6]
                ],
                "sensitive_sample": [
                    {"name": x["name"], "old": x["old_version"], "new": x["new_version"]}
                    for x in (pending_sec.get("security_sensitive_unverified") or [])[:6]
                ],
            },
            "six_blocks": [
                {"id": b["id"], "title_tr": b["title_tr"], "tier": b["tier"], "count": b["count"], "headline_tr": b["headline_tr"]}
                for b in (dash.get("blocks") or [])
            ],
            "target_detail": target_detail,
            "inspect_report_hint": (
                "Yalnız kullanıcı ayrıntı isterse veya bu özet yetmezse `guardian.inspect_report(section=...)` çağır."
            ),
        })
        ctx_json = json.dumps(context_payload, ensure_ascii=False, separators=(",", ":"))
        if len(ctx_json) > 4200:
            ctx_json = ctx_json[:4190] + "…"
        context_text = (
            "MUHAFIZ YAPILANDIRILMIŞ BAĞLAM (salt-okunur, maskeli; önce `freshness` alanına bak, eskiyse kesin hüküm verme; "
            "doğrulanmamış kaydı güvenli ilan etme, belirsiz olayları kanıtsız beyaz listeleme). Yanıtta sonucu, riski ve "
            "`recommended_actions` içindeki uygun güvenli işlemi kısaca ver; kimlik numaraları ve sürümler yalnız açılır ayrıntıda:\n"
            + ctx_json
        )
        return {
            "kind": k,
            "target_id": tid,
            "prompt": str(mask_user_paths(visible_prompt)),
            "context_payload": context_payload,
            "context_text": context_text,
        }

    def status_summary(self, *, compact: bool = False) -> dict[str, Any]:
        cfg = self.get_config()
        self._close_removed_test_files()
        active = self.list_issues("active")
        if not compact:
            self._reconcile_notifications(active)  # acknowledge/dismiss from the GUI withdraws the toast too
        if compact:
            keep = ("key", "rule_id", "domain_tr", "severity_tr", "severity_tier", "status_tr", "title_tr",
                    "plain_what", "plain_affects_me", "plain_how_to_fix", "plain_fix_available",
                    "measurements_tr", "possible_cause_tr", "confidence", "recommended_action_tr",
                    "first_seen_tr", "last_seen_tr", "resolved_at_tr", "occurrences")
            last = self._live_last_scan(active)
            for k in ("findings", "coverage", "vulnerabilities"):
                last.pop(k, None)
            return {
                "enabled": cfg["enabled"], "interval_seconds": cfg["interval_seconds"],
                "custom_rules": list(cfg.get("custom_rules") or []), "last_scan": last,
                "report_manifest": self.build_report_manifest(active_issues=active, nonblocking_pending=True),
                "active_issues": [{k: i.get(k) for k in keep if k in i} for i in active[:20]],
                "acknowledged_issues": [{k: i.get(k) for k in keep if k in i} for i in self.list_issues("acknowledged", limit=10)],
                "recently_resolved": [{k: i.get(k) for k in keep if k in i} for i in self.list_issues("resolved", limit=10)],
            }
        dash_summary = self.build_dashboard_summary(active_issues=active, nonblocking_pending=True)
        return {
            "enabled": cfg["enabled"],
            "realtime_enabled": bool(cfg.get("realtime_enabled", True)),
            "antivirus_realtime_enabled": bool(cfg.get("antivirus_realtime_enabled", False)),
            "notify_spoken_critical": bool(cfg.get("notify_spoken_critical", False)),
            "quick_scan_schedule": dict(cfg.get("quick_scan_schedule") or DEFAULT_QUICK_SCAN_SCHEDULE),
            "full_scan_schedule": dict(cfg.get("full_scan_schedule") or DEFAULT_FULL_SCAN_SCHEDULE),
            "deferred_scan_status": dict(self.get_state("deferred_scan_status", {}) or {}),
            "realtime": self.realtime_status(),
            "interval_seconds": cfg["interval_seconds"],
            "thresholds": cfg["thresholds"],
            "custom_rules": list(cfg.get("custom_rules") or []),
            "last_scan": self._live_last_scan(active),
            "dashboard_summary": dash_summary,
            "six_blocks": dash_summary["blocks"],
            "simple_cards": dash_summary.get("simple_cards") or [],
            "cache_freshness": dash_summary.get("cache_freshness") or {},
            "security_notifications": self.security_notification_status(),
            "report_manifest": self.build_report_manifest(active_issues=active, nonblocking_pending=True),
            "extended_coverage": load_extended_coverage_summary(self.runtime_dir),
            "history": self.list_history(limit=25),
            "issues_active": active,
            "issues_acknowledged": self.list_issues("acknowledged", limit=50),
            "issues_resolved": self.list_issues("resolved", limit=60),
            "security_investigation": dict(self._last_security_investigation or {}),
            "last_remediation": dict(self._last_remediation or {}),
            "remediations": list(self._remediations[:12]),
            "quarantine": self.list_quarantine_items(),
            "permissions": self.list_permissions(),
            "feed_state": self.feed_manager.get_state(),
            "last_file_scan": dict(self._last_malware_scan or self.get_state("last_malware_scan", {}) or {}),
            "scan_progress": dict(self._scan_progress),
            "security_update_progress": dict(self._security_update_progress),
            "engines_status": self._engines_status_summary(),
            "daemon_status": self._daemon_status_summary(),
        }

    def _engines_status_summary(self) -> dict[str, Any]:
        from .guardian_scanner import detect_optional_engines
        return detect_optional_engines(self.feed_manager)

    def _daemon_status_summary(self) -> dict[str, Any]:
        from .guardian_daemon import daemon_service_status
        return daemon_service_status(self.runtime_dir)

    def _cap_configure(self, p: dict[str, Any], _ctx, _h) -> dict[str, Any]:
        patch: dict[str, Any] = {}
        if "enabled" in p:
            patch["enabled"] = bool(p["enabled"])
        if "interval_seconds" in p:
            patch["interval_seconds"] = int(p["interval_seconds"])
        if "thresholds" in p and isinstance(p["thresholds"], dict):
            patch["thresholds"] = dict(p["thresholds"])
            # Updating thresholds via natural language implicitly enables Guardian unless explicitly disabled
            if "enabled" not in patch:
                patch["enabled"] = True
        if isinstance(p.get("add_rule"), dict) and finite_number(p["add_rule"].get("threshold", 0.0)) is None:
            raise ValueError("Kural eşiği bir sayı olmalı.")  # isteğin yarısı kaydedilmesin
        if patch:
            self.update_config(patch)

        added_rule = None
        if isinstance(p.get("add_rule"), dict):
            ar = p["add_rule"]
            added_rule = self.add_custom_rule(
                title=str(ar.get("title") or ""),
                metric=str(ar.get("metric") or ""),
                op=str(ar.get("op") or ">="),
                threshold=float(ar.get("threshold", 0.0)),
                severity=str(ar.get("severity") or "high"),
                notify_desktop=bool(ar.get("notify_desktop", True)),
                notify_spoken=bool(ar.get("notify_spoken", False)),
                enable_guardian=bool(p.get("enabled", True)),
                sustained_seconds=int(ar.get("sustained_seconds") or 0),
                sample_interval_seconds=(int(ar["sample_interval_seconds"]) if ar.get("sample_interval_seconds") is not None else None),
                recovery_threshold=(float(ar["recovery_threshold"]) if ar.get("recovery_threshold") is not None else None),
                cooldown_seconds=int(ar.get("cooldown_seconds") or 600),
            )
            # Only sync instantaneous built-in thresholds when the custom rule has NO sustained duration
            if int(added_rule.get("sustained_seconds") or 0) <= 0:
                m_key = added_rule["metric"]
                thr_sync_map = {
                    "cpu_temp_c": "cpu_temp_warn_c",
                    "gpu_edge_c": "gpu_edge_warn_c",
                    "nvme_temp_c": "nvme_temp_warn_c",
                    "disk_root_pct": "disk_used_pct_warn",
                    "ram_avail_pct": "ram_avail_pct_warn",
                }
                if valid_threshold(thr_sync_map.get(m_key, ""), added_rule["threshold"]) is not None and m_key in thr_sync_map:
                    self.update_config({"thresholds": {thr_sync_map[m_key]: float(added_rule["threshold"])}})

        removed = False
        if p.get("remove_rule_id"):
            removed = self.remove_custom_rule(str(p["remove_rule_id"]))

        cfg = self.get_config()
        parts: list[str] = [f"Sistem sağlığı ve güvenlik izleme {'açık' if cfg['enabled'] else 'kapalı'} (aralık: {cfg['interval_seconds']} sn)."]
        if added_rule:
            parts.append(
                f"Kalıcı kural eklendi: '{added_rule['title']}' "
                f"({added_rule['metric_label_tr']} {added_rule['op']} {added_rule['threshold']:g}{added_rule['unit']})."
            )
        if removed:
            parts.append(f"Kural kaldırıldı: {p.get('remove_rule_id')}.")
        return {
            "ok": True,
            "verified": True,
            "config": cfg,
            "added_rule": added_rule,
            "removed": removed,
            "summary": " ".join(parts),
        }

    def register_capabilities(self, registry) -> None:
        registry.register(
            CapabilitySpec(
                name="guardian.configure",
                title_tr="Yaver Guardian izleme kurallarını ve eşiklerini yapılandır",
                description_tr=(
                    "Doğal dilden proaktif izleme istekleri için Yaver Guardian'ı kalıcı olarak etkinleştirir, "
                    "sıcaklık/disk/RAM uyarı eşiklerini günceller ve kalıcı özel izleme kuralları ekler/kaldırır."
                ),
                category="automation",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "enabled": {"type": "boolean"},
                        "interval_seconds": {"type": "integer", "minimum": 60, "maximum": 3600},
                        "thresholds": {
                            "type": "object",
                            "properties": {
                                "cpu_temp_warn_c": {"type": "number"},
                                "cpu_temp_crit_c": {"type": "number"},
                                "gpu_edge_warn_c": {"type": "number"},
                                "gpu_edge_crit_c": {"type": "number"},
                                "nvme_temp_warn_c": {"type": "number"},
                                "disk_used_pct_warn": {"type": "number"},
                                "disk_used_pct_crit": {"type": "number"},
                                "ram_avail_pct_warn": {"type": "number"},
                                "ram_avail_pct_crit": {"type": "number"},
                            },
                            "additionalProperties": False,
                        },
                        "add_rule": {
                            "type": "object",
                            "required": ["metric", "threshold"],
                            "properties": {
                                "title": {"type": "string", "maxLength": 140},
                                "metric": {
                                    "type": "string",
                                    "enum": [
                                        "cpu_temp_c", "gpu_edge_c", "nvme_temp_c",
                                        "cpu_percent", "ram_percent", "ram_avail_pct",
                                        "disk_root_pct", "jarvis_pss_mib",
                                    ],
                                },
                                "op": {"type": "string", "enum": [">=", ">", "<=", "<", "=="]},
                                "threshold": {"type": "number"},
                                "sustained_seconds": {"type": "integer", "minimum": 0, "maximum": 86400},
                                "sample_interval_seconds": {"type": "integer", "minimum": 10, "maximum": 3600},
                                "recovery_threshold": {"type": "number"},
                                "cooldown_seconds": {"type": "integer", "minimum": 30, "maximum": 86400},
                                "severity": {"type": "string", "enum": ["critical", "high", "medium", "low"]},
                                "notify_desktop": {"type": "boolean"},
                                "notify_spoken": {"type": "boolean"},
                            },
                            "additionalProperties": False,
                        },
                        "remove_rule_id": {"type": "string", "maxLength": 64},
                    },
                    "additionalProperties": False,
                },
                handler=self._cap_configure,
                source="guardian",
            ),
            replace=True,
        )
        registry.register(
            CapabilitySpec(
                name="guardian.scan",
                title_tr="Yaver Guardian salt okunur sistem ve güvenlik taraması çalıştır",
                description_tr=(
                    "CPU/RAM/PSI, sıcaklıklar, SMART/disk, çekirdek/AMDGPU/KWin/servis hataları, "
                    "Arch/CachyOS paket güvenlik eşleşmesi ve port/kalıcılık durumunu salt okunur tarar."
                ),
                category="automation",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "include_vulnerabilities": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, _ctx, _h: self.run_scan(
                    manual=True,
                    include_vulnerabilities=bool(p.get("include_vulnerabilities", True)),
                ),
                source="guardian",
            ),
            replace=True,
        )
        def _guardian_status_handler(_p, _ctx, _h):
            st = self.status_summary(compact=True)
            enabled = bool(st.get("enabled", True))
            active_issues = list(st.get("active_issues") or [])
            last = st.get("last_scan") if isinstance(st.get("last_scan"), dict) else {}
            overall = str(last.get("overall_status_tr") or ("Koruma etkin" if enabled else "Duraklatıldı"))
            scanned_at = str(last.get("scanned_at_tr") or "henüz tarama yapılmadı")
            if active_issues:
                top_titles = "; ".join(str(i.get("title_tr") or "Uyarı") for i in active_issues[:3])
                summary_tr = (
                    f"Yaver Guardian {'etkin' if enabled else 'kapalı'} — {len(active_issues)} aktif uyarı var "
                    f"({top_titles}). Son tarama: {scanned_at} ({overall})."
                )
            else:
                summary_tr = (
                    f"Yaver Guardian {'etkin' if enabled else 'kapalı'} — aktif güvenlik uyarısı yok (0 uyarı). "
                    f"Genel durum: {overall} · Son tarama: {scanned_at}."
                )
            return {"ok": True, "verified": True, "summary": summary_tr, **st}

        registry.register(
            CapabilitySpec(
                name="guardian.status",
                title_tr="Sistem sağlığı ve güvenlik özetini, aktif/çözülmüş bulguları oku",
                description_tr="Son Guardian taramasını, izleme kapsamını, report_manifest özetini ve uyarı geçmişini salt okunur döndürür.",
                category="automation",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=_guardian_status_handler,
                source="guardian",
            ),
            replace=True,
        )
        registry.register(
            CapabilitySpec(
                name="guardian.inspect_report",
                title_tr="Muhafız güvenlik raporunu bölüm bazlı ve sayfalı incele",
                description_tr=(
                    "Muhafız raporunun herhangi bir bölümünü (overview, vulnerabilities, python_deps, "
                    "extended_coverage, unverified_packages, pending_security_updates, active_issues, "
                    "issue_detail, quarantine, network, history) kesilmeden ve sayfalı (<4500 krk) salt okunur döndürür."
                ),
                category="automation",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "section": {
                            "type": "string",
                            "enum": [
                                "overview", "vulnerabilities", "python_deps", "extended_coverage",
                                "unverified_packages", "pending_security_updates", "active_issues",
                                "issue_detail", "quarantine", "network", "history",
                            ],
                        },
                        "package": {"type": "string", "maxLength": 120},
                        "issue_key": {"type": "string", "maxLength": 120},
                        "offset": {"type": "integer", "minimum": 0, "maximum": 10000},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 25},
                        "include_technical": {"type": "boolean"},
                        "auto_collect_all": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, _ctx, _h: self.inspect_report(
                    section=str(p.get("section") or "overview"),
                    package=str(p.get("package") or ""),
                    issue_key=str(p.get("issue_key") or ""),
                    offset=int(p.get("offset") or 0),
                    limit=int(p.get("limit") or 10),
                    include_technical=bool(p.get("include_technical", False)),
                    auto_collect_all=bool(p.get("auto_collect_all", False)),
                ),
                source="guardian",
            ),
            replace=True,
        )
        def _investigate(_p, _ctx, _h):
            from .security_investigation import investigate
            return investigate()

        registry.register(
            CapabilitySpec(
                name="security.investigate",
                title_tr="Şüpheli süreç, ağ bağlantısı ve kalıcılık incelemesi yap",
                description_tr=("Çalışan süreçlerin program dosyası ve paket kökenini, dış bağlantıları, dinleyen portları ve "
                                "otomatik başlatma kayıtlarını salt okunur inceler; şüpheli / bilinmeyen / meşru ayırır ve "
                                "görülemeyen alanları bildirir. 'Şüpheli uygulama/bağlantı/virüs var mı' soruları için."),
                category="automation",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=_investigate,
                source="guardian",
            ),
            replace=True,
        )

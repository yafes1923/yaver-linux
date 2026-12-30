"""Local, zero-LLM Proactive Personal Assistant Engine for Yaver Linux.

Design & Safety Invariants:
- 100% local, deterministic, fast, and ZERO AI/LLM token cost.
- Default OFF (`enabled: False`): never enables routines, timers, or notifications without explicit user opt-in.
- Strictly read-only inspection of system hardware, security caches, disk/SMART health,
  resumable task checkpoints, failed automation runs, learned useful methods, upcoming reminders,
  and game-deferred background jobs.
- Deduplicates and merges repeated or same-category alerts within a configurable cooldown window.
- Strictly enforces quiet hours (including midnight wrap such as `23:00–08:00`), game-mode deferral
  (only `critical` items break through), and minimum severity (`info | attention | high | critical`).
- Persists dedup/cooldown/dismiss/snooze/deferred state atomically with `0o600` permissions.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
from typing import Any, Callable
from zoneinfo import ZoneInfo

from .db_recovery import connect_readonly
from .workload_state import low_memory_mib

ISTANBUL_TZ = ZoneInfo("Europe/Istanbul")

SEVERITY_ORDER: tuple[str, ...] = ("info", "attention", "high", "critical")
SEVERITY_RANK: dict[str, int] = {name: idx for idx, name in enumerate(SEVERITY_ORDER)}

PROACTIVE_CATEGORIES: tuple[str, ...] = (
    "hardware_thermal",
    "security_updates",
    "storage_health",
    "interrupted_tasks",
    "failed_automations",
    "useful_lessons",
    "upcoming_reminders",
    "game_deferred_jobs",
)

PROACTIVE_EXTENDED_CATEGORIES: tuple[str, ...] = (
    "memory_pressure",
    "recurring_solved_error",
    "automation_opportunity",
)

ALL_PROACTIVE_CATEGORIES: tuple[str, ...] = PROACTIVE_CATEGORIES + PROACTIVE_EXTENDED_CATEGORIES

PROACTIVE_CATEGORY_LABELS_TR: dict[str, str] = {
    "hardware_thermal": "Donanım sıcaklığı ve kaynak baskısı",
    "memory_pressure": "Gerçek bellek baskısı (MemAvailable)",
    "recurring_solved_error": "Tekrarlayan çözülmüş hatalar",
    "security_updates": "Önemli güvenlik güncellemeleri",
    "storage_health": "Depolama sağlığı ve disk alanı",
    "interrupted_tasks": "Yarım kalan önemli görevler",
    "failed_automations": "Başarısız otomasyonlar",
    "automation_opportunity": "Otomasyona uygun tekrarlı işlemler",
    "useful_lessons": "Öğrenilen faydalı yöntemler",
    "upcoming_reminders": "Yaklaşan hatırlatmalar",
    "game_deferred_jobs": "Oyun nedeniyle ertelenen görevler",
}

DEFAULT_PROACTIVE_PREFS: dict[str, Any] = {
    "enabled": False,
    "quiet_hours_enabled": True,
    "quiet_hours_start": "23:00",
    "quiet_hours_end": "08:00",
    "respect_game_mode": True,
    "allow_critical_security_in_game_mode": True,
    "min_severity": "attention",
    "cooldown_minutes": 90,
    "daily_non_critical_limit": 4,
    "categories": {cat: True for cat in ALL_PROACTIVE_CATEGORIES},
}

# Hardware / disk thresholds
_CPU_HIGH_C = 85.0
_CPU_CRIT_C = 95.0
_GPU_HIGH_C = 85.0
_GPU_CRIT_C = 92.0
_NVME_ATTN_C = 65.0
_NVME_CRIT_C = 75.0
_DISK_HIGH_PCT = 85.0
_DISK_CRIT_PCT = 92.0
_RAM_LOW_HIGH_MIB = 1024.0
_PSI_ATTN_AVG10 = 8.0
_PSI_HIGH_AVG10 = 25.0

_HHMM_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


def parse_hhmm(raw: str | None, *, default: tuple[int, int] = (23, 0)) -> tuple[int, int]:
    """Parse an `HH:MM` wall-clock string into `(hour, minute)` safely."""
    m = _HHMM_RE.match(str(raw or "").strip())
    if not m:
        return default
    hour = int(m.group(1))
    minute = int(m.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return default
    return hour, minute


def format_hhmm(raw: str | None, *, default: str = "23:00") -> str:
    d_h, d_m = parse_hhmm(default, default=(23, 0))
    h, m = parse_hhmm(raw, default=(d_h, d_m))
    return f"{h:02d}:{m:02d}"


def is_in_quiet_hours(
    now_dt: datetime,
    start_hhmm: str = "23:00",
    end_hhmm: str = "08:00",
) -> bool:
    """Return True when `now_dt` falls inside `[start, end)` in Europe/Istanbul, handling midnight wrap."""
    local_dt = now_dt.astimezone(ISTANBUL_TZ) if now_dt.tzinfo else now_dt.replace(tzinfo=ISTANBUL_TZ)
    cur_min = local_dt.hour * 60 + local_dt.minute
    s_h, s_m = parse_hhmm(start_hhmm, default=(23, 0))
    e_h, e_m = parse_hhmm(end_hhmm, default=(8, 0))
    start_min = s_h * 60 + s_m
    end_min = e_h * 60 + e_m
    if start_min == end_min:
        return False
    if start_min < end_min:
        return start_min <= cur_min < end_min
    # Midnight wrap (e.g. 23:00 -> 08:00)
    return cur_min >= start_min or cur_min < end_min


def normalize_proactive_prefs(prefs: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return a clean, validated proactive preference dict supporting both nested and flat category keys."""
    cfg: dict[str, Any] = {
        "enabled": bool(DEFAULT_PROACTIVE_PREFS["enabled"]),
        "quiet_hours_enabled": bool(DEFAULT_PROACTIVE_PREFS["quiet_hours_enabled"]),
        "quiet_hours_start": str(DEFAULT_PROACTIVE_PREFS["quiet_hours_start"]),
        "quiet_hours_end": str(DEFAULT_PROACTIVE_PREFS["quiet_hours_end"]),
        "respect_game_mode": bool(DEFAULT_PROACTIVE_PREFS["respect_game_mode"]),
        "allow_critical_security_in_game_mode": bool(
            DEFAULT_PROACTIVE_PREFS["allow_critical_security_in_game_mode"]
        ),
        "min_severity": str(DEFAULT_PROACTIVE_PREFS["min_severity"]),
        "cooldown_minutes": int(DEFAULT_PROACTIVE_PREFS["cooldown_minutes"]),
        "daily_non_critical_limit": int(DEFAULT_PROACTIVE_PREFS["daily_non_critical_limit"]),
        "categories": dict(DEFAULT_PROACTIVE_PREFS["categories"]),
    }
    if not isinstance(prefs, dict):
        return cfg

    if "enabled" in prefs:
        cfg["enabled"] = bool(prefs["enabled"])
    if "quiet_hours_enabled" in prefs:
        cfg["quiet_hours_enabled"] = bool(prefs["quiet_hours_enabled"])
    if "quiet_hours_start" in prefs:
        cfg["quiet_hours_start"] = format_hhmm(prefs["quiet_hours_start"], default="23:00")
    if "quiet_hours_end" in prefs:
        cfg["quiet_hours_end"] = format_hhmm(prefs["quiet_hours_end"], default="08:00")
    if "respect_game_mode" in prefs:
        cfg["respect_game_mode"] = bool(prefs["respect_game_mode"])
    if "allow_critical_security_in_game_mode" in prefs:
        cfg["allow_critical_security_in_game_mode"] = bool(prefs["allow_critical_security_in_game_mode"])
    if "min_severity" in prefs:
        sev = str(prefs["min_severity"] or "attention").strip().lower()
        cfg["min_severity"] = sev if sev in SEVERITY_RANK else "attention"
    if "cooldown_minutes" in prefs:
        try:
            cfg["cooldown_minutes"] = max(5, min(1440, int(prefs["cooldown_minutes"])))
        except (TypeError, ValueError):
            pass
    if "daily_non_critical_limit" in prefs:
        try:
            cfg["daily_non_critical_limit"] = max(1, min(20, int(prefs["daily_non_critical_limit"])))
        except (TypeError, ValueError):
            pass

    raw_cats = prefs.get("categories")
    if isinstance(raw_cats, dict):
        for cat in ALL_PROACTIVE_CATEGORIES:
            if cat in raw_cats:
                cfg["categories"][cat] = bool(raw_cats[cat])
    # Also accept flat category keys (e.g. prefs["hardware_thermal"] = False)
    for cat in ALL_PROACTIVE_CATEGORIES:
        if cat in prefs:
            cfg["categories"][cat] = bool(prefs[cat])
    return cfg


def _atomic_write_json_0600(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(tmp, flags, 0o600)
    try:
        os.write(fd, raw)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _make_item_id(category: str, dedup_key: str) -> str:
    digest = hashlib.sha256(f"{category}|{dedup_key}".encode("utf-8", errors="ignore")).hexdigest()[:12]
    return f"proact-{category[:6]}-{digest}"


def _build_item(
    *,
    category: str,
    severity: str,
    title_tr: str,
    summary_tr: str,
    suggested_action_tr: str,
    action_id: str,
    dedup_key: str,
    created_at: str,
    merged_count: int = 1,
) -> dict[str, Any]:
    sev = severity if severity in SEVERITY_RANK else "attention"
    cat = category if category in ALL_PROACTIVE_CATEGORIES else "hardware_thermal"
    act_id = str(action_id or "").strip()
    return {
        "id": _make_item_id(cat, dedup_key),
        "category": cat,
        "category_label_tr": PROACTIVE_CATEGORY_LABELS_TR.get(cat, cat),
        "severity": sev,
        "title_tr": str(title_tr or "").strip(),
        "summary_tr": str(summary_tr or "").strip(),
        "suggested_action_tr": str(suggested_action_tr or "").strip(),
        "action_id": act_id,
        "actions": [
            {"id": "inspect", "label_tr": "İncele", "action_id": act_id},
            {"id": "snooze", "label_tr": "Daha sonra", "minutes": 120},
            {"id": "dismiss", "label_tr": "Bir daha önerme"},
        ],
        "created_at": str(created_at or ""),
        "dedup_key": str(dedup_key or "").strip(),
        "merged_count": max(1, int(merged_count)),
    }


def _resolve_profile_roots(runtime_dir: Path) -> tuple[Path, Path]:
    """Return `(profile_root, actions_dir)` cleanly without creating missing subdirectories."""
    rt = Path(runtime_dir)
    if rt.name == "actions":
        return rt.parent, rt
    if (rt / "actions").is_dir():
        return rt, rt / "actions"
    return rt, rt


def _read_local_hwmon_temps() -> dict[str, float]:
    """Zero-subprocess read of CPU, GPU, and NVMe peak temperatures from `/sys/class/hwmon` (psutil fallback)."""
    peaks: dict[str, float] = {}
    try:
        from . import _native
        if _native.is_available():
            native_res = _native.read_hwmon_sensors("/sys")
            if native_res is not None:
                temps, _fans = native_res
                for item in temps:
                    val_c = item.get("value")
                    if not isinstance(val_c, (int, float)) or not (0.0 < float(val_c) < 140.0):
                        continue
                    tag = f"{str(item.get('name') or '').lower()} {str(item.get('label') or '').lower()}"
                    val = round(float(val_c), 1)
                    if any(k in tag for k in ("nvme", "composite")):
                        peaks["nvme_c"] = max(peaks.get("nvme_c", 0.0), val)
                    elif any(k in tag for k in ("amdgpu", "nouveau", "nvidia", "radeon", "gpu", "edge", "junction")):
                        peaks["gpu_c"] = max(peaks.get("gpu_c", 0.0), val)
                    elif any(k in tag for k in ("k10temp", "coretemp", "zenpower", "tctl", "tdie", "package", "cpu")):
                        peaks["cpu_c"] = max(peaks.get("cpu_c", 0.0), val)
                if peaks:
                    return peaks
    except Exception:
        pass
    hwmon_root = Path("/sys/class/hwmon")
    try:
        if hwmon_root.is_dir():
            for dev in hwmon_root.iterdir():
                try:
                    name = (dev / "name").read_text(encoding="utf-8", errors="ignore").strip().lower()
                except OSError:
                    name = ""
                for inp in dev.glob("temp*_input"):
                    try:
                        val_c = int(inp.read_text(encoding="ascii", errors="ignore").strip()) / 1000.0
                    except (OSError, ValueError):
                        continue
                    if not (0.0 < val_c < 140.0):
                        continue
                    lbl_path = inp.with_name(inp.name.replace("_input", "_label"))
                    try:
                        lbl = lbl_path.read_text(encoding="utf-8", errors="ignore").strip().lower()
                    except OSError:
                        lbl = ""
                    tag = f"{name} {lbl}"
                    if any(k in tag for k in ("nvme", "composite")):
                        peaks["nvme_c"] = max(peaks.get("nvme_c", 0.0), round(val_c, 1))
                    elif any(k in tag for k in ("amdgpu", "nouveau", "nvidia", "radeon", "gpu", "edge", "junction")):
                        peaks["gpu_c"] = max(peaks.get("gpu_c", 0.0), round(val_c, 1))
                    elif any(k in tag for k in ("k10temp", "coretemp", "zenpower", "tctl", "tdie", "package", "cpu")):
                        peaks["cpu_c"] = max(peaks.get("cpu_c", 0.0), round(val_c, 1))
    except OSError:
        pass

    if peaks:
        return peaks

    # Optional psutil fallback (read-only)
    try:
        import psutil  # type: ignore[import-untyped]
        fn = getattr(psutil, "sensors_temperatures", None)
        if callable(fn):
            readings = fn() or {}
            for chip, entries in readings.items():
                chip_low = str(chip or "").lower()
                for entry in entries or ():
                    cur = getattr(entry, "current", None)
                    if not isinstance(cur, (int, float)) or not (0.0 < float(cur) < 140.0):
                        continue
                    lbl = str(getattr(entry, "label", "") or "").lower()
                    tag = f"{chip_low} {lbl}"
                    val = round(float(cur), 1)
                    if "nvme" in tag:
                        peaks["nvme_c"] = max(peaks.get("nvme_c", 0.0), val)
                    elif any(k in tag for k in ("amdgpu", "gpu", "radeon", "nvidia", "edge")):
                        peaks["gpu_c"] = max(peaks.get("gpu_c", 0.0), val)
                    elif any(k in tag for k in ("k10temp", "coretemp", "cpu", "tctl", "package")):
                        peaks["cpu_c"] = max(peaks.get("cpu_c", 0.0), val)
    except Exception:
        pass
    return peaks


def _read_local_memory_pressure() -> dict[str, Any]:
    """Read REAL Linux memory pressure based on `/proc/meminfo` `MemAvailable` and PSI.

    Linux page cache (`Cached`, `Buffers`, `SReclaimable`) is reclaimable memory and is NEVER
    treated as RAM exhaustion; pressure is derived strictly from `MemAvailable` and PSI.
    """
    try:
        from . import _native
        if _native.is_available():
            mp = _native.read_mem_pressure()
            if mp is not None and "mem_total_mib" in mp:
                mem_avail_mib = mp.get("mem_available_mib")
                psi_avg10 = mp.get("psi_mem_some_avg10")
                return {
                    "mem_total_mib": mp.get("mem_total_mib"),
                    "mem_available_mib": mem_avail_mib,
                    "mem_available_pct": mp.get("mem_available_pct"),
                    "mem_free_mib": mp.get("mem_free_mib"),
                    "cached_mib": mp.get("cached_mib"),
                    "buffers_mib": mp.get("buffers_mib"),
                    "sreclaimable_mib": mp.get("sreclaimable_mib"),
                    "psi_mem_some_avg10": psi_avg10,
                    "memory_pressure": bool(
                        (isinstance(mem_avail_mib, (int, float)) and float(mem_avail_mib) < low_memory_mib(mp.get("mem_total_mib")))
                        or (isinstance(psi_avg10, (int, float)) and float(psi_avg10) >= _PSI_ATTN_AVG10)
                    ),
                }
    except Exception:
        pass
    mem_total_mib: float | None = None
    mem_avail_mib: float | None = None
    mem_free_mib: float | None = None
    cached_mib: float | None = None
    buffers_mib: float | None = None
    sreclaimable_mib: float | None = None
    psi_avg10: float | None = None
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii", errors="ignore").splitlines()[:40]:
            parts = line.split()
            if len(parts) < 2:
                continue
            key = parts[0]
            if key == "MemTotal:":
                mem_total_mib = round(int(parts[1]) / 1024.0, 1)
            elif key == "MemAvailable:":
                mem_avail_mib = round(int(parts[1]) / 1024.0, 1)
            elif key == "MemFree:":
                mem_free_mib = round(int(parts[1]) / 1024.0, 1)
            elif key == "Cached:":
                cached_mib = round(int(parts[1]) / 1024.0, 1)
            elif key == "Buffers:":
                buffers_mib = round(int(parts[1]) / 1024.0, 1)
            elif key == "SReclaimable:":
                sreclaimable_mib = round(int(parts[1]) / 1024.0, 1)
    except (OSError, ValueError):
        pass
    try:
        for line in Path("/proc/pressure/memory").read_text(encoding="ascii", errors="ignore").splitlines():
            if line.startswith("some "):
                for tok in line.split()[1:]:
                    if tok.startswith("avg10="):
                        psi_avg10 = float(tok.split("=", 1)[1])
                        break
                break
    except (OSError, ValueError):
        pass

    if mem_avail_mib is None:
        try:
            from . import workload_state  # type: ignore[import-not-found]
            fn = getattr(workload_state, "read_memory_pressure", None)
            if callable(fn):
                res = fn()
                if isinstance(res, dict):
                    mem_avail_mib = res.get("mem_available_mib")
                    if psi_avg10 is None:
                        psi_avg10 = res.get("psi_mem_some_avg10")
        except Exception:
            pass

    mem_avail_pct: float | None = None
    if isinstance(mem_total_mib, (int, float)) and mem_total_mib > 0 and isinstance(mem_avail_mib, (int, float)):
        mem_avail_pct = round((float(mem_avail_mib) / float(mem_total_mib)) * 100.0, 1)

    return {
        "mem_total_mib": mem_total_mib,
        "mem_available_mib": mem_avail_mib,
        "mem_available_pct": mem_avail_pct,
        "mem_free_mib": mem_free_mib,
        "cached_mib": cached_mib,
        "buffers_mib": buffers_mib,
        "sreclaimable_mib": sreclaimable_mib,
        "psi_mem_some_avg10": psi_avg10,
        "memory_pressure": bool(
            (isinstance(mem_avail_mib, (int, float)) and float(mem_avail_mib) < low_memory_mib(mem_total_mib))
            or (isinstance(psi_avg10, (int, float)) and float(psi_avg10) >= _PSI_ATTN_AVG10)
        ),
    }


def _read_workload_snapshot() -> dict[str, Any]:
    """Loose read-only query to `workload_state.detect_workload`."""
    try:
        from . import workload_state
        fn = getattr(workload_state, "detect_workload", None)
        if callable(fn):
            st = fn()
            if isinstance(st, dict):
                return st
    except Exception:
        pass
    return {"gaming": False, "cooldown_active": False, "active_games": []}


def _read_deferred_game_jobs(runtime_dir: Path) -> list[dict[str, Any]]:
    """Loose read-only lookup for game-deferred jobs from `workload_state` or persisted JSON."""
    jobs: list[dict[str, Any]] = []
    try:
        from . import workload_state
        for fn_name in ("list_deferred_jobs", "get_deferred_jobs"):
            fn = getattr(workload_state, fn_name, None)
            if callable(fn):
                res = fn()
                if isinstance(res, list):
                    jobs.extend(x for x in res if isinstance(x, dict))
                elif isinstance(res, dict):
                    jobs.extend(v for v in res.values() if isinstance(v, dict))
                if jobs:
                    return jobs
        raw_map = getattr(workload_state, "_DEFERRED_JOBS", None)
        if isinstance(raw_map, dict) and raw_map:
            for key, val in raw_map.items():
                if isinstance(val, dict):
                    row = dict(val)
                    row.setdefault("id", str(key))
                    jobs.append(row)
            if jobs:
                return jobs
    except Exception:
        pass

    profile_root, actions_dir = _resolve_profile_roots(runtime_dir)
    for cand in (
        profile_root / "deferred_jobs.json",
        actions_dir / "deferred_jobs.json",
        profile_root / "workload_deferred_jobs.json",
    ):
        if cand.is_file():
            try:
                data = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    return [x for x in data if isinstance(x, dict)]
                if isinstance(data, dict) and isinstance(data.get("jobs"), list):
                    return [x for x in data["jobs"] if isinstance(x, dict)]
            except (OSError, ValueError):
                pass
    return jobs


def _read_disk_usage_mounts() -> list[dict[str, Any]]:
    """Read disk usage for `/` and `/home` (skipping `/home` if it shares the same device as `/`)."""
    mounts: list[dict[str, Any]] = []
    seen_devs: set[int] = set()
    for mp in ("/", "/home"):
        p = Path(mp)
        if not p.exists():
            continue
        try:
            st_dev = os.stat(p).st_dev
            if st_dev in seen_devs:
                continue
            seen_devs.add(st_dev)
            du = shutil.disk_usage(p)
            if du.total <= 0:
                continue
            used_pct = round((du.used / du.total) * 100.0, 1)
            free_gib = round(du.free / (1024 ** 3), 1)
            mounts.append({
                "mount": mp,
                "used_pct": used_pct,
                "free_gib": free_gib,
                "total_gib": round(du.total / (1024 ** 3), 1),
            })
        except OSError:
            continue
    return mounts


def _load_cached_smart_payload(runtime_dir: Path) -> dict[str, Any] | None:
    """Best-effort read of cached SMART data from Guardian state without running privileged smartctl."""
    profile_root, actions_dir = _resolve_profile_roots(runtime_dir)
    for db_cand in (actions_dir / "guardian.sqlite3", profile_root / "guardian.sqlite3"):
        if not db_cand.is_file():
            continue
        try:
            with closing(connect_readonly(db_cand, timeout=2.0)) as conn:
                conn.row_factory = sqlite3.Row
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                if "guardian_state" in tables:
                    for key in ("last_smart_snapshot", "smart_snapshot", "last_snapshot"):
                        row = conn.execute("SELECT value_json FROM guardian_state WHERE key = ?", (key,)).fetchone()
                        if row and row["value_json"]:
                            parsed = json.loads(row["value_json"])
                            if isinstance(parsed, dict):
                                if "smart" in parsed and isinstance(parsed["smart"], dict):
                                    return parsed["smart"]
                                if "devices" in parsed or "udisks_drives" in parsed:
                                    return parsed
        except Exception:
            continue
    for json_cand in (actions_dir / "smart_cache.json", profile_root / "smart_cache.json"):
        if json_cand.is_file():
            try:
                parsed = json.loads(json_cand.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    return parsed
            except (OSError, ValueError):
                pass
    return None


def _parse_iso_ts(raw: str | None) -> float | None:
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


class ProactiveAssistantEngine:
    """Local, zero-LLM Proactive Personal Assistant Engine with 8 checks, smart dedup, quiet hours & game mode."""

    def __init__(self, runtime_dir: Path, *, state_filename: str = "proactive_assistant_state.json") -> None:
        self.runtime_dir = Path(runtime_dir)
        self.profile_root, self.actions_dir = _resolve_profile_roots(self.runtime_dir)
        self.state_path = self.runtime_dir / state_filename

    # ---- State persistence (`0o600` atomic JSON) ----

    @contextmanager
    def _state_lock(self):
        self.state_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock_path = self.state_path.with_suffix(".lock")
        fd = os.open(lock_path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def load_state(self) -> dict[str, Any]:
        default_state: dict[str, Any] = {
            "dispatched_log": {},   # dedup_key -> {"last_sent_ts": float, "severity": str, "title_tr": str}
            "dismissed": {},        # key_or_id -> {"at": float}
            "snoozed": {},          # key_or_id -> {"until_ts": float}
            "deferred_queue": [],   # list of deferred proactive item dicts
            "active_items": [],     # latest visible proactive cards
            "daily_non_critical_counts": {},  # "YYYY-MM-DD" -> int
            "updated_at": "",
        }
        if not self.state_path.is_file():
            return default_state
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                merged = dict(default_state)
                for k in default_state:
                    if k in raw and type(raw[k]) is type(default_state[k]):
                        merged[k] = raw[k]
                return merged
        except (OSError, ValueError):
            pass
        return default_state

    def save_state(self, state: dict[str, Any]) -> None:
        _atomic_write_json_0600(self.state_path, state)

    def dismiss(self, key_or_id: str, *, now_dt: datetime | None = None) -> bool:
        """Dismiss a proactive suggestion by `dedup_key` or `id` so it won't nag again."""
        target = str(key_or_id or "").strip()
        if not target:
            return False
        now_ts = (now_dt or datetime.now(timezone.utc)).timestamp()
        with self._state_lock():
            state = self.load_state()
            matched_keys = {target}
            for bucket in ("active_items", "deferred_queue"):
                remaining = []
                for item in state.get(bucket) or []:
                    if not isinstance(item, dict):
                        continue
                    if item.get("id") == target or item.get("dedup_key") == target:
                        if item.get("dedup_key"):
                            matched_keys.add(str(item["dedup_key"]))
                        if item.get("id"):
                            matched_keys.add(str(item["id"]))
                    else:
                        remaining.append(item)
                state[bucket] = remaining
            for k in matched_keys:
                state["dismissed"][k] = {"at": now_ts}
            state["updated_at"] = datetime.fromtimestamp(now_ts, timezone.utc).isoformat()
            self.save_state(state)
        return True

    def snooze(self, key_or_id: str, *, minutes: int = 120, now_dt: datetime | None = None) -> bool:
        """Temporarily snooze a proactive suggestion for `minutes`."""
        target = str(key_or_id or "").strip()
        if not target:
            return False
        now_ts = (now_dt or datetime.now(timezone.utc)).timestamp()
        until_ts = now_ts + max(5, min(7 * 1440, int(minutes))) * 60.0
        with self._state_lock():
            state = self.load_state()
            matched_keys = {target}
            for bucket in ("active_items", "deferred_queue"):
                remaining = []
                for item in state.get(bucket) or []:
                    if not isinstance(item, dict):
                        continue
                    if item.get("id") == target or item.get("dedup_key") == target:
                        if item.get("dedup_key"):
                            matched_keys.add(str(item["dedup_key"]))
                        if item.get("id"):
                            matched_keys.add(str(item["id"]))
                    else:
                        remaining.append(item)
                state[bucket] = remaining
            for k in matched_keys:
                state["snoozed"][k] = {"until_ts": until_ts}
            state["updated_at"] = datetime.fromtimestamp(now_ts, timezone.utc).isoformat()
            self.save_state(state)
        return True

    def dismiss_item(self, key_or_id: str, *, now_dt: datetime | None = None) -> bool:
        """Public alias for `dismiss()` — permanently suppresses repeat suggestions for `key_or_id`."""
        return self.dismiss(key_or_id, now_dt=now_dt)

    def snooze_item(self, key_or_id: str, *, minutes: int = 120, now_dt: datetime | None = None) -> bool:
        """Public alias for `snooze()` — temporarily suppresses repeat suggestions for `minutes`."""
        return self.snooze(key_or_id, minutes=minutes, now_dt=now_dt)

    def clear_dismissed(self, key_or_id: str | None = None) -> None:
        with self._state_lock():
            state = self.load_state()
            if key_or_id:
                state["dismissed"].pop(str(key_or_id), None)
                state["snoozed"].pop(str(key_or_id), None)
            else:
                state["dismissed"] = {}
                state["snoozed"] = {}
            state["updated_at"] = datetime.now(timezone.utc).isoformat()
            self.save_state(state)

    # ---- 8 Local Zero-LLM Checks ----

    def check_hardware_thermal(
        self,
        *,
        now_iso: str,
        override: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """1. Hardware temperature (CPU/GPU/NVMe) & RAM/PSI pressure."""
        if isinstance(override, dict):
            temps = dict(override.get("temps") or {})
            mem = dict(override.get("memory") or {})
            for k in ("cpu_c", "gpu_c", "nvme_c"):
                if k in override and override[k] is not None:
                    temps[k] = override[k]
            for k in ("mem_available_mib", "psi_mem_some_avg10", "memory_pressure"):
                if k in override and override[k] is not None:
                    mem[k] = override[k]
        else:
            temps = _read_local_hwmon_temps()
            mem = _read_local_memory_pressure()

        notes: list[str] = []
        severity = "info"
        triggers: list[str] = []

        cpu_c = temps.get("cpu_c")
        if isinstance(cpu_c, (int, float)):
            if float(cpu_c) >= _CPU_CRIT_C:
                severity = "critical"
                notes.append(f"CPU sıcaklığı kritik düzeyde ({float(cpu_c):.0f} °C)")
                triggers.append("cpu_crit")
            elif float(cpu_c) >= _CPU_HIGH_C:
                if SEVERITY_RANK["high"] > SEVERITY_RANK[severity]:
                    severity = "high"
                notes.append(f"CPU sıcaklığı yüksek ({float(cpu_c):.0f} °C)")
                triggers.append("cpu_high")

        gpu_c = temps.get("gpu_c")
        if isinstance(gpu_c, (int, float)):
            if float(gpu_c) >= _GPU_CRIT_C:
                severity = "critical"
                notes.append(f"GPU sıcaklığı kritik düzeyde ({float(gpu_c):.0f} °C)")
                triggers.append("gpu_crit")
            elif float(gpu_c) >= _GPU_HIGH_C:
                if SEVERITY_RANK["high"] > SEVERITY_RANK[severity]:
                    severity = "high"
                notes.append(f"GPU sıcaklığı yüksek ({float(gpu_c):.0f} °C)")
                triggers.append("gpu_high")

        nvme_c = temps.get("nvme_c")
        if isinstance(nvme_c, (int, float)):
            if float(nvme_c) >= _NVME_CRIT_C:
                severity = "critical"
                notes.append(f"NVMe SSD sıcaklığı kritik düzeyde ({float(nvme_c):.0f} °C)")
                triggers.append("nvme_crit")
            elif float(nvme_c) >= _NVME_ATTN_C:
                if SEVERITY_RANK["attention"] > SEVERITY_RANK[severity]:
                    severity = "attention"
                notes.append(f"NVMe SSD sıcaklığı yüksek ({float(nvme_c):.0f} °C)")
                triggers.append("nvme_high")

        mem_avail = mem.get("mem_available_mib")
        psi_avg10 = mem.get("psi_mem_some_avg10")
        if (isinstance(mem_avail, (int, float)) and float(mem_avail) < min(_RAM_LOW_HIGH_MIB, 0.6 * low_memory_mib(mem.get("mem_total_mib")))) or (
            isinstance(psi_avg10, (int, float)) and float(psi_avg10) >= _PSI_HIGH_AVG10
        ):
            if SEVERITY_RANK["high"] > SEVERITY_RANK[severity]:
                severity = "high"
            detail_parts = []
            if isinstance(mem_avail, (int, float)):
                detail_parts.append(f"boş RAM {float(mem_avail):.0f} MiB")
            if isinstance(psi_avg10, (int, float)):
                detail_parts.append(f"PSI %{float(psi_avg10):.1f}")
            notes.append(f"Bellek baskısı yüksek ({', '.join(detail_parts)})")
            triggers.append("ram_high")
        elif (isinstance(mem_avail, (int, float)) and float(mem_avail) < low_memory_mib(mem.get("mem_total_mib"))) or (
            isinstance(psi_avg10, (int, float)) and float(psi_avg10) >= _PSI_ATTN_AVG10
        ):
            if SEVERITY_RANK["attention"] > SEVERITY_RANK[severity]:
                severity = "attention"
            detail_parts = []
            if isinstance(mem_avail, (int, float)):
                detail_parts.append(f"boş RAM {float(mem_avail):.0f} MiB")
            if isinstance(psi_avg10, (int, float)):
                detail_parts.append(f"PSI %{float(psi_avg10):.1f}")
            notes.append(f"Bellek baskısı artıyor ({', '.join(detail_parts)})")
            triggers.append("ram_attn")

        if not notes:
            return []

        title = (
            "Kritik donanım sıcaklığı uyarısı"
            if severity == "critical"
            else ("Yüksek donanım sıcaklığı veya kaynak baskısı" if severity == "high" else "Donanım ve bellek baskısı uyarısı")
        )
        suggestion = (
            "Ağır arka plan süreçlerini ve hava akışını/fan hızını kontrol et; gerekirse gereksiz tarayıcı sekmelerini kapat."
        )
        return [
            _build_item(
                category="hardware_thermal",
                severity=severity,
                title_tr=title,
                summary_tr="; ".join(notes) + ".",
                suggested_action_tr=suggestion,
                action_id="open_hardware_page",
                dedup_key=f"hw:{'+'.join(sorted(set(triggers)))}",
                created_at=now_iso,
            )
        ]

    def check_security_updates(
        self,
        *,
        now_iso: str,
        override: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """2. Verified security updates ONLY (never spam on ordinary package updates)."""
        confirmed_fixes: list[dict[str, Any]] = []
        active_crit: list[dict[str, Any]] = []
        active_high: list[dict[str, Any]] = []

        if isinstance(override, dict):
            if "pending_rows" in override:
                try:
                    from .agent import guardian as g_mod
                    fn = getattr(g_mod, "classify_pending_security_updates", None)
                    if callable(fn):
                        classified = fn(self.runtime_dir, list(override.get("pending_rows") or []))
                        confirmed_fixes = list(classified.get("confirmed_security_fixes") or [])
                except Exception:
                    pass
            if "confirmed_security_fixes" in override:
                confirmed_fixes = [x for x in (override.get("confirmed_security_fixes") or []) if isinstance(x, dict)]
            if "affected_critical" in override:
                active_crit = [x for x in (override.get("affected_critical") or []) if isinstance(x, dict)]
            if "affected_high" in override:
                active_high = [x for x in (override.get("affected_high") or []) if isinstance(x, dict)]
        else:
            # Read-only check against cached pending rows / cached vulnerability data (zero network)
            pending_rows: list[Any] = []
            for cand in (self.actions_dir / "pending_updates_cache.json", self.runtime_dir / "pending_updates_cache.json"):
                if cand.is_file():
                    try:
                        data = json.loads(cand.read_text(encoding="utf-8"))
                        if isinstance(data, list):
                            pending_rows = data
                        elif isinstance(data, dict) and isinstance(data.get("rows"), list):
                            pending_rows = data["rows"]
                        break
                    except (OSError, ValueError):
                        pass
            if pending_rows:
                try:
                    from .agent import guardian as g_mod
                    fn = getattr(g_mod, "classify_pending_security_updates", None)
                    if callable(fn):
                        classified = fn(self.runtime_dir, pending_rows)
                        confirmed_fixes = list(classified.get("confirmed_security_fixes") or [])
                except Exception:
                    pass

        if not confirmed_fixes and not active_crit and not active_high:
            return []

        pkg_names: list[str] = []
        issue_ids: list[str] = []
        severity = "attention"

        if active_crit:
            severity = "critical"
            for it in active_crit[:4]:
                p = str(it.get("package") or it.get("name") or "").strip()
                if p and p not in pkg_names:
                    pkg_names.append(p)
                for iss in (it.get("issues") or [])[:2]:
                    if str(iss) not in issue_ids:
                        issue_ids.append(str(iss))

        if active_high:
            if SEVERITY_RANK["high"] > SEVERITY_RANK[severity]:
                severity = "high"
            for it in active_high[:4]:
                p = str(it.get("package") or it.get("name") or "").strip()
                if p and p not in pkg_names:
                    pkg_names.append(p)
                for iss in (it.get("issues") or [])[:2]:
                    if str(iss) not in issue_ids:
                        issue_ids.append(str(iss))

        active_system_fixes = [f for f in confirmed_fixes if not f.get("is_standby_kernel")]
        for f in confirmed_fixes[:6]:
            p = str(f.get("name") or f.get("package") or "").strip()
            if p and p not in pkg_names:
                pkg_names.append(p)
            sev_raw = str(f.get("severity") or "").strip().lower()
            if sev_raw == "critical" and not f.get("is_standby_kernel"):
                severity = "critical"
            elif SEVERITY_RANK["high"] > SEVERITY_RANK[severity] and active_system_fixes:
                severity = "high"
            for iss in (f.get("issues") or [])[:2]:
                if str(iss) not in issue_ids:
                    issue_ids.append(str(iss))

        if not pkg_names:
            return []

        iss_part = f" ({', '.join(issue_ids[:3])})" if issue_ids else ""
        if severity == "critical":
            title = "Kritik güvenlik güncellemesi bekliyor"
        elif active_system_fixes or active_high:
            title = "Doğrulanmış güvenlik güncellemesi mevcut"
        else:
            title = "Yedek çekirdek için güvenlik güncellemesi mevcut"

        summary = f"Doğrulanmış güvenlik düzeltmesi bulunan paketler: {', '.join(pkg_names[:4])}{iss_part}."
        suggestion = (
            "Arch/CachyOS uyumu için kısmi güncelleme yerine onaylı tam sistem güncellemesini incele "
            "(otomatik paket kurulumu yapılmaz)."
        )
        dedup_token = ",".join(sorted(pkg_names[:6]))
        return [
            _build_item(
                category="security_updates",
                severity=severity,
                title_tr=title,
                summary_tr=summary,
                suggested_action_tr=suggestion,
                action_id="open_software_updates",
                dedup_key=f"sec:{dedup_token}",
                created_at=now_iso,
            )
        ]

    def check_storage_health(
        self,
        *,
        now_iso: str,
        override: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """3. Disk usage (`/` & `/home` >= 85%/92%) + NVMe/SMART summary via `ssd_health.py`."""
        if isinstance(override, dict) and "mounts" in override:
            mounts = [m for m in (override.get("mounts") or []) if isinstance(m, dict)]
        else:
            mounts = _read_disk_usage_mounts()

        smart_payload = (
            override.get("smart")
            if isinstance(override, dict) and "smart" in override
            else _load_cached_smart_payload(self.runtime_dir)
        )

        notes: list[str] = []
        triggers: list[str] = []
        severity = "info"

        for m in mounts:
            mp = str(m.get("mount") or "/")
            pct = m.get("used_pct")
            free_gib = m.get("free_gib")
            if not isinstance(pct, (int, float)):
                continue
            free_txt = f", {float(free_gib):.1f} GiB boş" if isinstance(free_gib, (int, float)) else ""
            if float(pct) >= _DISK_CRIT_PCT:
                severity = "critical"
                notes.append(f"`{mp}` bölümü kritik dolulukta (%{float(pct):.1f}{free_txt})")
                triggers.append(f"disk_crit:{mp}")
            elif float(pct) >= _DISK_HIGH_PCT:
                if SEVERITY_RANK["high"] > SEVERITY_RANK[severity]:
                    severity = "high"
                notes.append(f"`{mp}` bölümü dolmak üzere (%{float(pct):.1f}{free_txt})")
                triggers.append(f"disk_high:{mp}")

        if isinstance(smart_payload, dict) and smart_payload:
            try:
                from . import ssd_health
                eval_fn = getattr(ssd_health, "evaluate_smart_payload", None)
                if callable(eval_fn):
                    res = eval_fn(smart_payload)
                    st = str(res.get("status") or "")
                    if st == "critical":
                        severity = "critical"
                        notes.append(f"SSD/NVMe SMART kritik: {res.get('subtitle_tr') or 'kritik bulgu'}")
                        triggers.append("smart_crit")
                    elif st == "attention":
                        if SEVERITY_RANK["high"] > SEVERITY_RANK[severity]:
                            severity = "high"
                        notes.append(f"SSD/NVMe SMART dikkat gerektiriyor: {res.get('subtitle_tr') or res.get('wear_text_tr') or 'kontrol önerilir'}")
                        triggers.append("smart_attn")
            except Exception:
                pass

        if not notes:
            return []

        title = (
            "Kritik depolama alanı veya SSD sağlık uyarısı"
            if severity == "critical"
            else "Depolama alanı veya SSD sağlığı dikkat gerektiriyor"
        )
        suggestion = (
            "Büyük önbellek/arşiv dosyalarını gözden geçir; SMART uyarısı varsa önemli verilerini yedekle."
        )
        return [
            _build_item(
                category="storage_health",
                severity=severity,
                title_tr=title,
                summary_tr="; ".join(notes) + ".",
                suggested_action_tr=suggestion,
                action_id="open_health_security_page",
                dedup_key=f"storage:{'+'.join(sorted(set(triggers)))}",
                created_at=now_iso,
            )
        ]

    def check_interrupted_tasks(
        self,
        *,
        now_iso: str,
        now_ts: float,
        override: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """4. Resumable interrupted task checkpoints from `TaskContextStore` / `task_checkpoints`."""
        checkpoints: list[dict[str, Any]] = []
        if override is not None:
            checkpoints = [c for c in override if isinstance(c, dict)]
        else:
            db_candidates = [
                self.runtime_dir / "task-context.db",
                self.profile_root / "agent" / "task-context.db",
                self.actions_dir / "task-context.db",
                self.profile_root / "task-context.db",
            ]
            seen_cp_ids: set[str] = set()
            for db_path in db_candidates:
                if not db_path.is_file():
                    continue
                try:
                    from .agent import task_context as tc_mod
                    store_cls = getattr(tc_mod, "TaskContextStore", None)
                    if store_cls is not None:
                        store = store_cls(db_path)
                        list_fn = getattr(store, "list_resumable_checkpoints", None)
                        if callable(list_fn):
                            for cp in list_fn(limit=8):
                                cid = str(cp.get("checkpoint_id") or "")
                                if cid and cid not in seen_cp_ids:
                                    seen_cp_ids.add(cid)
                                    checkpoints.append(cp)
                except Exception:
                    # Fallback strictly read-only SQLite query
                    try:
                        with closing(connect_readonly(db_path, timeout=2.0)) as conn:
                            conn.row_factory = sqlite3.Row
                            rows = conn.execute(
                                "SELECT payload_json FROM task_checkpoints "
                                "WHERE status IN ('paused','interrupted','partial','failed','resumed') "
                                "ORDER BY updated_at DESC LIMIT 8"
                            ).fetchall()
                            for r in rows:
                                doc = json.loads(r["payload_json"] or "{}")
                                cid = str(doc.get("checkpoint_id") or "")
                                if isinstance(doc, dict) and cid and cid not in seen_cp_ids:
                                    seen_cp_ids.add(cid)
                                    checkpoints.append(doc)
                    except Exception:
                        continue

        # Keep recent (last 7 days) meaningful resumable checkpoints only
        try:
            from .agent.task_context import is_meaningful_interrupted_task
        except Exception:
            is_meaningful_interrupted_task = None  # type: ignore[assignment]

        recent: list[dict[str, Any]] = []
        cutoff = now_ts - 7 * 86400.0
        for cp in checkpoints:
            st = str(cp.get("status") or "").strip().lower()
            if st not in ("paused", "interrupted", "partial", "failed", "resumed"):
                continue
            upd = cp.get("updated_at")
            if isinstance(upd, (int, float)) and float(upd) < cutoff:
                continue
            goal = str(cp.get("goal") or "").strip()
            if not goal:
                continue
            if callable(is_meaningful_interrupted_task):
                if not is_meaningful_interrupted_task(
                    goal,
                    status=st,
                    completed_steps=cp.get("completed_steps"),
                    pending_steps=cp.get("pending_steps"),
                    verified_artifacts=cp.get("verified_artifacts"),
                    tool_records=cp.get("tool_records"),
                ):
                    continue
            recent.append(cp)

        if not recent:
            return []

        items: list[dict[str, Any]] = []
        for cp in recent[:5]:
            cp_id = str(cp.get("checkpoint_id") or cp.get("task_id") or hashlib.sha1(str(cp.get("goal")).encode("utf-8")).hexdigest()[:8])
            goal = str(cp.get("goal") or "Yarım kalan görev").strip()[:120]
            reason = str(cp.get("interruption_reason") or "").strip()
            reason_suffix = f" ({reason})" if reason else ""
            items.append(
                _build_item(
                    category="interrupted_tasks",
                    severity="attention",
                    title_tr=f"Yarım kalan görev: {goal[:64]}",
                    summary_tr=f"\"{goal}\" görevi kaldığı yerden devam ettirilebilir{reason_suffix}.",
                    suggested_action_tr="Sohbetten devam et veya görev kontrol noktasını incele (otomatik yeniden oynatma yapılmaz).",
                    action_id=f"resume_checkpoint:{cp_id}",
                    dedup_key=f"cp:{cp_id}",
                    created_at=now_iso,
                )
            )
        return items

    def check_failed_automations(
        self,
        *,
        now_iso: str,
        now_ts: float,
        override: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """5. Recently failed automation/routine runs (last 24h) from `AutomationStore`."""
        runs: list[dict[str, Any]] = []
        if override is not None:
            runs = [r for r in override if isinstance(r, dict)]
        else:
            db_candidates = [
                self.actions_dir / "tasks.sqlite3",
                self.runtime_dir / "tasks.sqlite3",
                self.profile_root / "tasks.sqlite3",
            ]
            for db_path in db_candidates:
                if not db_path.is_file():
                    continue
                try:
                    from .agent import automation as auto_mod
                    store_cls = getattr(auto_mod, "AutomationStore", None)
                    if store_cls is not None:
                        store = store_cls(db_path)
                        list_runs_fn = getattr(store, "list_runs", None)
                        if callable(list_runs_fn):
                            runs = list_runs_fn(limit=25)
                            break
                except Exception:
                    continue

        if not runs:
            return []

        cutoff = now_ts - 24 * 3600.0
        # Inspect latest run per task_id so already-recovered tasks do not trigger false alerts
        latest_by_task: dict[str, dict[str, Any]] = {}
        for r in runs:
            tid = str(r.get("task_id") or r.get("run_id") or "")
            if not tid:
                continue
            if tid not in latest_by_task:
                latest_by_task[tid] = r

        failed: list[dict[str, Any]] = []
        for tid, r in latest_by_task.items():
            st = str(r.get("status") or "").strip().lower()
            if st not in ("failed", "error"):
                continue
            ts = _parse_iso_ts(r.get("finished_at") or r.get("started_at"))
            if ts is not None and ts < cutoff:
                continue
            failed.append(r)

        if not failed:
            return []

        items: list[dict[str, Any]] = []
        for r in failed[:5]:
            tid = str(r.get("task_id") or r.get("run_id") or "auto")
            title = str(r.get("task_title") or r.get("title") or "Zamanlanmış otomasyon").strip()[:80]
            err = str(r.get("error") or r.get("summary") or "Hata ayrıntısı kaydedilmedi").strip()[:140]
            items.append(
                _build_item(
                    category="failed_automations",
                    severity="high" if len(failed) >= 2 else "attention",
                    title_tr=f"Başarısız otomasyon: {title}",
                    summary_tr=f"{title} son çalışmasında başarısız oldu: {err}.",
                    suggested_action_tr="Otomasyonlar sayfasından çalışma günlüğünü inceleyip yeniden deneyebilirsin.",
                    action_id=f"open_automation_run:{tid}",
                    dedup_key=f"auto_fail:{tid}:{r.get('run_id') or ''}",
                    created_at=now_iso,
                )
            )
        return items

    def check_useful_lessons(
        self,
        *,
        now_iso: str,
        now_ts: float,
        override: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """6. Useful learned methods from `learning/store.py` (low-frequency, non-intrusive)."""
        lessons: list[dict[str, Any]] = []
        if override is not None:
            lessons = [l for l in override if isinstance(l, dict)]
        else:
            db_candidates = [
                self.profile_root / "learning" / "learning.sqlite3",
                self.runtime_dir / "learning" / "learning.sqlite3",
                self.runtime_dir / "learning.sqlite3",
            ]
            for db_path in db_candidates:
                if not db_path.is_file():
                    continue
                try:
                    from .learning import store as learn_mod
                    store_cls = getattr(learn_mod, "LearningStore", None)
                    if store_cls is not None:
                        ls = store_cls(db_path)
                        try:
                            list_fn = getattr(ls, "list_lessons", None)
                            if callable(list_fn):
                                lessons = list_fn(status="active", limit=20)
                        finally:
                            close_fn = getattr(ls, "close", None)
                            if callable(close_fn):
                                close_fn()
                        break
                except Exception:
                    continue

        if not lessons:
            return []

        # Pick at most ONE genuinely high-confidence, recent (14 days) useful lesson so it never nags
        cutoff = now_ts - 14 * 86400.0
        best: dict[str, Any] | None = None
        best_score = -1.0
        for les in lessons:
            if str(les.get("status") or "active") != "active":
                continue
            conf = float(les.get("confidence") if les.get("confidence") is not None else 0.0)
            use_cnt = int(les.get("use_count") or 0)
            utility = float(les.get("measured_utility") or 0.0)
            tier = str(les.get("trust_tier") or "")
            upd = les.get("updated_at")
            if isinstance(upd, (int, float)) and float(upd) < cutoff:
                continue
            qualifies = (conf >= 0.78 and (use_cnt >= 2 or utility > 0.0 or tier == "user_confirmed"))
            if not qualifies:
                continue
            score = conf + (0.2 if tier == "user_confirmed" else 0.0) + min(0.3, use_cnt * 0.05) + max(0.0, utility * 0.2)
            if score > best_score:
                best_score = score
                best = les

        if best is None:
            return []

        lid = str(best.get("id") or hashlib.sha1(str(best.get("title_tr") or "").encode("utf-8")).hexdigest()[:10])
        title = str(best.get("title_tr") or "Faydalı yöntem").strip()[:80]
        body = str(best.get("lesson_tr") or "").strip()[:180]
        return [
            _build_item(
                category="useful_lessons",
                severity="info",
                title_tr=f"Öğrenilen faydalı yöntem: {title}",
                summary_tr=body or "Sık kullanılan iş akışında doğrulanan bir yöntem hazır.",
                suggested_action_tr="Öğrenme Merkezi'nden sabitleyebilir veya istemiyorsan kapatabilirsin.",
                action_id=f"open_learning_lesson:{lid}",
                dedup_key=f"lesson:{lid}",
                created_at=now_iso,
            )
        ]

    def check_upcoming_reminders(
        self,
        *,
        now_dt: datetime,
        now_iso: str,
        horizon_hours: float = 2.0,
        override: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """7. Upcoming reminders/scheduled tasks within the next 2 hours."""
        tasks: list[dict[str, Any]] = []
        if override is not None:
            tasks = [t for t in override if isinstance(t, dict)]
        else:
            db_candidates = [
                self.actions_dir / "tasks.sqlite3",
                self.runtime_dir / "tasks.sqlite3",
                self.profile_root / "tasks.sqlite3",
            ]
            for db_path in db_candidates:
                if not db_path.is_file():
                    continue
                try:
                    from .agent import automation as auto_mod
                    store_cls = getattr(auto_mod, "AutomationStore", None)
                    if store_cls is not None:
                        store = store_cls(db_path)
                        list_fn = getattr(store, "list_tasks", None)
                        if callable(list_fn):
                            tasks = list_fn(limit=100)
                            break
                except Exception:
                    continue

        if not tasks:
            return []

        now_utc = now_dt.astimezone(timezone.utc) if now_dt.tzinfo else now_dt.replace(tzinfo=ISTANBUL_TZ).astimezone(timezone.utc)
        horizon = now_utc + timedelta(hours=horizon_hours)
        items: list[dict[str, Any]] = []
        for t in tasks:
            if t.get("enabled") is False:
                continue
            st = str(t.get("status") or "active").strip().lower()
            if st in ("completed", "done", "cancelled", "expired", "paused"):
                continue
            nxt_raw = str(t.get("next_run_at") or t.get("due_iso") or "").strip()
            if not nxt_raw:
                continue
            try:
                dt = datetime.fromisoformat(nxt_raw.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=ISTANBUL_TZ)
                dt_utc = dt.astimezone(timezone.utc)
            except ValueError:
                continue
            if not (now_utc < dt_utc <= horizon):
                continue
            mins_left = max(1, int(round((dt_utc - now_utc).total_seconds() / 60.0)))
            local_hhmm = dt_utc.astimezone(ISTANBUL_TZ).strftime("%H:%M")
            tid = str(t.get("id") or hashlib.sha1(f"{t.get('title')}|{nxt_raw}".encode("utf-8")).hexdigest()[:8])
            title = str(t.get("title") or "Hatırlatma").strip()[:80]
            items.append(
                _build_item(
                    category="upcoming_reminders",
                    severity="attention",
                    title_tr=f"Yaklaşan hatırlatma ({local_hhmm}): {title}",
                    summary_tr=f"Saat {local_hhmm} için \"{title}\" hatırlatmasına yaklaşık {mins_left} dakika kaldı.",
                    suggested_action_tr="Otomasyonlar ekranından ayrıntıları görebilir veya erteleyebilirsin.",
                    action_id=f"open_automation_task:{tid}",
                    dedup_key=f"rem:{tid}:{dt_utc.strftime('%Y%m%d%H%M')}",
                    created_at=now_iso,
                )
            )
        return items[:5]

    def check_game_deferred_jobs(
        self,
        *,
        now_iso: str,
        workload: dict[str, Any],
        override: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """8. Jobs deferred during gaming — report ONLY after gaming AND post-game cooldown have ended."""
        if bool(workload.get("gaming")) or bool(workload.get("cooldown_active")):
            return []

        jobs = (
            [j for j in override if isinstance(j, dict)]
            if override is not None
            else _read_deferred_game_jobs(self.runtime_dir)
        )
        if not jobs:
            return []

        names = [
            str(j.get("title_tr") or j.get("title") or j.get("label") or j.get("category") or "Arka plan işi").strip()
            for j in jobs[:5]
        ]
        count = len(jobs)
        dedup_sig = ",".join(sorted(str(j.get("id") or j.get("category") or n) for j, n in zip(jobs, names)))
        return [
            _build_item(
                category="game_deferred_jobs",
                severity="attention",
                title_tr=f"Oyun sırasında ertelenen {count} görev hazır",
                summary_tr=f"Oyun oturumu sonrası sakinleşen işler: {', '.join(names[:3])}" + (f" (+{count - 3})" if count > 3 else "") + ".",
                suggested_action_tr="Uygun olduğunda ertelenen görevleri çalıştırabilir veya iptal edebilirsin.",
                action_id="open_automation_deferred",
                dedup_key=f"game_def:{hashlib.sha256(dedup_sig.encode('utf-8')).hexdigest()[:10]}",
                created_at=now_iso,
                merged_count=count,
            )
        ]

    def check_memory_pressure(
        self,
        *,
        now_iso: str,
        override: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """9. Genuine Linux RAM pressure based strictly on `MemAvailable` and PSI (never page cache)."""
        if isinstance(override, dict):
            if not override:
                return []
            mem = dict(override)
        else:
            mem = _read_local_memory_pressure()

        mem_avail = mem.get("mem_available_mib")
        mem_total = mem.get("mem_total_mib")
        mem_avail_pct = mem.get("mem_available_pct")
        if (
            mem_avail_pct is None
            and isinstance(mem_total, (int, float))
            and float(mem_total) > 0
            and isinstance(mem_avail, (int, float))
        ):
            mem_avail_pct = round((float(mem_avail) / float(mem_total)) * 100.0, 1)
        psi_avg10 = mem.get("psi_mem_some_avg10")

        # File cache (`Cached`, `Buffers`, `SReclaimable`) is reclaimable on Linux; never treat low
        # `MemFree` + high `Cached` as memory pressure when `MemAvailable` is healthy.
        has_avail = isinstance(mem_avail, (int, float))
        has_psi = isinstance(psi_avg10, (int, float))
        if not has_avail and not has_psi:
            return []

        severity = ""
        trigger = ""
        if (
            (has_avail and float(mem_avail) < 512.0 and (not has_psi or float(psi_avg10) >= _PSI_HIGH_AVG10))
            or (has_avail and float(mem_avail) < 768.0 and has_psi and float(psi_avg10) >= 40.0)
        ):
            severity = "critical"
            trigger = "mem_crit"
        elif (
            (has_avail and float(mem_avail) < min(_RAM_LOW_HIGH_MIB, 0.6 * low_memory_mib(mem.get("mem_total_mib"))))
            or (
                isinstance(mem_avail_pct, (int, float))
                and float(mem_avail_pct) < 8.0
                and has_avail
                and float(mem_avail) < 2048.0
            )
            or (has_psi and float(psi_avg10) >= _PSI_HIGH_AVG10)
        ):
            severity = "high"
            trigger = "mem_high"
        elif (
            (has_avail and float(mem_avail) < low_memory_mib(mem.get("mem_total_mib")))
            or (
                isinstance(mem_avail_pct, (int, float))
                and float(mem_avail_pct) < 15.0
                and has_avail
                and float(mem_avail) < 4096.0
            )
            or (has_psi and float(psi_avg10) >= _PSI_ATTN_AVG10)
        ):
            severity = "attention"
            trigger = "mem_attn"

        if not severity:
            return []

        detail_parts: list[str] = []
        if has_avail:
            if float(mem_avail) >= 1024.0:
                detail_parts.append(f"kullanılabilir bellek {float(mem_avail) / 1024.0:.1f} GiB")
            else:
                detail_parts.append(f"kullanılabilir bellek {float(mem_avail):.0f} MiB")
        if isinstance(mem_avail_pct, (int, float)):
            detail_parts.append(f"toplamın %{float(mem_avail_pct):.0f}'i")
        if has_psi and float(psi_avg10) > 0.0:
            detail_parts.append(f"bellek baskısı PSI %{float(psi_avg10):.1f}")

        title = (
            "Kritik bellek baskısı tespit edildi"
            if severity == "critical"
            else ("Gerçek bellek baskısı yüksek" if severity == "high" else "Kullanılabilir bellek azalıyor")
        )
        return [
            _build_item(
                category="memory_pressure",
                severity=severity,
                title_tr=title,
                summary_tr=f"Gerçek kullanılabilir bellek (MemAvailable) düşük: {', '.join(detail_parts)}.",
                suggested_action_tr="En çok RAM kullanan süreçleri ve açık tarayıcı sekmelerini inceleyebilirsin.",
                action_id="open_hardware_page",
                dedup_key=f"mem:{trigger}",
                created_at=now_iso,
            )
        ]

    @staticmethod
    def _error_tokens(text: str) -> set[str]:
        folded = str(text or "").replace("İ", "i").replace("I", "ı").casefold().replace("i\u0307", "i")
        stop = {
            "hata", "hatası", "sorun", "sorunu", "çözüm", "için", "olan", "veya",
            "olarak", "nedeniyle", "tekrar", "error", "failed", "failure", "with", "from",
        }
        return {
            tok[:6]
            for tok in re.findall(r"[0-9a-zçğıöşü_.-]{4,}", folded)
            if tok not in stop
        }

    def check_recurring_solved_error(
        self,
        *,
        now_iso: str,
        now_ts: float,
        override: dict[str, Any] | list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """10. Previously solved error has recurred recently (matches recent failures to learned fixes)."""
        direct_matches: list[dict[str, Any]] = []
        recent_errors: list[dict[str, Any]] = []
        solved_lessons: list[dict[str, Any]] = []

        if isinstance(override, list):
            direct_matches = [m for m in override if isinstance(m, dict)]
        elif isinstance(override, dict):
            if not override:
                return []
            if isinstance(override.get("matches"), list):
                direct_matches = [m for m in override["matches"] if isinstance(m, dict)]
            recent_errors = [e for e in (override.get("recent_errors") or []) if isinstance(e, dict)]
            solved_lessons = [l for l in (override.get("solved_lessons") or []) if isinstance(l, dict)]
        else:
            cutoff_48h = now_ts - 48 * 3600.0
            # Read solved error/strategy lessons + recent failed episodes from local learning.sqlite3
            learn_candidates = [
                self.profile_root / "learning" / "learning.sqlite3",
                self.runtime_dir / "learning" / "learning.sqlite3",
                self.runtime_dir / "learning.sqlite3",
            ]
            for db_path in learn_candidates:
                if not db_path.is_file():
                    continue
                try:
                    with closing(connect_readonly(db_path, timeout=2.0)) as conn:
                        conn.row_factory = sqlite3.Row
                        l_rows = conn.execute(
                            "SELECT id, kind, scope_key, title_tr, lesson_tr, alternative_tr, alpha, beta "
                            "FROM learned_lessons "
                            "WHERE status = 'active' AND kind IN ('tool_error', 'alternative_strategy', 'working_method') "
                            "ORDER BY updated_at DESC LIMIT 60"
                        ).fetchall()
                        for r in l_rows:
                            solved_lessons.append(dict(r))

                        ep_rows = conn.execute(
                            "SELECT id, goal_signature, tool_chain_json, superseded_failures_json, outcome_class, created_at "
                            "FROM learning_episodes "
                            "WHERE created_at >= ? AND outcome_class IN ('failure', 'failed', 'partial', 'error') "
                            "ORDER BY created_at DESC LIMIT 30",
                            (cutoff_48h,),
                        ).fetchall()
                        for r in ep_rows:
                            fails_raw = str(r["superseded_failures_json"] or "[]")
                            tools_raw = str(r["tool_chain_json"] or "[]")
                            recent_errors.append({
                                "id": str(r["id"] or ""),
                                "scope_key": str(r["goal_signature"] or ""),
                                "error_text": f"{r['goal_signature'] or ''} {fails_raw} {tools_raw}",
                                "label": str(r["goal_signature"] or "Tekrarlayan hata"),
                                "created_at": float(r["created_at"] or now_ts),
                            })
                    break
                except Exception:
                    continue

            # Also inspect recent failed automation runs (last 48h) against solved lessons
            if solved_lessons:
                for db_path in (
                    self.actions_dir / "tasks.sqlite3",
                    self.runtime_dir / "tasks.sqlite3",
                    self.profile_root / "tasks.sqlite3",
                ):
                    if not db_path.is_file():
                        continue
                    try:
                        from .agent import automation as auto_mod
                        store_cls = getattr(auto_mod, "AutomationStore", None)
                        if store_cls is not None:
                            for run in store_cls(db_path).list_runs(limit=20):
                                if str(run.get("status") or "").lower() not in ("failed", "error"):
                                    continue
                                ts = _parse_iso_ts(run.get("finished_at") or run.get("started_at"))
                                if ts is not None and ts < cutoff_48h:
                                    continue
                                err_txt = str(run.get("error") or run.get("summary") or "").strip()
                                if err_txt:
                                    recent_errors.append({
                                        "id": str(run.get("run_id") or run.get("task_id") or ""),
                                        "scope_key": str(run.get("task_title") or ""),
                                        "error_text": f"{run.get('task_title') or ''} {err_txt}",
                                        "label": str(run.get("task_title") or err_txt[:60]),
                                        "created_at": ts or now_ts,
                                    })
                        break
                    except Exception:
                        continue

        items: list[dict[str, Any]] = []
        seen_sigs: set[str] = set()

        for m in direct_matches[:4]:
            err_label = str(m.get("error_title") or m.get("error") or m.get("title_tr") or "Bilinen hata").strip()[:80]
            fix_txt = str(m.get("solution_tr") or m.get("lesson_tr") or m.get("alternative_tr") or "").strip()[:180]
            if not err_label or not fix_txt:
                continue
            occ = max(1, int(m.get("occurrences") or 1))
            lid = str(m.get("lesson_id") or m.get("id") or hashlib.sha1(err_label.encode("utf-8")).hexdigest()[:10])
            sig = f"rec_err:{lid}"
            if sig in seen_sigs:
                continue
            seen_sigs.add(sig)
            items.append(
                _build_item(
                    category="recurring_solved_error",
                    severity="high" if occ >= 2 else "attention",
                    title_tr=f"Önceden çözülen hata tekrarladı: {err_label}",
                    summary_tr=f"Bu hata yeniden görüldü. Daha önce işe yarayan çözüm: {fix_txt}",
                    suggested_action_tr="Kayıtlı çözümü incele ve uygun görürsen uygula.",
                    action_id=f"open_learning_lesson:{lid}",
                    dedup_key=sig,
                    created_at=now_iso,
                    merged_count=occ,
                )
            )

        if not items and recent_errors and solved_lessons:
            for les in solved_lessons:
                lid = str(les.get("id") or "")
                l_scope = str(les.get("scope_key") or "").strip().lower()
                l_title = str(les.get("title_tr") or "").strip()
                l_fix = str(les.get("alternative_tr") or les.get("lesson_tr") or "").strip()
                if not l_fix:
                    continue
                l_tokens = self._error_tokens(f"{l_scope} {l_title} {les.get('lesson_tr') or ''}")
                if len(l_tokens) < 2 and not l_scope:
                    continue
                matched_errs: list[dict[str, Any]] = []
                for err in recent_errors:
                    e_scope = str(err.get("scope_key") or "").strip().lower()
                    e_tokens = self._error_tokens(f"{e_scope} {err.get('error_text') or ''}")
                    scope_hit = bool(l_scope and e_scope and (l_scope in e_scope or e_scope in l_scope))
                    overlap = len(l_tokens & e_tokens)
                    if scope_hit or overlap >= 2:
                        matched_errs.append(err)
                if not matched_errs:
                    continue
                sig = f"rec_err:{lid or hashlib.sha1(l_title.encode('utf-8')).hexdigest()[:10]}"
                if sig in seen_sigs:
                    continue
                seen_sigs.add(sig)
                err_name = str(matched_errs[0].get("label") or l_title or "Tekrarlayan hata").strip()[:80]
                items.append(
                    _build_item(
                        category="recurring_solved_error",
                        severity="high" if len(matched_errs) >= 2 else "attention",
                        title_tr=f"Önceden çözülen hata tekrarladı: {err_name}",
                        summary_tr=f"Son 48 saatte {len(matched_errs)} kez tekrarladı. Kayıtlı çözüm: {l_fix[:180]}",
                        suggested_action_tr="Öğrenme Merkezi'ndeki kayıtlı çözümü incele ve uygun görürsen uygula.",
                        action_id=f"open_learning_lesson:{lid}",
                        dedup_key=sig,
                        created_at=now_iso,
                        merged_count=len(matched_errs),
                    )
                )
                if len(items) >= 3:
                    break

        return items

    def check_automation_opportunity(
        self,
        *,
        now_iso: str,
        now_ts: float,
        override: list[dict[str, Any]] | dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """11. Repeated routine task suitable for user-approved automation (never auto-creates)."""
        candidates: list[dict[str, Any]] = []
        existing_auto_titles: list[str] = []

        if isinstance(override, list):
            candidates = [c for c in override if isinstance(c, dict)]
        elif isinstance(override, dict):
            if not override:
                return []
            candidates = [c for c in (override.get("candidates") or []) if isinstance(c, dict)]
            existing_auto_titles = [str(t) for t in (override.get("existing_automations") or []) if t]
        else:
            cutoff_30d = now_ts - 30 * 86400.0
            # Collect existing active automation titles so already-automated routines are skipped
            for db_path in (
                self.actions_dir / "tasks.sqlite3",
                self.runtime_dir / "tasks.sqlite3",
                self.profile_root / "tasks.sqlite3",
            ):
                if not db_path.is_file():
                    continue
                try:
                    from .agent import automation as auto_mod
                    store_cls = getattr(auto_mod, "AutomationStore", None)
                    if store_cls is not None:
                        for t in store_cls(db_path).list_tasks(limit=100):
                            if t.get("enabled") and str(t.get("status") or "") not in ("cancelled", "completed"):
                                existing_auto_titles.append(
                                    f"{t.get('title') or ''} {t.get('description') or ''}"
                                )
                    break
                except Exception:
                    continue

            # Group successful repeated episodes in learning.sqlite3 by goal_signature
            for db_path in (
                self.profile_root / "learning" / "learning.sqlite3",
                self.runtime_dir / "learning" / "learning.sqlite3",
                self.runtime_dir / "learning.sqlite3",
            ):
                if not db_path.is_file():
                    continue
                try:
                    with closing(connect_readonly(db_path, timeout=2.0)) as conn:
                        conn.row_factory = sqlite3.Row
                        rows = conn.execute(
                            "SELECT goal_signature, created_at FROM learning_episodes "
                            "WHERE created_at >= ? AND verified = 1 AND outcome_class IN ('first_attempt_success', 'recovered_success', 'completed', 'success') "
                            "ORDER BY created_at DESC LIMIT 300",
                            (cutoff_30d,),
                        ).fetchall()
                    grouped: dict[str, dict[str, Any]] = {}
                    for r in rows:
                        gs = " ".join(str(r["goal_signature"] or "").strip().split())
                        if len(gs) < 6:
                            continue
                        key = gs.casefold()
                        bucket = grouped.setdefault(key, {"goal_signature": gs, "count": 0, "days": set()})
                        bucket["count"] += 1
                        ts_val = float(r["created_at"] or 0.0)
                        if ts_val > 0:
                            day_str = datetime.fromtimestamp(ts_val, ISTANBUL_TZ).strftime("%Y-%m-%d")
                            bucket["days"].add(day_str)
                    for b in grouped.values():
                        if b["count"] >= 3 and len(b["days"]) >= 2:
                            candidates.append({
                                "goal_signature": b["goal_signature"],
                                "count": b["count"],
                                "distinct_days": len(b["days"]),
                            })
                    break
                except Exception:
                    continue

        if not candidates:
            return []

        try:
            from .agent.task_context import is_meaningful_interrupted_task
        except Exception:
            is_meaningful_interrupted_task = None  # type: ignore[assignment]

        existing_token_sets = [self._error_tokens(t) for t in existing_auto_titles if t]
        items: list[dict[str, Any]] = []
        candidates.sort(key=lambda c: (-int(c.get("count") or 0), -int(c.get("distinct_days") or 0)))

        for cand in candidates:
            if cand.get("already_automated"):
                continue
            goal = str(cand.get("title_tr") or cand.get("goal_signature") or cand.get("goal") or "").strip()[:100]
            if not goal:
                continue
            count = int(cand.get("count") or 0)
            distinct_days = int(cand.get("distinct_days") or 1)
            if count < 3:
                continue
            if callable(is_meaningful_interrupted_task) and not is_meaningful_interrupted_task(goal):
                continue
            g_tokens = self._error_tokens(goal)
            if g_tokens and any(
                len(g_tokens & et) >= max(2, min(len(g_tokens), len(et)))
                for et in existing_token_sets
                if et
            ):
                continue
            sig = hashlib.sha256(goal.casefold().encode("utf-8")).hexdigest()[:10]
            day_note = f" ({distinct_days} farklı günde)" if distinct_days >= 2 else ""
            items.append(
                _build_item(
                    category="automation_opportunity",
                    severity="attention",
                    title_tr=f"Otomasyona uygun tekrarlı işlem: {goal[:56]}",
                    summary_tr=f"\"{goal}\" işlemini yakın zamanda {count} kez{day_note} tekrarladın; zamanlanmış görev yapılabilir.",
                    suggested_action_tr="İstersen Otomasyonlar ekranından bu işlem için takvim oluşturabilirsin (izinsiz eklenmez).",
                    action_id=f"suggest_automation:{sig}",
                    dedup_key=f"auto_opp:{sig}",
                    created_at=now_iso,
                    merged_count=count,
                )
            )
            if len(items) >= 2:
                break

        return items

    # ---- Merging & Orchestration ----

    @staticmethod
    def _merge_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Deduplicate exact `dedup_key` entries and merge multiple items of the same category into one card."""
        # Step 1: exact dedup_key collapse (keep highest severity)
        by_key: dict[str, dict[str, Any]] = {}
        for item in items:
            dk = str(item.get("dedup_key") or item.get("id") or "")
            if dk not in by_key:
                by_key[dk] = dict(item)
            else:
                prev = by_key[dk]
                if SEVERITY_RANK.get(item["severity"], 0) > SEVERITY_RANK.get(prev["severity"], 0):
                    merged_c = int(prev.get("merged_count") or 1) + int(item.get("merged_count") or 1)
                    by_key[dk] = dict(item, merged_count=merged_c)
                else:
                    prev["merged_count"] = int(prev.get("merged_count") or 1) + int(item.get("merged_count") or 1)

        # Step 2: group by category so multiple alerts in the same category merge into a single summary card
        by_cat: dict[str, list[dict[str, Any]]] = {}
        for item in by_key.values():
            by_cat.setdefault(str(item["category"]), []).append(item)

        merged_list: list[dict[str, Any]] = []
        for cat, group in by_cat.items():
            if len(group) == 1:
                merged_list.append(group[0])
                continue
            group.sort(key=lambda x: SEVERITY_RANK.get(x["severity"], 0), reverse=True)
            top = group[0]
            total_count = sum(int(x.get("merged_count") or 1) for x in group)
            cat_label = PROACTIVE_CATEGORY_LABELS_TR.get(cat, cat)
            sub_summaries = [str(x.get("title_tr") or x.get("summary_tr") or "").strip() for x in group[:3]]
            extra = f" ve {len(group) - 3} öğe daha" if len(group) > 3 else ""
            combined_key = f"{cat}:merged:" + hashlib.sha256(
                "|".join(sorted(str(x.get("dedup_key") or "") for x in group)).encode("utf-8")
            ).hexdigest()[:10]
            merged_list.append(
                _build_item(
                    category=cat,
                    severity=top["severity"],
                    title_tr=f"{cat_label} ({total_count} bildirim birleştirildi)",
                    summary_tr="; ".join(sub_summaries) + extra + ".",
                    suggested_action_tr=top.get("suggested_action_tr") or "İlgili ekranı açıp ayrıntıları inceleyebilirsin.",
                    action_id=top.get("action_id") or f"open_{cat}",
                    dedup_key=combined_key,
                    created_at=top.get("created_at") or "",
                    merged_count=total_count,
                )
            )

        merged_list.sort(key=lambda x: (-SEVERITY_RANK.get(x["severity"], 0), x["category"]))
        return merged_list

    def evaluate_and_dispatch(
        self,
        prefs: dict[str, Any] | None = None,
        *,
        now_dt: datetime | None = None,
        force: bool = False,
        dispatch_notify: bool = False,
        notifier: Callable[[str, str, str], Any] | None = None,
        overrides: dict[str, Any] | None = None,
        still_enabled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Run enabled local checks, deduplicate/merge, enforce quiet hours & game mode, and persist state."""
        cfg = normalize_proactive_prefs(prefs)
        ov = overrides if isinstance(overrides, dict) else {}
        now_local = (now_dt or datetime.now(ISTANBUL_TZ)).astimezone(ISTANBUL_TZ)
        now_utc = now_local.astimezone(timezone.utc)
        now_ts = now_utc.timestamp()
        now_iso = now_utc.isoformat()

        if not cfg["enabled"] and not force:
            return {
                "enabled": False,
                "items": [],
                "dispatched": [],
                "deferred": [],
                "suppressed": [],
                "quiet_hours_active": False,
                "game_mode_active": False,
                "notified": False,
                "daily_non_critical_count": 0,
                "daily_non_critical_limit": int(cfg["daily_non_critical_limit"]),
                "daily_limit_reached": False,
                "reason_tr": "Proaktif kişisel asistan kapalı (kullanıcı onayı olmadan etkinleştirilmez).",
                "evaluated_at": now_iso,
            }

        workload = dict(ov["workload"]) if isinstance(ov.get("workload"), dict) else _read_workload_snapshot()
        if "game_active" in ov:
            workload["gaming"] = bool(ov["game_active"])
        game_active = bool(workload.get("gaming"))
        quiet_active = bool(
            cfg["quiet_hours_enabled"]
            and is_in_quiet_hours(now_local, cfg["quiet_hours_start"], cfg["quiet_hours_end"])
        )

        # 1. Run enabled local checks (ZERO LLM calls)
        cats = cfg["categories"]
        raw_items: list[dict[str, Any]] = []
        if cats.get("hardware_thermal", True):
            raw_items.extend(self.check_hardware_thermal(now_iso=now_iso, override=ov.get("hardware_thermal")))
        if cats.get("memory_pressure", True):
            raw_items.extend(self.check_memory_pressure(now_iso=now_iso, override=ov.get("memory_pressure")))
        if cats.get("recurring_solved_error", True):
            raw_items.extend(self.check_recurring_solved_error(now_iso=now_iso, now_ts=now_ts, override=ov.get("recurring_solved_error")))
        if cats.get("security_updates", True):
            raw_items.extend(self.check_security_updates(now_iso=now_iso, override=ov.get("security_updates")))
        if cats.get("storage_health", True):
            raw_items.extend(self.check_storage_health(now_iso=now_iso, override=ov.get("storage_health")))
        if cats.get("interrupted_tasks", True):
            raw_items.extend(self.check_interrupted_tasks(now_iso=now_iso, now_ts=now_ts, override=ov.get("interrupted_tasks")))
        if cats.get("failed_automations", True):
            raw_items.extend(self.check_failed_automations(now_iso=now_iso, now_ts=now_ts, override=ov.get("failed_automations")))
        if cats.get("automation_opportunity", True):
            raw_items.extend(self.check_automation_opportunity(now_iso=now_iso, now_ts=now_ts, override=ov.get("automation_opportunity")))
        if cats.get("useful_lessons", True):
            raw_items.extend(self.check_useful_lessons(now_iso=now_iso, now_ts=now_ts, override=ov.get("useful_lessons")))
        if cats.get("upcoming_reminders", True):
            raw_items.extend(self.check_upcoming_reminders(now_dt=now_local, now_iso=now_iso, override=ov.get("upcoming_reminders")))
        if cats.get("game_deferred_jobs", True):
            raw_items.extend(self.check_game_deferred_jobs(now_iso=now_iso, workload=workload, override=ov.get("game_deferred_jobs")))
        if isinstance(ov.get("extra_items"), list):
            for extra in ov["extra_items"]:
                if isinstance(extra, dict) and cats.get(str(extra.get("category") or ""), True):
                    raw_items.append(
                        _build_item(
                            category=str(extra.get("category") or "hardware_thermal"),
                            severity=str(extra.get("severity") or "attention"),
                            title_tr=str(extra.get("title_tr") or "Proaktif öneri"),
                            summary_tr=str(extra.get("summary_tr") or ""),
                            suggested_action_tr=str(extra.get("suggested_action_tr") or ""),
                            action_id=str(extra.get("action_id") or ""),
                            dedup_key=str(extra.get("dedup_key") or extra.get("id") or "extra"),
                            created_at=str(extra.get("created_at") or now_iso),
                        )
                    )

        with self._state_lock():
            if still_enabled is not None and not still_enabled():
                return {"items": [], "dispatched": [], "notified": False}
            state = self.load_state()
            dispatched_log: dict[str, Any] = dict(state.get("dispatched_log") or {})
            dismissed_map: dict[str, Any] = dict(state.get("dismissed") or {})
            snoozed_map: dict[str, Any] = dict(state.get("snoozed") or {})
            daily_counts_raw = state.get("daily_non_critical_counts")
            daily_counts: dict[str, int] = (
                {str(k): int(v) for k, v in daily_counts_raw.items() if isinstance(v, (int, float))}
                if isinstance(daily_counts_raw, dict)
                else {}
            )
            today_key = now_local.strftime("%Y-%m-%d")
            # Keep only today's counter to prevent unbounded growth
            today_nc_count = int(daily_counts.get(today_key, 0))
            daily_limit = int(cfg["daily_non_critical_limit"])

            # Expire old snoozes
            snoozed_map = {
                k: v for k, v in snoozed_map.items()
                if isinstance(v, dict) and float(v.get("until_ts") or 0.0) > now_ts
            }

            merged_candidates = self._merge_items(raw_items)

            min_rank = SEVERITY_RANK.get(cfg["min_severity"], 1)
            cooldown_s = float(cfg["cooldown_minutes"]) * 60.0

            dispatched: list[dict[str, Any]] = []
            deferred: list[dict[str, Any]] = []
            suppressed: list[dict[str, Any]] = []

            for item in merged_candidates:
                sev = item["severity"]
                sev_rank = SEVERITY_RANK.get(sev, 1)
                dk = item["dedup_key"]
                iid = item["id"]

                # Severity threshold check
                if sev_rank < min_rank:
                    suppressed.append({**item, "suppressed_reason": "below_min_severity"})
                    continue

                # Dismissed check
                if dk in dismissed_map or iid in dismissed_map:
                    suppressed.append({**item, "suppressed_reason": "dismissed"})
                    continue

                # Snoozed check
                if dk in snoozed_map or iid in snoozed_map:
                    suppressed.append({**item, "suppressed_reason": "snoozed"})
                    continue

                # Cooldown check (escalated severity bypasses cooldown)
                prev_rec = dispatched_log.get(dk)
                if isinstance(prev_rec, dict) and not force:
                    last_ts = float(prev_rec.get("last_sent_ts") or 0.0)
                    prev_rank = SEVERITY_RANK.get(str(prev_rec.get("severity") or "info"), 0)
                    if (now_ts - last_ts) < cooldown_s and sev_rank <= prev_rank:
                        suppressed.append({**item, "suppressed_reason": "cooldown"})
                        continue

                # Game mode deferral: non-critical always deferred; critical security respects user policy
                if cfg["respect_game_mode"] and game_active:
                    defer_for_game = False
                    if sev != "critical":
                        defer_for_game = True
                    elif (
                        item["category"] == "security_updates"
                        and not cfg.get("allow_critical_security_in_game_mode", True)
                    ):
                        defer_for_game = True
                    if defer_for_game:
                        reason_tag = "game_mode_policy" if sev == "critical" else "game_mode"
                        def_item = {**item, "deferred_reason": reason_tag}
                        if not any(x.get("dedup_key") == dk for x in deferred):
                            deferred.append(def_item)
                        suppressed.append({**item, "suppressed_reason": reason_tag})
                        continue

                # Quiet hours deferral (only `critical` breaks through)
                if quiet_active and sev != "critical":
                    def_item = {**item, "deferred_reason": "quiet_hours"}
                    if not any(x.get("dedup_key") == dk for x in deferred):
                        deferred.append(def_item)
                    suppressed.append({**item, "suppressed_reason": "quiet_hours"})
                    continue

                # Daily non-critical notification/dispatch cap (critical alerts are NEVER capped)
                if sev != "critical" and not force and today_nc_count >= daily_limit:
                    def_item = {**item, "deferred_reason": "daily_limit"}
                    if not any(x.get("dedup_key") == dk for x in deferred):
                        deferred.append(def_item)
                    suppressed.append({**item, "suppressed_reason": "daily_limit"})
                    continue

                dispatched.append(item)
                dispatched_log[dk] = {
                    "last_sent_ts": now_ts,
                    "severity": sev,
                    "title_tr": item["title_tr"],
                }

            if any(it.get("severity") != "critical" for it in dispatched):
                today_nc_count += 1

            # Prune stale dispatched_log entries older than 7 days to keep state file tiny
            dispatched_log = {
                k: v for k, v in dispatched_log.items()
                if isinstance(v, dict) and (now_ts - float(v.get("last_sent_ts") or 0.0)) < 7 * 86400.0
            }

            # Keep only findings that still exist. A cooldown preserves the visible card.
            active_keys = {it["dedup_key"] for it in state["active_items"] if isinstance(it, dict) and "dedup_key" in it}
            active_items_now = (
                dispatched + [it for it in suppressed if it["suppressed_reason"] == "cooldown"
                              and it["dedup_key"] in active_keys]
            )[:20]
            active_items_now = [{k: v for k, v in it.items() if k != "suppressed_reason"} for it in active_items_now]

            new_state = {
                "dispatched_log": dispatched_log,
                "dismissed": dismissed_map,
                "snoozed": snoozed_map,
                "deferred_queue": deferred[:30],
                "active_items": active_items_now,
                "daily_non_critical_counts": {today_key: today_nc_count},
                "updated_at": now_iso,
            }
            self.save_state(new_state)

        # Optional single consolidated desktop notification (never spam multiple toasts)
        notified = False
        if dispatch_notify and dispatched and (still_enabled is None or still_enabled()):
            top = dispatched[0]
            if len(dispatched) == 1:
                ntitle = top["title_tr"]
                nbody = top["summary_tr"]
            else:
                ntitle = f"Yaver Proaktif Özet ({len(dispatched)} öneri)"
                nbody = " · ".join(it["title_tr"] for it in dispatched[:3])
            urgency = "critical" if any(it["severity"] == "critical" for it in dispatched) else "normal"
            if callable(notifier):
                try:
                    notifier(ntitle, nbody, urgency)
                    notified = True
                except Exception:
                    notified = False
            else:
                try:
                    from .desktop_notifications import send_desktop_notification
                    send_desktop_notification(
                        ntitle,
                        nbody[:240],
                        urgency=urgency,
                        category="yaver.proactive",
                        route_page="automation",
                    )
                    notified = True
                except Exception:
                    notified = False

        return {
            "enabled": True,
            "items": list(active_items_now),
            "dispatched": dispatched,
            "deferred": deferred,
            "suppressed": suppressed,
            "quiet_hours_active": quiet_active,
            "game_mode_active": game_active,
            "notified": notified,
            "daily_non_critical_count": today_nc_count,
            "daily_non_critical_limit": daily_limit,
            "daily_limit_reached": today_nc_count >= daily_limit,
            "reason_tr": "",
            "evaluated_at": now_iso,
        }

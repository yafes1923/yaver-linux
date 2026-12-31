"""Unified, cached, low-overhead active gaming & heavy workload detector.

Replaces scattered /proc game lists across guardian, realtime_guardian,
automation, portal, screen_watch, ocr_worker, and learning/maintenance so
every background subsystem throttles consistently during gameplay or high GPU load.

Read-only invariants:
- NEVER touches game settings, Steam/CS2 `fps_max`, Linux kernel sysctls, or swap/zram policy.
- All telemetry is collected strictly read-only from `/proc` and `/sys` with zero subprocesses.
- Real-time Guardian (`Muhafız`) security protection is NEVER disabled or deferred during gaming.
"""
from __future__ import annotations

import os
from pathlib import Path
import threading
import time
from typing import Any

_ORIG_PATH_READ_TEXT = Path.read_text

# Canonical lowercase binary names (comm or argv[0] basename) treated as active games.
# Generic helper names like `javaw` or `reaper` are NOT unconditionally trusted here to
# avoid both false positives on non-game Java apps and low-privilege comm spoofing.
GAME_PROCESS_NAMES: frozenset[str] = frozenset({
    "cs2", "csgo_linux64", "dota2", "hl2_linux", "tf_linux64", "portal2_linux",
    "gamescope", "gamemoderun", "mangohud", "wine-preloader", "wine64-preloader",
    "wineserver", "pressure-vessel", "factorio", "cyberpunk2077.exe",
    "eldenring.exe", "baldursgate3", "bg3", "bg3_dx11.exe", "valorant",
    "minecraft-launcher", "witcher3.exe", "gta5.exe", "rdr2.exe",
    "apex", "overwatch.exe", "rocketleague.exe", "rustclient", "helldivers2.exe",
    "starfield.exe", "pubg", "warframe.x64.exe", "pathofexile", "diablo",
    "x4", "stellaris", "eu4", "hoi4", "ck3", "civ6", "subnautica",
    "terraria", "stardewvalley", "valheim", "palworld", "enshrouded",
})

_AMBIGUOUS_GAME_COMMS: dict[str, tuple[str, ...]] = {
    "javaw": ("minecraft", "steamapps", "curseforge", "prismlauncher", "lwjgl"),
    "reaper": ("steam-runtime", "pressure-vessel", "steamapps"),
}

HEAVY_WORKLOAD_NAMES: frozenset[str] = frozenset({
    "blender", "resolve", "kdenlive", "obs", "obs-studio", "handbrake",
    "ffmpeg", "clang++", "cc1plus", "rustc", "cargo", "ld.lld", "mold",
})

DEFAULT_POST_GAME_COOLDOWN_S = 45.0

# Deferrable background job categories vs. protected real-time security services.
DEFERRABLE_JOB_CATEGORIES_TR: dict[str, str] = {
    "heavy_scan": "ağır tarama",
    "ocr": "OCR",
    "learning_maintenance": "öğrenme bakımı",
    "background_research": "arka plan araştırma",
    "automation": "uygun otomasyonlar",
}

NON_DEFERRABLE_CATEGORIES: frozenset[str] = frozenset({
    "realtime_guardian",
    "muhafiz_realtime",
    "security_monitor",
    "guardian_realtime",
})

PROTECTED_GAME_MODE_SERVICES_TR: tuple[str, ...] = (
    "gerçek zamanlı Muhafız koruması",
)

GAME_MODE_POLICY_NOTE_TR = (
    "Oyun ayarlarına, Steam/CS2 fps_max değerine, Linux çekirdeğine ve swap/zram politikasına dokunulmaz."
)

# Process group markers for separate component PSS / CPU accounting (strictly read-only /proc scan).
_MUHAFIZ_COMMS: frozenset[str] = frozenset({
    "yaver-muhafiz",
    "guardian_scan_worker",
    "clamscan",
    "clamd",
    "freshclam",
    "guardian-access-monitor",
    "guardian_daemon",
})
_MUHAFIZ_CMD_MARKERS: tuple[str, ...] = (
    "yaver-muhafiz",
    "guardian-daemon",
    "guardian_daemon",
    "update-guardian-feeds",
    "guardian_scan_worker",
    "guardian-access-monitor",
    "realtime_guardian",
    "clamscan",
    "clamd",
)
_EXCLUDED_NON_AGENT_COMMS: frozenset[str] = frozenset({
    "brave", "brave-browser", "chromium", "chrome", "firefox", "librewolf", "vivaldi", "opera",
})

_DEV_AGENT_COMMS: frozenset[str] = frozenset({
    "codex",
    "agy",
    "antigravity",
    "claude",
    "computer-use-linux",
    "yaver-bilgisayar-denetimi",
})
_DEV_AGENT_CMD_MARKERS: tuple[str, ...] = (
    "computer-use-linux",
    "yaver-bilgisayar-denetimi",
    "codex app-server",
    "/codex",
    "agy acp",
    "/agy",
    "antigravity",
    "/claude",
    "@anthropic-ai/claude",
)

_YAVER_COMMS: frozenset[str] = frozenset({
    "yaver",
    "yaver-linux",
    "yaver_linux",
})
_YAVER_CMD_MARKERS: tuple[str, ...] = (
    "yaver_linux",
    "yaver-linux",
    "yaver.py",
)

_CACHE_LOCK = threading.Lock()
_CACHE_TS = 0.0
_CACHE_TTL_S = 2.0
_CACHE_VALUE: dict[str, Any] = {}
_WAS_GAMING = False
_LAST_GAMING_ENDED_MONOTONIC = 0.0

_GPU_CACHE_TS = 0.0
_GPU_CACHE_TTL_S = 0.35
_GPU_CACHE_VALUE = -1

_CPU_STAT_LOCK = threading.Lock()
_LAST_CPU_TOTALS: tuple[int, int] | None = None

_DEFERRED_LOCK = threading.Lock()
_DEFERRED_JOBS: dict[str, dict[str, Any]] = {}


def read_gpu_busy_percent(*, force: bool = False) -> int:
    """Fast sysfs GPU busy percentage (cached 0.35s, zero subprocesses). Returns -1 if unavailable."""
    global _GPU_CACHE_TS, _GPU_CACHE_VALUE
    now = time.monotonic()
    if not force and now - _GPU_CACHE_TS < _GPU_CACHE_TTL_S:
        return _GPU_CACHE_VALUE
    from . import _native
    if _native.is_available():
        native_peak = _native.read_gpu_busy_percent("/sys")
        if native_peak is not None:
            _GPU_CACHE_TS = now
            _GPU_CACHE_VALUE = native_peak
            return native_peak
    peak = -1
    drm = Path("/sys/class/drm")
    try:
        if drm.is_dir():
            for card in drm.iterdir():
                busy = card / "device" / "gpu_busy_percent"
                if busy.is_file():
                    try:
                        val = int(busy.read_text(encoding="ascii").strip())
                        if 0 <= val <= 100 and val > peak:
                            peak = val
                    except (OSError, ValueError):
                        pass
    except OSError:
        pass
    _GPU_CACHE_TS = now
    _GPU_CACHE_VALUE = peak
    return peak


def low_memory_mib(total_mib: float | None) -> float:
    """Less than this available counts as short of memory."""
    return min(2560.0, 0.18 * total_mib) if total_mib else 2560.0


NEEDS_MIB = {"pocket": 800, "piper": 380, "clamscan": 1200}


def fits_in_memory(need_mib: float, *, background: bool = False, proc_root: Path = Path("/proc")) -> bool:
    """Whether this work fits in what is free now, on any computer."""
    ram = _read_ram_info(proc_root)
    if ram["available_mib"] is None:
        return True
    return ram["available_mib"] >= need_mib + (low_memory_mib(ram["total_mib"]) if background else 256)


def read_memory_pressure() -> dict[str, Any]:
    """Read Linux MemAvailable (MiB) and PSI memory.some.avg10 without spawning subprocesses."""
    from . import _native
    if Path.read_text is _ORIG_PATH_READ_TEXT and _native.is_available():
        native_mp = _native.read_mem_pressure()
        if native_mp is not None:
            avail = native_mp.get("mem_available_mib")
            total = native_mp.get("mem_total_mib")
            psi = native_mp.get("psi_mem_some_avg10")
            pressure = bool(
                (avail is not None and avail < low_memory_mib(total))
                or (psi is not None and psi >= 8.0)
            )
            return {
                "mem_available_mib": avail,
                "psi_mem_some_avg10": psi,
                "memory_pressure": pressure,
            }
    mem_avail_mib: float | None = None
    total_mib = 0.0
    psi_some_avg10: float | None = None
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii", errors="ignore").splitlines()[:16]:
            if line.startswith("MemTotal:"):
                total_mib = int(line.split()[1]) / 1024.0
            if line.startswith("MemAvailable:"):
                parts = line.split()
                if len(parts) >= 2:
                    mem_avail_mib = round(int(parts[1]) / 1024.0, 1)
                break
    except (OSError, ValueError):
        pass
    try:
        for line in Path("/proc/pressure/memory").read_text(encoding="ascii", errors="ignore").splitlines():
            if line.startswith("some "):
                for tok in line.split()[1:]:
                    if tok.startswith("avg10="):
                        psi_some_avg10 = float(tok.split("=", 1)[1])
                        break
                break
    except (OSError, ValueError):
        pass
    pressure = bool(
        (mem_avail_mib is not None and mem_avail_mib < low_memory_mib(total_mib))
        or (psi_some_avg10 is not None and psi_some_avg10 >= 8.0)
    )
    return {
        "mem_available_mib": mem_avail_mib,
        "psi_mem_some_avg10": psi_some_avg10,
        "memory_pressure": pressure,
    }


def _read_proc(path: str) -> bytes:
    """The first 512 bytes. This runs for every process every two seconds, and file objects and paths cost three times the read itself."""
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        return os.read(fd, 512)
    finally:
        os.close(fd)


def _scan_proc_workloads() -> tuple[list[str], list[str]]:
    """Single lightweight pass over /proc to find running games and heavy workloads."""
    from . import _native
    if _native.is_available():
        native_scan = _native.scan_proc_workloads()
        if native_scan is not None:
            return native_scan
    games: list[str] = []
    heavy: list[str] = []
    seen_g: set[str] = set()
    seen_h: set[str] = set()
    try:
        entries = os.listdir("/proc")
    except OSError:
        return games, heavy
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            comm = _read_proc(f"/proc/{entry}/comm").decode("utf-8", errors="ignore").strip().casefold()
        except OSError:
            continue
        if not comm:
            continue
        if comm in GAME_PROCESS_NAMES:
            if comm not in seen_g:
                seen_g.add(comm)
                games.append(comm)
            continue
        if comm in HEAVY_WORKLOAD_NAMES:
            if comm not in seen_h:
                seen_h.add(comm)
                heavy.append(comm)
            continue
        # Detect Steam/Proton/Wine game executables by cmdline without reading env or private args.
        if comm in ("python", "python3", "bash", "sh", "zsh", "fish", "yaver", "agy", "codex", "claude", "node"):
            continue
        try:
            raw_cmd = _read_proc(f"/proc/{entry}/cmdline")
        except OSError:
            continue
        if not raw_cmd:
            continue
        low_cmd = raw_cmd.replace(b"\x00", b" ").decode("utf-8", errors="ignore").casefold()
        amb_markers = _AMBIGUOUS_GAME_COMMS.get(comm)
        if amb_markers is not None:
            if any(m in low_cmd for m in amb_markers):
                if comm not in seen_g:
                    seen_g.add(comm)
                    games.append(comm)
            continue
        if "steamapps/common/" in low_cmd or "steamapps\\common\\" in low_cmd:
            # Exclude steam client helpers themselves
            if "steamwebhelper" not in low_cmd and "steamlinuxruntime" not in comm:
                label = comm or "steam_game"
                if label not in seen_g:
                    seen_g.add(label)
                    games.append(label)
    return games, heavy


def detect_workload(*, force: bool = False, cooldown_s: float = DEFAULT_POST_GAME_COOLDOWN_S) -> dict[str, Any]:
    """Return unified cached workload state with post-game cooldown and memory-pressure awareness."""
    global _CACHE_TS, _CACHE_VALUE, _WAS_GAMING, _LAST_GAMING_ENDED_MONOTONIC
    now = time.monotonic()
    with _CACHE_LOCK:
        if not force and _CACHE_VALUE and (now - _CACHE_TS) < _CACHE_TTL_S:
            cached = dict(_CACHE_VALUE)
            if not cached.get("gaming") and _LAST_GAMING_ENDED_MONOTONIC > 0.0:
                since_end = max(0.0, now - _LAST_GAMING_ENDED_MONOTONIC)
                cool = since_end < max(0.0, float(cooldown_s))
                cached["cooldown_active"] = cool
                cached["seconds_since_game_end"] = round(since_end, 1)
                cached["defer_heavy"] = bool(
                    cached.get("gaming")
                    or cool
                    or bool(cached.get("active_heavy"))
                    or cached.get("high_gpu_load")
                    or cached.get("memory_pressure")
                )
            return cached
    games, heavy = _scan_proc_workloads()
    gpu_pct = read_gpu_busy_percent(force=force)
    mem_info = read_memory_pressure()
    gaming = bool(games)
    high_gpu = gpu_pct >= 65
    mem_pressure = bool(mem_info.get("memory_pressure"))
    with _CACHE_LOCK:
        if _WAS_GAMING and not gaming:
            _LAST_GAMING_ENDED_MONOTONIC = now
        _WAS_GAMING = gaming
        last_end = _LAST_GAMING_ENDED_MONOTONIC
    since_end = max(0.0, now - last_end) if (not gaming and last_end > 0.0) else None
    cooldown_active = bool(since_end is not None and since_end < max(0.0, float(cooldown_s)))
    state = {
        "gaming": gaming,
        "cooldown_active": cooldown_active,
        "seconds_since_game_end": round(since_end, 1) if since_end is not None else None,
        "heavy": bool(heavy) or high_gpu,
        "high_gpu_load": high_gpu,
        "gpu_busy_pct": gpu_pct,
        "memory_pressure": mem_pressure,
        "mem_available_mib": mem_info.get("mem_available_mib"),
        "psi_mem_some_avg10": mem_info.get("psi_mem_some_avg10"),
        "active_games": games[:8],
        "active_heavy": heavy[:8],
        "defer_heavy": gaming or cooldown_active or bool(heavy) or high_gpu or mem_pressure,
        "checked_monotonic": now,
    }
    with _CACHE_LOCK:
        _CACHE_TS = now
        _CACHE_VALUE = dict(state)
    return state


def is_gaming_active(*, force: bool = False) -> bool:
    return bool(detect_workload(force=force).get("gaming"))


def is_gaming_or_cooldown_active(cooldown_s: float = DEFAULT_POST_GAME_COOLDOWN_S, *, force: bool = False) -> bool:
    if is_gaming_active(force=force):
        return True
    st = detect_workload(force=force, cooldown_s=cooldown_s)
    return bool(st.get("gaming") or st.get("cooldown_active"))


def is_high_gpu_load(threshold: int = 60, *, force: bool = False) -> bool:
    pct = read_gpu_busy_percent(force=force)
    return pct >= threshold


def reset_cache() -> None:
    global _CACHE_TS, _CACHE_VALUE, _GPU_CACHE_TS, _GPU_CACHE_VALUE, _WAS_GAMING, _LAST_GAMING_ENDED_MONOTONIC
    global _LAST_CPU_TOTALS
    with _CACHE_LOCK:
        _CACHE_TS = 0.0
        _CACHE_VALUE = {}
        _WAS_GAMING = False
        _LAST_GAMING_ENDED_MONOTONIC = 0.0
    _GPU_CACHE_TS = 0.0
    _GPU_CACHE_VALUE = -1
    with _CPU_STAT_LOCK:
        _LAST_CPU_TOTALS = None
    with _DEFERRED_LOCK:
        _DEFERRED_JOBS.clear()
    _DEFAULT_LEARNING_GUARD.reset()


def apply_background_priority(nice_inc: int = 12) -> None:
    """Lower CPU nice and Linux best-effort I/O priority for background workers (best-effort, never raises)."""
    try:
        os.nice(max(0, min(19, int(nice_inc))))
    except OSError:
        pass
    try:
        import ctypes
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        # Linux x86_64 SYS_ioprio_set = 251; IOPRIO_WHO_PROCESS = 1; IOPRIO_CLASS_IDLE = 3
        ioprio_idle = (3 << 13) | 0
        libc.syscall(251, 1, 0, ioprio_idle)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Read-only system resource snapshot (zero subprocesses, zero system writes)
# ---------------------------------------------------------------------------

def _parse_psi_file(path: Path) -> dict[str, float | None]:
    out: dict[str, float | None] = {
        "some_avg10": None,
        "some_avg60": None,
        "full_avg10": None,
        "full_avg60": None,
    }
    try:
        lines = path.read_text(encoding="ascii", errors="ignore").splitlines()
    except OSError:
        return out
    for line in lines:
        parts = line.split()
        if not parts or parts[0] not in ("some", "full"):
            continue
        prefix = parts[0]
        for tok in parts[1:]:
            if tok.startswith("avg10="):
                try:
                    out[f"{prefix}_avg10"] = round(float(tok.split("=", 1)[1]), 2)
                except ValueError:
                    pass
            elif tok.startswith("avg60="):
                try:
                    out[f"{prefix}_avg60"] = round(float(tok.split("=", 1)[1]), 2)
                except ValueError:
                    pass
    return out


def _read_cpu_totals(proc_root: Path) -> tuple[int, int] | None:
    try:
        first = (proc_root / "stat").read_text(encoding="ascii", errors="ignore").splitlines()
        if not first or not first[0].startswith("cpu "):
            return None
        vals = [int(x) for x in first[0].split()[1:10]]
        if len(vals) < 4:
            return None
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        total = sum(vals)
        return total, idle
    except (OSError, ValueError):
        return None


PROFILES = ("auto", "low", "balanced", "high")


def suggested_profile(proc_root: Path = Path("/proc"), sys_root: Path = Path("/sys"), cores: int | None = None) -> tuple[str, str]:
    """(profile, why) for this computer, from its memory, processor, graphics and system disk."""
    ram = _read_ram_info(proc_root)["total_mib"] or 8192
    cores = cores or os.cpu_count() or 4
    gpu = has_graphics_driver(sys_root)
    slow_disk = not any((sys_root / "block").glob("nvme*")) and any(
        d.name.startswith("mmcblk") or _read_file(d / "queue/rotational") == "1" for d in (sys_root / "block").glob("[hsm]*"))
    said = f"{ram / 1024:.0f} GB bellek, {cores} iş parçacığı, {'grafik sürücüsü var' if gpu else 'grafik sürücüsü yok'}{', yavaş disk' if slow_disk else ''}"
    if ram < 4200 or cores <= 2 or (ram < 8400 and (slow_disk or not gpu)):
        return "low", said
    return ("high" if ram > 15000 and cores >= 8 and gpu and not slow_disk else "balanced"), said


def _read_file(path: Path) -> str:
    try:
        return path.read_text(encoding="ascii", errors="ignore").strip()
    except OSError:
        return ""


def has_graphics_driver(sys_root: Path = Path("/sys")) -> bool:
    """A graphics card that programs may draw with; without one the pictures are computed by the processor."""
    return any((sys_root / "class/drm").glob("renderD*"))


def apply_profile(choice: str) -> str:
    """Make this choice hold for Yaver and for the helpers it starts from now on. Returns the profile in use."""
    if os.environ.get("YAVER_LIGHT_BY_HAND") is None:
        os.environ["YAVER_LIGHT_BY_HAND"] = os.environ.get("YAVER_LIGHT", "")
    by_hand = os.environ["YAVER_LIGHT_BY_HAND"]
    profile = choice if choice in PROFILES[1:] else suggested_profile()[0]
    if by_hand in ("0", "1"):
        return "low" if by_hand == "1" else profile if profile != "low" else "balanced"
    os.environ["YAVER_LIGHT"] = "1" if profile == "low" else "0"
    return profile


def light_profile(proc_root: Path = Path("/proc")) -> bool:
    """The low profile: Yaver speaks with the small voice and lets go of its helpers sooner. Its looks, its skills, its learning and
    everything that protects the user stay. YAVER_LIGHT=1 or 0 decides it by hand."""
    if (said := os.environ.get("YAVER_LIGHT", "").strip()) in ("0", "1"):
        return said == "1"
    total = _read_ram_info(proc_root)["total_mib"]
    return total is not None and total < 4200


def _read_ram_info(proc_root: Path) -> dict[str, Any]:
    total_kb: int | None = None
    avail_kb: int | None = None
    try:
        for line in (proc_root / "meminfo").read_text(encoding="ascii", errors="ignore").splitlines()[:24]:
            if line.startswith("MemTotal:"):
                parts = line.split()
                if len(parts) >= 2:
                    total_kb = int(parts[1])
            elif line.startswith("MemAvailable:"):
                parts = line.split()
                if len(parts) >= 2:
                    avail_kb = int(parts[1])
            if total_kb is not None and avail_kb is not None:
                break
    except (OSError, ValueError):
        pass
    total_mib = round(total_kb / 1024.0, 1) if total_kb is not None else None
    avail_mib = round(avail_kb / 1024.0, 1) if avail_kb is not None else None
    used_mib: float | None = None
    used_pct: float | None = None
    if total_mib is not None and avail_mib is not None and total_mib > 0:
        used_mib = round(max(0.0, total_mib - avail_mib), 1)
        used_pct = round(max(0.0, min(100.0, (used_mib / total_mib) * 100.0)), 1)
    return {
        "total_mib": total_mib,
        "available_mib": avail_mib,
        "used_mib": used_mib,
        "used_pct": used_pct,
    }


def _read_cpu_info(proc_root: Path, *, sample_ms: int = 0) -> dict[str, Any]:
    global _LAST_CPU_TOTALS
    load1 = load5 = load15 = None
    try:
        parts = (proc_root / "loadavg").read_text(encoding="ascii", errors="ignore").split()
        if len(parts) >= 3:
            load1 = round(float(parts[0]), 2)
            load5 = round(float(parts[1]), 2)
            load15 = round(float(parts[2]), 2)
    except (OSError, ValueError):
        pass

    cpu_count = os.cpu_count() or 1
    usage_pct: float | None = None
    cur = _read_cpu_totals(proc_root)
    if cur is not None:
        if sample_ms > 0:
            time.sleep(min(0.25, max(0.01, sample_ms / 1000.0)))
            nxt = _read_cpu_totals(proc_root)
            if nxt is not None:
                d_total = nxt[0] - cur[0]
                d_idle = nxt[1] - cur[1]
                if d_total > 0:
                    usage_pct = round(max(0.0, min(100.0, (1.0 - d_idle / d_total) * 100.0)), 1)
                with _CPU_STAT_LOCK:
                    _LAST_CPU_TOTALS = nxt
        else:
            with _CPU_STAT_LOCK:
                prev = _LAST_CPU_TOTALS
                _LAST_CPU_TOTALS = cur
            if prev is not None:
                d_total = cur[0] - prev[0]
                d_idle = cur[1] - prev[1]
                if d_total > 0:
                    usage_pct = round(max(0.0, min(100.0, (1.0 - d_idle / d_total) * 100.0)), 1)

    return {
        "usage_pct": usage_pct,
        "loadavg_1m": load1,
        "loadavg_5m": load5,
        "loadavg_15m": load15,
        "cpu_count": int(cpu_count),
    }


def _read_gpu_info(sys_root: Path) -> dict[str, Any]:
    drm = sys_root / "class" / "drm"
    cards: list[dict[str, Any]] = []
    try:
        if drm.is_dir():
            for card in sorted(drm.iterdir(), key=lambda p: p.name):
                name = card.name
                if not name.startswith("card") or "-" in name:
                    continue
                dev = card / "device"
                if not dev.is_dir():
                    continue
                busy_pct: int | None = None
                busy_f = dev / "gpu_busy_percent"
                if busy_f.is_file():
                    try:
                        v = int(busy_f.read_text(encoding="ascii").strip())
                        if 0 <= v <= 100:
                            busy_pct = v
                    except (OSError, ValueError):
                        pass

                vram_used_mib: float | None = None
                vram_total_mib: float | None = None
                vram_used_pct: float | None = None
                vu_f = dev / "mem_info_vram_used"
                vt_f = dev / "mem_info_vram_total"
                try:
                    if vu_f.is_file():
                        vram_used_mib = round(int(vu_f.read_text(encoding="ascii").strip()) / (1024.0 * 1024.0), 1)
                    if vt_f.is_file():
                        vram_total_mib = round(int(vt_f.read_text(encoding="ascii").strip()) / (1024.0 * 1024.0), 1)
                    if vram_used_mib is not None and vram_total_mib and vram_total_mib > 0:
                        vram_used_pct = round(max(0.0, min(100.0, (vram_used_mib / vram_total_mib) * 100.0)), 1)
                except (OSError, ValueError):
                    pass

                temp_c: float | None = None
                hwmon_dir = dev / "hwmon"
                if hwmon_dir.is_dir():
                    try:
                        for hm in sorted(hwmon_dir.iterdir(), key=lambda p: p.name):
                            for tf in sorted(hm.glob("temp*_input")):
                                try:
                                    raw_t = int(tf.read_text(encoding="ascii").strip())
                                    cand_c = round(raw_t / 1000.0, 1)
                                    if 0.0 <= cand_c <= 130.0:
                                        temp_c = cand_c
                                        break
                                except (OSError, ValueError):
                                    continue
                            if temp_c is not None:
                                break
                    except OSError:
                        pass

                if busy_pct is not None or vram_total_mib is not None or temp_c is not None:
                    cards.append({
                        "card": name,
                        "busy_pct": busy_pct,
                        "vram_used_mib": vram_used_mib,
                        "vram_total_mib": vram_total_mib,
                        "vram_used_pct": vram_used_pct,
                        "temp_c": temp_c,
                    })
    except OSError:
        pass

    if not cards:
        return {
            "present": False,
            "busy_pct": None,
            "vram_used_mib": None,
            "vram_total_mib": None,
            "vram_used_pct": None,
            "temp_c": None,
            "cards": [],
        }

    primary = max(cards, key=lambda c: (c["busy_pct"] if c["busy_pct"] is not None else -1, c["vram_total_mib"] or 0.0))
    return {
        "present": True,
        "card": primary["card"],
        "busy_pct": primary["busy_pct"],
        "vram_used_mib": primary["vram_used_mib"],
        "vram_total_mib": primary["vram_total_mib"],
        "vram_used_pct": primary["vram_used_pct"],
        "temp_c": primary["temp_c"],
        "cards": cards,
    }


def _read_zram_info(sys_root: Path) -> dict[str, Any]:
    mm_stat = sys_root / "block" / "zram0" / "mm_stat"
    if not mm_stat.is_file():
        return {
            "present": False,
            "orig_data_mib": None,
            "compr_data_mib": None,
            "mem_used_mib": None,
            "compression_ratio": None,
        }
    try:
        parts = mm_stat.read_text(encoding="ascii", errors="ignore").split()
        if len(parts) < 3:
            raise ValueError("incomplete mm_stat")
        orig_b = int(parts[0])
        compr_b = int(parts[1])
        mem_b = int(parts[2])
        orig_mib = round(orig_b / (1024.0 * 1024.0), 1)
        compr_mib = round(compr_b / (1024.0 * 1024.0), 1)
        mem_mib = round(mem_b / (1024.0 * 1024.0), 1)
        ratio = round(orig_b / compr_b, 2) if compr_b > 0 else None
        return {
            "present": True,
            "orig_data_mib": orig_mib,
            "compr_data_mib": compr_mib,
            "mem_used_mib": mem_mib,
            "compression_ratio": ratio,
        }
    except (OSError, ValueError):
        return {
            "present": False,
            "orig_data_mib": None,
            "compr_data_mib": None,
            "mem_used_mib": None,
            "compression_ratio": None,
        }


def _is_whole_block_device(dev_name: str) -> bool:
    if not dev_name:
        return False
    if dev_name.startswith(("loop", "ram", "zram", "dm-", "sr", "fd")):
        return False
    if dev_name.startswith("nvme"):
        return "p" not in dev_name.split("n", 1)[-1]
    if dev_name.startswith("mmcblk"):
        return "p" not in dev_name[6:]
    if dev_name.startswith(("sd", "vd", "hd", "xvd")):
        return not dev_name[-1].isdigit()
    return False


def _read_disk_io_info(proc_root: Path, psi_io: dict[str, float | None]) -> dict[str, Any]:
    sectors_read = 0
    sectors_written = 0
    io_in_progress = 0
    io_time_ms = 0
    devices: list[str] = []
    try:
        for line in (proc_root / "diskstats").read_text(encoding="ascii", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) < 13:
                continue
            dev_name = parts[2]
            if not _is_whole_block_device(dev_name):
                continue
            devices.append(dev_name)
            sectors_read += int(parts[5])
            sectors_written += int(parts[9])
            io_in_progress += int(parts[11])
            io_time_ms += int(parts[12])
    except (OSError, ValueError):
        pass

    io_some = psi_io.get("some_avg10")
    io_full = psi_io.get("full_avg10")
    io_pressure = bool(
        (io_some is not None and io_some >= 10.0)
        or (io_full is not None and io_full >= 5.0)
    )
    return {
        "devices": devices,
        "read_mib_total": round((sectors_read * 512.0) / (1024.0 * 1024.0), 1),
        "written_mib_total": round((sectors_written * 512.0) / (1024.0 * 1024.0), 1),
        "io_in_progress": int(io_in_progress),
        "io_time_ms": int(io_time_ms),
        "psi_some_avg10": io_some,
        "psi_full_avg10": io_full,
        "io_pressure": io_pressure,
    }


def read_system_resource_snapshot(
    *,
    proc_root: Path = Path("/proc"),
    sys_root: Path = Path("/sys"),
    sample_cpu_ms: int = 0,
) -> dict[str, Any]:
    """Read-only, zero-subprocess snapshot of RAM, CPU, GPU, zram, PSI, and Disk I/O."""
    proc_p = Path(proc_root)
    sys_p = Path(sys_root)
    psi_mem = _parse_psi_file(proc_p / "pressure" / "memory")
    psi_cpu = _parse_psi_file(proc_p / "pressure" / "cpu")
    psi_io = _parse_psi_file(proc_p / "pressure" / "io")
    return {
        "read_only": True,
        "captured_at": time.time(),
        "ram": _read_ram_info(proc_p),
        "cpu": _read_cpu_info(proc_p, sample_ms=sample_cpu_ms),
        "gpu": _read_gpu_info(sys_p),
        "zram": _read_zram_info(sys_p),
        "psi": {
            "memory": psi_mem,
            "cpu": psi_cpu,
            "io": psi_io,
        },
        "disk_io": _read_disk_io_info(proc_p, psi_io),
    }


# ---------------------------------------------------------------------------
# Separate component consumption: Yaver vs Muhafız vs Developer Agents
# ---------------------------------------------------------------------------

def _classify_process_group(comm_low: str, cmdline_low: str) -> str | None:
    """Classify a process into `muhafiz`, `dev_agents`, or `yaver` (strictly mutually exclusive)."""
    if comm_low in _EXCLUDED_NON_AGENT_COMMS:
        return None
    # 1. Muhafız must be checked BEFORE generic Yaver because guardian workers run under yaver_linux.
    if comm_low in _MUHAFIZ_COMMS or any(m in cmdline_low for m in _MUHAFIZ_CMD_MARKERS):
        return "muhafiz"
    # 2. Developer agents / MCP helpers must also be checked before generic Yaver.
    if comm_low in _DEV_AGENT_COMMS or any(m in cmdline_low for m in _DEV_AGENT_CMD_MARKERS):
        return "dev_agents"
    # 3. Yaver GUI / core runtime.
    if comm_low in _YAVER_COMMS or any(m in cmdline_low for m in _YAVER_CMD_MARKERS):
        return "yaver"
    return None


def _read_proc_pss_mib(pid_dir: Path) -> tuple[float | None, bool]:
    """Read PSS (MiB) from `/proc/<pid>/smaps_rollup`. Returns `(pss_mib, readable)`."""
    try:
        for line in (pid_dir / "smaps_rollup").read_text(encoding="ascii", errors="ignore").splitlines():
            if line.startswith("Pss:"):
                parts = line.split()
                if len(parts) >= 2:
                    return round(int(parts[1]) / 1024.0, 2), True
    except (OSError, ValueError):
        pass
    return None, False


def _read_proc_cpu_time_s(pid_dir: Path, clk_tck: float) -> float:
    try:
        raw = (pid_dir / "stat").read_text(encoding="ascii", errors="ignore")
        rparen = raw.rfind(")")
        if rparen < 0:
            return 0.0
        fields = raw[rparen + 1:].split()
        if len(fields) < 13:
            return 0.0
        utime = int(fields[11])
        stime = int(fields[12])
        return round((utime + stime) / max(1.0, clk_tck), 2)
    except (OSError, ValueError):
        return 0.0


def measure_component_consumption(*, proc_root: Path = Path("/proc")) -> dict[str, Any]:
    """Measure PSS (MiB), process count, and CPU seconds separately for Yaver, Muhafız, and Dev Agents."""
    proc_p = Path(proc_root)
    try:
        clk_tck = float(os.sysconf("SC_CLK_TCK"))
    except (AttributeError, ValueError, OSError):
        clk_tck = 100.0

    groups: dict[str, dict[str, Any]] = {
        "yaver": {
            "group": "yaver",
            "label_tr": "Yaver (GUI ve Çekirdek)",
            "process_count": 0,
            "pss_mib": 0.0,
            "pss_unreadable_count": 0,
            "cpu_time_s": 0.0,
            "pids": [],
            "processes": [],
        },
        "muhafiz": {
            "group": "muhafiz",
            "label_tr": "Muhafız (Güvenlik İzleme)",
            "process_count": 0,
            "pss_mib": 0.0,
            "pss_unreadable_count": 0,
            "cpu_time_s": 0.0,
            "pids": [],
            "processes": [],
        },
        "dev_agents": {
            "group": "dev_agents",
            "label_tr": "Geliştirici Ajanlar",
            "process_count": 0,
            "pss_mib": 0.0,
            "pss_unreadable_count": 0,
            "cpu_time_s": 0.0,
            "pids": [],
            "processes": [],
        },
    }

    try:
        entries = list(proc_p.iterdir())
    except OSError:
        entries = []

    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            comm = (entry / "comm").read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            continue
        if not comm:
            continue
        try:
            raw_cmd = (entry / "cmdline").read_bytes()[:1024]
            cmdline = raw_cmd.replace(b"\x00", b" ").decode("utf-8", errors="ignore").strip()
        except OSError:
            cmdline = ""

        grp_key = _classify_process_group(comm.casefold(), cmdline.casefold())
        if grp_key is None:
            continue

        pid = int(entry.name)
        pss_mib, readable = _read_proc_pss_mib(entry)
        cpu_s = _read_proc_cpu_time_s(entry, clk_tck)
        bucket = groups[grp_key]
        bucket["process_count"] += 1
        bucket["pids"].append(pid)
        if readable and pss_mib is not None:
            bucket["pss_mib"] += pss_mib
        else:
            bucket["pss_unreadable_count"] += 1
        bucket["cpu_time_s"] += cpu_s
        bucket["processes"].append({
            "pid": pid,
            "comm": comm,
            "pss_mib": pss_mib,
            "cpu_time_s": cpu_s,
        })

    total_pss = 0.0
    total_procs = 0
    total_cpu = 0.0
    for bucket in groups.values():
        bucket["pss_mib"] = round(bucket["pss_mib"], 1)
        bucket["cpu_time_s"] = round(bucket["cpu_time_s"], 2)
        bucket["pids"].sort()
        total_pss += bucket["pss_mib"]
        total_procs += bucket["process_count"]
        total_cpu += bucket["cpu_time_s"]

    return {
        "read_only": True,
        "measured_at": time.time(),
        "yaver": groups["yaver"],
        "muhafiz": groups["muhafiz"],
        "dev_agents": groups["dev_agents"],
        "total_pss_mib": round(total_pss, 1),
        "total_process_count": total_procs,
        "total_cpu_time_s": round(total_cpu, 2),
    }


_YAVER_COMPONENTS = {
    "main": ("Ana uygulama", "unavailable"),
    "providers": ("Sağlayıcı süreçleri", "inactive"),
    "audio": ("Ses motorları", "inactive"),
    "guardian": ("Muhafız", "in_process"),
    "orb": ("Masaüstü küresi", "in_process"),
    "screen": ("Ekran paylaşımı", "in_process"),
    "video": ("Video oynatıcı", "inactive"),
    "learning": ("Öğrenme ve indeksleme", "in_process"),
    "other": ("Diğer yardımcı süreçler", "inactive"),
}


def _resource_process_stat(pid_dir: Path) -> tuple[int, int, int] | None:
    try:
        raw = (pid_dir / "stat").read_text(encoding="ascii", errors="replace")
        fields = raw.rsplit(")", maxsplit=1)[1].split()
        return int(fields[1]), int(fields[19]), int(fields[11]) + int(fields[12])
    except (OSError, ValueError, IndexError):
        return None


def _resource_process_args(pid_dir: Path) -> list[str]:
    try:
        with (pid_dir / "cmdline").open("rb") as fh:
            return [os.fsdecode(arg) for arg in fh.read(4096).split(b"\x00") if arg]
    except OSError:
        return []


def _profile_guardian_pid(runtime_dir: Path, proc_root: Path) -> int:
    from .agent.guardian_daemon import read_daemon_heartbeat
    from .paths import project_root

    profile = runtime_dir.resolve()
    heartbeat = read_daemon_heartbeat(profile)
    pid = int(heartbeat.get("pid") or 0)
    if pid <= 1:
        return 0
    args = _resource_process_args(proc_root / str(pid))
    if args[1:3] != ["-m", "yaver_linux"] or "--guardian-daemon" not in args[3:]:
        return 0
    if "--profile" not in args:
        return pid if profile == (project_root() / ".runtime").resolve() else 0
    index = args.index("--profile")
    if index + 1 >= len(args):
        return 0
    configured = Path(args[index + 1])
    return pid if configured.is_absolute() and configured.resolve() == profile else 0


def _yaver_child_role(args: list[str]) -> str:
    if not args:
        return ""
    executable = Path(args[0]).name.casefold()
    entrypoint = ""
    if executable.startswith("python") and len(args) > 1:
        entrypoint = args[2] if args[1] == "-m" and len(args) > 2 else Path(args[1]).name
    if executable in {"codex", "agy", "antigravity", "codex-code-mode-host"}:
        return "providers"
    if executable == "bwrap" and "/codex-bin/codex" in args:
        return "providers"
    if executable in {"piper", "pw-record", "pw-play"} or entrypoint in {
        "pocket_worker.py", "yaver_linux.audio.worker", "yaver_linux.audio.device_worker",
    }:
        return "audio"
    if entrypoint == "yaver_linux.video_player_worker":
        return "video"
    if executable in {"gst-launch", "gst-launch-1.0"} and "pipewiresrc" in args:
        return "screen"
    if executable == "clamscan" or entrypoint == "yaver_linux.agent.guardian_scan_worker":
        return "guardian"
    return ""


class YaverResourceSampler:
    """Profile-scoped PSS and CPU usage. The caller runs samples on a background thread."""

    def __init__(self) -> None:
        self._previous: dict[tuple[int, int], int] = {}
        self._previous_at: float | None = None
        self._scope: tuple[Path, Path, int] | None = None
        self._clock_ticks = os.sysconf("SC_CLK_TCK")

    def sample(
        self,
        runtime_dir: Path,
        *,
        main_pid: int | None = None,
        proc_root: Path = Path("/proc"),
    ) -> dict[str, Any]:
        pid = os.getpid() if main_pid is None else main_pid
        root = Path(proc_root)
        scope = (Path(runtime_dir).resolve(), root, pid)
        if self._scope != scope:
            self._previous.clear()
            self._previous_at = None
            self._scope = scope
        sampled_at = time.monotonic()
        elapsed = sampled_at - self._previous_at if self._previous_at is not None else 0.0

        processes: dict[int, tuple[int, int, int]] = {}
        children: dict[int, list[int]] = {}
        try:
            entries = list(root.iterdir())
        except OSError:
            entries = []
        for entry in entries:
            if not entry.name.isdecimal():
                continue
            stat = _resource_process_stat(entry)
            if stat is None:
                continue
            process_pid = int(entry.name)
            processes[process_pid] = stat
            children.setdefault(stat[0], []).append(process_pid)

        guardian_pid = _profile_guardian_pid(scope[0], root)
        pending = [(pid, "main")]
        if guardian_pid and guardian_pid != pid:
            pending.append((guardian_pid, "guardian"))
        roles: dict[int, str] = {}
        while pending:
            current, role = pending.pop()
            if current in roles or current not in processes:
                continue
            roles[current] = role
            for child in children.get(current, ()):
                child_role = role
                if role in {"main", "other"}:
                    child_role = _yaver_child_role(_resource_process_args(root / str(child))) or "other"
                pending.append((child, child_role))

        groups: dict[str, list[tuple[float | None, float | None]]] = {
            key: [] for key in _YAVER_COMPONENTS
        }
        previous: dict[tuple[int, int], int] = {}
        for current, role in roles.items():
            process_dir = root / str(current)
            _, started, ticks = processes[current]
            pss, _ = _read_proc_pss_mib(process_dir)
            fresh = _resource_process_stat(process_dir)
            if fresh is None or fresh[1] != started:
                continue
            identity = (current, started)
            before = self._previous.get(identity)
            cpu = None
            if elapsed > 0 and before is not None and ticks >= before:
                cpu = (ticks - before) * 100 / (self._clock_ticks * elapsed)
            previous[identity] = ticks
            groups[role].append((pss, cpu))

        def summary(values: list[tuple[float | None, float | None]], fallback: str) -> dict[str, Any]:
            pss_samples = [pss for pss, _ in values if pss is not None]
            cpu_samples = [cpu for _, cpu in values if cpu is not None]
            status = fallback
            if values:
                status = "unavailable"
                if pss_samples:
                    status = "measured" if len(pss_samples) == len(values) else "partial"
            return {
                "status": status,
                "process_count": len(values),
                "pss_count": len(pss_samples),
                "pss_mib": round(sum(pss_samples), 2) if pss_samples else None,
                "cpu_pct": round(sum(cpu_samples), 1) if cpu_samples else None,
                "cpu_count": len(cpu_samples),
            }

        self._previous = previous
        self._previous_at = sampled_at
        components = [
            {"key": key, "label": label, **summary(groups[key], fallback)}
            for key, (label, fallback) in _YAVER_COMPONENTS.items() if key != "other" or groups[key]
        ]
        return {
            "components": components,
            "total": summary([value for group in groups.values() for value in group], "unavailable"),
            "measured_at": time.time(),
        }

# ---------------------------------------------------------------------------
# Deferred job queue during game mode (never allows deferring realtime Muhafız)
# ---------------------------------------------------------------------------

def is_category_deferrable(category: str) -> bool:
    """Return False for real-time Guardian security monitoring (never disabled or deferred)."""
    key = str(category or "").strip().lower()
    if key in NON_DEFERRABLE_CATEGORIES:
        return False
    return key in DEFERRABLE_JOB_CATEGORIES_TR


def record_deferred_job(
    job_id: str,
    category: str,
    title_tr: str,
    *,
    reason_tr: str = "",
    resume_hint_tr: str = "",
) -> dict[str, Any]:
    """Record a background job deferred during Game Mode. Refuses real-time Guardian monitoring."""
    key = str(category or "").strip().lower()
    jid = str(job_id or "").strip()
    if not jid:
        return {"deferred": False, "reason_tr": "Geçersiz görev kimliği."}
    if key in NON_DEFERRABLE_CATEGORIES:
        return {
            "deferred": False,
            "protected": True,
            "category": key,
            "reason_tr": "Gerçek zamanlı Muhafız güvenlik izlemesi oyun modunda asla ertelenmez veya kapatılmaz.",
        }
    cat_label = DEFERRABLE_JOB_CATEGORIES_TR.get(key, key or "arka plan işi")
    item = {
        "job_id": jid,
        "category": key,
        "category_label_tr": cat_label,
        "title_tr": str(title_tr or cat_label).strip()[:160],
        "reason_tr": str(reason_tr or "Oyun modu etkin olduğu için ertelendi.").strip()[:200],
        "resume_hint_tr": str(
            resume_hint_tr or "Oyun kapandıktan sonra kademeli olarak devam edecek."
        ).strip()[:200],
        "deferred_at": time.time(),
    }
    with _DEFERRED_LOCK:
        _DEFERRED_JOBS[jid] = item
    return {"deferred": True, "job": dict(item)}


def list_deferred_jobs(*, category: str = "") -> list[dict[str, Any]]:
    cat_f = str(category or "").strip().lower()
    with _DEFERRED_LOCK:
        rows = list(_DEFERRED_JOBS.values())
    if cat_f:
        rows = [r for r in rows if r.get("category") == cat_f]
    rows.sort(key=lambda r: float(r.get("deferred_at") or 0.0), reverse=True)
    return [dict(r) for r in rows]


def clear_deferred_jobs(job_id: str | None = None, *, category: str = "") -> int:
    cat_f = str(category or "").strip().lower()
    with _DEFERRED_LOCK:
        if job_id is not None:
            removed = 1 if _DEFERRED_JOBS.pop(str(job_id), None) is not None else 0
            return removed
        if cat_f:
            keys = [k for k, v in _DEFERRED_JOBS.items() if v.get("category") == cat_f]
            for k in keys:
                _DEFERRED_JOBS.pop(k, None)
            return len(keys)
        count = len(_DEFERRED_JOBS)
        _DEFERRED_JOBS.clear()
        return count


# ---------------------------------------------------------------------------
# Plain-Turkish UI status summary for Smart Game Mode
# ---------------------------------------------------------------------------

def game_mode_status_summary(
    *,
    force: bool = False,
    cooldown_s: float = DEFAULT_POST_GAME_COOLDOWN_S,
    include_consumption: bool = True,
    include_resources: bool = False,
    proc_root: Path = Path("/proc"),
    sys_root: Path = Path("/sys"),
) -> dict[str, Any]:
    """Plain-Turkish status summary for Controller / top-bar indicator and proactive assistant."""
    st = detect_workload(force=force, cooldown_s=cooldown_s)
    gaming = bool(st.get("gaming"))
    cooldown_active = bool(st.get("cooldown_active"))
    since_end = st.get("seconds_since_game_end")
    cooldown_remaining_s = (
        round(max(0.0, float(cooldown_s) - float(since_end)), 1)
        if (cooldown_active and since_end is not None)
        else 0.0
    )
    games = list(st.get("active_games") or [])
    game_display = ", ".join(games[:2]) if games else ""

    if gaming:
        mode = "active"
        status_label_tr = "Oyun Modu Etkin"
        game_part = f" ({game_display})" if game_display else ""
        status_detail_tr = (
            f"Oyun algılandı{game_part}; ağır arka plan işleri ertelendi, "
            "gerçek zamanlı Muhafız koruması etkin kalmaya devam ediyor."
        )
    elif cooldown_active:
        mode = "cooldown"
        status_label_tr = "Oyun Sonrası Kademeli Devam"
        status_detail_tr = (
            f"Oyun kapandı; ertelenen işler yaklaşık {int(round(cooldown_remaining_s))} sn sonra "
            "kademeli olarak devam edecek. Gerçek zamanlı Muhafız koruması etkin."
        )
    else:
        mode = "normal"
        status_label_tr = "Normal Mod"
        status_detail_tr = "Etkin oyun algılanmadı; tüm bileşenler normal düzende çalışıyor."

    deferred_jobs = list_deferred_jobs()
    consumption = measure_component_consumption(proc_root=proc_root) if include_consumption else None
    resources = (
        read_system_resource_snapshot(proc_root=proc_root, sys_root=sys_root)
        if include_resources
        else None
    )

    consumption_summary_tr = ""
    if consumption is not None:
        consumption_summary_tr = (
            f"Yaver: {consumption['yaver']['pss_mib']:.1f} MiB ({consumption['yaver']['process_count']} süreç) · "
            f"Muhafız: {consumption['muhafiz']['pss_mib']:.1f} MiB ({consumption['muhafiz']['process_count']} süreç) · "
            f"Geliştirici Ajanlar: {consumption['dev_agents']['pss_mib']:.1f} MiB ({consumption['dev_agents']['process_count']} süreç)"
        )

    return {
        "mode": mode,
        "active": gaming,
        "cooldown_active": cooldown_active,
        "defer_heavy": bool(st.get("defer_heavy")),
        "status_label_tr": status_label_tr,
        "status_detail_tr": status_detail_tr,
        "detected_games": games,
        "detected_game_display": game_display,
        "cooldown_remaining_s": cooldown_remaining_s,
        "cooldown_total_s": round(float(cooldown_s), 1),
        "deferred_categories": list(DEFERRABLE_JOB_CATEGORIES_TR.values()),
        "protected_services": list(PROTECTED_GAME_MODE_SERVICES_TR),
        "realtime_guardian_active": True,
        "deferred_jobs": deferred_jobs,
        "deferred_jobs_count": len(deferred_jobs),
        "component_consumption": consumption,
        "consumption_summary_tr": consumption_summary_tr,
        "resource_snapshot": resources,
        "policy_note_tr": GAME_MODE_POLICY_NOTE_TR,
    }


# ---------------------------------------------------------------------------
# Learning Resource Guard — MemAvailable-based hysteresis & manual/auto separation
# ---------------------------------------------------------------------------

LEARNING_PAUSE_MEM_AVAIL_PCT = 20.0
LEARNING_RESUME_MEM_AVAIL_PCT = 28.0
LEARNING_PAUSE_CPU_PCT = 85.0
LEARNING_RESUME_CPU_PCT = 70.0

LEARNING_STATE_LABELS_TR: dict[str, str] = {
    "active": "Etkin",
    "auto_paused": "Kaynak/oyun nedeniyle otomatik duraklatıldı",
    "manually_paused": "Elle duraklatıldı",
    "manually_off": "Öğrenme kapalı",
}

GUARDIAN_UNAFFECTED_NOTE_TR = (
    "Zorunlu Muhafız güvenlik izlemesi öğrenme ayarlarıyla kapatılmaz; her zaman etkin kalır."
)


def read_mem_available_pct(*, proc_root: Path = Path("/proc")) -> dict[str, Any]:
    """Read real Linux MemAvailable percentage from /proc/meminfo (page cache is NOT counted as RAM pressure)."""
    info = _read_ram_info(Path(proc_root))
    total_mib = info.get("total_mib")
    avail_mib = info.get("available_mib")
    avail_pct: float | None = None
    if total_mib is not None and avail_mib is not None and total_mib > 0:
        avail_pct = round(max(0.0, min(100.0, (avail_mib / total_mib) * 100.0)), 1)
    return {
        "total_mib": total_mib,
        "available_mib": avail_mib,
        "mem_available_pct": avail_pct,
        "used_pct": info.get("used_pct"),
    }


def _extract_learning_prefs(prefs: Any) -> dict[str, Any]:
    if prefs is None:
        return {}
    if isinstance(prefs, dict):
        return dict(prefs)
    vals = getattr(prefs, "values", None)
    if isinstance(vals, dict):
        return dict(vals)
    return {}


class LearningResourceGuard:
    """Hysteresis resource gate for learning & background maintenance.

    Strictly separates:
    - `manually_off` (learningAutoEnabled=False): NEVER auto-resumes.
    - `manually_paused` (learningManualPaused=True): NEVER auto-resumes.
    - `auto_paused` (game / MemAvailable < 20% / CPU > 85%): holds until
      MemAvailable > 28% AND CPU < 70% AND game + cooldown ended, then auto-resumes.
    - `active`: learning allowed.
    Real-time Guardian (`Muhafız`) security monitoring is NEVER affected or disabled.
    """

    def __init__(
        self,
        *,
        pause_mem_avail_pct: float = LEARNING_PAUSE_MEM_AVAIL_PCT,
        resume_mem_avail_pct: float = LEARNING_RESUME_MEM_AVAIL_PCT,
        pause_cpu_pct: float = LEARNING_PAUSE_CPU_PCT,
        resume_cpu_pct: float = LEARNING_RESUME_CPU_PCT,
    ) -> None:
        self.pause_mem_avail_pct = float(pause_mem_avail_pct)
        self.resume_mem_avail_pct = float(resume_mem_avail_pct)
        self.pause_cpu_pct = float(pause_cpu_pct)
        self.resume_cpu_pct = float(resume_cpu_pct)
        self._lock = threading.Lock()
        self._auto_paused = False
        self._last_pause_reason = ""

    def reset(self) -> None:
        with self._lock:
            self._auto_paused = False
            self._last_pause_reason = ""

    def evaluate(
        self,
        prefs: Any = None,
        *,
        mem_available_pct: float | None = None,
        cpu_pct: float | None = None,
        gaming: bool | None = None,
        cooldown_active: bool | None = None,
        active_games: list[str] | None = None,
        proc_root: Path = Path("/proc"),
        sample_live: bool = True,
    ) -> dict[str, Any]:
        p = _extract_learning_prefs(prefs)
        auto_enabled = bool(p.get("learningAutoEnabled", True))
        manual_paused = bool(p.get("learningManualPaused", False))
        manual_reason = str(p.get("learningManualPauseReason") or "").strip()
        pause_in_games = bool(p.get("learningPauseInGames", True))
        pause_on_ram = bool(p.get("learningPauseOnHighRam", True))
        pause_on_cpu = bool(p.get("learningPauseOnHighCpu", True))

        # Sample live telemetry if not explicitly provided
        eff_mem_pct = mem_available_pct
        eff_cpu_pct = cpu_pct
        eff_gaming = gaming
        eff_cooldown = cooldown_active
        eff_games = list(active_games) if active_games is not None else []

        if sample_live:
            if eff_mem_pct is None:
                eff_mem_pct = read_mem_available_pct(proc_root=proc_root).get("mem_available_pct")
            if eff_cpu_pct is None:
                eff_cpu_pct = _read_cpu_info(Path(proc_root)).get("usage_pct")
            if eff_gaming is None or eff_cooldown is None:
                wl = detect_workload()
                if eff_gaming is None:
                    eff_gaming = bool(wl.get("gaming"))
                if eff_cooldown is None:
                    eff_cooldown = bool(wl.get("cooldown_active"))
                if not eff_games:
                    eff_games = list(wl.get("active_games") or [])
        else:
            eff_gaming = bool(eff_gaming)
            eff_cooldown = bool(eff_cooldown)

        base_metrics = {
            "auto_enabled": auto_enabled,
            "manual_paused": manual_paused,
            "mem_available_pct": round(float(eff_mem_pct), 1) if eff_mem_pct is not None else None,
            "cpu_pct": round(float(eff_cpu_pct), 1) if eff_cpu_pct is not None else None,
            "gaming": bool(eff_gaming),
            "cooldown_active": bool(eff_cooldown),
            "active_games": eff_games,
            "guardian_always_active": True,
            "guardian_affected": False,
            "guardian_note_tr": GUARDIAN_UNAFFECTED_NOTE_TR,
        }

        # 1. Master manual OFF — NEVER auto-resumes even when system is idle
        if not auto_enabled:
            with self._lock:
                self._auto_paused = False
            return {
                **base_metrics,
                "state": "manually_off",
                "allowed": False,
                "auto_resume_allowed": False,
                "state_label_tr": LEARNING_STATE_LABELS_TR["manually_off"],
                "pause_reason_tr": "Otomatik öğrenme kullanıcı tarafından kapatıldı; elle açılana kadar başlatılmaz.",
            }

        # 2. Manual temporary pause — NEVER auto-resumes when RAM/CPU/game recover
        if manual_paused:
            with self._lock:
                self._auto_paused = False
            reason_tr = manual_reason or "Kullanıcı tarafından geçici olarak duraklatıldı; devam ettirilene kadar bekleniyor."
            return {
                **base_metrics,
                "state": "manually_paused",
                "allowed": False,
                "auto_resume_allowed": False,
                "state_label_tr": LEARNING_STATE_LABELS_TR["manually_paused"],
                "pause_reason_tr": reason_tr,
            }

        # 3. Resource / game automatic pause with hysteresis
        trigger_reasons: list[str] = []
        if pause_in_games and eff_gaming:
            gname = ", ".join(eff_games[:2])
            trigger_reasons.append(f"Oyun etkin ({gname})" if gname else "Oyun etkin")
        if pause_on_ram and eff_mem_pct is not None and float(eff_mem_pct) < self.pause_mem_avail_pct:
            trigger_reasons.append(
                f"Kullanılabilir bellek düşük (%{float(eff_mem_pct):.0f} < %{self.pause_mem_avail_pct:.0f})"
            )
        if pause_on_cpu and eff_cpu_pct is not None and float(eff_cpu_pct) > self.pause_cpu_pct:
            trigger_reasons.append(
                f"İşlemci kullanımı yüksek (%{float(eff_cpu_pct):.0f} > %{self.pause_cpu_pct:.0f})"
            )

        with self._lock:
            if trigger_reasons:
                self._auto_paused = True
                self._last_pause_reason = "; ".join(trigger_reasons) + "."
            elif self._auto_paused:
                # Hysteresis: remain paused until ALL resume thresholds clear
                hold_reasons: list[str] = []
                if pause_in_games and (eff_gaming or eff_cooldown):
                    hold_reasons.append(
                        "Oyun sonrası sakinleşme penceresi sürüyor"
                        if eff_cooldown and not eff_gaming
                        else "Oyun etkin"
                    )
                if pause_on_ram and eff_mem_pct is not None and float(eff_mem_pct) <= self.resume_mem_avail_pct:
                    hold_reasons.append(
                        f"Kullanılabilir belleğin %{self.resume_mem_avail_pct:.0f} üzerine çıkması bekleniyor "
                        f"(şu an %{float(eff_mem_pct):.0f})"
                    )
                if pause_on_cpu and eff_cpu_pct is not None and float(eff_cpu_pct) >= self.resume_cpu_pct:
                    hold_reasons.append(
                        f"İşlemci yükünün %{self.resume_cpu_pct:.0f} altına inmesi bekleniyor "
                        f"(şu an %{float(eff_cpu_pct):.0f})"
                    )
                if hold_reasons:
                    self._last_pause_reason = "; ".join(hold_reasons) + "."
                else:
                    self._auto_paused = False
                    self._last_pause_reason = ""

            if self._auto_paused:
                return {
                    **base_metrics,
                    "state": "auto_paused",
                    "allowed": False,
                    "auto_resume_allowed": True,
                    "state_label_tr": LEARNING_STATE_LABELS_TR["auto_paused"],
                    "pause_reason_tr": self._last_pause_reason or "Sistem kaynakları yoğun olduğu için otomatik duraklatıldı.",
                }

        return {
            **base_metrics,
            "state": "active",
            "allowed": True,
            "auto_resume_allowed": True,
            "state_label_tr": LEARNING_STATE_LABELS_TR["active"],
            "pause_reason_tr": "",
        }


_DEFAULT_LEARNING_GUARD = LearningResourceGuard()


def evaluate_learning_resource_gate(
    prefs: Any = None,
    *,
    guard: LearningResourceGuard | None = None,
    mem_available_pct: float | None = None,
    cpu_pct: float | None = None,
    gaming: bool | None = None,
    cooldown_active: bool | None = None,
    active_games: list[str] | None = None,
    proc_root: Path = Path("/proc"),
    sample_live: bool = True,
) -> dict[str, Any]:
    """Evaluate learning resource & manual pause gate with hysteresis."""
    g = guard or _DEFAULT_LEARNING_GUARD
    return g.evaluate(
        prefs,
        mem_available_pct=mem_available_pct,
        cpu_pct=cpu_pct,
        gaming=gaming,
        cooldown_active=cooldown_active,
        active_games=active_games,
        proc_root=proc_root,
        sample_live=sample_live,
    )


def learning_runtime_status(
    prefs: Any = None,
    *,
    guard: LearningResourceGuard | None = None,
    mem_available_pct: float | None = None,
    cpu_pct: float | None = None,
    gaming: bool | None = None,
    cooldown_active: bool | None = None,
    active_games: list[str] | None = None,
    proc_root: Path = Path("/proc"),
    sample_live: bool = True,
) -> dict[str, Any]:
    """Return full runtime status (`active` | `auto_paused` | `manually_paused` | `manually_off`)."""
    return evaluate_learning_resource_gate(
        prefs,
        guard=guard,
        mem_available_pct=mem_available_pct,
        cpu_pct=cpu_pct,
        gaming=gaming,
        cooldown_active=cooldown_active,
        active_games=active_games,
        proc_root=proc_root,
        sample_live=sample_live,
    )


def is_learning_allowed(
    prefs: Any = None,
    *,
    guard: LearningResourceGuard | None = None,
    mem_available_pct: float | None = None,
    cpu_pct: float | None = None,
    gaming: bool | None = None,
    cooldown_active: bool | None = None,
    active_games: list[str] | None = None,
    proc_root: Path = Path("/proc"),
    sample_live: bool = True,
) -> bool:
    """Return True iff learning is currently allowed (neither manually off/paused nor auto-paused)."""
    return bool(
        evaluate_learning_resource_gate(
            prefs,
            guard=guard,
            mem_available_pct=mem_available_pct,
            cpu_pct=cpu_pct,
            gaming=gaming,
            cooldown_active=cooldown_active,
            active_games=active_games,
            proc_root=proc_root,
            sample_live=sample_live,
        ).get("allowed")
    )

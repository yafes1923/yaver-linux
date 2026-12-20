"""Unified, cached, low-overhead active gaming & heavy workload detector.

Replaces scattered /proc game lists across guardian, realtime_guardian,
automation, portal, screen_watch, ocr_worker, and learning/maintenance so
every background subsystem throttles consistently during gameplay or high GPU load.
"""
from __future__ import annotations

import os
from pathlib import Path
import threading
import time
from typing import Any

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

_CACHE_LOCK = threading.Lock()
_CACHE_TS = 0.0
_CACHE_TTL_S = 2.0
_CACHE_VALUE: dict[str, Any] = {}
_WAS_GAMING = False
_LAST_GAMING_ENDED_MONOTONIC = 0.0

_GPU_CACHE_TS = 0.0
_GPU_CACHE_TTL_S = 0.35
_GPU_CACHE_VALUE = -1


def read_gpu_busy_percent(*, force: bool = False) -> int:
    """Fast sysfs GPU busy percentage (cached 0.35s, zero subprocesses). Returns -1 if unavailable."""
    global _GPU_CACHE_TS, _GPU_CACHE_VALUE
    now = time.monotonic()
    if not force and now - _GPU_CACHE_TS < _GPU_CACHE_TTL_S:
        return _GPU_CACHE_VALUE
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


def read_memory_pressure() -> dict[str, Any]:
    """Read Linux MemAvailable (MiB) and PSI memory.some.avg10 without spawning subprocesses."""
    mem_avail_mib: float | None = None
    psi_some_avg10: float | None = None
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii", errors="ignore").splitlines()[:16]:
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
        (mem_avail_mib is not None and mem_avail_mib < 2560.0)
        or (psi_some_avg10 is not None and psi_some_avg10 >= 8.0)
    )
    return {
        "mem_available_mib": mem_avail_mib,
        "psi_mem_some_avg10": psi_some_avg10,
        "memory_pressure": pressure,
    }


def _scan_proc_workloads() -> tuple[list[str], list[str]]:
    """Single lightweight pass over /proc to find running games and heavy workloads."""
    games: list[str] = []
    heavy: list[str] = []
    seen_g: set[str] = set()
    seen_h: set[str] = set()
    proc_root = Path("/proc")
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return games, heavy
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            comm = (entry / "comm").read_text(encoding="utf-8", errors="ignore").strip().casefold()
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
            raw_cmd = (entry / "cmdline").read_bytes()[:512]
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
    with _CACHE_LOCK:
        _CACHE_TS = 0.0
        _CACHE_VALUE = {}
        _WAS_GAMING = False
        _LAST_GAMING_ENDED_MONOTONIC = 0.0
    _GPU_CACHE_TS = 0.0
    _GPU_CACHE_VALUE = -1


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

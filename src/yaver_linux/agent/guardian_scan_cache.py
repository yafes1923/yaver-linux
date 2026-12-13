"""Lightweight file scan cache, signature-epoch invalidation, and zero-subprocess load/thermal controller.

Design goals:
- Prevent rescanning unchanged clean files by keying on (path, ino, size, mtime_ns, ctime_ns, sig_fp).
- Automatically invalidate cached clean entries whenever threat signatures (rules.json, YARA-X .yrx,
  or ClamAV .cvd/.cld databases) change.
- Never cache infected/suspicious files as clean.
- Assess gaming, CPU/GPU load, and CPU/GPU/NVMe temperatures in <2 ms with ZERO subprocess forks.
- Lower scan worker CPU (`os.nice`) and Linux I/O priority (`ioprio_set` IDLE/BE7) to keep gaming/desktop smooth.
"""
from __future__ import annotations

from contextlib import closing
import ctypes
import ctypes.util
import hashlib
import json
import os
from pathlib import Path
import platform
import sqlite3
import stat
import time
from typing import Any

SCANNER_CACHE_EPOCH = "v1"
_MAX_CACHE_ROWS = 200_000

_GAME_PROC_NAMES: frozenset[str] = frozenset((
    "cs2", "dota2", "gamescope", "wine64-preloader", "wineserver", "proton",
    "cyberpunk2077.exe", "eldenring.exe", "valorant", "hl2_linux", "factorio",
    "minecraft-launcher", "lutris", "heroic", "theforest.exe", "mangohud",
    "apex", "r5apex.exe", "gta5.exe", "witcher3.exe", "bg3", "bg3_dx11.exe",
))
_HEAVY_WORKLOAD_NAMES: frozenset[str] = frozenset((
    "gcc", "g++", "cc1", "cc1plus", "clang", "clang++", "rustc", "cargo",
    "ninja", "make", "cmake", "ld", "lld", "mold", "makepkg",
    "ffmpeg", "blender", "gst-launch-1.0", "x264", "x265", "handbrakecli",
))


def apply_low_io_and_cpu_priority(*, nice_inc: int = 15) -> None:
    """Apply low CPU nice value and Linux idle/best-effort-7 I/O scheduling class (zero subprocess)."""
    try:
        cur = os.nice(0)
        if cur < nice_inc:
            os.nice(nice_inc - cur)
    except OSError:
        pass
    try:
        arch = platform.machine().lower()
        # Linux SYS_ioprio_set syscall numbers
        sys_ioprio_set = 251 if arch in ("x86_64", "amd64") else (30 if arch in ("aarch64", "arm64") else None)
        if sys_ioprio_set is None:
            return
        libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
        # IOPRIO_WHO_PROCESS = 1; IOPRIO_CLASS_IDLE = 3 (shift 13); IOPRIO_CLASS_BE = 2, prio 7
        ioprio_idle = (3 << 13) | 0
        ioprio_be_low = (2 << 13) | 7
        rc = libc.syscall(sys_ioprio_set, 1, 0, ioprio_idle)
        if rc != 0:
            libc.syscall(sys_ioprio_set, 1, 0, ioprio_be_low)
    except Exception:
        pass


def read_fast_hwmon_temps() -> dict[str, float | None]:
    """Read primary CPU (Tctl/Package), GPU (edge), and NVMe (Composite) temperatures from /sys/class/hwmon (<1 ms)."""
    out: dict[str, float | None] = {"cpu_c": None, "gpu_c": None, "nvme_c": None}
    hwmon_root = Path("/sys/class/hwmon")
    if not hwmon_root.is_dir():
        return out
    preferred_labels = {
        "cpu_c": ("tctl", "tdie", "package id 0", "cpu"),
        "gpu_c": ("edge",),
        "nvme_c": ("composite",),
    }
    try:
        for hdir in hwmon_root.iterdir():
            name_p = hdir / "name"
            try:
                chip = name_p.read_text(encoding="utf-8", errors="ignore").strip().lower()
            except OSError:
                continue
            target_key = None
            if chip in ("k10temp", "coretemp", "zenpower", "cpu_thermal", "acpitz"):
                target_key = "cpu_c"
            elif chip in ("amdgpu", "nouveau", "radeon"):
                target_key = "gpu_c"
            elif chip.startswith("nvme"):
                target_key = "nvme_c"
            if not target_key:
                continue
            prefs = preferred_labels[target_key]
            labeled_val: float | None = None
            fallback_val: float | None = None
            for tin in sorted(hdir.glob("temp*_input")):
                try:
                    raw = int(tin.read_text(encoding="utf-8", errors="ignore").strip())
                except (OSError, ValueError):
                    continue
                val_c = raw / 1000.0 if raw > 200 else float(raw)
                if not (0.0 < val_c < 130.0):
                    continue
                lbl_p = tin.with_name(tin.name.replace("_input", "_label"))
                lbl = ""
                if lbl_p.is_file():
                    try:
                        lbl = lbl_p.read_text(encoding="utf-8", errors="ignore").strip().lower()
                    except OSError:
                        lbl = ""
                if any(p == lbl or p in lbl for p in prefs):
                    labeled_val = round(val_c, 1)
                    break
                if fallback_val is None and tin.name == "temp1_input":
                    fallback_val = round(val_c, 1)
                elif fallback_val is None:
                    fallback_val = round(val_c, 1)
            picked = labeled_val if labeled_val is not None else fallback_val
            if picked is not None and (out[target_key] is None or picked > out[target_key]):
                out[target_key] = picked
    except OSError:
        pass
    return out


def read_gpu_busy_percent() -> float | None:
    """Read GPU busy percentage directly from /sys/class/drm/card*/device/gpu_busy_percent (zero subprocess)."""
    drm_root = Path("/sys/class/drm")
    if not drm_root.is_dir():
        return None
    best: float | None = None
    try:
        for card in drm_root.glob("card[0-9]*"):
            busy_p = card / "device" / "gpu_busy_percent"
            if not busy_p.is_file():
                continue
            try:
                val = float(busy_p.read_text(encoding="utf-8", errors="ignore").strip())
            except (OSError, ValueError):
                continue
            if 0.0 <= val <= 100.0 and (best is None or val > best):
                best = val
    except OSError:
        pass
    return best


def _detect_gaming_and_heavy_fast() -> tuple[list[str], list[str]]:
    """Fast /proc scan for running games (including Steam/Proton/CS2) and heavy compile/render tasks."""
    games: list[str] = []
    heavy: list[str] = []
    try:
        entries = os.listdir("/proc")
    except OSError:
        return games, heavy
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            comm = Path(f"/proc/{entry}/comm").read_text(encoding="utf-8", errors="ignore").strip().lower()
        except OSError:
            continue
        if comm in _GAME_PROC_NAMES:
            if comm not in games:
                games.append(comm)
            continue
        if comm in _HEAVY_WORKLOAD_NAMES:
            if comm not in heavy:
                heavy.append(comm)
            continue
        # Detect Steam native/Proton games launched from steamapps/common (excluding steam client itself)
        if comm not in ("steam", "steamwebhelper", "python", "python3", "bash", "sh"):
            try:
                cmd = Path(f"/proc/{entry}/cmdline").read_bytes()[:512].decode("utf-8", errors="ignore").lower()
            except OSError:
                continue
            if "steamapps/common/" in cmd and "steamlinuxruntime" not in cmd:
                if comm and comm not in games:
                    games.append(comm)
    return games[:6], heavy[:6]


def read_fast_cpu_percent(sample_s: float = 0.08) -> float | None:
    """Measure instantaneous system-wide CPU usage directly from /proc/stat (zero subprocess)."""
    def _read():
        line = Path("/proc/stat").read_text(encoding="utf-8", errors="ignore").splitlines()[0]
        parts = [int(x) for x in line.split()[1:9]]
        idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
        total = sum(parts)
        return idle, total
    try:
        i0, t0 = _read()
        time.sleep(max(0.02, min(0.25, float(sample_s))))
        i1, t1 = _read()
        dt = t1 - t0
        if dt <= 0:
            return None
        return round(max(0.0, min(100.0, (1.0 - (i1 - i0) / float(dt)) * 100.0)), 1)
    except Exception:
        return None


def assess_system_load_and_thermals(
    *,
    cpu_pct_hint: float | None = None,
    cpu_high_load_ratio: float = 0.75,
    gpu_high_busy_pct: float = 60.0,
    cpu_throttle_c: float = 74.0,
    cpu_critical_c: float = 85.0,
    nvme_throttle_c: float = 58.0,
    nvme_critical_c: float = 68.0,
    gpu_throttle_c: float = 76.0,
    gpu_critical_c: float = 88.0,
) -> dict[str, Any]:
    """Evaluate gaming, system load, and temperatures to decide whether to defer or throttle heavy scans."""
    games, heavy = _detect_gaming_and_heavy_fast()
    gpu_busy = read_gpu_busy_percent()
    temps = read_fast_hwmon_temps()
    cpu_c = temps.get("cpu_c")
    gpu_c = temps.get("gpu_c")
    nvme_c = temps.get("nvme_c")

    ncpu = max(1, os.cpu_count() or 1)
    try:
        load1 = float(os.getloadavg()[0])
    except OSError:
        load1 = 0.0
    load_ratio = round(load1 / float(ncpu), 2)
    cpu_pct = cpu_pct_hint if cpu_pct_hint is not None else read_fast_cpu_percent(0.08)

    gaming = bool(games)
    heavy_workload = bool(heavy)
    high_cpu = load_ratio >= cpu_high_load_ratio or (cpu_pct is not None and cpu_pct >= 65.0)
    high_gpu = gpu_busy is not None and gpu_busy >= gpu_high_busy_pct
    high_load = bool(high_cpu or high_gpu)

    thermal_critical = bool(
        (cpu_c is not None and cpu_c >= cpu_critical_c)
        or (nvme_c is not None and nvme_c >= nvme_critical_c)
        or (gpu_c is not None and gpu_c >= gpu_critical_c)
    )
    thermal_high = bool(
        thermal_critical
        or (cpu_c is not None and cpu_c >= cpu_throttle_c)
        or (nvme_c is not None and nvme_c >= nvme_throttle_c)
        or (gpu_c is not None and gpu_c >= gpu_throttle_c)
    )

    defer_reason_tr = ""
    if gaming:
        defer_reason_tr = f"Oyun etkin ({', '.join(games[:2])})"
    elif thermal_critical:
        defer_reason_tr = "Sıcaklık yüksek olduğu için ağır tarama ertelendi"
    elif high_gpu:
        defer_reason_tr = f"Ekran kartı yükü yüksek (%{gpu_busy:.0f})"
    elif heavy_workload:
        defer_reason_tr = f"Yoğun işlem etkin ({', '.join(heavy[:2])})"
    elif high_cpu:
        cpu_str = f"%{cpu_pct:.0f}" if cpu_pct is not None else f"oran {load_ratio:.2f}"
        defer_reason_tr = f"İşlemci yükü yüksek ({cpu_str})"

    throttle_delay_s = 0.0
    if thermal_critical:
        throttle_delay_s = 0.35
    elif thermal_high:
        throttle_delay_s = 0.12
    elif gaming or high_load:
        throttle_delay_s = 0.08

    return {
        "gaming": gaming,
        "game_procs": games,
        "heavy_workload": heavy_workload,
        "heavy_procs": heavy,
        "high_load": high_load,
        "cpu_pct": cpu_pct,
        "load1": round(load1, 2),
        "load_ratio": load_ratio,
        "gpu_busy_pct": gpu_busy,
        "cpu_temp_c": cpu_c,
        "gpu_temp_c": gpu_c,
        "nvme_temp_c": nvme_c,
        "thermal_high": thermal_high,
        "thermal_critical": thermal_critical,
        "defer_heavy": bool(gaming or heavy_workload or high_load or thermal_critical),
        "defer_reason_tr": defer_reason_tr,
        "throttle_delay_s": throttle_delay_s,
    }


def compute_signature_fingerprint(
    *,
    feed_dir: Path | None = None,
    clam_db_dir: Path | None = None,
) -> str:
    """Compute a deterministic fingerprint of all active AV signature sources.

    Any update to rules.json, yara_forge_core.yrx, or ClamAV .cvd/.cld files changes this digest,
    automatically invalidating cached clean file entries.
    """
    parts: list[str] = [f"epoch={SCANNER_CACHE_EPOCH}"]

    current_dir: Path | None = None
    if feed_dir is not None:
        fd = Path(feed_dir)
        if (fd / "current").is_dir():
            current_dir = fd / "current"
        elif (fd / "guardian-feeds" / "current").is_dir():
            current_dir = fd / "guardian-feeds" / "current"
        elif fd.name == "current" and fd.is_dir():
            current_dir = fd

    if current_dir is not None:
        for fname in ("rules.json", "yara_forge_core.yrx"):
            fp = current_dir / fname
            try:
                st = fp.stat()
                if fname == "rules.json" and st.st_size <= 8 * 1024 * 1024:
                    digest = hashlib.sha256(fp.read_bytes()).hexdigest()[:24]
                    parts.append(f"{fname}:{st.st_size}:{st.st_mtime_ns}:{digest}")
                else:
                    parts.append(f"{fname}:{st.st_size}:{st.st_mtime_ns}")
            except OSError:
                parts.append(f"{fname}:missing")

    # Include ClamAV database file headers/versions when present
    db_dirs: list[Path] = []
    if clam_db_dir is not None:
        db_dirs.append(Path(clam_db_dir))
    elif current_dir is not None:
        db_dirs.append(current_dir.parent / "clamav")
    db_dirs.append(Path("/var/lib/clamav"))
    seen_stems: set[str] = set()
    for d in db_dirs:
        if not d.is_dir():
            continue
        for cand in sorted(d.glob("*.c[lv]d")):
            if cand.is_symlink() or not cand.is_file():
                continue
            stem = cand.stem.casefold()
            if stem in seen_stems:
                continue
            seen_stems.add(stem)
            try:
                st = cand.stat()
                with cand.open("rb") as fh:
                    hdr = fh.read(128).decode("ascii", errors="ignore").split("\x00", 1)[0].strip()
                parts.append(f"clam:{cand.name}:{st.st_size}:{st.st_mtime_ns}:{hdr[:64]}")
            except OSError:
                continue

    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]


class ScanCache:
    """Persistent, low-write SQLite cache of unchanged clean files keyed by signature fingerprint."""

    def __init__(self, cache_path: Path) -> None:
        self.path = Path(cache_path)
        self._initialized = False

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        conn = sqlite3.connect(str(self.path), timeout=5.0)
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA busy_timeout=5000")
        if not self._initialized:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS file_scan_cache (
                    path TEXT PRIMARY KEY,
                    ino INTEGER NOT NULL,
                    size INTEGER NOT NULL,
                    mtime_ns INTEGER NOT NULL,
                    ctime_ns INTEGER NOT NULL,
                    sig_fp TEXT NOT NULL,
                    scanned_at REAL NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_fsc_sig ON file_scan_cache(sig_fp)")
            conn.commit()
            self._initialized = True
        return closing(conn)

    @staticmethod
    def _stat_tuple(path: str | Path) -> tuple[int, int, int, int] | None:
        try:
            st = os.lstat(path)
            if not stat.S_ISREG(st.st_mode):
                return None
            return (int(st.st_ino), int(st.st_size), int(st.st_mtime_ns), int(st.st_ctime_ns))
        except OSError:
            return None

    def is_clean(self, path: str | Path, sig_fp: str) -> bool:
        st = self._stat_tuple(path)
        if st is None:
            return False
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT ino, size, mtime_ns, ctime_ns, sig_fp FROM file_scan_cache WHERE path = ?",
                    (str(path),),
                ).fetchone()
            return bool(row and row[4] == sig_fp and tuple(row[:4]) == st)
        except sqlite3.Error:
            return False

    def filter_unchanged(self, paths: list[str], sig_fp: str) -> tuple[list[str], int]:
        """Return `(paths_to_scan, cached_clean_count)` using chunked lookups."""
        if not paths:
            return [], 0
        stats_map: dict[str, tuple[int, int, int, int]] = {}
        for p in paths:
            st = self._stat_tuple(p)
            if st is not None:
                stats_map[p] = st
        if not stats_map:
            return [], 0

        cached: dict[str, tuple[int, int, int, int]] = {}
        keys = list(stats_map.keys())
        try:
            with self._connect() as conn:
                for i in range(0, len(keys), 400):
                    chunk = keys[i:i + 400]
                    placeholders = ",".join("?" for _ in chunk)
                    rows = conn.execute(
                        f"SELECT path, ino, size, mtime_ns, ctime_ns FROM file_scan_cache "
                        f"WHERE sig_fp = ? AND path IN ({placeholders})",
                        [sig_fp, *chunk],
                    ).fetchall()
                    for r in rows:
                        cached[str(r[0])] = (int(r[1]), int(r[2]), int(r[3]), int(r[4]))
        except sqlite3.Error:
            return list(stats_map.keys()), 0

        to_scan: list[str] = []
        skipped = 0
        for p, st in stats_map.items():
            if cached.get(p) == st:
                skipped += 1
            else:
                to_scan.append(p)
        return to_scan, skipped

    def record_clean_batch(self, paths: list[str], sig_fp: str) -> int:
        """Persist clean scanned files in ONE transaction and prune obsolete signature epochs."""
        if not paths:
            return 0
        now = time.time()
        rows: list[tuple[str, int, int, int, int, str, float]] = []
        for p in paths:
            st = self._stat_tuple(p)
            if st is not None:
                rows.append((p, st[0], st[1], st[2], st[3], sig_fp, now))
        if not rows:
            return 0
        try:
            with self._connect() as conn:
                conn.executemany(
                    "INSERT OR REPLACE INTO file_scan_cache(path, ino, size, mtime_ns, ctime_ns, sig_fp, scanned_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    rows,
                )
                # Drop entries belonging to superseded signature sets
                conn.execute("DELETE FROM file_scan_cache WHERE sig_fp != ?", (sig_fp,))
                cnt = conn.execute("SELECT COUNT(*) FROM file_scan_cache").fetchone()[0]
                if cnt > _MAX_CACHE_ROWS:
                    conn.execute(
                        "DELETE FROM file_scan_cache WHERE path IN ("
                        "SELECT path FROM file_scan_cache ORDER BY scanned_at ASC LIMIT ?)",
                        (cnt - _MAX_CACHE_ROWS,),
                    )
                conn.commit()
            return len(rows)
        except sqlite3.Error:
            return 0

    def invalidate(self) -> None:
        try:
            if not self.path.exists():
                return
            with self._connect() as conn:
                conn.execute("DELETE FROM file_scan_cache")
                conn.commit()
        except sqlite3.Error:
            pass

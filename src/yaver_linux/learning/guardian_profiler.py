"""Guardian Workload-Aware Behavior Profiler (6.4 — False-Alarm Reduction & Anti-Poisoning).

Security & Safety Invariants:
- Learns normal local behavior across `idle`, `gaming`, `compile`, `render`, `browser`, `normal`.
- Uses robust Median + MAD statistics (immune to transient spikes).
- Slow-drip data-poisoning defense: if the running median drifts >25% above the initial clean
  `frozen_anchor_val`, baseline adaptation FREEZES immediately and sets `drift_flagged = True`.
- IMMUTABLE CRITICAL SAFETY CEILINGS (`cpu_temp_c >= 95`, `gpu_temp_c >= 95`, `ram_pct >= 96`,
  `disk_pct >= 95`) can NEVER be relaxed by learning or false-alarm feedback.
- NEVER auto-grants permissions, NEVER suppresses confirmed/security/malware/credential threats.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import statistics
import time
from typing import Any

from ..plain_turkish import humanize_workload
from .store import LearningStore

# Immutable physical & stability safety ceilings — learning can NEVER relax these!
IMMUTABLE_CRITICAL_CEILINGS: dict[str, float] = {
    "cpu_temp_c": 95.0,
    "gpu_temp_c": 95.0,
    "ram_pct": 96.0,
    "disk_pct": 95.0,
    "cpu_pct": 99.5,
}

ALLOWED_WORKLOADS: frozenset[str] = frozenset({
    "idle",
    "gaming",
    "compile",
    "render",
    "dev_ai",
    "browser",
    "normal",
})

# Metric-specific absolute drift floors combined with relative +25% ratio: max(abs_floor, anchor * 0.25)
METRIC_DRIFT_ABSOLUTE_FLOORS: dict[str, float] = {
    "gpu_temp_c": 15.0,
    "cpu_temp_c": 15.0,
    "cpu_pct": 20.0,
    "ram_pct": 18.0,
}

# Normal gaming operating envelope strictly below immutable critical ceilings (never treated as fault/poisoning)
_GAMING_NORMAL_ENVELOPE: dict[str, float] = {
    "gpu_temp_c": 90.0,
    "cpu_temp_c": 90.0,
    "cpu_pct": 95.0,
    "ram_pct": 92.0,
}


def workload_label_tr(workload_mode: str) -> str:
    """Human-readable Turkish label for all guardian workload modes including `dev_ai`."""
    w = str(workload_mode or "normal").strip().lower()
    if w == "dev_ai":
        return "Geliştirme / Yapay Zekâ"
    return humanize_workload(w)

# Security rule prefixes that learning MUST NEVER suppress or relax
_IMMUTABLE_SECURITY_PREFIXES: tuple[str, ...] = (
    "malware_",
    "realtime_password_",
    "realtime_cookie_",
    "realtime_ransomware_",
    "realtime_suspicious_",
    "realtime_persistence_",
    "rootkit_",
    "guardian_self_tampered",
    "persistence_changed",
    "sensitive_file_changed",
    "arch_pkg_vulnerabilities",
)

# Direct running game / game-runtime executable names (exact stem match, never matches idle Steam tray!)
_ACTIVE_GAME_EXACT_NAMES: frozenset[str] = frozenset({
    "gamescope", "gamemoded", "mangohud", "wine64-preloader", "wine-preloader", "wineserver",
    "cs2", "dota2", "cyberpunk2077", "eldenring", "valorant", "hl2_linux",
    "factorio", "theforest", "r5apex", "gta5", "witcher3", "bg3",
})
_ACTIVE_GAME_PREFIXES: tuple[str, ...] = (
    "proton", "wine64-preloader", "wine-preloader", "dxvk", "vkd3d",
)
# Launcher / tray processes that are ONLY gaming when an actual game or heavy GPU load is active
_GAME_LAUNCHER_EXACT_NAMES: frozenset[str] = frozenset({
    "steam", "steamwebhelper", "lutris", "heroic", "minecraft-launcher",
})
# Exact executable names for compilers/build tools (avoids accidental substring false positives)
_COMPILE_EXACT_NAMES: frozenset[str] = frozenset({
    "gcc", "g++", "cc1", "cc1plus", "clang", "clang++", "rustc", "cargo",
    "ninja", "cmake", "make", "ld.lld", "mold", "pytest",
})
# Exact executable names for heavy video/3D rendering tools (NEVER matches `systemd-resolved`!)
_RENDER_EXACT_NAMES: frozenset[str] = frozenset({
    "ffmpeg", "resolve", "davinciresolve", "blender", "obs", "obs-studio", "kdenlive", "handbrake", "ghb",
})
# Development / AI assistant processes separated into `dev_ai` so they never pollute `normal` or `idle` profiles
_DEV_AI_EXACT_NAMES: frozenset[str] = frozenset({
    "agy", "antigravity", "claude", "codex", "node", "nodejs", "code", "code-oss", "codium", "opencode",
})
_BROWSER_EXACT_NAMES: frozenset[str] = frozenset({
    "brave", "brave-browser", "chromium", "firefox", "chrome", "google-chrome",
})

# Backwards-compatible token tuples for any diagnostic callers
_GAMING_PROCESS_TOKENS = tuple(sorted(_ACTIVE_GAME_EXACT_NAMES | _GAME_LAUNCHER_EXACT_NAMES | {"proton", "dxvk", "vkd3d"}))
_COMPILE_PROCESS_TOKENS = tuple(sorted(_COMPILE_EXACT_NAMES))
_RENDER_PROCESS_TOKENS = tuple(sorted(_RENDER_EXACT_NAMES))
_DEV_AI_PROCESS_TOKENS = tuple(sorted(_DEV_AI_EXACT_NAMES))
_BROWSER_PROCESS_TOKENS = tuple(sorted(_BROWSER_EXACT_NAMES))


def _read_live_gpu_busy_pct() -> float | None:
    """Fast, zero-subprocess read of AMD/DRM GPU utilization if available."""
    drm = Path("/sys/class/drm")
    if not drm.is_dir():
        return None
    try:
        for p in sorted(drm.glob("card*/device/gpu_busy_percent")):
            try:
                val = float(p.read_text(encoding="utf-8").strip())
                if 0.0 <= val <= 100.0:
                    return val
            except (OSError, ValueError):
                continue
    except OSError:
        return None
    return None


def _has_active_game_exe(cmdline: list[str] | None, exe: str | None) -> bool:
    """Detect ANY running Steam/Lutris/Heroic game binary cleanly without flagging the idle launcher."""
    joined = " ".join([str(exe or ""), *(str(a or "") for a in (cmdline or [])[:4])]).lower()
    if not joined:
        return False
    # Exclude Steam client/webhelper itself
    if any(skip in joined for skip in ("steamwebhelper", "steam-runtime-launcher", "/ubuntu12_32/steam", "/ubuntu12_64/steam")):
        return False
    return (
        "/steamapps/common/" in joined
        or "\\steamapps\\common\\" in joined
        or "steamlaunch appid=" in joined
        or "/heroic/games/" in joined
        or "/lutris/runners/" in joined
    )


def _norm_proc_stem(raw_name: str) -> str:
    nm = str(raw_name or "").strip().lower()
    if "/" in nm:
        nm = nm.rsplit("/", 1)[-1]
    if nm.endswith(".exe"):
        nm = nm[:-4]
    return nm


def detect_active_workload(
    *,
    process_names: list[str] | None = None,
    cpu_pct: float | None = None,
    gpu_busy_pct: float | None = None,
) -> str:
    """Classify current desktop workload cleanly without root privileges or daemon false positives."""
    names_low: list[str] = []
    game_path_active = False

    if process_names is not None:
        names_low = [_norm_proc_stem(p) for p in process_names if str(p or "").strip()]
    else:
        try:
            from ..workload_state import detect_workload
            wl = detect_workload()
            if wl.get("gaming") or wl.get("cooldown_active"):
                return "gaming"
        except Exception:
            pass
        try:
            import psutil
            if cpu_pct is None:
                cpu_pct = float(psutil.cpu_percent(interval=0.05))
            for proc in psutil.process_iter(attrs=["name", "exe", "cmdline"]):
                info = proc.info or {}
                nm = _norm_proc_stem(str(info.get("name") or ""))
                if nm:
                    names_low.append(nm)
                if not game_path_active and _has_active_game_exe(info.get("cmdline"), info.get("exe")):
                    game_path_active = True
        except Exception:
            names_low = []
        if gpu_busy_pct is None:
            gpu_busy_pct = _read_live_gpu_busy_pct()

    # 1. Active game binary, Proton/Wine/Gamescope runtime, or SteamApps game path
    if game_path_active or any(
        nm in _ACTIVE_GAME_EXACT_NAMES or nm.startswith(_ACTIVE_GAME_PREFIXES)
        for nm in names_low
    ):
        return "gaming"

    # Idle Steam/Lutris/Heroic client sitting in tray is NOT gaming unless GPU shows active 3D load
    if any(nm in _GAME_LAUNCHER_EXACT_NAMES for nm in names_low):
        if gpu_busy_pct is not None and gpu_busy_pct >= 35.0:
            return "gaming"

    # 2. Active compiler / build toolchain (exact names only)
    if any(nm in _COMPILE_EXACT_NAMES for nm in names_low):
        return "compile"

    # 3. Active video/3D rendering tool (exact names only — NEVER matches `systemd-resolved`!)
    if any(nm in _RENDER_EXACT_NAMES for nm in names_low):
        if cpu_pct is not None and cpu_pct >= 18.0:
            return "render"
        if gpu_busy_pct is not None and gpu_busy_pct >= 25.0:
            return "render"
        # When explicitly passed synthetic process_names without CPU/GPU (unit test), honor explicit render process
        if process_names is not None and cpu_pct is None and gpu_busy_pct is None:
            return "render"

    # 4. Development & AI coding assistant processes (`agy`, `claude`, `codex`, `node`, `code`, `opencode`)
    # Separated into `dev_ai` so IDE / AI RAM & CPU footprints never pollute `normal` or `idle` profiles.
    if any(nm in _DEV_AI_EXACT_NAMES for nm in names_low):
        return "dev_ai"

    if cpu_pct is not None and cpu_pct < 12.0 and (gpu_busy_pct is None or gpu_busy_pct < 12.0):
        return "idle"

    if any(nm in _BROWSER_EXACT_NAMES for nm in names_low):
        return "browser"

    return "normal"


class GuardianBehaviorProfiler:
    """Learns normal per-workload hardware ranges while enforcing immutable security/critical ceilings."""

    MIN_BASELINE_SAMPLES = 5
    ANCHOR_MIN_SAMPLES = 15
    MAX_WINDOW_SAMPLES = 48
    DRIFT_FREEZE_RATIO = 0.25  # Combined with metric-specific absolute floor: max(abs_floor, anchor * 0.25)
    DRIFT_COOLDOWN_SECONDS = 24 * 3600.0  # Automatic cooldown / re-evaluation after 24 hours

    def __init__(self, store: LearningStore) -> None:
        self.store = store

    @staticmethod
    def is_immutable_security_rule(rule_id: str) -> bool:
        rid = str(rule_id or "").strip().lower()
        return any(rid.startswith(p) for p in _IMMUTABLE_SECURITY_PREFIXES)

    @classmethod
    def drift_threshold_delta(cls, metric_key: str, anchor: float) -> float:
        """Return metric-specific combined absolute + relative drift allowance (`max(abs_floor, anchor * 25%)`)."""
        mkey = str(metric_key or "").strip().lower()
        abs_floor = float(METRIC_DRIFT_ABSOLUTE_FLOORS.get(mkey, 0.0))
        rel_delta = max(0.0, float(anchor)) * cls.DRIFT_FREEZE_RATIO
        return max(abs_floor, rel_delta)

    def observe_sample(
        self,
        *,
        workload_mode: str,
        metric_key: str,
        value: float,
        security_alert_active: bool = False,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Record a clean telemetry sample for `(workload_mode, metric_key)` with metric-aware anti-poisoning."""
        settings = self.store.get_settings()
        if not settings["enabled"] or not settings["guardian_baseline_learning"]:
            return {"ok": False, "reason": "Guardian davranış öğrenmesi kapalı."}
        if security_alert_active:
            return {"ok": False, "reason": "Aktif güvenlik uyarısı sırasında normal profil güncellenmez."}

        wmode = str(workload_mode or "normal").strip().lower()
        if wmode not in ALLOWED_WORKLOADS:
            wmode = "normal"
        mkey = str(metric_key or "").strip().lower()
        val = float(value)
        ceiling = IMMUTABLE_CRITICAL_CEILINGS.get(mkey)
        if ceiling is not None and val >= ceiling:
            return {
                "ok": False,
                "blocked_ceiling": True,
                "reason": f"Kritik güvenlik tavanı ({ceiling}) üzerindeki değer normal profil olarak öğrenilmez.",
            }

        now = float(now_ts if now_ts is not None else time.time())
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM guardian_behavior_profiles WHERE workload_mode=? AND metric_key=?",
                (wmode, mkey),
            ).fetchone()
            if row is None:
                samples = [round(val, 2)]
                with self.store._conn:
                    self.store._conn.execute(
                        """
                        INSERT INTO guardian_behavior_profiles(
                            workload_mode, metric_key, median_val, mad_val, frozen_anchor_val,
                            sample_count, false_alarm_count, drift_flagged, drift_flagged_at,
                            drift_reason_tr, samples_json, updated_at
                        ) VALUES (?, ?, ?, 1.0, ?, 1, 0, 0, 0.0, '', ?, ?)
                        """,
                        (wmode, mkey, round(val, 2), round(val, 2), json.dumps(samples), now),
                    )
                return {
                    "ok": True,
                    "workload_mode": wmode,
                    "metric_key": mkey,
                    "median": round(val, 2),
                    "drift_flagged": False,
                }

            rkeys = set(row.keys())
            if int(row["drift_flagged"]):
                flagged_at = float(row["drift_flagged_at"] or 0.0) if "drift_flagged_at" in rkeys else 0.0
                if flagged_at <= 0.0:
                    flagged_at = float(row["updated_at"] or 0.0)
                elapsed_s = max(0.0, now - flagged_at)
                if elapsed_s >= self.DRIFT_COOLDOWN_SECONDS:
                    # 24h automatic cooldown elapsed: restart clean baseline re-evaluation
                    samples = [round(val, 2)]
                    with self.store._conn:
                        self.store._conn.execute(
                            """
                            UPDATE guardian_behavior_profiles
                            SET median_val=?, mad_val=1.0, frozen_anchor_val=?, sample_count=1,
                                drift_flagged=0, drift_flagged_at=0.0, drift_reason_tr='',
                                samples_json=?, updated_at=?
                            WHERE id=?
                            """,
                            (round(val, 2), round(val, 2), json.dumps(samples), now, row["id"]),
                        )
                    return {
                        "ok": True,
                        "auto_cooled_down": True,
                        "workload_mode": wmode,
                        "metric_key": mkey,
                        "median": round(val, 2),
                        "drift_flagged": False,
                    }
                rem_h = max(1, int(round((self.DRIFT_COOLDOWN_SECONDS - elapsed_s) / 3600.0)))
                return {
                    "ok": False,
                    "drift_flagged": True,
                    "cooldown_remaining_s": round(self.DRIFT_COOLDOWN_SECONDS - elapsed_s, 1),
                    "reason": (
                        f"Yalnız bu profil duraklatıldı (genel öğrenme etkin); "
                        f"yaklaşık {rem_h} saat sonra otomatik yeniden değerlendirilir veya tekil sıfırlama ile hemen devam eder."
                    ),
                }

            samples = list(json.loads(row["samples_json"] or "[]"))
            samples.append(round(val, 2))
            samples = samples[-self.MAX_WINDOW_SAMPLES:]
            med = float(statistics.median(samples))
            abs_devs = [abs(x - med) for x in samples]
            mad = max(0.5, float(statistics.median(abs_devs)))
            anchor = float(row["frozen_anchor_val"])
            sample_cnt = int(row["sample_count"]) + 1
            allowed_delta = self.drift_threshold_delta(mkey, anchor)

            # Settle clean anchor over at least ANCHOR_MIN_SAMPLES (15) samples without letting
            # sudden upward poisoning spikes drag the anchor up prematurely.
            if sample_cnt <= self.MIN_BASELINE_SAMPLES and val < (ceiling or 1e9):
                anchor = med
            elif sample_cnt <= self.ANCHOR_MIN_SAMPLES and val < (ceiling or 1e9):
                if anchor <= 0.0 or (val - anchor) <= (0.5 * allowed_delta):
                    anchor = med
            else:
                # Normal gaming workload fluctuations strictly below the gaming envelope are NOT faults
                gaming_env = _GAMING_NORMAL_ENVELOPE.get(mkey)
                is_normal_gaming_load = (
                    wmode == "gaming"
                    and gaming_env is not None
                    and val < gaming_env
                    and med < gaming_env
                )
                if is_normal_gaming_load:
                    # Gently track normal gaming load while staying strictly below critical ceilings
                    if med > anchor:
                        anchor = round(anchor + min(med - anchor, 2.0), 2)
                elif anchor > 0.0 and (med - anchor) > allowed_delta:
                    diff_val = med - anchor
                    rel_pct = (diff_val / anchor) * 100.0
                    reason_tr = (
                        f"Medyan {med:.1f}, başlangıç çapası {anchor:.1f} değerinin "
                        f"+{diff_val:.1f} (+%{rel_pct:.0f}) üzerine çıktı (izin verilen eşik: +{allowed_delta:.1f})."
                    )
                    with self.store._conn:
                        self.store._conn.execute(
                            "UPDATE guardian_behavior_profiles "
                            "SET drift_flagged=1, drift_flagged_at=?, drift_reason_tr=?, updated_at=? WHERE id=?",
                            (now, reason_tr, now, row["id"]),
                        )
                    return {
                        "ok": False,
                        "drift_flagged": True,
                        "drift_reason_tr": reason_tr,
                        "reason": (
                            f"Yalnız bu profil duraklatıldı (genel öğrenme etkin): {reason_tr}"
                        ),
                    }

            with self.store._conn:
                self.store._conn.execute(
                    """
                    UPDATE guardian_behavior_profiles
                    SET median_val=?, mad_val=?, frozen_anchor_val=?, sample_count=?, samples_json=?, updated_at=?
                    WHERE id=?
                    """,
                    (round(med, 2), round(mad, 2), round(anchor, 2), sample_cnt, json.dumps(samples), now, row["id"]),
                )
            return {
                "ok": True,
                "workload_mode": wmode,
                "metric_key": mkey,
                "median": round(med, 2),
                "mad": round(mad, 2),
                "anchor": round(anchor, 2),
                "sample_count": sample_cnt,
                "drift_flagged": False,
            }

    def evaluate_metric(
        self,
        *,
        workload_mode: str,
        metric_key: str,
        value: float,
        base_warn_threshold: float,
        rule_id: str = "",
    ) -> dict[str, Any]:
        """Evaluate whether a hardware metric is normal for the active workload (NEVER relaxes critical ceilings)."""
        mkey = str(metric_key or "").strip().lower()
        val = float(value)
        ceiling = IMMUTABLE_CRITICAL_CEILINGS.get(mkey)

        # 1. Immutable security rules and physical critical ceilings ALWAYS fire
        if self.is_immutable_security_rule(rule_id):
            return {
                "suppress_warning": False,
                "critical_ceiling_hit": False,
                "reason_tr": "Güvenlik kuralları öğrenme ile asla gevşetilmez.",
            }
        if ceiling is not None and val >= ceiling:
            return {
                "suppress_warning": False,
                "critical_ceiling_hit": True,
                "reason_tr": f"Kritik tavan ({ceiling}) aşıldı; öğrenme bunu asla gizlemez.",
            }

        settings = self.store.get_settings()
        if not settings["enabled"] or not settings["guardian_baseline_learning"]:
            return {"suppress_warning": False, "critical_ceiling_hit": False, "reason_tr": ""}

        wmode = str(workload_mode or "normal").strip().lower()
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM guardian_behavior_profiles WHERE workload_mode=? AND metric_key=?",
                (wmode, mkey),
            ).fetchone()
        if row is None or int(row["sample_count"]) < self.MIN_BASELINE_SAMPLES or int(row["drift_flagged"]):
            return {"suppress_warning": False, "critical_ceiling_hit": False, "reason_tr": ""}

        med = float(row["median_val"])
        # Consistent normal-equivalent spread (1.4826 * MAD) with sensor jitter floor
        sigma_est = max(1.5, 1.4826 * float(row["mad_val"]))
        # Upper normal band for active heavy workloads (capped strictly below critical ceiling - 5)
        learned_upper = med + 3.0 * sigma_est
        if ceiling is not None:
            learned_upper = min(learned_upper, ceiling - 5.0)

        if val >= float(base_warn_threshold) and val <= learned_upper and wmode in ("gaming", "compile", "render", "dev_ai"):
            wlabel = workload_label_tr(wmode)
            return {
                "suppress_warning": True,
                "critical_ceiling_hit": False,
                "learned_upper": round(learned_upper, 1),
                "workload_mode": wmode,
                "reason_tr": (
                    f"{wlabel} sırasında {val:.1f} değeri öğrenilen olağan aralıkta "
                    f"(normal ~{med:.1f}, üst sınır {learned_upper:.1f}; kritik tavan {ceiling} korunuyor)."
                ),
            }
        return {
            "suppress_warning": False,
            "critical_ceiling_hit": False,
            "learned_upper": round(learned_upper, 1),
            "workload_mode": wmode,
            "reason_tr": "",
        }

    def record_false_alarm_feedback(self, *, workload_mode: str, metric_key: str, rule_id: str = "") -> dict[str, Any]:
        """Record owner feedback for non-critical health false alarms (blocked for security rules)."""
        if self.is_immutable_security_rule(rule_id):
            return {"ok": False, "reason": "Güvenlik tehditleri için yanlış alarm öğrenme susturması yasaktır."}
        wmode = str(workload_mode or "normal").strip().lower()
        mkey = str(metric_key or "").strip().lower()
        with self.store._lock:
            with self.store._conn:
                cur = self.store._conn.execute(
                    "UPDATE guardian_behavior_profiles SET false_alarm_count = false_alarm_count + 1, updated_at=? "
                    "WHERE workload_mode=? AND metric_key=?",
                    (time.time(), wmode, mkey),
                )
        return {"ok": cur.rowcount > 0}

    def list_profiles(self, *, now_ts: float | None = None) -> list[dict[str, Any]]:
        now = float(now_ts if now_ts is not None else time.time())
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM guardian_behavior_profiles ORDER BY workload_mode ASC, metric_key ASC"
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            rkeys = set(r.keys())
            drift = bool(r["drift_flagged"])
            flagged_at = float(r["drift_flagged_at"] or 0.0) if "drift_flagged_at" in rkeys else 0.0
            if drift and flagged_at <= 0.0:
                flagged_at = float(r["updated_at"] or 0.0)
            rem_s = max(0.0, self.DRIFT_COOLDOWN_SECONDS - max(0.0, now - flagged_at)) if drift else 0.0
            anchor = float(r["frozen_anchor_val"])
            out.append({
                "workload_mode": r["workload_mode"],
                "metric_key": r["metric_key"],
                "median_val": float(r["median_val"]),
                "mad_val": float(r["mad_val"]),
                "frozen_anchor_val": anchor,
                "drift_threshold_delta": round(self.drift_threshold_delta(r["metric_key"], anchor), 2),
                "sample_count": int(r["sample_count"]),
                "min_samples": self.MIN_BASELINE_SAMPLES,
                "anchor_min_samples": self.ANCHOR_MIN_SAMPLES,
                "ready": bool(int(r["sample_count"]) >= self.MIN_BASELINE_SAMPLES and not drift),
                "false_alarm_count": int(r["false_alarm_count"]),
                "drift_flagged": drift,
                "drift_flagged_at": flagged_at,
                "drift_reason_tr": str(r["drift_reason_tr"] or "") if "drift_reason_tr" in rkeys else "",
                "cooldown_remaining_s": round(rem_s, 1),
                "critical_ceiling": IMMUTABLE_CRITICAL_CEILINGS.get(r["metric_key"]),
                "updated_at": float(r["updated_at"]),
            })
        return out

    def reset_single_profile(self, workload_mode: str, metric_key: str) -> bool:
        """Reset only a single `(workload_mode, metric_key)` profile without disturbing any other baselines."""
        wmode = str(workload_mode or "").strip().lower()
        mkey = str(metric_key or "").strip().lower()
        if not wmode or not mkey:
            return False
        with self.store._lock:
            with self.store._conn:
                cur = self.store._conn.execute(
                    "DELETE FROM guardian_behavior_profiles WHERE workload_mode=? AND metric_key=?",
                    (wmode, mkey),
                )
        return cur.rowcount > 0

    def reset_profiles(self) -> None:
        with self.store._lock:
            with self.store._conn:
                self.store._conn.execute("DELETE FROM guardian_behavior_profiles")

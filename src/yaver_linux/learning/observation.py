"""Lightweight 24–48 Hour Real-Usage Observation Telemetry (Phase 6 Final).

Guarantees:
- Append-only `0o600` JSONL log (`<runtime>/learning/observation_48h.jsonl`), written ONLY on
  real learning events (never on idle ticks — zero idle SSD writes).
- Measures real wall-clock elapsed hours, process PSS RAM (MiB), process CPU seconds, cumulative
  storage write bytes (`/proc/self/io`), SQLite DB size, learning counts, and quota usage.
- Strictly honest: `ready_for_24h_verdict` and `ready_for_48h_verdict` remain `False` until
  genuine wall-clock 24h / 48h has elapsed (NEVER simulates or fabricates elapsed hours).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import time
from typing import Any

from .store import LearningStore


def read_process_resource_snapshot() -> dict[str, float]:
    """Read lightweight Linux /proc metrics for the current Yaver process."""
    pss_mib = 0.0
    try:
        rollup = Path("/proc/self/smaps_rollup").read_text(encoding="utf-8", errors="ignore")
        for line in rollup.splitlines():
            if line.startswith("Pss:"):
                kb = float(line.split()[1])
                pss_mib = round(kb / 1024.0, 2)
                break
    except OSError:
        pass

    write_kb = 0.0
    try:
        io_txt = Path("/proc/self/io").read_text(encoding="utf-8", errors="ignore")
        for line in io_txt.splitlines():
            if line.startswith("write_bytes:"):
                write_kb = round(float(line.split()[1]) / 1024.0, 2)
                break
    except OSError:
        pass

    t = os.times()
    cpu_s = round(float(t.user + t.system), 3)
    return {
        "pss_mib": pss_mib,
        "cpu_seconds": cpu_s,
        "proc_write_kib": write_kb,
    }


class LearningObservationTracker:
    """Zero-idle-write tracker for genuine 24–48 hour real-usage observation."""

    def __init__(self, store: LearningStore) -> None:
        self.store = store
        self.log_path = store.learning_dir / "observation_48h.jsonl"

    def record_sample(
        self,
        *,
        event_kind: str,
        duration_ms: int = 0,
        quota_used_pct: float = 0.0,
        note: str = "",
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Append one compact JSONL sample (only called on real events, never idle ticks)."""
        now = float(now_ts if now_ts is not None else time.time())
        res = read_process_resource_snapshot()
        counts = self.store.summary_counts()
        db_size_kib = round(self.store.db_path.stat().st_size / 1024.0, 2) if self.store.db_path.is_file() else 0.0
        entry = {
            "ts": round(now, 3),
            "event": str(event_kind or "sample")[:40],
            "pss_mib": res["pss_mib"],
            "cpu_seconds": res["cpu_seconds"],
            "proc_write_kib": res["proc_write_kib"],
            "db_size_kib": db_size_kib,
            "duration_ms": max(0, int(duration_ms or 0)),
            "quota_used_pct": round(float(quota_used_pct or 0.0), 3),
            "episodes": counts["episodes"],
            "lessons_active": counts["lessons_active"],
            "skills_active": counts["skills_active"],
            "note": str(note or "")[:160],
        }
        self.log_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        line = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")
        fd = os.open(self.log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
        return entry

    def summarize(self, *, now_ts: float | None = None) -> dict[str, Any]:
        """Return an honest summary of real elapsed observation time and measured resource footprint."""
        now = float(now_ts if now_ts is not None else time.time())
        samples: list[dict[str, Any]] = []
        if self.log_path.is_file() and not self.log_path.is_symlink():
            try:
                for raw in self.log_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        samples.append(json.loads(raw))
                    except json.JSONDecodeError:
                        continue
            except OSError:
                pass

        if not samples:
            return {
                "active": False,
                "sample_count": 0,
                "started_at": 0.0,
                "elapsed_hours": 0.0,
                "ready_for_24h_verdict": False,
                "ready_for_48h_verdict": False,
                "peak_pss_mib": 0.0,
                "total_quota_used_pct": 0.0,
                "status_tr": "24–48 saatlik gerçek kullanım gözlemi hazır · İlk görev veya araştırmayla başlar",
            }

        started_at = min(float(s.get("ts") or now) for s in samples)
        elapsed_h = round(max(0.0, (now - started_at) / 3600.0), 2)
        ready_24 = elapsed_h >= 24.0
        ready_48 = elapsed_h >= 48.0
        peak_pss = round(max((float(s.get("pss_mib") or 0.0) for s in samples), default=0.0), 1)
        last_db_kib = round(float(samples[-1].get("db_size_kib") or 0.0), 1)
        total_quota = round(sum(float(s.get("quota_used_pct") or 0.0) for s in samples), 2)

        if ready_48:
            status_tr = f"48 saatlik gerçek kullanım gözlemi tamamlandı ({elapsed_h:.1f} saat · {len(samples)} ölçüm · tepe RAM {peak_pss:.0f} MiB)"
        elif ready_24:
            status_tr = f"24 saatlik eşik geçti, 48 saat gözlemi sürüyor ({elapsed_h:.1f}/48 saat · {len(samples)} ölçüm · tepe RAM {peak_pss:.0f} MiB)"
        else:
            status_tr = f"24–48 saatlik gerçek kullanım gözlemi sürüyor ({elapsed_h:.1f}/24 saat · {len(samples)} ölçüm · süre henüz dolmadı)"

        return {
            "active": True,
            "sample_count": len(samples),
            "started_at": started_at,
            "elapsed_hours": elapsed_h,
            "ready_for_24h_verdict": ready_24,
            "ready_for_48h_verdict": ready_48,
            "peak_pss_mib": peak_pss,
            "db_size_kib": last_db_kib,
            "total_quota_used_pct": total_quota,
            "status_tr": status_tr,
        }

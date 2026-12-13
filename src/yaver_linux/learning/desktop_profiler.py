"""Computer Use & Desktop Method Profiler (6.3 — Lower Latency, Fewer Retries & Screenshots).

Learns which verified control channel (`cli_native`, `dbus_ipc`, `playwright_dom`, `atspi_native`,
`mcp_tool`, `run_batch`, `vision_gui`) is fastest and most reliable for each app + action,
while NEVER weakening KDE Portal, Root mode, or consent boundaries.
"""
from __future__ import annotations

import re
import time
from typing import Any

from .store import LearningStore

# Preferred priority order (higher priority = lower latency, zero/fewer screenshots, lower quota)
METHOD_TIER_PRIORITY: dict[str, int] = {
    "cli_native": 100,
    "dbus_ipc": 95,
    "playwright_dom": 90,
    "atspi_native": 85,
    "mcp_tool": 80,
    "run_batch": 75,
    "vision_gui": 40,
}

METHOD_LABELS_TR: dict[str, str] = {
    "cli_native": "Doğrudan komut/API kanalı",
    "dbus_ipc": "Doğrudan sistem bağlantısı (D-Bus)",
    "playwright_dom": "Tarayıcı doğrudan kontrolü (Playwright)",
    "atspi_native": "Hızlı erişilebilirlik kontrolü (AT-SPI)",
    "mcp_tool": "Doğrudan MCP aracı",
    "run_batch": "Toplu adım yürütme",
    "vision_gui": "Görsel ekran kontrolü",
}


class DesktopMethodProfiler:
    """EWMA latency, reliability, and screenshot profiler per `(app_id, action_kind, method_tier)`."""

    MIN_PROFILE_SAMPLES = 3
    EWMA_ALPHA = 0.30

    def __init__(self, store: LearningStore) -> None:
        self.store = store

    def record_observation(
        self,
        *,
        app_id: str,
        action_kind: str,
        method_tier: str,
        succeeded: bool,
        latency_ms: float,
        screenshots_used: int = 0,
        scroll_ticks: float | None = None,
        settling_ms: float | None = None,
    ) -> dict[str, Any]:
        settings = self.store.get_settings()
        if not settings["enabled"] or not settings["desktop_profiling"]:
            return {"ok": False, "reason": "Masaüstü profilleme kapalı."}

        clean_app = re.sub(r"[^A-Za-z0-9_.\-]", "", str(app_id or "").strip().lower())[:80]
        clean_act = re.sub(r"[^A-Za-z0-9_.\-]", "", str(action_kind or "").strip().lower())[:40]
        clean_tier = str(method_tier or "").strip().lower()
        if not clean_app or not clean_act or clean_tier not in METHOD_TIER_PRIORITY:
            return {"ok": False, "reason": "Geçersiz profil parametresi."}

        lat = max(1.0, min(60000.0, float(latency_ms or 1.0)))
        shots = max(0.0, float(screenshots_used or 0))
        now = time.time()

        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM desktop_method_profiles WHERE app_id=? AND action_kind=? AND method_tier=?",
                (clean_app, clean_act, clean_tier),
            ).fetchone()
            if row is None:
                succ = 1 if succeeded else 0
                fail = 0 if succeeded else 1
                conf = round((succ + 1.0) / (succ + fail + 2.0), 4)
                with self.store._conn:
                    self.store._conn.execute(
                        """
                        INSERT INTO desktop_method_profiles(
                            app_id, action_kind, method_tier, success_count, failure_count,
                            ewma_latency_ms, screenshots_ema, scroll_ticks_ema, settling_ms_p90,
                            confidence, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            clean_app, clean_act, clean_tier, succ, fail, lat, shots,
                            float(scroll_ticks) if scroll_ticks is not None else None,
                            float(settling_ms) if settling_ms is not None else None,
                            conf, now,
                        ),
                    )
            else:
                succ = int(row["success_count"]) + (1 if succeeded else 0)
                fail = int(row["failure_count"]) + (0 if succeeded else 1)
                ewma_lat = (1.0 - self.EWMA_ALPHA) * float(row["ewma_latency_ms"]) + self.EWMA_ALPHA * lat
                ewma_shots = (1.0 - self.EWMA_ALPHA) * float(row["screenshots_ema"] or 0.0) + self.EWMA_ALPHA * shots
                cur_scroll = row["scroll_ticks_ema"]
                if scroll_ticks is not None:
                    cur_scroll = (
                        float(scroll_ticks)
                        if cur_scroll is None
                        else (1.0 - self.EWMA_ALPHA) * float(cur_scroll) + self.EWMA_ALPHA * float(scroll_ticks)
                    )
                cur_settle = row["settling_ms_p90"]
                if settling_ms is not None:
                    cur_settle = max(float(settling_ms), float(cur_settle or 0.0) * 0.92)
                conf = round((succ + 1.0) / (succ + fail + 2.0), 4)
                with self.store._conn:
                    self.store._conn.execute(
                        """
                        UPDATE desktop_method_profiles
                        SET success_count=?, failure_count=?, ewma_latency_ms=?, screenshots_ema=?,
                            scroll_ticks_ema=?, settling_ms_p90=?, confidence=?, updated_at=?
                        WHERE id=?
                        """,
                        (succ, fail, round(ewma_lat, 2), round(ewma_shots, 3), cur_scroll, cur_settle, conf, now, row["id"]),
                    )
        return {"ok": True, "app_id": clean_app, "action_kind": clean_act, "method_tier": clean_tier}

    def recommend_method(self, app_id: str, action_kind: str) -> dict[str, Any] | None:
        clean_app = re.sub(r"[^A-Za-z0-9_.\-]", "", str(app_id or "").strip().lower())[:80]
        clean_act = re.sub(r"[^A-Za-z0-9_.\-]", "", str(action_kind or "").strip().lower())[:40]
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM desktop_method_profiles WHERE app_id=? AND action_kind=? AND success_count >= 1",
                (clean_app, clean_act),
            ).fetchall()
        if not rows:
            return None

        def _score(r: Any) -> float:
            conf = float(r["confidence"])
            prio = METHOD_TIER_PRIORITY.get(r["method_tier"], 50) / 100.0
            lat_penalty = min(0.5, float(r["ewma_latency_ms"]) / 4000.0)
            shot_penalty = min(0.3, float(r["screenshots_ema"] or 0.0) * 0.12)
            return conf * 0.55 + prio * 0.45 - lat_penalty - shot_penalty

        best = max(rows, key=_score)
        return {
            "app_id": best["app_id"],
            "action_kind": best["action_kind"],
            "method_tier": best["method_tier"],
            "method_label_tr": METHOD_LABELS_TR.get(best["method_tier"], best["method_tier"]),
            "ewma_latency_ms": float(best["ewma_latency_ms"]),
            "screenshots_ema": float(best["screenshots_ema"] or 0.0),
            "confidence": float(best["confidence"]),
            "success_count": int(best["success_count"]),
            "failure_count": int(best["failure_count"]),
        }

    def format_advisory_hint(self, app_id: str) -> str:
        clean_app = re.sub(r"[^A-Za-z0-9_.\-]", "", str(app_id or "").strip().lower())[:80]
        if not clean_app:
            return ""
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT DISTINCT action_kind FROM desktop_method_profiles WHERE app_id=? AND success_count >= 1",
                (clean_app,),
            ).fetchall()
        parts: list[str] = []
        for r in rows[:3]:
            rec = self.recommend_method(clean_app, r["action_kind"])
            if rec:
                shot_note = ", ekran görüntüsüz" if rec["screenshots_ema"] <= 0.1 else ""
                parts.append(
                    f"{rec['action_kind']}→{rec['method_tier']} (~{int(round(rec['ewma_latency_ms']))} ms{shot_note})"
                )
        if not parts:
            return ""
        return f"{clean_app} için doğrulanmış hızlı yöntemler: {'; '.join(parts)}."

    def list_profiles(self, *, limit: int = 60) -> list[dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM desktop_method_profiles ORDER BY updated_at DESC LIMIT ?",
                (max(1, min(200, int(limit))),),
            ).fetchall()
        return [
            {
                "app_id": r["app_id"],
                "action_kind": r["action_kind"],
                "method_tier": r["method_tier"],
                "success_count": int(r["success_count"]),
                "failure_count": int(r["failure_count"]),
                "sample_count": int(r["success_count"]) + int(r["failure_count"]),
                "min_samples": self.MIN_PROFILE_SAMPLES,
                "ready": (int(r["success_count"]) + int(r["failure_count"])) >= self.MIN_PROFILE_SAMPLES,
                "ewma_latency_ms": float(r["ewma_latency_ms"]),
                "screenshots_ema": float(r["screenshots_ema"] or 0.0),
                "scroll_ticks_ema": r["scroll_ticks_ema"],
                "settling_ms_p90": r["settling_ms_p90"],
                "confidence": float(r["confidence"]),
                "updated_at": float(r["updated_at"]),
            }
            for r in rows
        ]

    def reset_profiles(self) -> None:
        with self.store._lock:
            with self.store._conn:
                self.store._conn.execute("DELETE FROM desktop_method_profiles")

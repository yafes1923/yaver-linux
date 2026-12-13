"""Phase 6 audit tests: accurate game/render detection, auto-resume (GUI open & closed), live progress/sources, and quota/guard protection."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

from yaver_linux.controller import parse_remaining_quota_pct
from yaver_linux.learning.guardian_profiler import detect_active_workload
from yaver_linux.learning.qt_bridge import LearningCenterBridge
from yaver_linux.learning.researcher import AutonomousResearchService, run_due_research_headless
from yaver_linux.learning.store import LearningStore


def _ensure_qapp() -> QCoreApplication:
    app = QCoreApplication.instance()
    if app is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QCoreApplication([])
    return app


def _pump_until(pred, *, timeout_s: float = 4.0) -> bool:
    app = _ensure_qapp()
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        app.processEvents()
        if pred():
            return True
        time.sleep(0.02)
    app.processEvents()
    return bool(pred())


class Phase6ResearchAutoResumeTests(unittest.TestCase):
    def test_workload_detection_eliminates_systemd_resolved_and_idle_steam_false_positives(self):
        # 1. systemd-resolved + idle steam/steamwebhelper MUST NEVER trigger 'render' or 'gaming'!
        self.assertEqual(
            detect_active_workload(
                process_names=["systemd", "systemd-resolved", "steam", "steamwebhelper", "plasmashell", "python3"],
                cpu_pct=28.0,
                gpu_busy_pct=8.0,
            ),
            "normal",
        )
        # Even at idle CPU with systemd-resolved running, must be 'idle' (NOT 'render'!)
        self.assertEqual(
            detect_active_workload(
                process_names=["systemd-resolved", "steam", "steamwebhelper", "kwin_wayland"],
                cpu_pct=6.0,
                gpu_busy_pct=5.0,
            ),
            "idle",
        )
        # 2. Active game process (cs2 / gamescope / wine64-preloader) -> 'gaming'
        self.assertEqual(
            detect_active_workload(
                process_names=["systemd-resolved", "steam", "cs2"],
                cpu_pct=35.0,
                gpu_busy_pct=70.0,
            ),
            "gaming",
        )
        # 3. Steam launcher + high GPU load (e.g. Proton game without known binary name) -> 'gaming'
        self.assertEqual(
            detect_active_workload(
                process_names=["systemd-resolved", "steam"],
                cpu_pct=42.0,
                gpu_busy_pct=65.0,
            ),
            "gaming",
        )
        # 4. Real video editor / render engine (blender / resolve) at active CPU -> 'render'
        self.assertEqual(
            detect_active_workload(
                process_names=["systemd-resolved", "blender"],
                cpu_pct=40.0,
                gpu_busy_pct=50.0,
            ),
            "render",
        )
        # 5. Real compiler under CPU load -> 'compile'
        self.assertEqual(
            detect_active_workload(
                process_names=["systemd-resolved", "rustc"],
                cpu_pct=45.0,
                gpu_busy_pct=5.0,
            ),
            "compile",
        )

    def test_gui_auto_resume_after_game_closes_and_refresh_button_behavior(self):
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            store = LearningStore(Path(tmp) / "learning.sqlite3")
            store.update_settings(
                enabled=True,
                self_improvement_research=True,
                research_frequency="daily",
                research_idle_only=True,
                research_allow_gui_closed=True,
            )
            fake_payload = {
                "tag_name": "v0.7.69",
                "published_at": "2026-12-08T12:00:00Z",
                "html_url": "https://github.com/agent-sh/computer-use-linux/releases/tag/v0.7.69",
            }
            rs = AutonomousResearchService(store, fetcher=lambda _u: fake_payload)

            # Simulate game running first
            sim_state = {"wl": "gaming", "cpu": 42.0, "ram": 52.0}
            bridge = LearningCenterBridge(
                store,
                researcher=rs,
                quota_pct_getter=lambda: 82.0,
                workload_getter=lambda: (sim_state["wl"], sim_state["cpu"], sim_state["ram"]),
            )
            try:
                # While game is running: status shows paused, blocker explains it will auto-resume
                self.assertIn("Oyun oynandığı için duraklatıldı", bridge.researchStatus["current_state_tr"])
                self.assertIn("otomatik devam eder", bridge.researchStatus["blocker_tr"])
                self.assertFalse(bridge.check_and_auto_resume(allow_network=True))

                # Clicking Yenile while game is running gives immediate timestamped feedback & does NOT create guard spam
                bridge.refreshFromUser()
                self.assertTrue(bridge.researchStatus["last_refreshed_tr"])
                self.assertIn("Güncellendi (", bridge.statusMessage)
                self.assertEqual(len(rs.list_runs(limit=50)), 0)

                # Now the game closes!
                sim_state.update({"wl": "idle", "cpu": 7.0, "ram": 32.0})
                # Calling refreshFromUser in desktop mode immediately clears paused status AND auto-resumes!
                with patch("yaver_linux.learning.qt_bridge.desktop_side_effects_allowed", return_value=True):
                    bridge.refreshFromUser()
                    ok = _pump_until(lambda: (not bridge.researchBusy) and len(bridge.researchRuns) >= 1, timeout_s=4.0)
                self.assertTrue(ok, "Auto-resume must complete after game closes")
                self.assertEqual(len(bridge.researchRuns), 1)
                self.assertEqual(bridge.researchRuns[0]["status"], "completed")
                self.assertTrue(bridge.researchProgress["auto_resumed"])
                self.assertEqual(bridge.researchProgress["percent"], 100)
                self.assertTrue(bridge.researchProgress["topic_title_tr"])
                self.assertGreaterEqual(len(bridge.researchProgress["sources"]), 1)
                self.assertTrue(bridge.researchProgress["sources"][0]["url"].startswith("https://"))
                self.assertIn("otomatik devam etti ve tamamlandı", bridge.statusMessage.casefold())
                # Status is no longer paused!
                self.assertNotIn("duraklatıldı", bridge.researchStatus["current_state_tr"].casefold())
            finally:
                bridge.close()
                store.close()

    def test_run_research_now_streams_live_progress_topic_and_sources(self):
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            store = LearningStore(Path(tmp) / "learning.sqlite3")
            store.update_settings(enabled=True, self_improvement_research=False, research_frequency="manual")

            gate_evt = threading.Event()
            observed_stages: list[dict] = []

            def slow_fetcher(_url: str) -> dict:
                gate_evt.wait(timeout=2.0)
                return {
                    "tag_name": "v0.7.70",
                    "published_at": "2026-12-08T15:00:00Z",
                    "html_url": "https://github.com/agent-sh/computer-use-linux/releases/tag/v0.7.70",
                }

            rs = AutonomousResearchService(store, fetcher=slow_fetcher)
            bridge = LearningCenterBridge(
                store,
                researcher=rs,
                quota_pct_getter=lambda: 75.0,
                workload_getter=lambda: ("idle", 6.0, 28.0),
            )
            bridge.researchProgressChanged.connect(lambda: observed_stages.append(dict(bridge.researchProgress)))
            try:
                bridge.runResearchNow()
                # Wait until live in-flight stage 2 appears with topic + source while fetcher is still waiting
                in_flight = _pump_until(
                    lambda: bridge.researchProgress.get("running") and bridge.researchProgress.get("stage_index", 0) >= 2,
                    timeout_s=2.0,
                )
                self.assertTrue(in_flight, "Live stage 2 progress must be visible while research is running")
                self.assertTrue(bridge.researchBusy)
                self.assertGreaterEqual(int(bridge.researchProgress["percent"]), 40)
                self.assertLess(int(bridge.researchProgress["percent"]), 100)
                self.assertTrue(bridge.researchProgress["topic_title_tr"])
                self.assertGreaterEqual(len(bridge.researchProgress["sources"]), 1)

                # Release fetcher and wait for completion
                gate_evt.set()
                done = _pump_until(lambda: not bridge.researchBusy, timeout_s=4.0)
                self.assertTrue(done)
                self.assertEqual(bridge.researchProgress["percent"], 100)
                self.assertFalse(bridge.researchProgress["running"])
                self.assertIn("v0.7.70", bridge.researchProgress["outcome_tr"])
                self.assertEqual(bridge.researchProgress["sources"][0]["url"], "https://github.com/agent-sh/computer-use-linux/releases/tag/v0.7.70")
                # Confirm multiple incremental progress updates were emitted (stage 1 -> 2 -> 3 -> 4)
                percents = [int(s.get("percent") or 0) for s in observed_stages]
                self.assertIn(40, percents)
                self.assertIn(100, percents)
            finally:
                gate_evt.set()
                bridge.close()
                store.close()

    def test_headless_gui_closed_auto_resume_and_zero_duplicate_guard_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime_dir = Path(tmp)
            db_path = runtime_dir / "learning" / "learning.sqlite3"
            store = LearningStore(db_path)
            store.update_settings(
                enabled=True,
                self_improvement_research=True,
                research_frequency="daily",
                research_idle_only=True,
                research_allow_gui_closed=True,
            )
            store.close()

            # 1. Three consecutive scheduler ticks while a game is running (GUI closed):
            #    MUST pause cleanly AND coalesce into 1 single guard row (never create repeated rows!).
            for _ in range(3):
                r_pause = run_due_research_headless(
                    runtime_dir,
                    allow_network=False,
                    workload_mode="gaming",
                    cpu_pct=45.0,
                    ram_pct=55.0,
                )
                self.assertFalse(r_pause["ok"])
                self.assertEqual(r_pause["code"], "paused_workload_gaming")

            store = LearningStore(db_path)
            try:
                rows_during_game = AutonomousResearchService(store).list_runs(limit=50)
                self.assertEqual(len(rows_during_game), 1, "Repeated headless pauses must NOT create duplicate guard rows")
                self.assertEqual(rows_during_game[0]["repeat_count"], 3)
            finally:
                store.close()

            # 2. Game closes while GUI is STILL closed -> very next headless tick automatically resumes & completes!
            r_resume = run_due_research_headless(
                runtime_dir,
                allow_network=False,
                workload_mode="idle",
                cpu_pct=8.0,
                ram_pct=30.0,
            )
            self.assertTrue(r_resume["ok"], f"Headless auto-resume failed: {r_resume}")
            self.assertEqual(r_resume["status"], "completed")

            # 3. Subsequent headless tick right after completion skips via zero-write preflight ('not_due_yet')
            r_next = run_due_research_headless(
                runtime_dir,
                allow_network=False,
                workload_mode="idle",
                cpu_pct=6.0,
                ram_pct=28.0,
            )
            self.assertFalse(r_next["ok"])
            self.assertEqual(r_next["code"], "not_due_yet")

    def test_quota_and_security_blockers_remain_strict_and_clear(self):
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            store = LearningStore(Path(tmp) / "learning.sqlite3")
            store.update_settings(
                enabled=True,
                self_improvement_research=True,
                research_frequency="daily",
                min_quota_reserve_pct=25,
            )
            rs = AutonomousResearchService(store)
            try:
                # Unknown quota with uses_model=True -> STRICT fail-closed!
                g_unk = rs.check_preconditions(
                    provider="codex", uses_model=True, remaining_quota_pct=None,
                    gui_open=True, workload_mode="idle", cpu_pct=5.0, ram_pct=25.0,
                )
                self.assertFalse(g_unk["allowed"])
                self.assertEqual(g_unk["code"], "blocked_unknown_quota")

                # Low quota (12% < 25%) with uses_model=True -> STRICT block!
                g_low = rs.check_preconditions(
                    provider="codex", uses_model=True, remaining_quota_pct=12.0,
                    gui_open=True, workload_mode="idle", cpu_pct=5.0, ram_pct=25.0,
                )
                self.assertFalse(g_low["allowed"])
                self.assertEqual(g_low["code"], "below_quota_reserve")

                # Paid API -> STRICT ban even with force_manual=True!
                g_paid = rs.check_preconditions(
                    provider="openai_api", uses_model=False, remaining_quota_pct=90.0,
                    gui_open=True, workload_mode="idle", cpu_pct=5.0, ram_pct=25.0, force_manual=True,
                )
                self.assertFalse(g_paid["allowed"])
                self.assertEqual(g_paid["code"], "paid_api_forbidden")

                # Bridge surfaces clear Turkish blocker for low quota and unknown quota!
                br_low = LearningCenterBridge(
                    store, researcher=rs, quota_pct_getter=lambda: 12.0, workload_getter=lambda: ("idle", 5.0, 25.0),
                )
                try:
                    self.assertIn("%12", br_low.researchStatus["quota_label_tr"])
                    self.assertIn("%25", br_low.researchStatus["blocker_tr"])
                    self.assertEqual(br_low.researchStatus["blocker_tone"], "warning")
                finally:
                    br_low.close()

                br_unk = LearningCenterBridge(
                    store, researcher=rs, quota_pct_getter=lambda: None, workload_getter=lambda: ("idle", 5.0, 25.0),
                )
                try:
                    self.assertIn("okunamadı", br_unk.researchStatus["quota_label_tr"].casefold())
                    self.assertIn("kota", br_unk.researchStatus["blocker_tr"].casefold())
                finally:
                    br_unk.close()
            finally:
                store.close()

    def test_controller_quota_parser_uses_binding_minimum_window(self):
        # Multi-window Codex status: 5h has 99% left, Weekly has 12% left -> binding minimum MUST be 12.0!
        self.assertEqual(
            parse_remaining_quota_pct("5 saat: %99 kalan · Haftalık: %12 kalan (yenilenme: 10.12 TSİ)"),
            12.0,
        )
        # Single window -> returns exact value
        self.assertEqual(parse_remaining_quota_pct("Gemini Pro: %64 kalan"), 64.0)
        # Zero remaining -> 0.0 (not None!)
        self.assertEqual(parse_remaining_quota_pct("Codex kotası tükendi (%0 kaldı)."), 0.0)
        # Unknown -> returns None (fail-closed!)
        self.assertIsNone(parse_remaining_quota_pct("Kota bilgisi bağlantıdan sonra gösterilir"))
        self.assertIsNone(parse_remaining_quota_pct(""))


if __name__ == "__main__":
    unittest.main()

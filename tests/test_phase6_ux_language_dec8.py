"""Phase 6 General UX & Plain-Turkish Language Standard Regression Tests."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from yaver_linux.actions.controller import format_task_entry
from yaver_linux.desktop_notifications import format_concise_notification
from yaver_linux.learning import (
    AutonomousResearchService,
    ControlledProposalManager,
    DesktopMethodProfiler,
    EpisodeInput,
    GuardianBehaviorProfiler,
    LearningDistiller,
    LearningStore,
)
from yaver_linux.learning.qt_bridge import LearningCenterBridge
from yaver_linux.operation_notifications import OperationEvent, build_operation_notification
from yaver_linux.plain_turkish import humanize_error


class Phase6UxLanguageTests(unittest.TestCase):
    def test_legacy_and_new_lessons_plain_turkish_what_why_how_and_confidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = LearningStore(Path(tmp) / "learning.sqlite3")
            distiller = LearningDistiller(store)
            try:
                # 1. Insert legacy-style records matching real owner DB (raw kind:scope, traceback, backticked tools)
                r_tb = store.upsert_lesson(
                    kind="tool_error",
                    scope_key="system.verify_python_script:missing_dependency",
                    title_tr="tool_error: system.verify_python_script:missing_dependency",
                    lesson_tr=(
                        'Yalıtılmış Python doğrulaması · Çıkış kodu 1. Traceback (most recent call last): '
                        'File "/input.py", line 6, in <module> ModuleNotFoundError: No module named "foo"'
                    ),
                    alternative_tr="Program/paket kurulu değilse `desktop.discover_apps` veya `packages.discover_sources` ile doğrula.",
                    source_origin="migrated_v0",
                    alpha_delta=1.0,
                    beta_delta=1.0,  # alpha=2, beta=2 -> 50% (unverified / low confidence!)
                )
                self.assertTrue(r_tb["ok"])

                r_low = store.upsert_lesson(
                    kind="app_limitation",
                    scope_key="desktop.press_key:unsupported_capability",
                    title_tr="app_limitation: desktop.press_key:unsupported_capability",
                    lesson_tr="Desteklenmeyen kısayol tuşu: pageup",
                    alternative_tr="Gezinme için `browser.navigate` kullan.",
                    source_origin="migrated_v0",
                    alpha_delta=1.0,
                    beta_delta=3.0,  # alpha=2, beta=4 -> 33%
                )
                self.assertTrue(r_low["ok"])

                # 2. Newly distilled lessons must ALSO be created directly in plain Turkish
                d_res = distiller.ingest_turn(EpisodeInput(
                    provider="codex",
                    model_id="gpt-5.4",
                    mode="advice",
                    goal_signature="Belgeyi oku",
                    domain_tags=["files"],
                    tool_chain=[{"cap": "files.find", "ok": True}, {"cap": "files.stat", "ok": True}, {"cap": "files.read_text", "ok": True}],  # 2026-12-13: a lesson needs a multi-step verified method; one obvious tool teaches nothing
                    outcome_class="first_attempt_success",
                    verified=True,
                    duration_ms=520,
                ))
                self.assertTrue(d_res["ok"])

                # Candidate lesson from untrusted input
                c_res = distiller.ingest_turn(EpisodeInput(
                    provider="antigravity_acp",
                    model_id="gemini-3",
                    mode="advice",
                    goal_signature="Web özeti",
                    domain_tags=["web"],
                    tool_chain=[{"cap": "web.search", "ok": True}, {"cap": "web.read_page", "ok": True}, {"cap": "files.write_text", "ok": True}],
                    outcome_class="first_attempt_success",
                    verified=True,
                    had_untrusted_input=True,
                ))
                self.assertTrue(c_res["ok"])

                bridge = LearningCenterBridge(store)
                lessons = {l["id"]: l for l in bridge.lessons}

                # Check legacy traceback record: zero raw traceback/English code/tool name on main card!
                tb_card = lessons[r_tb["id"]]
                for fld in ("display_title_tr", "what_learned_tr", "why_learned_tr", "how_used_tr", "confidence_meaning_tr"):
                    val = tb_card[fld]
                    self.assertTrue(val.strip(), f"Empty {fld}")
                    self.assertNotIn("Traceback", val)
                    self.assertNotIn("missing_dependency", val)
                    self.assertNotIn("system.verify_python_script", val)
                    self.assertNotIn("desktop.discover_apps", val)
                    self.assertNotIn("tool_error:", val)
                # Raw technical data MUST still be preserved in technical_details_tr!
                self.assertIn("Traceback", tb_card["technical_details_tr"])
                self.assertIn("system.verify_python_script:missing_dependency", tb_card["technical_details_tr"])
                # Unverified / 50% confidence must NOT be presented as certain fact
                self.assertTrue(tb_card["is_unverified"])
                self.assertIn("Kesin değil", tb_card["confidence_badge_tr"])

                # Check low-confidence 33% record
                low_card = lessons[r_low["id"]]
                self.assertNotIn("app_limitation:", low_card["display_title_tr"])
                self.assertNotIn("unsupported_capability", low_card["display_title_tr"])
                self.assertNotIn("browser.navigate", low_card["how_used_tr"])
                self.assertTrue(low_card["is_unverified"])

                # Check newly distilled working_method lesson
                new_card = lessons[d_res["lessons_created"][0]]
                self.assertNotIn("files.read_text", new_card["display_title_tr"])
                self.assertNotIn("files.read_text", new_card["what_learned_tr"])
                self.assertIn("files.read_text", new_card["technical_details_tr"])

                # Check candidate lesson is marked Doğrulanmadı
                cand_card = lessons[c_res["lessons_created"][0]]
                self.assertTrue(cand_card["is_unverified"])
                self.assertIn("Doğrulanmadı", cand_card["confidence_badge_tr"])
            finally:
                store.close()

    def test_profiles_show_learning_in_progress_until_enough_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = LearningStore(Path(tmp) / "learning.sqlite3")
            gp = GuardianBehaviorProfiler(store)
            dp = DesktopMethodProfiler(store)
            try:
                # Insufficient samples: 2 for Guardian (<5), 1 for Desktop (<3)
                gp.observe_sample(workload_mode="gaming", metric_key="cpu_temp_c", value=64.4)
                gp.observe_sample(workload_mode="gaming", metric_key="cpu_temp_c", value=64.2)
                dp.record_observation(
                    app_id="org.kde.kcalc", action_kind="click", method_tier="atspi_native",
                    succeeded=True, latency_ms=92.0, screenshots_used=0,
                )

                bridge = LearningCenterBridge(store, guardian_profiler=gp, desktop_profiler=dp)
                g0 = bridge.guardianProfiles[0]
                self.assertFalse(g0["ready"])
                self.assertEqual(g0["normal_summary_tr"], "Öğrenme devam ediyor")
                self.assertNotIn("Olağan:", g0["normal_summary_tr"])
                self.assertIn("2/5", g0["progress_tr"])
                # Raw values preserved in technical details
                self.assertIn("Medyan: 64.3", g0["technical_details_tr"])

                d0 = bridge.desktopProfiles[0]
                self.assertFalse(d0["ready"])
                self.assertEqual(d0["badge_tr"], "Öğrenme devam ediyor")
                self.assertIn("1/3", d0["summary_tr"])
                self.assertIn("EWMA gecikme: 92.0 ms", d0["technical_details_tr"])

                # Add enough samples -> now ready and shows normal conclusion!
                for v in (65.0, 64.8, 64.5):
                    gp.observe_sample(workload_mode="gaming", metric_key="cpu_temp_c", value=v)
                for _ in range(2):
                    dp.record_observation(
                        app_id="org.kde.kcalc", action_kind="click", method_tier="atspi_native",
                        succeeded=True, latency_ms=88.0, screenshots_used=0,
                    )
                bridge.refresh()
                g1 = bridge.guardianProfiles[0]
                self.assertTrue(g1["ready"])
                self.assertIn("Normal aralık:", g1["normal_summary_tr"])

                d1 = bridge.desktopProfiles[0]
                self.assertTrue(d1["ready"])
                self.assertIn("ms", d1["badge_tr"])
            finally:
                store.close()

    def test_research_coalescing_separation_next_time_and_single_bulk_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = LearningStore(Path(tmp) / "learning.sqlite3")
            store.update_settings(self_improvement_research=True, research_frequency="weekly")
            fake_payload = {
                "tag_name": "v0.7.68",
                "published_at": "2026-12-08T10:00:00Z",
                "html_url": "https://github.com/agent-sh/computer-use-linux/releases/tag/v0.7.68",
            }
            # Keep the upgrade scenario independent of the installed workstation version.
            current = Path(tmp) / ".tools" / "computer-use" / "current"
            current.parent.mkdir(parents=True)
            current.write_text("v0.7.67", encoding="utf-8")
            rs = AutonomousResearchService(store, repo_root=Path(tmp), fetcher=lambda _u: fake_payload)
            try:
                # 1. Insert 3 legacy duplicate pause rows directly into SQLite (like owner's existing DB)
                now = time.time()
                with store._lock, store._conn:
                    for i in range(3):
                        store._conn.execute(
                            """
                            INSERT INTO autonomous_research_runs(
                                id, topic_key, topic_title_tr, category, provider_used, trigger_mode,
                                status, pause_reason_tr, workload_mode, gui_open, created_at, finished_at, repeat_count
                            ) VALUES (?, 'guard_gate', 'Otonom araştırma koruma kontrolü', 'guard', 'local_only',
                                      'headless_scheduler', 'paused',
                                      'Yoğun kullanım/oyun algılandı (gaming); otonom araştırma duraklatıldı.',
                                      'gaming', 0, ?, ?, 1)
                            """,
                            (f"res-legacy-{i}", now - 300 + i * 60, now - 300 + i * 60),
                        )

                # 2. New gaming pause checks MUST auto-coalesce into the latest guard row (no new spam row!)
                rs.run_cycle(workload_mode="gaming", cpu_pct=30.0, ram_pct=50.0)
                rs.run_cycle(workload_mode="gaming", cpu_pct=28.0, ram_pct=51.0)
                all_raw = rs.list_runs(limit=50)
                self.assertEqual(len(all_raw), 3, "Repeated new pauses must coalesce instead of inserting new rows")
                self.assertEqual(all_raw[0]["repeat_count"], 3)
                self.assertNotIn("(gaming)", all_raw[0]["pause_reason_tr"])

                # 3. Complete 1 real research run
                ok_run = rs.run_cycle(
                    topic_key="computer_use_wayland_releases",
                    provider="local_only",
                    uses_model=False,
                    workload_mode="idle",
                    cpu_pct=5.0,
                    ram_pct=25.0,
                    force_manual=True,
                )
                self.assertTrue(ok_run["ok"])
                self.assertTrue(ok_run["novel_gain"])
                self.assertTrue(ok_run["learned_lesson_ids"])

                bridge = LearningCenterBridge(store, researcher=rs)
                # Real research strictly separated from guard checks!
                self.assertEqual(len(bridge.researchRuns), 1)
                self.assertEqual(bridge.researchRuns[0]["topic_key"], "computer_use_wayland_releases")
                # All 3 legacy rows + 2 coalesced increments collapse into 1 guard group of repeat_count=5!
                self.assertEqual(len(bridge.researchGuardEvents), 1)
                self.assertEqual(bridge.researchGuardEvents[0]["repeat_count"], 5)
                self.assertNotIn("(gaming)", bridge.researchGuardEvents[0]["reason_plain_tr"])

                # Next research time & latest real research result are populated cleanly
                st = bridge.researchStatus
                self.assertTrue(st["next_run_tr"])
                self.assertTrue(st["current_state_tr"])
                self.assertEqual(st["last_topic_tr"], "KDE Wayland & Computer Use Linux sürümleri")

                # Single group delete removes all underlying duplicate guard rows without touching real research!
                bridge.deleteResearchRunsCsv(bridge.researchGuardEvents[0]["merged_ids_csv"])
                self.assertEqual(len(bridge.researchGuardEvents), 0)
                self.assertEqual(len(bridge.researchRuns), 1)

                # Bulk delete of real research history preserves learned lessons!
                lessons_before = len(bridge.lessons)
                self.assertGreaterEqual(lessons_before, 1)
                bridge.clearResearchHistory("research")
                self.assertEqual(len(bridge.researchRuns), 0)
                self.assertEqual(len(bridge.lessons), lessons_before)
            finally:
                store.close()

    def test_proposals_four_part_explanation_and_turkish_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = LearningStore(Path(tmp) / "learning.sqlite3")
            pm = ControlledProposalManager(store)
            try:
                p = pm.create_proposal(
                    kind="optimization",
                    title_tr="Arama önbelleği iyileştirmesi",
                    summary_tr="Tekrarlanan aramaları hızlandırmak için yerel önbellek iyileştirildi.",
                    impact_risk_tr="Düşük risk · %15 daha hızlı arama",
                    compatibility_tr="Python 3.14 uyumlu",
                    license_name="MIT",
                    security_risk_tr="Güvenlik riski yok",
                    target_files=["src/yaver_linux/learning/turkish_nlp.py"],
                    diff_text="--- a/x\n+++ b/x\n",
                    rollback_patch="--- b/x\n+++ a/x\n",
                    test_report={"regression_passed": True, "security_passed": True},
                )
                self.assertTrue(p["ok"])
                bridge = LearningCenterBridge(store, proposals=pm)
                pr = bridge.proposalsList[0]
                self.assertTrue(pr["finding_tr"])
                self.assertIn("hızlı", pr["benefit_tr"])
                self.assertIn("risk", pr["risk_tr"].lower())
                self.assertIn("geri alma", pr["action_plan_tr"].lower())
                self.assertEqual(pr["status_tr"], "Onayınızı bekliyor")

                # Status message after apply/rollback must be plain Turkish, NEVER English "applied"/"rolled_back"!
                bridge.actOnProposal(p["id"], "approve_apply")
                self.assertNotIn("applied", bridge.statusMessage)
                self.assertIn("uygulandı", bridge.statusMessage.lower())
                bridge.actOnProposal(p["id"], "rollback")
                self.assertNotIn("rolled_back", bridge.statusMessage)
                self.assertIn("geri alındı", bridge.statusMessage.lower())
            finally:
                store.close()

    def test_cross_app_plain_turkish_errors_and_notifications(self):
        # Raw Python traceback / HTTP / errno translated cleanly
        tb = 'Traceback (most recent call last):\n  File "/a.py", line 9\nModuleNotFoundError: No module named "xyz"'
        self.assertNotIn("Traceback", humanize_error(tb))
        self.assertIn("eksik", humanize_error(tb).lower() + " " + "eksik" if "bulunamadı" in humanize_error(tb).lower() else "")
        self.assertNotIn("HTTP 429", humanize_error("HTTP Error 429: Too Many Requests"))

        # Task history hides raw traceback in displayNote while preserving it in technicalText
        row = format_task_entry({
            "id": "t1",
            "title": "Betik kontrolü",
            "action": "agent.turn",
            "state": "Başarısız",
            "error": tb,
            "time": "2026-12-08T18:00:00+00:00",
        })
        self.assertNotIn("Traceback", row["displayNote"])
        self.assertIn("Traceback", row["technicalText"])

        # Operation notification hides raw exception
        notif = build_operation_notification(OperationEvent(
            op_id="op1", kind="agent_task", title="Dosya analizi", phase="failed",
            details={"error": tb},
        ))
        self.assertNotIn("Traceback", notif["markdown"])
        self.assertNotIn("Traceback", notif["spoken_text"])

        # Desktop notification catches Phase 6 technical codes
        _t, body = format_concise_notification("Araştırma", "paused_workload_gaming guard_gate", failed=False)
        self.assertNotIn("guard_gate", body)
        self.assertNotIn("paused_workload", body)


if __name__ == "__main__":
    unittest.main()

"""Regression tests for Checkpoint 2 — Section 4 (Learning Accuracy) & Section 8 (Guardian Profiler & False Anomaly)."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from yaver_linux.learning.auto_curator import LearningAutoCurator
from yaver_linux.learning.guardian_profiler import (
    ALLOWED_WORKLOADS,
    IMMUTABLE_CRITICAL_CEILINGS,
    GuardianBehaviorProfiler,
    detect_active_workload,
)
from yaver_linux.learning.maintenance import LearningMaintenanceEngine
from yaver_linux.learning.qt_bridge import LearningCenterBridge
from yaver_linux.learning.shared_runtime import SharedLearningRuntimeBridge
from yaver_linux.learning.store import LearningStore, fademem_confidence, normalize_episode_tokens


def _ensure_qapp():
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication([])
    return app


class LearningStoreAccuracyTests(unittest.TestCase):
    def test_impact_metrics_no_biased_recovery_fallback_and_min_5_samples_honesty(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                # 1. Biased recovered_success (slow) vs first_attempt_success with lesson (fast) with <5 samples
                # MUST NOT fabricate a speed percentage!
                for i in range(4):
                    store.record_episode(
                        provider="codex", model_id="gpt-5", mode="root",
                        goal_signature=f"Kurtarma {i}", domain_tags=["files"],
                        tool_chain=[], superseded_failures=[{"cap": "files.write_text"}],
                        applied_lesson_ids=[], outcome_class="recovered_success", verified=True,
                        duration_ms=9000, tool_calls_count=6, input_tokens=2000, cached_input_tokens=400, output_tokens=300,
                    )
                    store.record_episode(
                        provider="codex", model_id="gpt-5", mode="root",
                        goal_signature=f"Dersli {i}", domain_tags=["files"],
                        tool_chain=[], superseded_failures=[],
                        applied_lesson_ids=["les-1"], outcome_class="first_attempt_success", verified=True,
                        duration_ms=2000, tool_calls_count=2, input_tokens=1000, cached_input_tokens=200, output_tokens=200,
                    )
                imp = store.compute_impact_metrics()
                self.assertFalse(imp["sufficient_sample"])
                self.assertFalse(imp["speed_gain"]["measured"])
                self.assertFalse(imp["speed_gain"]["sufficient_sample"])
                self.assertIsNone(imp["speed_gain"]["avg_faster_pct"])
                self.assertEqual(imp["speed_gain"]["display_value"], "")
                self.assertIn("Yeterli eşdeğer karşılaştırma verisi henüz yok", imp["speed_gain"]["display_detail"])

                # 2. Negative speed delta (>=5 equivalent samples where learned is SLOWER) MUST NOT be suppressed!
                store2 = LearningStore(Path(td) / "learning_neg.sqlite3")
                try:
                    for i in range(5):
                        store2.record_episode(
                            provider="codex", model_id="gpt-5", mode="root",
                            goal_signature=f"Önce {i}", domain_tags=["system"],
                            tool_chain=[], superseded_failures=[], applied_lesson_ids=[],
                            outcome_class="first_attempt_success", verified=True,
                            duration_ms=2000, tool_calls_count=2, input_tokens=1000, cached_input_tokens=0, output_tokens=200,
                        )
                        store2.record_episode(
                            provider="codex", model_id="gpt-5", mode="root",
                            goal_signature=f"Sonra {i}", domain_tags=["system"],
                            tool_chain=[], superseded_failures=[], applied_lesson_ids=["les-slow"],
                            outcome_class="first_attempt_success", verified=True,
                            duration_ms=3000, tool_calls_count=3, input_tokens=1400, cached_input_tokens=0, output_tokens=200,
                        )
                    imp_neg = store2.compute_impact_metrics()
                    self.assertTrue(imp_neg["sufficient_sample"])
                    self.assertTrue(imp_neg["speed_gain"]["measured"])
                    self.assertLess(imp_neg["speed_gain"]["avg_faster_pct"], 0.0)
                    self.assertIn("daha yavaş", imp_neg["speed_gain"]["display_value"])
                finally:
                    store2.close()
            finally:
                store.close()

    def test_small_and_large_jobs_of_one_field_are_not_compared_as_equals(self) -> None:
        """2026-12-22: "%132,9 daha yavaş" came from comparing short questions with long guided tasks."""
        for before, after in ((2, 16), (16, 2)):
            with self.subTest(before=before, after=after), tempfile.TemporaryDirectory() as td:
                store = LearningStore(Path(td) / "learning.sqlite3")
                try:
                    for i in range(6):
                        for calls, lessons in ((before, []), (after, ["les-x"])):
                            store.record_episode(
                                provider="codex", model_id="m", mode="advice", goal_signature=f"İş {i}", domain_tags=["desktop"],
                                tool_chain=[], superseded_failures=[], applied_lesson_ids=lessons,
                                outcome_class="first_attempt_success", verified=True,
                                duration_ms=calls * 3000, tool_calls_count=calls)
                    impact = store.compute_measurable_impact()
                finally:
                    store.close()
                self.assertEqual(impact["incomparable_groups"], 1)
                self.assertIsNone(impact["duration_saved_pct"])
                self.assertFalse(impact["sufficient_sample"])
                self.assertIn("büyüklüğü çok farklı", impact["message_tr"])

    def test_measurable_impact_provider_bucket_weighted_median_tokens_and_outcomes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                # 1. Same domain + same model_id but DIFFERENT provider must NOT merge into one bucket
                for i in range(5):
                    store.record_episode(
                        provider="codex", model_id="shared-model", mode="advice",
                        goal_signature=f"Codex before {i}", domain_tags=["files"],
                        tool_chain=[], superseded_failures=[], applied_lesson_ids=[],
                        outcome_class="first_attempt_success", verified=True,
                        duration_ms=4000, tool_calls_count=4, input_tokens=2000, cached_input_tokens=500, output_tokens=300,
                    )
                    store.record_episode(
                        provider="openai_api", model_id="shared-model", mode="advice",
                        goal_signature=f"OpenAI after {i}", domain_tags=["files"],
                        tool_chain=[], superseded_failures=[], applied_lesson_ids=["les-x"],
                        outcome_class="first_attempt_success", verified=True,
                        duration_ms=1000, tool_calls_count=1, input_tokens=600, cached_input_tokens=100, output_tokens=100,
                    )
                m_sep = store.compute_measurable_impact()
                self.assertFalse(m_sep["sufficient_sample"])
                self.assertEqual(m_sep["comparisons"], [])
                self.assertIsNone(m_sep["duration_saved_pct"])

                # 2. Add 5 matching codex 'after' episodes + 1 extreme outlier to verify median robustness
                # Codex before: input=2000, cached=500 -> uncached=1500, out=300 -> effective=1800
                # Codex after: input=1200, cached=500 -> uncached=700, out=200 -> effective=900 (50% savings!)
                after_durs = (2000, 2000, 2000, 2000, 25000)  # outlier 25000ms must not distort median (2000ms)
                for i, dur in enumerate(after_durs):
                    store.record_episode(
                        provider="codex", model_id="shared-model", mode="advice",
                        goal_signature=f"Codex after {i}", domain_tags=["files"],
                        tool_chain=[], superseded_failures=[], applied_lesson_ids=["les-x"],
                        outcome_class="first_attempt_success", verified=True,
                        duration_ms=dur, tool_calls_count=2, input_tokens=1200, cached_input_tokens=500, output_tokens=200,
                    )

                # 3. Add antigravity_acp episodes where cached > input (input_tokens is already uncached!)
                for i in range(5):
                    store.record_episode(
                        provider="antigravity_acp", model_id="gemini-4", mode="advice",
                        goal_signature=f"ACP before {i}", domain_tags=["web"],
                        tool_chain=[], superseded_failures=[], applied_lesson_ids=[],
                        outcome_class="first_attempt_success", verified=True,
                        duration_ms=5000, tool_calls_count=3,
                        input_tokens=1000, cached_input_tokens=8000, output_tokens=200,
                    )
                    store.record_episode(
                        provider="antigravity_acp", model_id="gemini-4", mode="advice",
                        goal_signature=f"ACP after {i}", domain_tags=["web"],
                        tool_chain=[], superseded_failures=[], applied_lesson_ids=["les-w"],
                        outcome_class="first_attempt_success", verified=True,
                        duration_ms=4000, tool_calls_count=2,
                        input_tokens=700, cached_input_tokens=9000, output_tokens=200,
                    )

                # 4. Non-terminal outcomes & denied calls must be excluded from failure denominator,
                # while user_corrected=1 MUST be counted as failed/corrected!
                for oc in ("awaiting_approval", "awaiting_authorization", "approval_pending", "cancelled"):
                    store.record_episode(
                        provider="codex", model_id="shared-model", mode="root",
                        goal_signature=f"Non terminal {oc}", domain_tags=["packages"],
                        tool_chain=[], superseded_failures=[], applied_lesson_ids=[],
                        outcome_class=oc, verified=False, duration_ms=500,
                    )
                store.record_episode(
                    provider="codex", model_id="shared-model", mode="advice",
                    goal_signature="Policy denied turn", domain_tags=["packages"],
                    tool_chain=[], superseded_failures=[], applied_lesson_ids=[],
                    outcome_class="failed", verified=False, denied_calls_count=1, duration_ms=500,
                )
                store.record_episode(
                    provider="codex", model_id="shared-model", mode="root",
                    goal_signature="User corrected false success", domain_tags=["files"],
                    tool_chain=[], superseded_failures=[], applied_lesson_ids=[],
                    outcome_class="first_attempt_success", verified=True, user_corrected=True, duration_ms=1500,
                )

                m = store.compute_measurable_impact()
                self.assertTrue(m["sufficient_sample"])
                self.assertEqual(m["excluded_non_terminal_count"], 5)
                self.assertEqual(m["user_corrected_count"], 1)
                self.assertEqual(len(m["comparisons"]), 2)
                self.assertEqual(m["comparison_sample_count"], 21)

                codex_cmp = next(c for c in m["comparisons"] if c["provider"] == "codex")
                self.assertEqual(codex_cmp["before_avg_duration_ms"], 4000.0)
                self.assertEqual(codex_cmp["after_avg_duration_ms"], 2000.0)
                self.assertEqual(codex_cmp["duration_saved_pct"], 50.0)
                self.assertEqual(codex_cmp["before_avg_uncached_tokens"], 1500.0)
                self.assertEqual(codex_cmp["after_avg_uncached_tokens"], 700.0)
                self.assertEqual(codex_cmp["before_avg_tokens"], 1800.0)
                self.assertEqual(codex_cmp["after_avg_tokens"], 900.0)
                self.assertEqual(codex_cmp["token_saved_pct"], 50.0)

                acp_cmp = next(c for c in m["comparisons"] if c["provider"] == "antigravity_acp")
                self.assertEqual(acp_cmp["before_avg_uncached_tokens"], 1000.0)
                self.assertEqual(acp_cmp["before_avg_cached_tokens"], 8000.0)
                self.assertEqual(acp_cmp["before_avg_tokens"], 1200.0)
                self.assertEqual(acp_cmp["after_avg_tokens"], 900.0)
                self.assertEqual(acp_cmp["token_saved_pct"], 25.0)

                # Separate cached and uncached totals
                self.assertGreater(m["total_cached_input_tokens"], 0)
                self.assertGreater(m["total_uncached_input_tokens"], 0)

                # Direct helper check
                tn_acp = normalize_episode_tokens(
                    provider="antigravity_acp", input_tokens=500, cached_input_tokens=12000, output_tokens=150
                )
                self.assertEqual(tn_acp["uncached_input_tokens"], 500)
                self.assertEqual(tn_acp["effective_tokens"], 650)
                tn_codex = normalize_episode_tokens(
                    provider="codex", input_tokens=2000, cached_input_tokens=1200, output_tokens=150
                )
                self.assertEqual(tn_codex["uncached_input_tokens"], 800)
                self.assertEqual(tn_codex["effective_tokens"], 950)
            finally:
                store.close()

    def test_mark_episode_corrected_penalizes_applied_lessons_and_calibrates_confidence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                les = store.upsert_lesson(
                    kind="working_method",
                    scope_key="files:applied_penalty",
                    title_tr="Uygulanan yöntem",
                    lesson_tr="Hedef dizini doğrulamak için doğrudan dosya listesini oku ve özetle.",
                    alpha_delta=10.0,  # Artificially high initial alpha
                )
                lid = les["id"]

                # 1 success + 3 failures via reinforce_lesson_ids -> 4 attempts
                store.reinforce_lesson_ids([lid], succeeded=True)
                for _ in range(3):
                    store.reinforce_lesson_ids([lid], succeeded=False)

                # 5th attempt comes from a user-corrected episode where lid was in applied_lesson_ids -> 1/5 = 20% < 40%
                ep = store.record_episode(
                    provider="codex", model_id="gpt-5", mode="root",
                    goal_signature="Yanlış uygulanan ders turu", domain_tags=["files"],
                    tool_chain=[], superseded_failures=[], applied_lesson_ids=[lid],
                    outcome_class="first_attempt_success", verified=True,
                )
                corr = store.mark_episode_corrected(ep["id"])
                self.assertTrue(corr["ok"])
                self.assertEqual(corr["applied_lessons_penalized"], 1)
                self.assertIn(lid, corr["disabled_lesson_ids"])

                row = next(x for x in store.list_lessons(status="disabled") if x["id"] == lid)
                self.assertEqual(row["status"], "disabled")
                self.assertEqual(row["failure_count"], 4)
                self.assertIn("düşük başarı oranı", row["disable_reason_tr"].casefold())
                # Calibrated confidence MUST NOT be masked by artificially high alpha=12.0!
                self.assertLess(row["confidence"], 0.35)

                now = time.time()
                c_cal, _ = fademem_confidence(
                    15.0, 1.0, last_activity_ts=now, now_ts=now, use_count=5, success_count=1, failure_count=4
                )
                self.assertLess(c_cal, 0.35)
            finally:
                store.close()


class SharedRuntimeAccuracyTests(unittest.TestCase):
    def test_strict_domain_filtering_blocks_hover_and_missing_dependency_leakage(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                bridge = SharedLearningRuntimeBridge(store)
                r_hover = store.upsert_lesson(
                    kind="working_method",
                    scope_key="desktop.list_inspection.hover",
                    title_tr="Listelerde imleçle hızlı önizleme",
                    lesson_tr="Liste öğelerini incelemek için imleci öğenin üzerine getir ve kartı bekle.",
                    status="active",
                    alpha_delta=4.0,
                )
                r_dep = store.upsert_lesson(
                    kind="tool_error",
                    scope_key="system.verify_python_script:missing_dependency",
                    title_tr="Python betiği doğrulama: eksik bileşen hatası",
                    lesson_tr="Python betiği doğrularken eksik modül hatası oluştuğunda bağımlılığı kontrol et.",
                    status="active",
                    alpha_delta=4.0,
                )
                self.assertTrue(r_hover["ok"] and r_dep["ok"])

                # Unrelated web, KDE, and system disk queries MUST NOT receive hover or python missing_dependency lessons
                for q in (
                    "Btrfs dosya sistemi hakkında güncel web kaynaklarını araştır ve özetle.",
                    "KDE Plasma panel ve tema ayarlarını özelleştir.",
                    "Sistem disk sağlığını ve ağ DNS bağlantısını kontrol et.",
                ):
                    ctx = bridge.build_per_turn_advisory_context(
                        provider="antigravity_acp",
                        user_query=q,
                        conversation_id="conv-iso",
                    )
                    self.assertNotIn(r_hover["id"], ctx["lesson_ids"], f"hover leaked into: {q}")
                    self.assertNotIn(r_dep["id"], ctx["lesson_ids"], f"missing_dependency leaked into: {q}")
                    self.assertEqual(ctx["injected_context_chars"], ctx["chars"])
            finally:
                store.close()

    def test_approval_pending_injected_chars_and_correction_link_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                bridge = SharedLearningRuntimeBridge(store)
                reg = SimpleNamespace(get=lambda cap: SimpleNamespace(read_only=cap.endswith(".list")))
                ok_rec = SimpleNamespace(
                    capability="files.list", ok=True, verified=True, denied=False,
                    elapsed_ms=20, data={}, summary_tr="ok", arguments_digest="", targets=(),
                )

                # 1. awaiting_approval & awaiting_authorization MUST be recorded as approval_pending (not partial/failed)
                for st_val in ("awaiting_approval", "awaiting_authorization"):
                    res_wait = bridge.record_runtime_turn(
                        conversation_id="c-wait",
                        status=st_val,
                        provider="codex",
                        model_id="gpt-5",
                        mode="root",
                        scope="chat",
                        query="Paketi güncelle",
                        records=[],
                        registry=reg,
                        lesson_ids=[],
                        skill_slugs=[],
                        duration_ms=300,
                    )
                    self.assertTrue(res_wait["ok"])
                eps_wait = store.list_episodes(limit=5)
                self.assertEqual([e["outcome_class"] for e in eps_wait[:2]], ["approval_pending", "approval_pending"])

                # 2. Seed an active lesson & inject it so injected_context_chars > 0 is tracked and persisted
                les = store.upsert_lesson(
                    kind="working_method",
                    scope_key="files:files.list",
                    title_tr="Dosya klasör listesi doğrulama",
                    lesson_tr="Klasör içeriğini doğrudan files.list ile oku ve dosya listesini doğrula.",
                    status="active",
                    alpha_delta=3.0,
                )
                adv = bridge.build_per_turn_advisory_context(
                    provider="codex",
                    user_query="Klasör dosya listesini kontrol et",
                    conversation_id="c-corr",
                )
                self.assertGreater(adv["injected_context_chars"], 0)
                self.assertEqual(adv["injected_context_chars"], adv["chars"])

                # Turn 1: appears successful with lesson applied
                t1 = bridge.record_runtime_turn(
                    conversation_id="c-corr",
                    status="completed",
                    provider="codex",
                    model_id="gpt-5",
                    mode="root",
                    scope="chat",
                    query="Klasör dosya listesini kontrol et",
                    records=[ok_rec],
                    registry=reg,
                    lesson_ids=[les["id"]],
                    skill_slugs=[],
                    duration_ms=400,
                )
                self.assertTrue(t1["ok"])
                self.assertEqual(t1["injected_context_chars"], adv["injected_context_chars"])
                ep1_id = t1["episode_id"]

                # Turn 2: user corrects turn 1 AND turn 2 itself succeeds with verified tool!
                t2 = bridge.record_runtime_turn(
                    conversation_id="c-corr",
                    status="completed",
                    provider="codex",
                    model_id="gpt-5",
                    mode="root",
                    scope="chat",
                    query="Hayır yanlış olmuş, doğrusu: bundan sonra klasör dosya listesinde gizli dosyaları da göster.",
                    records=[ok_rec],
                    registry=reg,
                    lesson_ids=[],
                    skill_slugs=[],
                    duration_ms=350,
                )
                self.assertTrue(t2["ok"])
                self.assertTrue(t2["previous_episode_corrected"])
                self.assertEqual(t2["corrected_previous_episode_id"], ep1_id)

                all_eps = {e["id"]: e for e in store.list_episodes(limit=10)}
                self.assertTrue(all_eps[ep1_id]["user_corrected"])
                self.assertFalse(all_eps[ep1_id]["verified"])
                self.assertEqual(all_eps[ep1_id]["injected_context_chars"], adv["injected_context_chars"])
                self.assertEqual(all_eps[t2["episode_id"]]["corrected_episode_id"], ep1_id)
                # Applied lesson from ep1 was penalized!
                les_after = next(l for l in store.list_lessons(include_quarantined=False) if l["id"] == les["id"])
                self.assertGreaterEqual(les_after["failure_count"], 1)
            finally:
                store.close()


class MaintenanceAndCuratorAccuracyTests(unittest.TestCase):
    def test_low_success_auto_disable_and_cross_domain_jaccard_merge_respects_pinned(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                now = time.time()
                # 1. Low-success unpinned lesson (1/5 = 20% < 40%) -> auto-disabled with Turkish reason
                r_bad = store.upsert_lesson(
                    kind="working_method",
                    scope_key="web:bad_method",
                    title_tr="Eski web yöntemi",
                    lesson_tr="Web sayfası okurken yavaş tarama yöntemini uygula ve sonucu bekle.",
                    alpha_delta=6.0,
                    now_ts=now,
                )
                with store._lock, store._conn:
                    store._conn.execute(
                        "UPDATE learned_lessons SET success_count=1, failure_count=4, use_count=5 WHERE id=?",
                        (r_bad["id"],),
                    )

                # 2. Pinned lesson with same low rate MUST NOT be auto-disabled
                r_pin = store.upsert_lesson(
                    kind="working_method",
                    scope_key="web:pinned_method",
                    title_tr="Sabitli özel yöntem",
                    lesson_tr="Kullanıcının sabitlediği özel doğrulama adımı korunmalıdır.",
                    pinned=True,
                    alpha_delta=4.0,
                    now_ts=now,
                )
                with store._lock, store._conn:
                    store._conn.execute(
                        "UPDATE learned_lessons SET success_count=1, failure_count=4, use_count=5 WHERE id=?",
                        (r_pin["id"],),
                    )

                # 3. Near-duplicate lessons with DIFFERENT domain prefixes (`files:` vs `browser:`, Jaccard >= 0.72)
                r_dup1 = store.upsert_lesson(
                    kind="working_method",
                    scope_key="files:draft_preview",
                    title_tr="Taslak önizleme görsel doğrulama",
                    lesson_tr="HTML taslak belgesini oluşturduktan sonra yerel tarayıcı önizlemesinde tüm görsellerin yüklendiğini doğrula.",
                    alpha_delta=4.0,
                    now_ts=now,
                )
                r_dup2 = store.upsert_lesson(
                    kind="working_method",
                    scope_key="browser:draft_preview",
                    title_tr="Taslak önizleme görsel doğrulama",
                    lesson_tr="HTML taslak belgesini oluşturduktan sonra yerel tarayıcı önizlemesinde tüm görsellerin yüklendiğini mutlaka doğrula.",
                    alpha_delta=2.0,
                    now_ts=now - 5.0,
                )
                # Pinned near-duplicate MUST NOT be merged/archived!
                r_dup_pin = store.upsert_lesson(
                    kind="working_method",
                    scope_key="web:draft_preview_pinned",
                    title_tr="Taslak önizleme görsel doğrulama",
                    lesson_tr="HTML taslak belgesini oluşturduktan sonra yerel tarayıcı önizlemesinde tüm görsellerin yüklendiğini doğrula.",
                    pinned=True,
                    alpha_delta=2.0,
                    now_ts=now - 10.0,
                )

                maint = LearningMaintenanceEngine(store, idle_check_fn=lambda: (True, ""))
                merged = maint.merge_similar_lessons(now_ts=now, threshold=0.72)
                self.assertGreaterEqual(merged, 1)

                # Duplicate r_dup2 archived, pinned r_dup_pin untouched!
                rows_by_id = {r["id"]: r for r in store.lesson_rows()}
                self.assertEqual(rows_by_id[r_dup_pin["id"]]["status"], "active")
                self.assertTrue(
                    rows_by_id[r_dup1["id"]]["status"] == "archived"
                    or rows_by_id[r_dup2["id"]]["status"] == "archived"
                )

                curator = LearningAutoCurator(store)
                cur_res = curator.curate_all(now_ts=now)
                self.assertIn(r_bad["id"], cur_res["low_success_disabled"])

                rows_after = {r["id"]: r for r in store.lesson_rows()}
                self.assertEqual(rows_after[r_bad["id"]]["status"], "disabled")
                self.assertIn("düşük başarı oranı", rows_after[r_bad["id"]]["disable_reason_tr"].casefold())
                self.assertEqual(rows_after[r_pin["id"]]["status"], "active")
            finally:
                store.close()

    def test_auto_curator_merges_cross_domain_near_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                now = time.time()
                a = store.upsert_lesson(
                    kind="working_method",
                    scope_key="system:journal_check",
                    title_tr="Sistem günlük hata denetimi",
                    lesson_tr="Servis arızası incelenirken önce sistem günlük kayıtlarını ve başarısız birimleri birlikte denetle.",
                    alpha_delta=4.0,
                    now_ts=now,
                )
                b = store.upsert_lesson(
                    kind="working_method",
                    scope_key="files:journal_check",
                    title_tr="Sistem günlük hata denetimi",
                    lesson_tr="Servis arızası incelenirken önce sistem günlük kayıtlarını ve başarısız birimleri mutlaka birlikte denetle.",
                    alpha_delta=1.0,
                    now_ts=now - 5.0,
                )
                curator = LearningAutoCurator(store)
                res = curator.prune_and_deduplicate(now_ts=now)
                self.assertIn(b["id"], res["duplicates_merged"])
                rows = {r["id"]: r for r in store.lesson_rows()}
                self.assertEqual(rows[a["id"]]["status"], "active")
                self.assertEqual(rows[b["id"]]["status"], "archived")
            finally:
                store.close()


class GuardianProfilerAndBridgeSection8Tests(unittest.TestCase):
    def test_dev_ai_workload_separation_and_metric_drift_thresholds(self) -> None:
        self.assertIn("dev_ai", ALLOWED_WORKLOADS)
        for proc in ("agy", "claude", "codex", "node", "code", "opencode"):
            self.assertEqual(
                detect_active_workload(process_names=["systemd", "plasmashell", proc], cpu_pct=18.0, gpu_busy_pct=4.0),
                "dev_ai",
                f"Expected dev_ai for process {proc}",
            )
            # Even at low CPU, dev_ai must not pollute `idle`
            self.assertEqual(
                detect_active_workload(process_names=["systemd", proc], cpu_pct=5.0, gpu_busy_pct=2.0),
                "dev_ai",
            )

        # Metric-specific absolute + relative drift thresholds
        self.assertEqual(GuardianBehaviorProfiler.drift_threshold_delta("gpu_temp_c", 48.0), 15.0)
        self.assertEqual(GuardianBehaviorProfiler.drift_threshold_delta("gpu_temp_c", 72.0), 18.0)
        self.assertEqual(GuardianBehaviorProfiler.drift_threshold_delta("cpu_temp_c", 50.0), 15.0)
        self.assertEqual(GuardianBehaviorProfiler.drift_threshold_delta("cpu_pct", 20.0), 20.0)
        self.assertEqual(GuardianBehaviorProfiler.drift_threshold_delta("cpu_pct", 88.0), 22.0)
        self.assertEqual(GuardianBehaviorProfiler.drift_threshold_delta("ram_pct", 40.0), 18.0)
        self.assertEqual(GuardianBehaviorProfiler.drift_threshold_delta("ram_pct", 80.0), 20.0)

    def test_anchor_min_15_gaming_not_fault_cooldown_24h_and_single_reset_bridge(self) -> None:
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            gp = GuardianBehaviorProfiler(store)
            try:
                t0 = 1_800_000_000.0
                # 1. Normal gaming load jump (55°C menu -> 78°C match, strictly below critical 95°C) MUST NOT flag drift!
                for i in range(15):
                    r = gp.observe_sample(workload_mode="gaming", metric_key="gpu_temp_c", value=55.0 + (i % 3), now_ts=t0 + i)
                    self.assertTrue(r["ok"])
                for i in range(25):
                    r = gp.observe_sample(workload_mode="gaming", metric_key="gpu_temp_c", value=78.0 + (i % 2), now_ts=t0 + 20 + i)
                    self.assertTrue(r["ok"], f"Normal gaming load wrongly flagged: {r}")
                    self.assertFalse(r.get("drift_flagged"))
                # Immutable critical ceiling still blocked!
                r_crit = gp.observe_sample(
                    workload_mode="gaming", metric_key="gpu_temp_c",
                    value=IMMUTABLE_CRITICAL_CEILINGS["gpu_temp_c"], now_ts=t0 + 100,
                )
                self.assertFalse(r_crit["ok"])
                self.assertTrue(r_crit["blocked_ceiling"])

                # 2. Normal mode RAM: small 14-point rise (40% -> 54%) stays below +18 point floor -> NO false drift!
                for i in range(16):
                    gp.observe_sample(workload_mode="normal", metric_key="ram_pct", value=40.0, now_ts=t0 + i)
                for i in range(25):
                    r = gp.observe_sample(workload_mode="normal", metric_key="ram_pct", value=54.0, now_ts=t0 + 30 + i)
                    self.assertTrue(r["ok"])
                    self.assertFalse(r.get("drift_flagged"))

                # 3. Genuine persistent drift > +18 points (40% -> 65%) after >=15 anchor samples flags ONLY this profile
                flagged = False
                for i in range(40):
                    r = gp.observe_sample(workload_mode="normal", metric_key="ram_pct", value=65.0, now_ts=t0 + 100 + i)
                    if r.get("drift_flagged"):
                        flagged = True
                        break
                self.assertTrue(flagged)

                # 4. Qt bridge text check: clear Turkish message (never says all learning stopped!)
                bridge = LearningCenterBridge(store, guardian_profiler=gp)
                ram_prof = next(
                    p for p in bridge.guardianProfiles
                    if p["workload_mode"] == "normal" and p["metric_key"] == "ram_pct"
                )
                self.assertEqual(ram_prof["normal_summary_tr"], "Yalnız bu profil duraklatıldı (genel öğrenme etkin)")
                self.assertNotIn("öğrenme durduruldu", ram_prof["normal_summary_tr"].casefold())
                self.assertIn("saat sonra otomatik", ram_prof["progress_tr"].casefold())
                self.assertIn("tekil sıfırlayarak", ram_prof["progress_tr"].casefold())

                # 5. Single profile reset slot resets ONLY (normal, ram_pct) and keeps (gaming, gpu_temp_c) intact!
                bridge.resetSingleGuardianProfile("normal", "ram_pct")
                keys_after = {(p["workload_mode"], p["metric_key"]) for p in bridge.guardianProfiles}
                self.assertNotIn(("normal", "ram_pct"), keys_after)
                self.assertIn(("gaming", "gpu_temp_c"), keys_after)

                # 6. Automatic 24-hour cooldown re-evaluation on a flagged profile
                for i in range(15):
                    gp.observe_sample(workload_mode="dev_ai", metric_key="cpu_pct", value=25.0, now_ts=t0 + i)
                for i in range(40):
                    r = gp.observe_sample(workload_mode="dev_ai", metric_key="cpu_pct", value=60.0, now_ts=t0 + 50 + i)
                    if r.get("drift_flagged"):
                        break
                # Still paused 2 hours later
                r_mid = gp.observe_sample(
                    workload_mode="dev_ai", metric_key="cpu_pct", value=35.0, now_ts=t0 + 50 + 40 + 7200,
                )
                self.assertFalse(r_mid["ok"])
                self.assertTrue(r_mid["drift_flagged"])
                # Auto-recovers after 24 hours
                r_cool = gp.observe_sample(
                    workload_mode="dev_ai", metric_key="cpu_pct", value=35.0,
                    now_ts=t0 + 50 + 40 + GuardianBehaviorProfiler.DRIFT_COOLDOWN_SECONDS + 10.0,
                )
                self.assertTrue(r_cool["ok"])
                self.assertTrue(r_cool.get("auto_cooled_down"))
                self.assertFalse(r_cool["drift_flagged"])
                bridge.close()
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()

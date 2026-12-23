"""Öğrenme Merkezi canlı veri sözleşmesi: Python çıktısı QML'in okuduğu alanlarla eşleşmeli."""
from __future__ import annotations

import re
import tempfile
import time
import unittest
from pathlib import Path

from yaver_linux.learning.presenter import build_learning_trend_summary, present_measurable_stats
from yaver_linux.learning.skills import SkillCompiler
from yaver_linux.learning.store import LearningStore

UI = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui"
PARTS = ("LearningCenterPage.qml", "LearnOverviewTab.qml", "LearnLessonsTab.qml", "LearnSkillsTab.qml", "LearnAdvancedTab.qml")


class SkillCategoryContractTest(unittest.TestCase):
    def test_groups_expose_qml_keys_with_items(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning" / "learning.sqlite3")
            try:
                groups = SkillCompiler(store).list_skills_by_category()
            finally:
                store.close()
        self.assertEqual(len(groups), 6)
        total = 0
        for g in groups:
            self.assertTrue(g["category_key"])
            self.assertTrue(g["category_label_tr"])
            self.assertIsInstance(g["items"], list)
            self.assertEqual(len(g["items"]), g["count"])
            total += len(g["items"])
        self.assertGreater(total, 0, "hazır beceriler kategorilere dağıtılmalı")

    def test_qml_reads_the_same_keys(self) -> None:
        src = "".join((UI / name).read_text(encoding="utf-8") for name in PARTS)
        for key in ("modelData.category_label_tr", "modelData.items", "modelData.category_key"):
            self.assertIn(key, src)


class TrendScopeTest(unittest.TestCase):
    def _les(self, status: str, **kw):
        base = {"status": status, "validity_status": "valid", "success_count": 3,
                "success_rate_pct": 80.0, "confidence": 0.8, "failure_count": 0,
                "created_at": time.time(), "updated_at": time.time()}
        base.update(kw)
        return base

    def test_archived_not_review_and_env_drift_separate(self) -> None:
        lessons = [
            self._les("active"),
            self._les("active", needs_revalidation=True),
            self._les("active", validity_status="needs_revalidation"),
            self._les("active", success_rate_pct=30.0),
            self._les("candidate"),
            self._les("archived"),
            self._les("deprecated", validity_status="disproven"),
        ]
        t = build_learning_trend_summary([], lessons)
        self.assertEqual(t["usefulCount"], 1)
        self.assertEqual(t["reviewNeededCount"], 2)  # düşük başarı + aday
        self.assertEqual(t["revalidationPendingCount"], 2)
        self.assertEqual(t["inScopeLessonCount"], 5)
        self.assertEqual(t["outOfScopeLessonCount"], 2)
        self.assertIn("arşiv", t["scopeNoteTr"].casefold())

    def test_trend_window_counts_new_lessons_only(self) -> None:
        old = time.time() - 40 * 86400
        lessons = [self._les("active", created_at=old, updated_at=time.time()),
                   self._les("archived", created_at=time.time())]
        t = build_learning_trend_summary([], lessons)
        self.assertEqual(t["last7d"]["lessons"], 0)


class ImpactHonestyTest(unittest.TestCase):
    def test_first_try_has_denominator_and_rate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning" / "learning.sqlite3")
            try:
                m = store.compute_impact_metrics()
            finally:
                store.close()
        ep = m["error_prevention"]
        for key in ("with_learning_total", "rate_pct"):
            self.assertIn(key, ep)

    def test_measurable_exposes_tool_calls_separately_from_tokens(self) -> None:
        out = present_measurable_stats(
            {"sufficient_data": True, "token_saved_pct": 17.9, "token_saved_count": 340,
             "tool_calls_saved": -8.9, "duration_saved_pct": -132.9, "duration_saved_ms": -35776},
            [],
        )
        self.assertNotIn("adım", out["token_saving_tr"])
        self.assertIn("araç çağrısı", out["tool_saving_tr"])

    def test_qml_quota_card_not_from_step_value_and_negative_speed_colored(self) -> None:
        src = "".join((UI / name).read_text(encoding="utf-8") for name in PARTS)
        quota = src[src.index('objectName: "impactQuotaCard"'):src.index('objectName: "statStaleLessonsBox"')]
        self.assertNotIn("quota_saving.display_value", quota)
        speed = src[src.index('objectName: "impactSpeedCard"'):src.index('objectName: "impactErrorCard"')]
        self.assertTrue(re.search(r"theme\.(danger|warning)", speed))
        cmp_sec = src[src.index('objectName: "abComparisonSection"'):]
        cmp_sec = cmp_sec[:cmp_sec.index("// Kullanılmayan veya eskiyen")]
        self.assertIn("domain_label_tr", cmp_sec)
        self.assertNotIn("task_label_tr", cmp_sec)

    def test_complexity_mismatch_is_flagged_not_hidden(self) -> None:
        base = {"domain_key": "desktop", "provider": "codex", "model_id": "m", "before_count": 6, "after_count": 20,
                "before_avg_duration_ms": 20000, "after_avg_duration_ms": 86000, "duration_saved_pct": -328.7}
        out = present_measurable_stats(
            {"sufficient_data": True, "duration_saved_pct": -132.9, "duration_saved_ms": -35776,
             "comparisons": [dict(base, before_avg_tool_calls=2.5, after_avg_tool_calls=16.0),
                             dict(base, before_avg_tool_calls=8.0, after_avg_tool_calls=9.0)]},
            [],
        )
        rows = out["comparisons"]
        self.assertTrue(rows[0]["complexity_mismatch"])
        self.assertIn("eşdeğer değil", rows[0]["comparability_tr"])
        self.assertFalse(rows[1]["complexity_mismatch"])
        self.assertEqual(out["complexity_mismatch_count"], 1)
        self.assertIn("daha yavaş", out["duration_saving_tr"])  # olumsuz değer gizlenmez
        self.assertTrue(out["complexity_note_tr"])

    def test_skill_tab_total_equals_category_sum(self) -> None:
        src = "".join((UI / name).read_text(encoding="utf-8") for name in PARTS)
        self.assertIn("skills_catalog_total", src)
        from PySide6.QtCore import QCoreApplication
        QCoreApplication.instance() or QCoreApplication([])
        from yaver_linux.learning.qt_bridge import LearningCenterBridge
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning" / "learning.sqlite3")
            try:
                b = LearningCenterBridge(store)
                total = sum(int(g["count"]) for g in b.skillsByCategory)
                self.assertEqual(b.counts["skills_catalog_total"], total)
                self.assertGreaterEqual(b.counts["skills_core_total"], 10)
                b.close()
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()

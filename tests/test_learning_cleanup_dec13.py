import tempfile
import time
import unittest
from pathlib import Path

from yaver_linux.learning.cleanup import plan_episode_corrections, plan_lesson_cleanup
from yaver_linux.learning.store import LearningStore


def _l(**kw):
    base = {"id": kw.get("id", "x"), "kind": "working_method", "status": "active", "trust_tier": "verified_auto",
            "source_origin": "verified_episode", "pinned": 0, "alpha": 2.0, "scope_key": "desktop:x", "title_tr": "t"}
    base.update(kw)
    return base


class LessonCleanupPlanTests(unittest.TestCase):
    def test_reasons_and_protection(self):
        lessons = [
            _l(id="tpl", lesson_tr="Kde görevinde masaüstü ayarı yöntemini kullan ve sonucu yeniden oku."),
            _l(id="tb", kind="tool_error", lesson_tr='Çıkış kodu 1. Traceback (most recent call last): File "/input.py", line 6'),
            _l(id="infra", kind="app_limitation", scope_key="desktop.hover:infrastructure_defect", lesson_tr="Hedef belirt."),
            _l(id="loop", kind="alternative_strategy", lesson_tr="(Aynı girdi ('x', aynı argümanlar) bu turda 5 kez başarıyla gönderildi ama)"),
            _l(id="hover", kind="alternative_strategy", alpha=6.0,
               lesson_tr="Çok öğeli liste incelemelerinde desktop.hover önizlemeleri sayfa açma yükünü azaltır."),
            _l(id="pin", pinned=1, lesson_tr="Kde görevinde masaüstü ayarı yöntemini kullan ve sonucu yeniden oku."),
            _l(id="res", kind="research_finding", trust_tier="untrusted_candidate", lesson_tr="Resmî kaynak doğrulandı."),
            _l(id="user", source_origin="user_direct", lesson_tr="Kde görevinde masaüstü ayarı yöntemini kullan ve sonucu yeniden oku."),
            _l(id="arch", status="archived", lesson_tr="Kde görevinde masaüstü ayarı yöntemini kullan ve sonucu yeniden oku."),
        ]
        plan = {p["id"]: p["reason_key"] for p in plan_lesson_cleanup(lessons)}
        self.assertEqual(plan, {"tpl": "template", "tb": "raw_output", "infra": "infrastructure", "loop": "loop_guard"})

    def test_single_step_concrete_lesson_is_kept_and_duplicate_archived(self):
        a = _l(id="a", kind="alternative_strategy", alpha=5.0, lesson_tr="Tooltip için imleci öğeye getir ve kartı bekle.")
        b = _l(id="b", kind="alternative_strategy", alpha=2.0, lesson_tr="Tooltip için imleci öğeye getir ve kartı bekle.")
        self.assertEqual([(p["id"], p["reason_key"]) for p in plan_lesson_cleanup([b, a])], [("b", "duplicate")])


class EpisodeCorrectionTests(unittest.TestCase):
    def test_success_corrected_next_turn_is_flagged(self):
        t = 1000.0
        eps = [
            {"id": "e1", "outcome_class": "first_attempt_success", "goal_signature": "tht rehber hazırla", "created_at": t},
            {"id": "e2", "outcome_class": "first_attempt_success", "goal_signature": "Hani resimler nerede?", "created_at": t + 60},
            {"id": "e3", "outcome_class": "first_attempt_success", "goal_signature": "teşekkürler", "created_at": t + 120},
            {"id": "e4", "outcome_class": "first_attempt_success", "goal_signature": "tema uygula", "created_at": t + 9000},
            {"id": "e5", "outcome_class": "partial", "goal_signature": "görünümü değişmiş", "created_at": t + 9100},
            {"id": "e6", "outcome_class": "first_attempt_success", "goal_signature": "x", "created_at": t + 99999},
        ]
        self.assertEqual([p["id"] for p in plan_episode_corrections(list(reversed(eps)))], ["e1", "e4"])


class StoreApplyTests(unittest.TestCase):
    def test_backup_bulk_archive_and_episode_mark(self):
        with tempfile.TemporaryDirectory() as td:
            st = LearningStore(Path(td) / "learning" / "learning.sqlite3")
            r = st.upsert_lesson(kind="working_method", scope_key="kde:x", title_tr="t",
                                 lesson_tr="Kde görevinde masaüstü ayarı yöntemini kullan ve sonucu yeniden oku.",
                                 source_origin="verified_episode", status="active")
            lid = r["id"]
            dest = st.backup("before-cleanup")
            self.assertTrue(dest.exists())
            self.assertEqual(oct(dest.stat().st_mode & 0o777), "0o600")
            self.assertEqual(st.set_lessons_status([lid, lid], "archived"), 1)
            self.assertEqual(st.lesson_rows()[0]["status"], "archived")
            # Re-deriving the same template must not resurrect it.
            st.upsert_lesson(kind="working_method", scope_key="kde:x", title_tr="t",
                             lesson_tr="Kde görevinde masaüstü ayarı yöntemini kullan ve sonucu yeniden oku.",
                             source_origin="verified_episode", status="active")
            self.assertEqual([x["status"] for x in st.lesson_rows()], ["archived"])
            self.assertEqual(st.mark_episodes_corrected(["nope"]), 0)


if __name__ == "__main__":
    unittest.main()

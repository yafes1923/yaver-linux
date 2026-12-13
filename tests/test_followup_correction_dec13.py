"""2026-12-13: none of the owner's 36 learning episodes was ever marked user-corrected, although several
"successful" turns were followed by "Hani resimler nerede?", "bu resimler değil", "en alttaki görsel saçma".
A dissatisfied follow-up corrects the previous episode, not the complaint turn itself."""
import tempfile
import time
import unittest
from pathlib import Path

from yaver_linux.learning.distiller import detect_followup_dissatisfaction
from yaver_linux.learning.store import LearningStore


class DissatisfactionDetectionTests(unittest.TestCase):
    def test_real_complaints(self):
        for q in ("Hani resimler nerede, renkli başlık nerede?",
                  "bu resimler değil jarvis 4 tane özgün oluşturmuştu onları ekle",
                  "en alttaki görsel saçma onu değiştir",
                  "konuyu incele eksiklerini çıkar örnek resimler çok alakasız",
                  "devam niye duruyon", "olmamış, başlıklar renkli değil", "yanlış yere ekledin",
                  "sıralama arayüz böyle değildi"):
            self.assertTrue(detect_followup_dissatisfaction(q), q)

    def test_new_requests_and_praise_are_not_complaints(self):
        for q in ("Güzel olmuş, bundan sonra rehberleri bu tarz hazırla.", "steam uygulamasını aç",
                  "Bilgisayarımın açılışını yavaşlatan bir şey var mı?", "devam et",
                  "konuyu incele eksiklerini çıkar", "hani şu dünkü haber vardı ya onu aç"):
            self.assertFalse(detect_followup_dissatisfaction(q), q)


class EpisodeCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="jarvis-corr-")
        self.store = LearningStore(Path(self.td.name) / "learning.sqlite3")

    def tearDown(self):
        self.td.cleanup()

    def _episode(self, outcome="first_attempt_success", verified=True):
        return self.store.record_episode(
            provider="codex", model_id="m", mode="root", goal_signature="rehber hazırla", domain_tags=["web"],
            tool_chain=[{"cap": "browser.fill_input", "ok": True}], superseded_failures=[], applied_lesson_ids=[],
            applied_skill_slugs=["guide_skill"], outcome_class=outcome, verified=verified)["id"]

    def test_previous_success_is_downgraded_and_its_lessons_lose_confidence(self):
        eid = self._episode()
        les = self.store.upsert_lesson(kind="working_method", scope_key="web:browser.fill_input",
                                       title_tr="Forum editörüne yazma", lesson_tr="Editöre yaz ve önizlemede doğrula.",
                                       episode_id=eid)
        before = self.store._conn.execute("SELECT beta FROM learned_lessons WHERE id=?", (les["id"],)).fetchone()[0]
        prev = self.store.latest_episode(max_age_s=1800)
        self.assertEqual(prev["id"], eid)
        res = self.store.mark_episode_corrected(eid)
        self.assertTrue(res["ok"])
        self.assertEqual(res["applied_skill_slugs"], ["guide_skill"])
        row = self.store._conn.execute(
            "SELECT outcome_class, verified, user_corrected FROM learning_episodes WHERE id=?", (eid,)).fetchone()
        self.assertEqual(tuple(row), ("partial", 0, 1))
        after = self.store._conn.execute("SELECT beta FROM learned_lessons WHERE id=?", (les["id"],)).fetchone()[0]
        self.assertGreater(after, before)
        self.assertFalse(self.store.mark_episode_corrected(eid)["ok"])  # only once

    def test_old_episode_is_not_blamed(self):
        eid = self._episode()
        self.store._conn.execute("UPDATE learning_episodes SET created_at=? WHERE id=?", (time.time() - 7200, eid))
        self.store._conn.commit()
        self.assertIsNone(self.store.latest_episode(max_age_s=1800))


if __name__ == "__main__":
    unittest.main()


class TrivialMethodLessonTests(unittest.TestCase):
    def test_single_obvious_tool_success_creates_no_lesson(self):
        from yaver_linux.learning.distiller import EpisodeInput, LearningDistiller
        with tempfile.TemporaryDirectory(prefix="jarvis-triv-") as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            res = LearningDistiller(store).ingest_turn(EpisodeInput(
                provider="codex", model_id="m", mode="advice", goal_signature="Notu hafızaya kaydet",
                domain_tags=["memory"], tool_chain=[{"cap": "memory.save_note", "ok": True}],
                outcome_class="first_attempt_success", verified=True))
            self.assertTrue(res["ok"])
            self.assertEqual(res.get("lessons_created") or [], [])
            multi = LearningDistiller(store).ingest_turn(EpisodeInput(
                provider="codex", model_id="m", mode="advice", goal_signature="Raporu bul ve oku",
                domain_tags=["files"], tool_chain=[{"cap": "files.find", "ok": True}, {"cap": "files.stat", "ok": True},
                                                   {"cap": "files.read_text", "ok": True}],
                outcome_class="first_attempt_success", verified=True))
            lesson = store._conn.execute("SELECT lesson_tr FROM learned_lessons WHERE id=?",
                                         (multi["lessons_created"][0],)).fetchone()[0]
            self.assertIn("→", lesson)

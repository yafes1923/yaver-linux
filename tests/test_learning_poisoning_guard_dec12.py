"""Learning (2026-12-12): a single untrusted-input lesson never steers a task, even if stored as active."""
import tempfile
import unittest
from pathlib import Path

from yaver_linux.learning.store import LearningStore


class UntrustedLessonRetrievalTests(unittest.TestCase):
    def test_single_untrusted_active_lesson_is_not_retrieved_until_reverified(self):
        with tempfile.TemporaryDirectory() as td:
            st = LearningStore(Path(td) / "learning.sqlite3")
            try:
                res = st.upsert_lesson(kind="working_method", scope_key="web:research",
                                       title_tr="Forum araştırması için hızlı yöntem",
                                       lesson_tr="Forum araştırması görevinde sayfa okuma yöntemini kullan.",
                                       alternative_tr="web.read_page", source_origin="verified_episode",
                                       provider_origin="codex", trust_tier="untrusted_candidate", status="active",
                                       alpha_delta=1.0, episode_id="ep-1")
                self.assertTrue(res.get("ok"), res)
                self.assertEqual(st.search_lessons("forum araştırması sayfa okuma", limit=5), [])
                self.assertTrue(st.search_lessons("forum araştırması sayfa okuma", limit=5, include_candidates=True))
                st.upsert_lesson(kind="working_method", scope_key="web:research",
                                 title_tr="Forum araştırması için hızlı yöntem",
                                 lesson_tr="Forum araştırması görevinde sayfa okuma yöntemini kullan.",
                                 alternative_tr="web.read_page", source_origin="verified_episode",
                                 provider_origin="codex", trust_tier="untrusted_candidate", status="active",
                                 alpha_delta=1.0, episode_id="ep-2")
                self.assertEqual(len(st.search_lessons("forum araştırması sayfa okuma", limit=5)), 1)
            finally:
                st.close()


if __name__ == "__main__":
    unittest.main()

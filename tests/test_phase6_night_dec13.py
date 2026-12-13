from datetime import datetime, timezone
import unittest

from yaver_linux.agent.automation import current_results
from yaver_linux.controller import _compact_context_excerpt


class NightRegressionTests(unittest.TestCase):
    def test_prior_items_are_not_new_and_expiry_does_not_mutate_history(self):
        now = datetime(2026, 12, 13, tzinfo=timezone.utc)
        items = [{"ends_at": "2026-12-13T03:00+03:00", "is_new": True},
                 {"ends_at": "2026-12-13T03:01+03:00", "is_new": True}]
        rows = current_results(items, previous=True, now=now)
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["is_new"])
        self.assertTrue(items[1]["is_new"])
        self.assertEqual(len(items), 2)

    def test_image_is_derived_from_store_identity_only(self):
        for url in ["file:///tmp/a", "https://store.steampowered.com.example.org/app/1/"]:
            self.assertEqual(current_results([{"url": url, "image_url": "file:///tmp/a"}])[0]["image_url"], "")
        row = current_results([{"url": "https://store.steampowered.com/app/99/name/"}])[0]
        self.assertIn("/apps/99/", row["image_url"])

    def test_compact_handoff_preserves_middle_headings(self):
        text = "\n".join(f"### {n}. Bölüm {n}\n" + "a" * 500 for n in range(1, 7))
        compact = _compact_context_excerpt(text)
        self.assertLessEqual(len(compact), 1600)
        for n in range(1, 7):
            self.assertIn(f"Bölüm {n}", compact)

    def test_corrections_are_scoped_to_the_latest_conversation(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from yaver_linux.learning.shared_runtime import SharedLearningRuntimeBridge
        from yaver_linux.learning.store import LearningStore

        with TemporaryDirectory() as folder:
            store = LearningStore(Path(folder) / "learning.sqlite3")
            try:
                bridge = SharedLearningRuntimeBridge(store)
                bridge.record_local_skill_execution(slug="", user_query="Klasörleri göster",
                    capability="files.list", succeeded=True, duration_ms=10, conversation_id="first")
                self.assertFalse(bridge.correct_previous_episode(conversation_id="other")["ok"])
                self.assertFalse(store.latest_episode()["user_corrected"])
                self.assertTrue(bridge.correct_previous_episode(conversation_id="first")["ok"])
                self.assertTrue(store.latest_episode()["user_corrected"])
            finally:
                store.close()

"""The Learning page must not send and rebuild its long lists when they did not change."""

import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from yaver_linux.learning.qt_bridge import LearningCenterBridge
from yaver_linux.learning.store import LearningStore


class LearningListsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = QCoreApplication.instance() or QCoreApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = LearningStore(Path(folder.name) / "learning.sqlite3")
        self.addCleanup(store.close)
        for n in range(3):
            store.upsert_lesson(kind="working_method", scope_key=f"app:{n}", title_tr=f"Örnek yöntem {n}",
                                lesson_tr="Önce pencere listesini oku.", status="active")
        self.bridge = LearningCenterBridge(store)
        self.addCleanup(self.bridge.close)
        self.bridge.refresh()
        self.seen: list[str] = []
        self.bridge.lessonsChanged.connect(lambda: self.seen.append("lessons"))
        self.bridge.skillsChanged.connect(lambda: self.seen.append("skills"))

    def test_nothing_new_means_no_list_signal(self) -> None:
        self.bridge.refresh()
        self.bridge.changed.emit()
        self.assertEqual(self.seen, [])

    def test_a_lesson_change_leaves_the_skills_alone(self) -> None:
        lesson = self.bridge.lessons[0]
        self.bridge.togglePinLesson(lesson["id"], True)
        self.assertEqual(self.seen, ["lessons"])
        self.assertTrue(next(x for x in self.bridge.lessons if x["id"] == lesson["id"])["pinned"])

    def test_a_skill_change_is_announced_and_visible(self) -> None:
        skill = self.bridge.bundledSkillsList[0]["slug"]
        self.bridge.setSkillEnabled(skill, False)
        self.assertEqual(self.seen, ["skills"])
        shown = [x for g in self.bridge.skillsByCategory for x in g["items"] if x["slug"] == skill]
        self.assertEqual([x["status"] for x in shown], ["disabled"])

    def test_counts_read_before_the_lists_are_corrected_when_the_page_is_shown(self) -> None:
        fresh = LearningCenterBridge(self.bridge.store)
        self.addCleanup(fresh.close)
        self.assertNotIn("skills_catalog_total", fresh.counts)  # the page reads its tab labels first
        self.assertTrue(fresh.lessons)  # this works everything out, without a signal
        told = []
        fresh.changed.connect(lambda: told.append(fresh.counts["skills_catalog_total"]))
        fresh.setShown(False)  # Qt says so first, while the page is being built
        fresh.setShown(True)
        self.assertEqual(len(told), 1)
        self.assertGreater(told[0], 0)
        fresh.setShown(True)
        self.assertEqual(len(told), 1)

    def test_search_and_filter_still_change_the_lists(self) -> None:
        total = sum(g["count"] for g in self.bridge.skillsByCategory)
        self.bridge.setSkillSearchQuery("tarayıcı")
        found = sum(g["count"] for g in self.bridge.skillsByCategory)
        self.assertTrue(0 < found < total)
        self.assertEqual(self.bridge.counts["skills_catalog_total"], total)
        self.bridge.setLessonFilter("archived")
        self.assertEqual(self.bridge.lessons, [])
        self.assertIn("lessons", self.seen)


if __name__ == "__main__":
    unittest.main()

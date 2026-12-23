"""The Learning Centre is worked out for somebody who looks at it, not after every answer."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

from yaver_linux.learning import researcher
from yaver_linux.learning.qt_bridge import LearningCenterBridge
from yaver_linux.learning.store import LearningStore


class OnDemandTest(unittest.TestCase):
    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = LearningStore(Path(folder.name) / "learning.sqlite3")
        self.addCleanup(self.store.close)
        self.bridge = LearningCenterBridge(self.store, workload_getter=lambda: ("idle", 5.0, 20.0))
        self.addCleanup(self.bridge.close)

    def learn(self, name):
        self.store.upsert_lesson(kind="working_method", scope_key=f"app:{name}", title_tr=f"{name} yöntemi", lesson_tr="Önce ekranı oku, sonra düğmeye bas.")

    def test_a_closed_page_costs_nothing_and_an_opened_one_is_current(self):
        self.learn("demo")
        with patch.object(self.bridge, "_refresh_content") as whole:
            self.bridge.turn_finished()
            self.bridge._on_auto_resume_tick()
            whole.assert_not_called()
        self.assertEqual(sum(self.bridge.counts[k] for k in ("lessons_active", "lessons_candidate")), 1)  # the badge outside the page is right
        self.assertEqual(self.bridge.lessons, [])
        self.bridge.setShown(True)
        self.assertEqual(len(self.bridge.lessons), 1)
        self.learn("other")
        self.bridge.turn_finished()  # while it is open every answer shows at once
        self.assertEqual(len(self.bridge.lessons), 2)

    def test_opening_the_page_works_it_out_once(self):
        self.learn("demo")
        with patch.object(self.bridge, "_refresh_content", wraps=self.bridge._refresh_content) as whole:
            self.assertEqual(len(self.bridge.lessons), 1)  # the page reads while it is being built ...
            self.bridge.setShown(True)                     # ... and then says that it is shown
            self.assertEqual(whole.call_count, 1)
            self.bridge.setShown(False)
            self.bridge._worked_out -= 10  # opened again later: worked out anew
            self.bridge.setShown(True)
            self.assertEqual(whole.call_count, 2)

    def test_the_pause_state_stays_live_while_the_page_is_closed(self):
        self.bridge._workload_getter = lambda: ("gaming", 80.0, 40.0)
        self.bridge._on_auto_resume_tick()
        self.assertNotEqual(self.bridge.learningState, "active")

    def test_the_load_is_read_without_waiting(self):
        researcher._read_system_load()
        with patch.object(researcher.time, "sleep") as wait, patch.object(researcher, "_cpu_before", tuple(
                v - d for v, d in zip(researcher._cpu_before, (30.0, 20.0, 100.0)))):
            cpu, ram = researcher._read_system_load()
        wait.assert_not_called()
        self.assertAlmostEqual(cpu, 20.0, delta=3.0)
        self.assertGreater(ram, 0)


if __name__ == "__main__":
    unittest.main()

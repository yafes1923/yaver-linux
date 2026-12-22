"""A new installation shows what Yaver came with, and shows none of it as something learned here."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from yaver_linux.learning.qt_bridge import LearningCenterBridge  # noqa: E402
from yaver_linux.learning.store import LearningStore  # noqa: E402


class NewInstallation(unittest.TestCase):
    def test_every_shipped_method_is_there_and_nothing_is_invented_as_learned(self):
        from yaver_linux.learning.bundled_skills import BundledSkillLibrary
        methods = LearningCenterBridge.builtinMethods.fget(type("B", (), {"skills": type("S", (), {"bundled": BundledSkillLibrary()})})())
        self.assertEqual(len(methods), len(BundledSkillLibrary()._raw_skills))
        self.assertGreater(len(methods), 70)
        for method in methods:
            self.assertTrue(method["title"] and method["what"] and method["steps"] and method["check"], method["slug"])
            self.assertNotIn("{", method["what"] + " ".join(method["steps"]), method["slug"])
        with tempfile.TemporaryDirectory() as folder:
            store = LearningStore(Path(folder) / "l.sqlite3")
            self.addCleanup(store.close)
            self.assertEqual(store._conn.execute("SELECT count(*) FROM learned_lessons").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()

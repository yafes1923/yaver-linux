"""files.size says what it left out (2026-12-13 18:04 live owner run).

Root cause: asked for the four largest home folders, Gemini reported `~/Projects` as 639.49 MiB; `du` measures
11.1 GiB. `calculate_size` skips hidden directories and files (`.venv`, `.git`, ...) for privacy, but said nothing,
so the partial total read as the real size and the ranking was wrong. Hidden content is still not walked (the
policy stays); only the omission is now counted and stated.
"""
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.files import FileOperationService


class HiddenDisclosureTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        proj = self.root / "Proje"
        (proj / ".venv" / "lib").mkdir(parents=True)
        (proj / ".venv" / "lib" / "big.bin").write_bytes(b"x" * 5000)
        (proj / ".gitignore").write_text("x")
        (proj / "main.py").write_text("print(1)\n")
        (self.root / "Temiz").mkdir()
        (self.root / "Temiz" / "a.txt").write_text("abc")
        self.files = FileOperationService(base_root=self.root, allow_gio_trash=False)

    def tearDown(self):
        self._td.cleanup()

    def test_skipped_hidden_entries_are_counted_and_stated(self):
        r = self.files.calculate_size("Proje")
        self.assertEqual(r["files"], 1)
        self.assertEqual(r["hidden_skipped"], {"dirs": 1, "files": 1})
        self.assertTrue(r["policy_limited"])
        self.assertIn("gizli", r["summary"])
        self.assertIn("daha büyük olabilir", r["summary"])

    def test_no_hidden_content_no_note(self):
        r = self.files.calculate_size("Temiz")
        self.assertEqual(r["hidden_skipped"], {"dirs": 0, "files": 0})
        self.assertFalse(r["policy_limited"])
        self.assertNotIn("gizli", r["summary"])


if __name__ == "__main__":
    unittest.main()

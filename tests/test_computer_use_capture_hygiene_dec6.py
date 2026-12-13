"""KDE's screenshot portal saves every Computer Use capture into the owner's Pictures folder
(~/Resimler/Screenshot_YYYYMMDD_HHMMSS.png; 104 of 174 files on Dec 6 matched capture times). The stdio
guard moves only the files that appeared DURING a capturing call to the freedesktop Trash (recoverable);
older files and the owner's other pictures are never touched."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import time
import unittest

from yaver_linux.computer_use_mcp import may_capture, portal_capture_listing, trash_new_portal_captures


class CaptureHygieneTests(unittest.TestCase):
    def test_only_captures_created_during_the_call_go_to_trash(self):
        with tempfile.TemporaryDirectory() as td:
            pics = Path(td) / "Resimler"; pics.mkdir(); trash = Path(td) / "Trash"
            old = pics / "Screenshot_20261206_101010.png"; old.write_bytes(b"old")
            mine = pics / "tatil.png"; mine.write_bytes(b"owner")
            before = portal_capture_listing(pics)
            started = time.time()
            new = pics / "Screenshot_20261206_215650.png"; new.write_bytes(b"capture")
            other_new = pics / "kendi-cizimim.png"; other_new.write_bytes(b"owner-new")
            moved = trash_new_portal_captures(pics, before, started, trash_dir=trash, manifest=Path(td) / "m.jsonl")
            self.assertEqual(moved, ["Screenshot_20261206_215650.png"])
            self.assertTrue(old.exists() and mine.exists() and other_new.exists())
            self.assertFalse(new.exists())
            self.assertEqual((trash / "files" / new.name).read_bytes(), b"capture")
            info = (trash / "info" / (new.name + ".trashinfo")).read_text()
            self.assertIn(f"Path={new}", info)
            self.assertIn("DeletionDate=", info)

    def test_file_older_than_the_call_is_kept_even_if_unlisted(self):
        with tempfile.TemporaryDirectory() as td:
            pics = Path(td); trash = Path(td) / ".T"
            f = pics / "Screenshot_20261206_090000.png"; f.write_bytes(b"x")
            os.utime(f, (time.time() - 600, time.time() - 600))
            self.assertEqual(trash_new_portal_captures(pics, set(), time.time(), trash_dir=trash, manifest=Path(td) / "m.jsonl"), [])
            self.assertTrue(f.exists())

    def test_which_calls_capture(self):
        self.assertTrue(may_capture("screenshot", {}))
        self.assertTrue(may_capture("get_app_state", {}))
        self.assertFalse(may_capture("get_app_state", {"include_screenshot": False}))
        self.assertTrue(may_capture("click", {"screenshot_after": "window"}))
        self.assertFalse(may_capture("click", {}))
        self.assertTrue(may_capture("run_batch", {"steps": [{"tool": "click", "args": {"screenshot_after": True}}]}))
        self.assertFalse(may_capture("list_windows", {}))


if __name__ == "__main__":
    unittest.main()

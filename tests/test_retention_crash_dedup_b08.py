from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from yaver_linux.retention import RecordArchive, add_line


class CrashAfterWrite(RuntimeError):
    pass


class TestRetentionCrashDedupB08(unittest.TestCase):
    def _populate_lines(self, path: Path, start: int, end: int) -> None:
        for i in range(start, end):
            add_line(path, f"line-{i:05d}")

    def test_crash_between_write_and_replace_does_not_duplicate_even_with_appends(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            log_path = root / "admin" / "audit.jsonl"
            log_path.parent.mkdir(parents=True)
            self._populate_lines(log_path, 0, 3000)

            archive = RecordArchive(root)
            orig_replace = os.replace

            def _crash_on_audit(src, dst):
                if str(dst).endswith("audit.jsonl"):
                    raise CrashAfterWrite("simulated crash before os.replace")
                return orig_replace(src, dst)

            with patch("yaver_linux.retention.os.replace", side_effect=_crash_on_audit):
                with self.assertRaises(CrashAfterWrite):
                    archive.sweep()

            # Simulate new lines appended before recovery sweep runs
            self._populate_lines(log_path, 3000, 3500)

            archive.sweep()

            on_disk = log_path.read_text(encoding="utf-8").splitlines()
            archived = [line.rstrip("\n") for chunk in archive.rows("audit.jsonl", limit=100) for line in chunk]
            combined = archived + on_disk
            self.assertEqual(len(on_disk), 2000)
            self.assertEqual(len(archived), 1500)
            self.assertEqual(len(combined), 3500)
            self.assertEqual(len(set(combined)), 3500)

    def test_crash_with_identical_lines_and_no_append_deduplicates_cleanly(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            log_path = root / "admin" / "audit.jsonl"
            log_path.parent.mkdir(parents=True)
            for _ in range(2300):
                add_line(log_path, "identical-entry")

            archive = RecordArchive(root)
            orig_replace = os.replace

            def _crash(src, dst):
                if str(dst).endswith("audit.jsonl"):
                    raise CrashAfterWrite("simulated crash")
                return orig_replace(src, dst)

            with patch("yaver_linux.retention.os.replace", side_effect=_crash):
                with self.assertRaises(CrashAfterWrite):
                    archive.sweep()

            archive.sweep()
            on_disk = log_path.read_text(encoding="utf-8").splitlines()
            archived = [line.rstrip("\n") for chunk in archive.rows("audit.jsonl", limit=100) for line in chunk]
            self.assertEqual(len(on_disk), 2000)
            self.assertEqual(len(archived), 300)
            self.assertEqual(len(on_disk) + len(archived), 2300)

    def test_crash_with_first_header_preserved(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            obs_path = root / "learning" / "observation_48h.jsonl"
            obs_path.parent.mkdir(parents=True)
            add_line(obs_path, "HEADER-SINCE-2026")
            self._populate_lines(obs_path, 0, 2400)

            archive = RecordArchive(root)
            orig_replace = os.replace

            def _crash(src, dst):
                if str(dst).endswith("observation_48h.jsonl"):
                    raise CrashAfterWrite("simulated crash")
                return orig_replace(src, dst)

            with patch("yaver_linux.retention.os.replace", side_effect=_crash):
                with self.assertRaises(CrashAfterWrite):
                    archive.sweep()

            self._populate_lines(obs_path, 2400, 2600)
            archive.sweep()

            on_disk = obs_path.read_text(encoding="utf-8").splitlines()
            archived = [line.rstrip("\n") for chunk in archive.rows("observation_48h.jsonl", limit=100) for line in chunk]
            self.assertEqual(on_disk[0], "HEADER-SINCE-2026")
            self.assertEqual(len(on_disk), 2001)
            self.assertEqual(len(archived), 600)
            self.assertEqual(len(set(archived + on_disk[1:])), 2600)

    def test_crash_before_write_commits_does_not_drop_lines(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            log_path = root / "admin" / "audit.jsonl"
            log_path.parent.mkdir(parents=True)
            self._populate_lines(log_path, 0, 2400)

            archive = RecordArchive(root)
            with patch.object(archive, "_write", side_effect=CrashAfterWrite("crash before sqlite write")):
                with self.assertRaises(CrashAfterWrite):
                    archive.sweep()

            archive.sweep()
            on_disk = log_path.read_text(encoding="utf-8").splitlines()
            archived = [line.rstrip("\n") for chunk in archive.rows("audit.jsonl", limit=100) for line in chunk]
            self.assertEqual(len(on_disk), 2000)
            self.assertEqual(len(archived), 400)
            self.assertEqual(len(set(archived + on_disk)), 2400)

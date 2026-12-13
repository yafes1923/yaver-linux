"""Dec 7: KDE's Screenshot portal writes every Computer Use capture into the owner's Pictures folder. The Dec 6 fix
moved them to the Trash, but there they piled up without bound (33 on Dec 7 alone). Lifecycle now: the tool records
what it trashed (name + SHA-256) and removes only those exact files once they have been recoverable for 24 h.
Anything the tool did not trash itself, or whose content changed, is never touched."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import unittest

from yaver_linux.computer_use_mcp import (
    portal_capture_listing,
    purge_expired_trashed_captures,
    trash_new_portal_captures,
)


class CaptureLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        root = Path(self.td.name)
        self.pics = root / "Resimler"; self.pics.mkdir()
        self.trash = root / "Trash"
        self.manifest = root / "state" / "portal-captures.jsonl"

    def tearDown(self):
        self.td.cleanup()

    def _capture(self, name, data=b"capture"):
        before = portal_capture_listing(self.pics)
        started = time.time()
        (self.pics / name).write_bytes(data)
        return trash_new_portal_captures(self.pics, before, started, trash_dir=self.trash, manifest=self.manifest)

    def test_trashed_capture_is_recorded_with_its_hash(self):
        self._capture("Screenshot_20261207_100000.png", b"abc")
        rows = [json.loads(line) for line in self.manifest.read_text().splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["target"], "Screenshot_20261207_100000.png")
        self.assertEqual(rows[0]["sha256"], hashlib.sha256(b"abc").hexdigest())
        self.assertEqual(oct(self.manifest.stat().st_mode & 0o777), "0o600")

    def test_capture_stays_recoverable_until_retention_ends(self):
        self._capture("Screenshot_20261207_100001.png")
        removed = purge_expired_trashed_captures(self.manifest, trash_dir=self.trash, now=time.time() + 3600)
        self.assertEqual(removed, [])
        self.assertTrue((self.trash / "files" / "Screenshot_20261207_100001.png").exists())

    def test_expired_own_capture_and_its_info_are_removed(self):
        self._capture("Screenshot_20261207_100002.png")
        removed = purge_expired_trashed_captures(self.manifest, trash_dir=self.trash, now=time.time() + 90000)
        self.assertEqual(removed, ["Screenshot_20261207_100002.png"])
        self.assertFalse((self.trash / "files" / "Screenshot_20261207_100002.png").exists())
        self.assertFalse((self.trash / "info" / "Screenshot_20261207_100002.png.trashinfo").exists())
        self.assertEqual(self.manifest.read_text(), "")

    def test_owner_files_in_trash_are_never_touched(self):
        (self.trash / "files").mkdir(parents=True)
        owner = self.trash / "files" / "Screenshot_20251203_101010.png"; owner.write_bytes(b"owner")
        self._capture("Screenshot_20261207_100003.png")
        purge_expired_trashed_captures(self.manifest, trash_dir=self.trash, now=time.time() + 90000)
        self.assertTrue(owner.exists())

    def test_changed_or_replaced_file_is_kept(self):
        self._capture("Screenshot_20261207_100004.png", b"capture")
        target = self.trash / "files" / "Screenshot_20261207_100004.png"
        target.write_bytes(b"something else now")
        removed = purge_expired_trashed_captures(self.manifest, trash_dir=self.trash, now=time.time() + 90000)
        self.assertEqual(removed, [])
        self.assertTrue(target.exists())

    def test_symlink_in_place_of_capture_is_not_followed(self):
        self._capture("Screenshot_20261207_100005.png", b"capture")
        target = self.trash / "files" / "Screenshot_20261207_100005.png"
        victim = Path(self.td.name) / "victim.txt"; victim.write_bytes(b"capture")
        target.unlink(); os.symlink(victim, target)
        purge_expired_trashed_captures(self.manifest, trash_dir=self.trash, now=time.time() + 90000)
        self.assertTrue(victim.exists())

    def test_restored_capture_is_forgotten(self):
        self._capture("Screenshot_20261207_100006.png")
        os.rename(self.trash / "files" / "Screenshot_20261207_100006.png", self.pics / "geri.png")
        purge_expired_trashed_captures(self.manifest, trash_dir=self.trash, now=time.time() + 90000)
        self.assertTrue((self.pics / "geri.png").exists())
        self.assertEqual(self.manifest.read_text(), "")


if __name__ == "__main__":
    unittest.main()

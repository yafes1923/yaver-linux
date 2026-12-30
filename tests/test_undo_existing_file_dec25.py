"""Existing files modified by tools must have a working, external-edit-safe undo path."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication

from yaver_linux.agent.service import AgentService
from yaver_linux.agent.step_journal import run_step
from yaver_linux.rollback_manager import RollbackManager
from yaver_linux.security import Mode


class UndoExistingFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="yaver-undo-ex-", ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.profile, self.work = Path(tmp.name) / "profil", Path(tmp.name) / "is"
        self.profile.mkdir()
        self.work.mkdir()
        self.service = AgentService(self.profile / "agent", workspace_root=self.work)
        self.addCleanup(self.service.close)

    def run_tool(self, name, **params):
        ctx = {"conversation_id": "s1", "turn_id": "t1", "workspace_root": str(self.work), "mode": Mode.ROOT}
        return run_step(self.service, self.service.registry.get(name), params, ctx, SimpleNamespace(cancelled=False, cancel_event=None))

    def test_revise_created_text_undo_with_restores_previous_version(self):
        made = self.run_tool("files.write_text", path="rapor.md", content="birinci sürüm")
        self.assertTrue(made["ok"])
        rev = self.run_tool("files.revise_created_text", path="rapor.md", content="ikinci sürüm", expected_sha256=made["content_sha256"])
        self.assertTrue(rev["ok"])
        latest = self.run_tool("files.list_changes")["changes"][0]
        way = latest["undo_with"]
        back = self.run_tool(way["tool"], **way["args"])
        self.assertTrue(back["ok"], back)
        self.assertEqual((self.work / "rapor.md").read_text(), "birinci sürüm")

    def test_restore_falls_back_to_rollback_snapshot_when_file_backups_missing(self):
        target = self.work / "not.txt"
        target.write_text("eski içerik")
        self.assertTrue(self.run_tool("files.patch_text", path="not.txt", old_text="eski", new_text="yeni")["ok"])
        shutil.rmtree(self.profile / "agent" / "file-backups", ignore_errors=True)
        latest = self.run_tool("files.list_changes")["changes"][0]
        way = latest["undo_with"]
        back = self.run_tool(way["tool"], **way["args"])
        self.assertTrue(back["ok"], back)
        self.assertEqual(target.read_text(), "eski içerik")

    def test_restore_refuses_to_overwrite_external_user_edit(self):
        target = self.work / "not.txt"
        target.write_text("ilk")
        self.assertTrue(self.run_tool("files.patch_text", path="not.txt", old_text="ilk", new_text="yaver")["ok"])
        target.write_text("kullanıcı elle düzenledi")
        back = self.run_tool("files.restore_trashed", paths=[str(target)])
        self.assertFalse(back["ok"])
        self.assertEqual(target.read_text(), "kullanıcı elle düzenledi")

    def test_move_overwriting_existing_file_does_not_offer_lossy_single_move_undo(self):
        (self.work / "a.md").write_text("taşınan")
        (self.work / "b.md").write_text("ezilen")
        self.assertTrue(self.run_tool("files.move", source="a.md", destination="b.md", overwrite=True)["ok"])
        latest = self.run_tool("files.list_changes")["changes"][0]
        self.assertNotIn("undo_with", latest)
        self.assertIn("Gizlilik Merkezi", latest.get("note", ""))
        (entry,) = RollbackManager(self.profile).list_entries()
        self.assertTrue(RollbackManager(self.profile).rollback_entry(entry["tx_id"])["ok"])
        self.assertEqual(((self.work / "a.md").read_text(), (self.work / "b.md").read_text()), ("taşınan", "ezilen"))


if __name__ == "__main__":
    unittest.main()

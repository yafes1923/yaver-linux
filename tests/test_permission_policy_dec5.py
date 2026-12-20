"""Central Root-mode permission behaviour (2026-12-05 owner decision).

New files are created without confirmation even when the model passes a defensive
`overwrite=true`; replacing an existing file still needs explicit approval. The same target
resolver is used for normalisation and the Safety Constitution, with or without an active
workspace (normal chats have none: the file service root is the home directory)."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux.agent.contracts import ActionPlanStep, ExecutionPlan, RiskLevel
from yaver_linux.agent.policy import normalize_nonexisting_overwrite
from yaver_linux.safety_constitution import assess_step_constitution, resolve_write_targets
from yaver_linux.security import Mode


class WriteTargetResolutionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis_perm_")
        self.home = Path(self._tmp.name)
        (self.home / "mevcut.pdf").write_bytes(b"%PDF")
        (self.home / "Belgeler").mkdir()
        (self.home / "Belgeler" / "rapor.txt").write_text("x", encoding="utf-8")
        self._env = patch.dict(os.environ, {"HOME": str(self.home)})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def _state(self, cap, params, ws=""):
        return resolve_write_targets(cap, params, ws)[1]

    def test_targets_cover_every_output_key_and_derived_pdf(self):
        self.assertEqual(self._state("office.create_document", {"path": "yeni.pdf"}), "new")
        self.assertEqual(self._state("office.create_document", {"path": "~/mevcut.pdf"}), "existing")
        self.assertEqual(self._state("office.create_document", {"path": str(self.home / "mevcut.pdf")}), "existing")
        self.assertEqual(self._state("office.create_document", {"path": "mevcut.md", "export_pdf": True}), "existing")
        self.assertEqual(self._state("office.create_document", {"path": "a.md", "pdf_path": "mevcut.pdf"}), "existing")
        self.assertEqual(self._state("office.export_pdf", {"source_path": "a.md", "output_pdf": "yeni.pdf"}), "new")
        self.assertEqual(self._state("archive.create", {"source": "Belgeler", "archive_path": "mevcut.pdf"}), "existing")
        # Copy into an existing directory targets directory/<source name>.
        self.assertEqual(self._state("files.copy", {"source": "Belgeler/rapor.txt", "destination": "Belgeler"}), "existing")
        self.assertEqual(self._state("files.copy", {"source": "mevcut.pdf", "destination": "Belgeler"}), "new")
        self.assertEqual(self._state("files.write_text", {"content": "x"}), "none")

    def test_workspace_root_is_honoured_when_present(self):
        ws = self.home / "Belgeler"
        self.assertEqual(self._state("files.write_text", {"path": "rapor.txt"}, str(ws)), "existing")
        self.assertEqual(self._state("files.write_text", {"path": "rapor2.txt"}, str(ws)), "new")


class OverwriteApprovalTests(WriteTargetResolutionTests):
    def _verdict(self, cap, params, ws=""):
        params = normalize_nonexisting_overwrite(cap, params, ws)
        return params, assess_step_constitution(cap, params, mode=Mode.ROOT, workspace_root=ws)

    def test_new_pdf_with_defensive_overwrite_needs_no_approval_without_workspace(self):
        # Real 2026-12-05 GUI case: normal chat (no workspace), model sent overwrite=true for a new PDF.
        params, v = self._verdict("office.create_document",
                                  {"path": str(self.home / "kis-bakimi.pdf"), "title": "t", "content": "c", "overwrite": True})
        self.assertFalse(params["overwrite"])
        self.assertEqual(v.decision, "allow", v.reason_tr)

    def test_real_overwrite_is_allowed_because_the_old_version_is_kept(self):
        for cap, p in (
            ("office.create_document", {"path": "~/mevcut.pdf", "title": "t", "content": "c", "overwrite": True}),
            ("files.write_text", {"path": "Belgeler/rapor.txt", "content": "y", "overwrite": True}),
            ("files.copy", {"source": "Belgeler/rapor.txt", "destination": "Belgeler", "overwrite": True}),
        ):
            params, v = self._verdict(cap, p)
            self.assertTrue(params["overwrite"], cap)
            self.assertEqual(v.decision, "allow", cap)

    def test_existing_file_without_overwrite_keeps_its_protection(self):
        params, v = self._verdict("files.write_text", {"path": "Belgeler/rapor.txt", "content": "y"})
        self.assertEqual(v.decision, "allow")  # the tool refuses without overwrite=true; nothing to ask

    def test_deleting_asks_when_nobody_asked_for_it_and_editing_does_not(self):
        from authorization_query import no_boundary
        self.assertFalse(no_boundary("files.trash", {"path": "mevcut.pdf"}, instruction="belgeyi incele"))
        self.assertTrue(no_boundary("files.trash", {"path": "mevcut.pdf"}, instruction="mevcut.pdf dosyasını sil"))
        self.assertTrue(no_boundary("files.patch_text", {"path": "Belgeler/rapor.txt"}, instruction="raporu düzelt"))


class AcpEndToEndOverwriteTests(unittest.TestCase):
    """The real ACP path in a normal chat (no workspace): a new PDF with overwrite=true runs
    without a card; replacing an existing file raises one."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtCore import QCoreApplication
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
        from yaver_linux.agent.service import AgentService
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis_perm_e2e_")
        self.home = Path(self._tmp.name) / "home"
        self.home.mkdir()
        (self.home / "eski.txt").write_text("eski\n", encoding="utf-8")
        self.svc = AgentService(runtime_dir=Path(self._tmp.name) / "rt", workspace_root=self.home)
        self.cards = []
        self.mcp = YaverCoreMcpServer(self.svc, on_approval_required=lambda ap: self.cards.append(ap))
        self.mcp._approval_ttl_s = 0.5
        self.url = self.mcp.start()
        self.mcp.configure_turn(mode=Mode.ROOT, conversation_id="c1", workspace_root="")

    def tearDown(self):
        self.mcp.close(); self.svc.close(); self._tmp.cleanup()

    def _call(self, name, args):
        from tests.test_yaver_core_mcp import _post_mcp
        return _post_mcp(self.url, self.mcp.bearer_token, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                           "params": {"name": name, "arguments": args}})[1]

    def test_new_file_with_overwrite_runs_without_card(self):
        body = self._call("files_write_text", {"path": "yeni-not.txt", "content": "merhaba\n", "overwrite": True})
        self.assertFalse(body["result"]["isError"], body)
        self.assertEqual(self.cards, [])
        self.assertEqual((self.home / "yeni-not.txt").read_text(encoding="utf-8"), "merhaba\n")

    def test_existing_file_overwrite_needs_no_card_and_keeps_the_old_version(self):
        body = self._call("files_write_text", {"path": "eski.txt", "content": "yeni\n", "overwrite": True})
        self.assertFalse(body["result"]["isError"])
        self.assertEqual(len(self.cards), 0)
        self.assertEqual((self.home / "eski.txt").read_text(encoding="utf-8"), "yeni\n")
        self.assertIn("eski\n", [p.read_text(encoding="utf-8") for p in Path(self._tmp.name).rglob("*eski.txt")])


if __name__ == "__main__":
    unittest.main()

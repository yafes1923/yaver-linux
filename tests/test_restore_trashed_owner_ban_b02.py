"""Owner bans on protected files must gate files.restore_trashed in both same-turn and cross-turn chats."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication

from yaver_linux.agent.authorization import AuthorizationEngine, AuthorizationRequest
from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel
from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.owner_bans import file_calls
from yaver_linux.security import Mode


class RestoreTrashedOwnerBanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _spec(self, files_svc=None):
        return CapabilitySpec(
            name="files.restore_trashed",
            title_tr="Çöpten geri yükle",
            description_tr="Çöpten veya yedekten dosyayı geri yükler",
            category="files",
            risk=RiskLevel.LOW,
            read_only=False,
            reversible=True,
            input_schema={"type": "object", "properties": {"paths": {"type": "array"}}},
            handler=lambda params, _ctx, _h: files_svc.restore_trashed(params["paths"]) if files_svc else {"ok": True},
        )

    def test_file_calls_covers_restore_trashed(self):
        calls = file_calls("files.restore_trashed", {"paths": ["/tmp/korunan.txt"]})
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].domain, "content")
        self.assertIn("korunan", calls[0].targets)
        self.assertFalse(calls[0].sure)

    def test_same_turn_and_cross_turn_ban_require_approval_never_direct_root(self):
        with tempfile.TemporaryDirectory() as td:
            eng = AuthorizationEngine(db_path=Path(td) / "auth.sqlite3")
            spec = self._spec()
            eng.owner_said("c1", "korunan.txt dosyasına asla dokunma")
            eng.begin_task_scope(
                conversation_id="c1",
                user_query="korunan.txt dosyasına asla dokunma",
                mode=Mode.ROOT,
                is_followup=False,
            )
            dec_same = eng.authorize(AuthorizationRequest(
                capability="files.restore_trashed",
                params={"paths": ["/tmp/korunan.txt"]},
                mode=Mode.ROOT,
                spec=spec,
                conversation_id="c1",
                user_query="geri yükle",
            ))
            self.assertEqual(dec_same.outcome, "require_approval")
            self.assertTrue(dec_same.requires_approval)
            self.assertEqual(dec_same.rule_id, "boundary:owner_words")

            eng.begin_task_scope(
                conversation_id="c2",
                user_query="dosyayı geri getir",
                mode=Mode.ROOT,
                is_followup=False,
            )
            dec_cross = eng.authorize(AuthorizationRequest(
                capability="files.restore_trashed",
                params={"paths": ["/tmp/korunan.txt"]},
                mode=Mode.ROOT,
                spec=spec,
                conversation_id="c2",
                user_query="dosyayı geri getir",
            ))
            self.assertEqual(dec_cross.outcome, "require_approval")
            self.assertTrue(dec_cross.requires_approval)
            self.assertEqual(dec_cross.rule_id, "boundary:owner_words")

            # Unrelated file remains direct_root
            dec_other = eng.authorize(AuthorizationRequest(
                capability="files.restore_trashed",
                params={"paths": ["/tmp/baska.txt"]},
                mode=Mode.ROOT,
                spec=spec,
                conversation_id="c2",
                user_query="baska.txt dosyasını geri getir",
            ))
            self.assertEqual(dec_other.outcome, "allow_direct_root")
            self.assertFalse(dec_other.requires_approval)

    def test_cross_check_with_files_service_blocks_unapproved_restore(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "ws"
            ws.mkdir()
            target = ws / "korunan.txt"
            target.write_text("orijinal", encoding="utf-8")
            files = FileOperationService(base_root=ws, state_dir=root / "state", jarvis_workspace=root / "jws")
            files.trash_item("korunan.txt")
            self.assertFalse(target.exists())

            eng = AuthorizationEngine(db_path=root / "auth.sqlite3")
            spec = self._spec(files)
            eng.owner_said("c1", "korunan.txt dosyasına asla dokunma")
            dec = eng.authorize(AuthorizationRequest(
                capability="files.restore_trashed",
                params={"paths": [str(target)]},
                mode=Mode.ROOT,
                spec=spec,
                conversation_id="c2",
                user_query="dosyayı geri yükle",
                file_service=files,
                workspace_root=str(ws),
            ))
            self.assertTrue(dec.requires_approval)
            self.assertNotEqual(dec.outcome, "allow_direct_root")
            self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()

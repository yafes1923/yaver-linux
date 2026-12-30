"""Async application/game alias resolution must enforce owner bans before creating a plan/approval card."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication

from yaver_linux.actions.controller import ActionService
from yaver_linux.agent.authorization import AuthorizationEngine
from yaver_linux.controller import Controller
from yaver_linux.security import Mode


class AsyncAliasOwnerBanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _service(self, td: Path, *phrases: str, auto_open: bool = False):
        auth = AuthorizationEngine()
        cid = "cid-b06"
        for p in phrases:
            auth.owner_said(cid, p)
        ctrl = Controller.__new__(Controller)
        ctrl._agent = SimpleNamespace(auth_engine=auth)
        ctrl._conversation_id = cid
        ac = ActionService(td, presence=lambda: True)
        ac.set_mode(Mode.ROOT)
        ac.setAutoOpenAllowed(auto_open)
        ac.ban_check = ctrl._action_ban_check
        return ac, auth, cid

    def test_hard_ban_blocks_async_alias_even_when_auto_open_disabled(self):
        with tempfile.TemporaryDirectory() as td:
            ac, _auth, _cid = self._service(Path(td), "VLC uygulamasını asla açma", auto_open=False)
            ac.propose_intent(("desktop.open", {"app": "medya"}))
            self.assertTrue(ac.busy)
            ac._result({"id": ac._request_id, "target": '{"id":"vlc","name":"VLC","program":"vlc"}'})
            self.assertIsNone(ac.plan)
            self.assertEqual(ac.state, "Başarısız")
            self.assertIn("yasağ", ac.status.lower())

    def test_hard_ban_filters_or_blocks_async_choices(self):
        with tempfile.TemporaryDirectory() as td:
            ac, _auth, _cid = self._service(Path(td), "VLC uygulamasını asla açma", auto_open=False)
            ac.propose_intent(("desktop.open", {"app": "medya"}))
            ac._result({
                "id": ac._request_id,
                "choices": [
                    {"id": "vlc", "name": "VLC"},
                    {"id": "mpv", "name": "mpv"},
                ],
            })
            self.assertEqual([c["id"] for c in ac.applicationChoices], ["mpv"])

            ac2, _auth2, _cid2 = self._service(Path(td), "VLC uygulamasını asla açma", auto_open=False)
            ac2.propose_intent(("desktop.open", {"app": "medya"}))
            ac2._result({"id": ac2._request_id, "choices": [{"id": "vlc", "name": "VLC"}]})
            self.assertEqual(ac2.applicationChoices, [])
            self.assertEqual(ac2.state, "Başarısız")
            self.assertIsNone(ac2.plan)

    def test_unbanned_async_alias_still_creates_approval_card(self):
        with tempfile.TemporaryDirectory() as td:
            ac, _auth, _cid = self._service(Path(td), auto_open=False)
            ac.propose_intent(("desktop.open", {"app": "medya"}))
            ac._result({"id": ac._request_id, "target": '{"id":"vlc","name":"VLC","program":"vlc"}'})
            self.assertIsNotNone(ac.plan)
            self.assertEqual(ac.plan.action, "desktop.open")
            self.assertEqual(ac.state, "Onay bekliyor")


if __name__ == "__main__":
    unittest.main()

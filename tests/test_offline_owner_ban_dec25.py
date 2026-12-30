"""Offline ActionService (try_auto_open/propose_intent/approve) and DesktopTasks must enforce owner bans."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication

from yaver_linux.actions.controller import ActionService
from yaver_linux.actions.tasks import DesktopTasks
from yaver_linux.agent.authorization import AuthorizationEngine
from yaver_linux.controller import Controller
from yaver_linux.security import Mode


class OfflineOwnerBanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _wire(self, td: Path, *phrases: str):
        auth = AuthorizationEngine()
        cid = "cid-offline"
        for phrase in phrases:
            auth.owner_said(cid, phrase)
        ctrl = Controller.__new__(Controller)
        ctrl._agent = SimpleNamespace(auth_engine=auth)
        ctrl._conversation_id = cid
        ac = ActionService(td, presence=lambda: True)
        ac._resolve_async = False
        ac.set_mode(Mode.ROOT)
        ac.setAutoOpenAllowed(True)
        ac.registry = SimpleNamespace(resolve=lambda app: f'{{"name":"{app}","desktop_id":"{app}.desktop","exec":["{app}"]}}')
        ac.ban_check = ctrl._action_ban_check
        dt = DesktopTasks(ac, lambda: Mode.ROOT)
        dt.ban_check = ctrl._action_ban_check
        return ac, dt, auth, cid

    def test_hard_ban_blocks_action_service_propose_and_try_auto_open(self):
        with tempfile.TemporaryDirectory() as td:
            ac, _dt, _auth, _cid = self._wire(Path(td), "VLC uygulamasını asla açma")
            launched = []
            ac.launcher = lambda *a, **k: (launched.append(a), "ok")[1]
            ac.propose_intent(("desktop.open", {"app": "vlc"}))
            self.assertIsNone(ac.plan)
            self.assertFalse(ac.try_auto_open())
            self.assertEqual(launched, [])
            self.assertIn("yasağ", ac.status.lower())

    def test_soft_ask_ban_blocks_try_auto_open_and_requires_card(self):
        with tempfile.TemporaryDirectory() as td:
            ac, _dt, _auth, _cid = self._wire(Path(td), "VLC uygulamasını açmadan önce bana sor")
            launched = []
            ac.launcher = lambda *a, **k: (launched.append(a), "ok")[1]
            ac.propose_intent(("desktop.open", {"app": "vlc"}))
            self.assertIsNotNone(ac.plan)
            self.assertFalse(ac.try_auto_open())
            self.assertEqual(launched, [])

    def test_late_hard_ban_blocks_action_service_approve_and_auto_open(self):
        with tempfile.TemporaryDirectory() as td:
            ac, _dt, auth, cid = self._wire(Path(td))
            launched = []
            ac.launcher = lambda *a, **k: (launched.append(a), "ok")[1]
            ac.propose_intent(("desktop.open", {"app": "vlc"}))
            self.assertIsNotNone(ac.plan)
            auth.owner_said(cid, "VLC uygulamasını asla açma")
            self.assertFalse(ac.try_auto_open())
            self.assertIsNone(ac.plan)
            self.assertEqual(launched, [])

            ac2, _dt2, auth2, cid2 = self._wire(Path(td))
            ac2.launcher = lambda *a, **k: (launched.append(a), "ok")[1]
            ac2.propose_intent(("desktop.open", {"app": "vlc"}))
            ac2._desktop = True
            auth2.owner_said(cid2, "VLC uygulamasını asla açma")
            ac2.approve()
            self.assertEqual(launched, [])
            self.assertIn("yasağ", ac2.status.lower())

    def test_desktop_tasks_prepare_and_start_enforce_hard_bans(self):
        with tempfile.TemporaryDirectory() as td:
            _ac, dt, _auth, _cid = self._wire(Path(td), "Firefox paketini asla kurma")
            self.assertTrue(dt.prepare("firefox kur ve aç"))
            self.assertEqual(dt.plan, {})
            self.assertIn("yasağ", dt.status.lower())

            _ac2, dt2, _auth2, _cid2 = self._wire(Path(td), "Sistemi asla güncelleme")
            self.assertTrue(dt2.prepare("sistem güncellemelerini kontrol et ve yedek al"))
            self.assertEqual(dt2.plan, {})

            ac3, dt3, auth3, cid3 = self._wire(Path(td))
            ac3._desktop = True
            self.assertTrue(dt3.prepare("vlc aç ve öne getir"))
            self.assertNotEqual(dt3.plan, {})
            auth3.owner_said(cid3, "VLC uygulamasını asla açma")
            dt3.start()
            self.assertEqual(dt3.plan, {})
            self.assertIn("yasağ", dt3.status.lower())


if __name__ == "__main__":
    unittest.main()

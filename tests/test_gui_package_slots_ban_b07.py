"""Direct GUI package slots (helper install & system update preview) must check hard owner bans first."""
from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication

from yaver_linux.agent.authorization import AuthorizationEngine
from yaver_linux.controller import Controller
from yaver_linux.security import Mode


class GuiPackageSlotsBanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _ctrl(self, *phrases: str):
        auth = AuthorizationEngine()
        cid = "cid-b07"
        for p in phrases:
            auth.owner_said(cid, p)
        prepared = []
        errors = []
        ctrl = Controller.__new__(Controller)
        ctrl._agent = SimpleNamespace(auth_engine=auth)
        ctrl._conversation_id = cid
        ctrl._mode = Mode.ROOT
        ctrl._packages = SimpleNamespace(busy=False, prepare=lambda *a, **k: prepared.append((a, k)) or True)
        ctrl._record = lambda *a: None
        ctrl._provider_error = lambda msg: errors.append(msg)
        ctrl.stateChanged = SimpleNamespace(emit=lambda: None)
        return ctrl, prepared, errors

    def test_hard_ban_blocks_system_update_preview_slot_before_prepare(self):
        ctrl, prepared, errors = self._ctrl("Sistemi asla güncelleme")
        Controller.requestSystemUpdatePreview(ctrl)
        self.assertEqual(prepared, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("yasağ", errors[0].lower())

    def test_hard_ban_blocks_helper_install_slot_before_prepare(self):
        ctrl, prepared, errors = self._ctrl("Hiçbir pakete asla dokunma")
        with mock.patch("yaver_linux.actions.native_alpm.helper_repository_status", return_value={"ready": True}):
            Controller.updatePrivilegedHelpers(ctrl)
        self.assertEqual(prepared, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("yasağ", errors[0].lower())

    def test_unbanned_slots_still_call_prepare_with_direct_polkit_false(self):
        ctrl, prepared, errors = self._ctrl()
        Controller.requestSystemUpdatePreview(ctrl)
        with mock.patch("yaver_linux.actions.native_alpm.helper_repository_status", return_value={"ready": True}):
            Controller.updatePrivilegedHelpers(ctrl)
        self.assertEqual(len(prepared), 2)
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()

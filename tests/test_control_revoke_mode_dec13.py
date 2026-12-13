"""Advice-mode control disable must not look like a user stop (2026-12-12 live finding).

Fresh profile starts in Advice → switched to Root → the agent's first screen share start was
refused with "Kullanıcı masaüstü kontrolünü durdurdu" although the user never stopped anything.
"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from yaver_linux.actions.screen_share import ScreenShareSession


class ControlRevokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_mode_change_disables_control_without_sticky_revoke(self):
        session = ScreenShareSession()
        session.control_active = True
        session.disable_control('Mod Sadece Öneri oldu', user_initiated=False)
        self.assertFalse(session.control_active)
        self.assertTrue(session.observation_only)
        self.assertFalse(session.control_revoked)

    def test_explicit_user_stop_still_revokes(self):
        session = ScreenShareSession()
        session.control_active = True
        session.disable_control('Kullanıcı kontrolü durdurdu')
        self.assertTrue(session.control_revoked)
        self.assertFalse(session.control_active)


if __name__ == "__main__":
    unittest.main()

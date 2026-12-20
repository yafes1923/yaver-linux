"""Faz 6 Görev 5/11 (2026-12-19, modelsiz): Qt aynı bağlantıyı önce kaydettiğinde kalıcı Portal izni kaybolmamalı."""
from __future__ import annotations

import unittest
from unittest import mock

from PySide6.QtDBus import QDBusMessage

from yaver_linux.actions import screen_restore as sr

ASSOCIATED = "Could not register app ID: Connection already associated with an application ID"


class PortalIdentityTests(unittest.TestCase):
    def _ensure(self, error="", desktop_name="yaver-linux"):
        kind = QDBusMessage.MessageType
        reply = mock.Mock()
        reply.type.return_value = kind.ErrorMessage if error else kind.ReplyMessage
        reply.errorMessage.return_value = error
        bus = mock.Mock()
        bus.isConnected.return_value = True
        bus.call.return_value = reply
        bus.interface.return_value.serviceOwner.return_value.isValid.return_value = True
        bus.interface.return_value.serviceOwner.return_value.value.return_value = ":1.9"
        with (mock.patch.object(sr, "_registered_owner", ""),
              mock.patch("PySide6.QtGui.QGuiApplication.desktopFileName", return_value=desktop_name)):
            return sr.ensure_portal_app_registered(bus), sr.portal_app_registered(bus)

    def test_own_registration(self):
        self.assertEqual(self._ensure(), (True, True))

    def test_qt_registered_the_same_identity_first(self):
        self.assertEqual(self._ensure(ASSOCIATED), (True, True))

    def test_other_identity_or_other_error_is_not_accepted(self):
        self.assertEqual(self._ensure(ASSOCIATED, desktop_name="org.kde.konsole"), (False, False))
        self.assertEqual(self._ensure(ASSOCIATED, desktop_name=""), (False, False))
        self.assertEqual(self._ensure("Timeout was reached"), (False, False))


if __name__ == "__main__":
    unittest.main()

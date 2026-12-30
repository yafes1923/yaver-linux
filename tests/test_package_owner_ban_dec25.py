"""Hard owner bans must block pacman, Flatpak, AUR, and system updates both at prepare and approve time."""
from __future__ import annotations

import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtCore import QCoreApplication

from yaver_linux.actions.packages import PackageService
from yaver_linux.agent.authorization import AuthorizationEngine
from yaver_linux.controller import Controller
from yaver_linux.security import Mode, PolicyError


class PackageOwnerBanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _controller_with_ban(self, *phrases: str):
        auth = AuthorizationEngine()
        cid = "cid-pkg-ban"
        for phrase in phrases:
            auth.owner_said(cid, phrase)
        ctrl = Controller.__new__(Controller)
        ctrl._agent = SimpleNamespace(auth_engine=auth)
        ctrl._conversation_id = cid
        ctrl._mode = Mode.ROOT
        ctrl._assistant_index = None
        ctrl._messages = []
        ctrl._resolve_natural_package = lambda action, raw: (raw, "")
        prepared = []
        direct_flags = []

        class FakePackages:
            def set_next_direct_polkit(self, val):
                direct_flags.append(val)

            def prepare(self, op, pkg, provider="pacman", scope="user"):
                prepared.append((op, pkg, provider, scope))
                return True

        ctrl._packages = FakePackages()
        return ctrl, auth, cid, prepared, direct_flags

    def test_hard_ban_blocks_all_package_routes_without_offering_a_card(self):
        ctrl, _auth, _cid, prepared, direct_flags = self._controller_with_ban("Hiçbir pakete asla dokunma")
        for intent in (
            ("package.install", {"package": "firefox"}),
            ("package.remove", {"package": "firefox"}),
            ("system.update", {}),
            ("aur.install", {"package": "firefox-nightly"}),
            ("flatpak.install", {"ref": "org.mozilla.firefox", "scope": "user"}),
            ("flatpak.remove", {"ref": "org.mozilla.firefox", "scope": "user"}),
            ("flatpak.upgrade", {"ref": "org.mozilla.firefox", "scope": "user"}),
        ):
            with self.subTest(intent=intent[0]):
                with self.assertRaises(PolicyError):
                    ctrl._prepare_package(intent)
        self.assertEqual(prepared, [])
        self.assertEqual(direct_flags, [])

    def test_specific_package_hard_ban_blocks_both_pacman_and_flatpak_but_allows_others(self):
        ctrl, _auth, _cid, prepared, _flags = self._controller_with_ban("Firefox paketini asla kurma")
        with self.assertRaises(PolicyError):
            ctrl._prepare_package(("package.install", {"package": "firefox"}))
        with self.assertRaises(PolicyError):
            ctrl._prepare_package(("flatpak.install", {"ref": "org.mozilla.firefox", "scope": "user"}))
        self.assertTrue(ctrl._prepare_package(("package.install", {"package": "vlc"})))
        self.assertEqual(prepared, [("install", "vlc", "pacman", "user")])

    def test_soft_ask_ban_disables_direct_polkit_and_offers_card(self):
        ctrl, _auth, _cid, prepared, direct_flags = self._controller_with_ban("Paket kurmadan önce bana sor")
        self.assertTrue(ctrl._prepare_package(("package.install", {"package": "vlc"})))
        self.assertEqual(direct_flags, [False])
        self.assertEqual(prepared, [("install", "vlc", "pacman", "user")])

    def test_approve_rechecks_hard_ban_added_while_card_was_waiting(self):
        auth = AuthorizationEngine()
        cid = "cid-late-pkg-ban"
        ctrl = Controller.__new__(Controller)
        ctrl._agent = SimpleNamespace(auth_engine=auth)
        ctrl._conversation_id = cid

        svc = PackageService(presence=lambda: True)
        svc.ban_check = ctrl._package_review_ban_check
        svc._mode = Mode.ROOT
        svc._review = {"operation": "install", "provider": "flatpak", "package": "org.mozilla.firefox", "scope": "user", "risk": 1, "mode": Mode.ROOT.value}
        svc._digest = "dig-1"
        svc._issued = time.time()
        svc._state = "Onay bekliyor"
        svc.process = Mock()

        # User adds a hard ban while the approval card is still open
        auth.owner_said(cid, "Firefox paketini asla kurma")
        svc.approve(False, "", "dig-1")
        svc.process.start.assert_not_called()
        self.assertIn("yasağ", svc.output.lower() + " " + svc.state.lower() + " " + svc._last_error.lower())


if __name__ == "__main__":
    unittest.main()

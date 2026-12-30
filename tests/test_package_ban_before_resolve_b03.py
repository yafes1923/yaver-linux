"""Hard package owner bans must reject before repository resolution and never escalate to AI research."""
from __future__ import annotations

import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication

from yaver_linux.agent.app_install import PackageNotInOfficialRepos
from yaver_linux.agent.authorization import AuthorizationEngine
from yaver_linux.controller import Controller
from yaver_linux.security import Mode, PolicyError


class PackageBanBeforeResolveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _ctrl(self, *phrases: str):
        auth = AuthorizationEngine()
        cid = "cid-b03"
        for p in phrases:
            auth.owner_said(cid, p)
        ctrl = Controller.__new__(Controller)
        ctrl._agent = SimpleNamespace(auth_engine=auth)
        ctrl._conversation_id = cid
        ctrl._mode = Mode.ROOT
        ctrl._assistant_index = 0
        ctrl._messages = [{"text": ""}]
        ctrl._dialogue_domain = ""
        ctrl._turn_screen_diag = {}
        ctrl._turn_id = "t1"
        ctrl._package_escalation_note = ""
        ctrl._packages = SimpleNamespace(busy=False, active=False, prepare=lambda *a, **k: True, set_next_direct_polkit=lambda *a: None)
        ctrl._actions = SimpleNamespace(plan=None, busy=False, store=None)
        ctrl._use_native_runtime = lambda: True
        ctrl._completed = lambda *_a: None
        ctrl._record = lambda *_a: None
        return ctrl

    def test_hard_ban_blocks_before_resolve_and_never_sets_escalation_note(self):
        ctrl = self._ctrl("Discord paketini asla kurma")
        resolve_calls = []

        def fail_resolve(_action, _raw):
            resolve_calls.append((_action, _raw))
            raise PackageNotInOfficialRepos("not in official repos")

        ctrl._resolve_natural_package = fail_resolve
        with self.assertRaises(PolicyError):
            ctrl._prepare_package(("package.install", {"package": "discord"}))
        self.assertEqual(resolve_calls, [])

        res = Controller._dispatch_action(ctrl, ("package.install", {"package": "discord"}), "discord kur")
        self.assertTrue(res)
        self.assertEqual(ctrl._package_escalation_note, "")
        self.assertIn("yasağ", ctrl._messages[0]["text"].lower())

    def test_resolved_alias_also_checked_after_resolution(self):
        ctrl = self._ctrl("VLC paketini asla kurma")
        ctrl._resolve_natural_package = lambda _a, _r: ({"package": "vlc"}, "resolved")
        with self.assertRaises(PolicyError):
            ctrl._prepare_package(("package.install", {"package": "medya oynatici"}))

    def test_unbanned_missing_package_still_escalates(self):
        ctrl = self._ctrl()
        ctrl._resolve_natural_package = lambda _a, _r: (_ for _ in ()).throw(PackageNotInOfficialRepos("not in repos"))
        res = Controller._dispatch_action(ctrl, ("package.install", {"package": "discord"}), "discord kur")
        self.assertIsNone(res)
        self.assertTrue(ctrl._package_escalation_note)


if __name__ == "__main__":
    unittest.main()

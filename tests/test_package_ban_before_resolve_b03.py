"""Hard package owner bans must reject before repository resolution and never escalate to AI research."""
from __future__ import annotations

import os
import time
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, QTimer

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
        QObject.__init__(ctrl)
        ctrl._closed = False
        ctrl._pkg_resolve_seq = 0
        ctrl._pkg_resolve_cancel = None
        ctrl._pkg_resolve_context = None
        ctrl._packageResolved.connect(ctrl._on_package_resolved)
        ctrl._agent = SimpleNamespace(auth_engine=auth)
        ctrl._conversation_id = cid
        ctrl._mode = Mode.ROOT
        ctrl._assistant_index = 0
        ctrl._messages = [{"text": ""}]
        ctrl._dialogue_domain = ""
        ctrl._turn_screen_diag = {}
        ctrl._turn_id = "t1"
        ctrl._metrics = {}
        ctrl._package_origin = None
        ctrl._package_escalation_note = ""
        ctrl._escalations = []
        ctrl._deliver_escalated_package_turn = lambda t, note: ctrl._escalations.append((t, note))
        ctrl._packages = SimpleNamespace(busy=False, active=False, prepare=lambda *a, **k: True, set_next_direct_polkit=lambda *a: None)
        ctrl._actions = SimpleNamespace(plan=None, busy=False, store=None)
        ctrl._use_native_runtime = lambda: True
        ctrl._completed = lambda *_a: None
        ctrl._record = lambda *_a: None
        return ctrl

    def test_hard_ban_blocks_before_resolve_and_never_sets_escalation_note(self):
        ctrl = self._ctrl("Discord paketini asla kurma")
        resolve_calls = []

        def fail_resolve(_action, _raw, **_kw):
            resolve_calls.append((_action, _raw))
            raise PackageNotInOfficialRepos("not in official repos")

        ctrl._resolve_natural_package = fail_resolve
        with self.assertRaises(PolicyError):
            ctrl._prepare_package(("package.install", {"package": "discord"}))
        self.assertEqual(resolve_calls, [])

        res = Controller._dispatch_action(ctrl, ("package.install", {"package": "discord"}), "discord kur")
        self.assertTrue(res)
        self.assertEqual(ctrl._package_escalation_note, "")
        self.assertEqual(ctrl._escalations, [])
        self.assertIn("yasağ", ctrl._messages[0]["text"].lower())

    def test_resolved_alias_also_checked_after_resolution(self):
        ctrl = self._ctrl("VLC paketini asla kurma")
        ctrl._resolve_natural_package = lambda _a, _r, **_kw: ({"package": "vlc"}, "resolved")
        with self.assertRaises(PolicyError):
            ctrl._prepare_package(("package.install", {"package": "medya oynatici"}))

    def test_unbanned_missing_package_still_escalates(self):
        ctrl = self._ctrl()
        ctrl._resolve_natural_package = lambda _a, _r, **_kw: (_ for _ in ()).throw(PackageNotInOfficialRepos("not in repos"))
        res = Controller._dispatch_action(ctrl, ("package.install", {"package": "discord"}), "discord kur")
        self.assertTrue(res)
        deadline = time.monotonic() + 2.0
        while not ctrl._escalations and time.monotonic() < deadline:
            QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 25)
            time.sleep(0.01)
        self.assertEqual(len(ctrl._escalations), 1)
        self.assertTrue(ctrl._escalations[0][1])


if __name__ == "__main__":
    unittest.main()

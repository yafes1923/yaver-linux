"""B-05: target_text clicks must fail closed on empty/unreadable labels even when editor=False,
and raw (x, y) clicks without target_text must enforce AuthorizationEngine/PermissionGate + window verification."""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication

from yaver_linux.agent.authorization import AuthorizationEngine
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.policy import PermissionGate
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.security import Mode


class ClickGateRawXYB05Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _backend(self, *, read_result=None, input_allowed=None, auth_engine=None, gate=None, focused=None):
        b = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
        b._judged = ("Sil", "Sil")
        b._hint_read = (0, 0, 0, "", 0.0)
        b._input_allowed = input_allowed
        b._auth_engine = auth_engine
        b._permission_gate = gate
        b._resolve_target_app = lambda a: a
        b.focused_target = focused or (lambda app, **kw: {"window_id": 11, "app_id": app or "org.kde.kate", "pid": 99999})
        b.click_target = lambda p, **kw: ({**p, "x": 100, "y": 200, "coordinate_space": "global"} if p.get("target_text") else dict(p))
        b.read_click_target = lambda *a, **k: dict(read_result) if read_result is not None else {}
        clicked = []
        b.portal_click = lambda **kw: (clicked.append(kw), {"ok": True, "verified": True})[1]
        b.visible_text = lambda **kw: ""
        return b, clicked

    def test_empty_label_with_editor_false_fails_closed(self):
        b, clicked = self._backend(read_result={"label": "", "editor": False, "typed": False, "unreadable": False})
        res = b._click_once({"target_text": "Sil", "app_id": "brave-browser"}, None)
        self.assertFalse(res["ok"])
        self.assertEqual(clicked, [])

    def test_invisible_or_whitespace_label_with_editor_false_fails_closed(self):
        b, clicked = self._backend(read_result={"label": " \u200b ", "editor": False, "typed": False, "unreadable": False})
        res = b._click_once({"target_text": "Sil", "app_id": "brave-browser"}, None)
        self.assertFalse(res["ok"])
        self.assertEqual(clicked, [])

    def test_raw_xy_click_without_gate_or_auth_fails_closed(self):
        b, clicked = self._backend()
        res = b._click_once({"x": 50, "y": 60, "app_id": "org.kde.kate"}, None)
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("blocked_by_policy"))
        self.assertEqual(clicked, [])

    def test_raw_xy_click_in_advice_mode_fails_closed(self):
        auth = AuthorizationEngine()
        gate = PermissionGate(CapabilityRegistry())
        gate.auth_engine = auth
        b, clicked = self._backend(input_allowed=lambda: False, auth_engine=auth, gate=gate)
        res = b._click_once({"x": 50, "y": 60, "app_id": "org.kde.kate"}, None)
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("blocked_by_policy"))
        self.assertEqual(clicked, [])

    def test_raw_xy_click_without_verified_target_window_fails_closed(self):
        b, clicked = self._backend(input_allowed=lambda: True, focused=lambda *a, **k: {})
        res = b._click_once({"x": 50, "y": 60, "app_id": "org.kde.kate"}, None)
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("blocked_by_policy"))
        self.assertEqual(clicked, [])

        # Missing app_id and window_id
        b2, clicked2 = self._backend(input_allowed=lambda: True)
        res2 = b2._click_once({"x": 50, "y": 60}, None)
        self.assertFalse(res2["ok"])
        self.assertEqual(clicked2, [])

        # Own Yaver window refused
        b3, clicked3 = self._backend(
            input_allowed=lambda: True,
            focused=lambda *a, **k: {"window_id": 1, "app_id": "yaver-linux", "pid": os.getpid()},
        )
        res3 = b3._click_once({"x": 50, "y": 60, "app_id": "yaver-linux"}, None)
        self.assertFalse(res3["ok"])
        self.assertEqual(clicked3, [])

    def test_raw_xy_click_on_unreadable_or_banned_control_fails_closed(self):
        auth = AuthorizationEngine()
        gate = PermissionGate(CapabilityRegistry())
        gate.auth_engine = auth
        auth.begin_task_scope(conversation_id="c1", user_query="Hiçbir şeyi değiştirme, ayarlara bak", mode=Mode.ROOT)
        b, clicked = self._backend(
            read_result={"label": "", "editor": False, "unreadable": True},
            input_allowed=lambda: True,
            auth_engine=auth,
            gate=gate,
        )
        b._conversation_id_getter = lambda: "c1"
        res = b._click_once({"x": 50, "y": 60, "app_id": "brave-browser"}, None)
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("blocked_by_policy"))
        self.assertEqual(clicked, [])

        # Even without a ban, unreadable control on raw (x, y) fails closed
        auth2 = AuthorizationEngine()
        gate2 = PermissionGate(CapabilityRegistry())
        gate2.auth_engine = auth2
        b2, clicked2 = self._backend(
            read_result={"label": "", "editor": False, "unreadable": True},
            input_allowed=lambda: True,
            auth_engine=auth2,
            gate=gate2,
        )
        b2._conversation_id_getter = lambda: "c2"
        res2 = b2._click_once({"x": 50, "y": 60, "app_id": "brave-browser"}, None)
        self.assertFalse(res2["ok"])
        self.assertEqual(clicked2, [])

    def test_raw_xy_click_with_verified_window_and_root_auth_succeeds(self):
        auth = AuthorizationEngine()
        gate = PermissionGate(CapabilityRegistry())
        gate.auth_engine = auth
        b, clicked = self._backend(
            read_result={"label": "Sonraki sayfa", "editor": False, "unreadable": False},
            input_allowed=lambda: True,
            auth_engine=auth,
            gate=gate,
        )
        b._mode_getter = lambda: Mode.ROOT
        b._conversation_id_getter = lambda: "c1"
        res = b._click_once({"x": 50, "y": 60, "app_id": "org.kde.kate"}, None)
        self.assertTrue(res["ok"])
        self.assertEqual(len(clicked), 1)


if __name__ == "__main__":
    unittest.main()

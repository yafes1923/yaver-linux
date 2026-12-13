"""2026-12-13 (madde 7): an app_id-only input target must not fall through to whichever window of that app happens
to be focused when the app has several windows (owner's fish Konsole, the agent's own ASF Konsole, ...)."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from yaver_linux.agent.desktop_backend import DesktopBackendAdapter

OWNER = {"window_id": 11, "pid": 100, "app_id": "org.kde.konsole", "title": "~ : fish — Konsole", "focused": True}
AGENT = {"window_id": 22, "pid": 100, "app_id": "org.kde.konsole", "title": "ASF — Konsole", "focused": False}


def adapter():
    portal = SimpleNamespace(active=True, pending=False, status="", _shared_session=True)
    return DesktopBackendAdapter(portal_input=portal, input_allowed=lambda: True)


class AmbiguousFocusedWindowTests(unittest.TestCase):
    def run_ensure(self, a, windows, window_id=None):
        with patch.object(a, "focused_window", return_value={"ok": True, "window": OWNER}), \
                patch.object(a, "list_windows", return_value={"ok": True, "windows": windows}), \
                patch.object(a, "activate_window", return_value={"ok": True}):
            return a._ensure_target_focused("org.kde.konsole", window_id=window_id)

    def test_focused_window_of_a_multi_window_app_is_not_guessed(self):
        a = adapter()
        self.assertEqual(self.run_ensure(a, [OWNER, AGENT]), {})
        self.assertIn("2 açık pencere", a._last_focus_error)

    def test_single_window_and_explicit_or_last_targeted_window_still_work(self):
        a = adapter()
        self.assertEqual(self.run_ensure(a, [OWNER])["window_id"], 11)
        self.assertEqual(self.run_ensure(a, [OWNER, AGENT], window_id=11)["window_id"], 11)
        a._last_target_window_id, a._last_target_app = 11, "org.kde.konsole"
        self.assertEqual(self.run_ensure(a, [OWNER, AGENT])["window_id"], 11)


class InputTargetAuditTests(unittest.TestCase):
    def test_audit_keeps_window_identity_not_typed_text(self):
        from yaver_linux.controller import _audit_input_target
        rec = SimpleNamespace(capability="desktop.type_text", data={
            "target_window": {"window_id": 22, "pid": 100, "app_id": "org.kde.konsole", "title": "ASF — Konsole",
                              "bounds": {"x": 0}}, "text": "gizli komut"})
        self.assertEqual(_audit_input_target(rec), {"target": {"window_id": 22, "pid": 100,
                                                                "app_id": "org.kde.konsole", "title": "ASF — Konsole"}})
        self.assertNotIn("gizli", str(_audit_input_target(rec)))
        self.assertEqual(_audit_input_target(SimpleNamespace(capability="web.search", data={"target_window": {}})), {})


if __name__ == "__main__":
    unittest.main()

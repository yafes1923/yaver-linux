"""Dec 6: approved physical input is sent only while the approved target is verifiably focused; if focus
moved to Yaver itself the refusal names the self-input boundary. Independent of the real desktop focus."""
from __future__ import annotations

import os
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from yaver_linux.agent.desktop_backend import DesktopBackendAdapter


def _adapter():
    portal = SimpleNamespace(active=True, pending=False, status="", _shared_session=True)
    return DesktopBackendAdapter(portal_input=portal, input_allowed=lambda: True), portal


class FocusGuardTests(unittest.TestCase):
    def test_focus_on_jarvis_is_refused_as_self_input(self):
        a, _ = _adapter()
        action = Mock()
        with patch.object(a, "_guard_input_target", return_value=None), \
                patch.object(a, "_ensure_target_focused", return_value={}), \
                patch.object(a, "focused_target", return_value={}), \
                patch.object(a, "focused_window", return_value={"ok": True, "window": {"pid": os.getpid(), "app_id": "yaver-linux"}}):
            res = a._run_portal_input(action, app_id="brave", cancel_event=threading.Event())
        action.assert_not_called()
        self.assertIn("kendi penceresine", res["error"])

    def test_other_unfocused_target_is_refused(self):
        a, _ = _adapter()
        action = Mock()
        with patch.object(a, "_guard_input_target", return_value=None), \
                patch.object(a, "_ensure_target_focused", return_value={}), \
                patch.object(a, "focused_target", return_value={}), \
                patch.object(a, "focused_window", return_value={"ok": True, "window": {"pid": 1, "app_id": "org.kde.konsole"}}):
            res = a._run_portal_input(action, app_id="brave", cancel_event=threading.Event())
        action.assert_not_called()
        self.assertIn("odakta değil", res["error"])


if __name__ == "__main__":
    unittest.main()

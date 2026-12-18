import os
import unittest
from unittest.mock import Mock

from yaver_linux.agent.desktop_backend import DesktopBackendAdapter


class InputLatencyTests(unittest.TestCase):
    def setUp(self):
        self.backend = DesktopBackendAdapter()
        self.node = {"index": 5, "name": "Not", "role": "entry"}
        self.state = {"accessibility_tree": [self.node]}
        self.backend.get_app_state = Mock(return_value={
            "ok": True, "verified": True, "snapshot_id": "fresh", "state": self.state,
        })
        self.backend.set_semantic_value = Mock(return_value={"ok": True, "verified": True})
        self.observe = {"action": "get_app_state", "args": {"app_id": "editor"}}
        self.write = {"action": "set_value", "args": {"target_id": "Not", "value": "abc", "app_id": "editor"}}

    def batch(self, *steps):
        return self.backend.portal_run_batch(steps=list(steps), delay_ms=0, stop_on_error=False)

    def test_snapshot_consumed_once(self):
        result = self.batch(self.observe, self.write, self.write)
        self.assertFalse(result["ok"])
        self.assertTrue(result["steps"][1]["verified"])
        self.backend.set_semantic_value.assert_called_once_with(
            snapshot_id="fresh", element_index=5, value="abc", app_id="editor", cancel_event=None,
        )

    def test_invalid_intervening_step_invalidates_selector(self):
        for step in (None, {"action": "unknown"}, {"sleep_ms": 0}):
            self.assertFalse(self.batch(self.observe, step, self.write)["ok"])
        self.backend.set_semantic_value.assert_not_called()

    def test_ambiguous_or_partial_tree_is_rejected(self):
        for key in ("accessibility_tree_partial", "accessibility_tree_truncated"):
            self.state[key] = True
            self.assertFalse(self.batch(self.observe, self.write)["ok"])
            del self.state[key]
        self.state["accessibility_tree"].append(dict(self.node, index=6))
        self.assertFalse(self.batch(self.observe, self.write)["ok"])
        self.backend.set_semantic_value.assert_not_called()

    def test_later_observation_cannot_verify_unconfirmed_action(self):
        self.backend.perform_semantic_action = Mock(return_value={"ok": True, "verified": False})
        result = self.batch(self.observe, {"action": "perform_action", "args": {
            "target_id": "Not", "action_name": "click", "app_id": "editor",
        }}, self.observe)
        self.assertTrue(result["ok"])
        self.assertFalse(result["verified"])
        self.backend.perform_semantic_action.assert_called_once_with(
            snapshot_id="fresh", element_index=5, action="click", app_id="editor", cancel_event=None,
        )

    def test_semantic_guard_uses_one_fresh_observation(self):
        app = "yaver-input-lab"
        for window, allowed in [
            ({}, False), ({"app_id": app}, False),
            ({"app_id": app, "pid": os.getpid()}, False),
            ({"app_id": "yaver", "pid": os.getpid() + 1}, False),
            ({"app_id": app, "pid": os.getpid() + 1}, True),
        ]:
            self.backend.focused_window = Mock(return_value={"ok": True, "window": window})
            error = self.backend._guard_input_target(app_id=app, semantic=True, check_game=False)
            self.assertEqual(not error, allowed, window)
            self.backend.focused_window.assert_called_once_with(cancel_event=None, fresh=True)

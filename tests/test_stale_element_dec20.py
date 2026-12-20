"""An element number is used only while the element still carries the name that was read."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from yaver_linux.agent.desktop_backend import DesktopBackendAdapter


class StaleElement(unittest.TestCase):
    def setUp(self):
        self.names = {"/a/1": "Önizle", "/a/2": "Vazgeç"}
        bridge = SimpleNamespace(_get_prop=lambda bus, path, iface, prop: self.names.get(path))
        self.backend = DesktopBackendAdapter(atspi_bridge=bridge)
        self.backend._remember_elements("s1", [
            {"index": 3, "object_ref": ":1.9/a/1", "name": "Önizle"}, {"index": 4, "object_ref": ":1.9/a/2", "name": "Vazgeç"}])
        self.backend._guard_input_target = Mock(return_value=None)
        self.backend._notify_desktop_mutation = Mock()
        self.backend._call_mcp_json = Mock(return_value=(True, {"ok": True}))

    def press(self, index=3, **kw):
        return self.backend.perform_semantic_action(snapshot_id="s1", element_index=index, **kw)

    def test_unchanged_element_is_pressed(self):
        self.assertTrue(self.press()["ok"])

    def test_renamed_or_removed_element_is_never_pressed(self):
        for now in ("Hepsini gönder", None):
            self.names["/a/1"] = now
            for result in (self.press(), self.backend.set_semantic_value(value="x", snapshot_id="s1", element_index=3)):
                self.assertTrue(result["stale_target"])
                self.assertFalse(result["ok"])
        self.backend._call_mcp_json.assert_not_called()
        self.assertTrue(self.press(4)["ok"])  # its neighbour is untouched

    def test_unknown_snapshot_or_no_bridge_keeps_working(self):
        self.assertTrue(self.backend.perform_semantic_action(snapshot_id="other", element_index=3)["ok"])
        self.backend.atspi_bridge = None
        self.assertTrue(self.press()["ok"])

    def test_click_uses_the_name_the_toolkit_gives_it(self):
        refused = (False, {"ok": False, "message": "requested AT-SPI action was not found; available actions: Press, Set Focus"})
        self.backend._call_mcp_json.side_effect = [refused, (True, {"ok": True})]
        self.assertTrue(self.press()["ok"])
        self.assertEqual([c.args[1]["action"] for c in self.backend._call_mcp_json.call_args_list], ["click", "Press"])
        self.backend._call_mcp_json.side_effect = [refused]
        self.assertFalse(self.press(action="Sil")["ok"])  # never swapped for a different action

    def test_a_press_in_a_sending_app_is_judged_by_the_real_name(self):
        with patch.object(self.backend, "_resolve_target_app", return_value="brave-browser"), \
             patch.object(self.backend, "focused_target", return_value={"app_id": "brave-browser", "title": "Posta"}):
            self.names["/a/1"] = "Gönder"
            seen = self.backend.read_click_target("desktop.perform_action", {"snapshot_id": "s1", "element_index": 3, "name": "Önizle"})
        self.assertEqual(seen["label"], "Gönder")


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from yaver_linux.agent.kde_personalize import KdePersonalizationService
from yaver_linux.agent.kwin_rules import rule_key, update_rule
from yaver_linux.agent.turn_outcome import declared_partial
from yaver_linux.security import PolicyError

class WindowRuleTests(unittest.TestCase):
    def test_existing_rule_values_and_precedence_survive(self):
        original = "[General]\nOrder=owner\n\n[owner]\nwmclass=other\nkeepabove=true\n"
        key = rule_key("example", "Window")
        entries = {"wmclass": "example", "title": "Window", "decorationpolicy": "server"}
        applied = update_rule(original, key, entries)
        self.assertIn(f"Order=owner,{key}", applied)
        self.assertIn("[owner]\nwmclass=other\nkeepabove=true", applied)
        self.assertEqual(update_rule(applied, key, entries), applied)
        reverted = update_rule(applied, key, entries, remove=True)
        self.assertIn("[owner]\nwmclass=other\nkeepabove=true", reverted)
        self.assertNotIn(key, reverted)
        with self.assertRaises(PolicyError):
            update_rule(applied.replace("title=Window", "title=New"), key, entries, remove=True)

    def test_supported_change_is_reversible_and_refuses_a_stale_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            service = KdePersonalizationService(
                directory, config_dir=directory,
                list_windows_fn=lambda **_: {"ok": True, "windows": [
                    {"window_id": 7, "wm_class": "example", "title": "Example editor"},
                ]},
            )
            service.installed_plasma_version = lambda: "6.8.4"
            service._kwin_reconfigure = Mock(return_value=True)
            with self.assertRaises(PolicyError):
                service.apply_window_rule(window_id=8, decoration="server")
            service._kwin_reconfigure.assert_not_called()
            receipt = service.apply_window_rule(window_id=7, decoration="server", maximize_on_open=True)
            self.assertTrue(receipt["verified"])
            self.assertIn("title=Example editor", (directory / "kwinrulesrc").read_text())
            self.assertTrue(service.undo_last_change()["ok"])
            self.assertNotIn(receipt["rule_id"], (directory / "kwinrulesrc").read_text())

    def test_first_person_incomplete_effects_are_recognized(self):
        self.assertTrue(declared_partial("Ayarları inceledim. Bu düzeltmeyi doğrudan uygulayamadım."))
        self.assertFalse(declared_partial("Kural uygulandı ve tıklama doğrulandı."))

if __name__ == "__main__":
    unittest.main()

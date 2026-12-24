"""Focused regression tests for Dec 2 (20:36 TRT) owner findings:
- Conversational Yaver non-sensitive settings capabilities (get/update/verify/restart/reject sensitive)
- Orb idle GPU pause when unfocused (gaming performance protection)
- Fallback UI & priority swap persistence
"""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtGui import QGuiApplication

from yaver_linux.agent.codex_runtime import CORE_TOP_LEVEL_CAPABILITIES
from yaver_linux.agent.policy import PERSONAL_MEMORY_CAPABILITIES
from yaver_linux.controller import Controller
from yaver_linux.security import Mode


class Item3ConversationalYaverSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_jarvis_settings_capabilities_registered_verified_and_block_sensitive(self):
        self.assertIn("yaver.get_settings", CORE_TOP_LEVEL_CAPABILITIES)
        self.assertIn("yaver.update_setting", CORE_TOP_LEVEL_CAPABILITIES)
        self.assertIn("yaver.update_setting", PERSONAL_MEMORY_CAPABILITIES)

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            with patch("yaver_linux.audio.conversation.discover_models", return_value={}):
                ctrl = Controller(d / "rt", auto_connect=False, memory_directory=d / "mem")
            try:
                # 1. Read current non-sensitive settings (never leaks secrets)
                read_res = ctrl._agent._yaver_get_settings_tool()
                self.assertTrue(read_res["ok"])
                self.assertTrue(read_res["verified"])
                self.assertEqual(read_res["settings"]["theme"], "obsidian")

                # 2. Update theme via shared capability -> verified live + persisted
                u_theme = ctrl._agent._yaver_update_setting_tool({"setting": "theme", "value": "classic_blue"})
                self.assertTrue(u_theme["ok"])
                self.assertTrue(u_theme["verified"])
                self.assertEqual(ctrl.themeName, "classic_blue")

                # 3. Update response length, volume, and auto_fallback_priority (with auto-swap!)
                u_len = ctrl._agent._yaver_update_setting_tool({"setting": "text_response_length", "value": "short"})
                self.assertTrue(u_len["ok"])
                self.assertEqual(ctrl.preferences.values["textResponseLength"], "short")

                u_vol = ctrl._agent._yaver_update_setting_tool({"setting": "volume", "value": 65})
                self.assertTrue(u_vol["ok"])
                self.assertAlmostEqual(ctrl.preferences.values["volume"], 0.65, places=2)

                u_prio = ctrl._agent._yaver_update_setting_tool(
                    {"setting": "auto_fallback_priority", "provider": "antigravity_acp", "rank": 1}
                )
                self.assertTrue(u_prio["ok"])
                self.assertEqual(ctrl.autoFallbackOrder, ["antigravity_acp", "codex", "openai_api"])

                # 4. Sensitive settings MUST be rejected by schema & handler
                spec = ctrl._agent.registry.get("yaver.update_setting")
                self.assertIsNotNone(spec)
                for bad_setting in ("selectedMode", "autoFallbackAllowPaidApi", "openaiApiBudgetUsd", "rememberSession"):
                    bad_res = ctrl._agent._yaver_update_setting_tool({"setting": bad_setting, "value": True})
                    self.assertFalse(bad_res["ok"])
                    with self.assertRaises(Exception):
                        ctrl._agent.registry.validate_params("yaver.update_setting", {"setting": bad_setting, "value": True})

                # 5. Credential-like address_name rejected
                cred_res = ctrl._agent._yaver_update_setting_tool({"setting": "address_name", "value": "sk-proj-secret1234567890"})
                self.assertFalse(cred_res["ok"])
            finally:
                ctrl.close()

            # 6. Verify settings persisted across fresh Controller restart!
            with patch("yaver_linux.audio.conversation.discover_models", return_value={}):
                ctrl2 = Controller(d / "rt", auto_connect=False, memory_directory=d / "mem")
            try:
                self.assertEqual(ctrl2.themeName, "classic_blue")
                self.assertEqual(ctrl2.preferences.values["textResponseLength"], "short")
                self.assertEqual(ctrl2.autoFallbackOrder, ["antigravity_acp", "codex", "openai_api"])
            finally:
                ctrl2.close()

    def test_orb_pauses_canvas_timer_when_window_inactive_for_gaming_safety(self):
        orb_qml = (Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui" / "YaverPage.qml").read_text(encoding="utf-8")
        self.assertIn("Qt.application.state === Qt.ApplicationActive", orb_qml)


if __name__ == "__main__":
    unittest.main()

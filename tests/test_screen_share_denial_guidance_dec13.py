"""A refused or expired screen-share approval must not end a desktop task silently.

Live root cause (2026-12-13, THT forum task on Codex): desktop.screen_share_start timed out and the model was told
only "işlem çalıştırılmadı"; it then gave up ("taslağa erişemiyorum") without trying the AT-SPI tree, which needs no
screen share. The denial now carries the share-free route, and still forbids blind physical input.
"""
import unittest

from yaver_linux.agent.codex_runtime import screen_share_denial_message


class ScreenShareDenialGuidanceTests(unittest.TestCase):
    def test_share_denial_points_to_accessibility_tree(self):
        msg = screen_share_denial_message("desktop.screen_share_start", "Onay süresi dolduğu için işlem çalıştırılmadı.")
        self.assertIn("Onay süresi dolduğu", msg)
        self.assertIn("desktop_get_app_state", msg)
        self.assertIn("görmeden", msg)
        self.assertNotIn("desktop_screen_share_start` çağır", msg)

    def test_other_denials_are_unchanged(self):
        base = "Onay süresi dolduğu için işlem çalıştırılmadı."
        self.assertEqual(screen_share_denial_message("files.write_text", base), base)

    def test_both_runtimes_use_it(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "agent"
        self.assertIn("screen_share_denial_message(", (root / "codex_runtime.py").read_text(encoding="utf-8").split("def screen_share_denial_message", 1)[1])
        self.assertIn("screen_share_denial_message(", (root / "yaver_core_mcp.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

"""Text typed into a field is data, not a file access or a command - unless the field can execute it.

Root cause (2026-12-13, live THT forum task, owner profile, Gemini ACP): `desktop.type_text` carrying a Linux server
security guide was hard-denied as "credential store access" because the constitution scanned every string argument,
including the literal text, with the credential-path pattern (`/etc/shadow`, `~/.ssh/`). The same scan also denied
`git checkout` (financial), `sudo reboot` (destructive) and asked for approval on "şifre değiştir" (social).

Fix: literal content fields are not path/command arguments. Where typed text could run (a terminal emulator or an IDE
with an integrated terminal, or an unverifiable focus), the input guard refuses credential paths and destructive
commands at execution time, against the real focused window.
"""
import unittest
from unittest import mock

from yaver_linux.safety_constitution import assess_step_constitution, typed_text_execution_risk
from yaver_linux.security import Mode

GUIDE = (
    "[COLOR=#1E90FF][SIZE=6]SSH sıkılaştırma[/SIZE][/COLOR]\n"
    "Parola özetleri /etc/shadow dosyasında tutulur; yalnız root okuyabilir.\n"
    "Anahtarınızı ~/.ssh/authorized_keys dosyasına ekleyin.\n"
    "Çekirdek güncellemesinden sonra sudo reboot gerekir. Dalı değiştirmek için git checkout main.\n"
    "Kullanıcı parolasını passwd ile şifre değiştir; KWallet ve keyring parolaları ayrıdır.\n"
)


class LiteralContentIsDataTests(unittest.TestCase):
    def test_guide_text_can_be_typed_into_an_editor(self):
        for cap, params in (
            ("desktop.type_text", {"text": GUIDE, "html": "<p>" + GUIDE + "</p>", "app_id": "brave-browser"}),
            ("desktop.set_value", {"value": GUIDE, "element_index": 3}),
            ("browser.fill_input", {"value": GUIDE, "selector": "textarea"}),
        ):
            v = assess_step_constitution(cap, params, mode=Mode.ROOT)
            self.assertEqual(v.decision, "allow", (cap, v.reason_tr))

    def test_control_arguments_are_still_scanned(self):
        v = assess_step_constitution("desktop.type_text", {"text": "x", "app_id": "~/.ssh/id_rsa"}, mode=Mode.ROOT)
        self.assertEqual(v.decision, "deny")
        v = assess_step_constitution("files.read_text", {"path": "~/.ssh/id_rsa"}, mode=Mode.ROOT)
        self.assertEqual(v.decision, "deny")
        v = assess_step_constitution("system.run", {"command": "sudo reboot"}, mode=Mode.ROOT)
        self.assertEqual(v.decision, "deny")

    def test_other_capabilities_keep_full_scanning(self):
        v = assess_step_constitution("files.write_text", {"path": "a.txt", "content": "cat /etc/shadow"}, mode=Mode.ROOT)
        self.assertEqual(v.decision, "deny")


class TypedTextExecutionRiskTests(unittest.TestCase):
    def test_terminal_targets_refuse_credential_and_destructive_text(self):
        for app in ("org.kde.konsole", "kitty", "Alacritty", "org.kde.yakuake", "com.mitchellh.ghostty", "code"):
            self.assertTrue(typed_text_execution_risk("cat ~/.ssh/id_ed25519", app), app)
            self.assertTrue(typed_text_execution_risk("sudo reboot", app), app)

    def test_unknown_focus_is_treated_as_executable(self):
        self.assertTrue(typed_text_execution_risk("cat /etc/shadow", ""))

    def test_browser_and_editor_targets_accept_the_guide(self):
        for app in ("brave-browser", "org.kde.kate", "libreoffice-writer", "firefox"):
            self.assertFalse(typed_text_execution_risk(GUIDE, app), app)

    def test_harmless_text_is_fine_everywhere(self):
        self.assertFalse(typed_text_execution_risk("ls -la", "org.kde.konsole"))

    def test_input_guard_uses_the_focused_window(self):
        from yaver_linux.agent import desktop_backend as db
        backend = db.DesktopBackendAdapter.__new__(db.DesktopBackendAdapter)
        backend.portal_input = None
        with mock.patch.object(db.DesktopBackendAdapter, "focused_window",
                               return_value={"ok": True, "window": {"app_id": "org.kde.konsole", "title": "~ : zsh"}}), \
                mock.patch("yaver_linux.agent.portal_input.detect_active_fullscreen_game", return_value=""):
            reason = backend._guard_input_target(app_id="org.kde.konsole", text="cat /etc/shadow")
            self.assertTrue(reason)
            self.assertIn("terminal", reason.casefold())
        with mock.patch.object(db.DesktopBackendAdapter, "focused_window",
                               return_value={"ok": True, "window": {"app_id": "brave-browser", "title": "Yeni konu aç"}}), \
                mock.patch("yaver_linux.agent.portal_input.detect_active_fullscreen_game", return_value=""):
            self.assertIsNone(backend._guard_input_target(app_id="brave-browser", text=GUIDE))


if __name__ == "__main__":
    unittest.main()

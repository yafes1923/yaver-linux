"""Apps Yaver starts for the user must expose their accessibility tree to Yaver's own desktop tools.

Root cause (2026-12-13, live THT forum task): Yaver opened the user's Brave through `open_url`; the browser never
registered on the AT-SPI bus (`org.a11y.Status.IsEnabled` is false on this Plasma session), so every editor/forum
step fell back to screenshots and pixel clicks. Reproduced with throwaway `--user-data-dir` profiles:

- `--force-renderer-accessibility` alone: the browser does not register with AT-SPI at all;
- `ACCESSIBILITY_ENABLED=1` alone: only window chrome (2 nodes);
- both: the page document, paragraphs, links and the address bar (159 nodes).

Both are process-scoped runtime switches; the user's profile, cookies and settings are not touched.
"""
import os
import unittest
from unittest import mock

from yaver_linux import desktop_session_env as dse


class AccessibleLaunchEnvTests(unittest.TestCase):
    def test_launch_env_turns_on_toolkit_accessibility(self):
        with mock.patch.dict(os.environ, {"HOME": "/home/u"}, clear=True), \
                mock.patch.object(dse, "_systemd_user_environment", return_value={}):
            env = dse.desktop_launch_env(accessible=True)
        self.assertEqual(env["ACCESSIBILITY_ENABLED"], "1")
        self.assertEqual(env["QT_LINUX_ACCESSIBILITY_ALWAYS_ON"], "1")

    def test_plain_launch_env_stays_unchanged(self):
        with mock.patch.dict(os.environ, {"HOME": "/home/u"}, clear=True), \
                mock.patch.object(dse, "_systemd_user_environment", return_value={}):
            env = dse.desktop_launch_env()
        self.assertNotIn("ACCESSIBILITY_ENABLED", env)

    def test_chromium_family_gets_renderer_accessibility_flag(self):
        for program in ("/opt/brave-bin/brave", "/usr/bin/brave", "/usr/bin/chromium", "/usr/bin/google-chrome-stable",
                        "/usr/bin/vivaldi-stable", "/usr/bin/microsoft-edge-stable", "/usr/bin/brave-browser"):
            cmd = dse.accessible_command([program, "https://example.org/"])
            self.assertEqual(cmd, [program, "--force-renderer-accessibility", "https://example.org/"], program)

    def test_flag_is_not_duplicated(self):
        cmd = dse.accessible_command(["/usr/bin/brave", "--force-renderer-accessibility", "x"])
        self.assertEqual(cmd.count("--force-renderer-accessibility"), 1)

    def test_non_browser_commands_are_unchanged(self):
        for cmd in (["/usr/bin/kate", "a.txt"], ["/usr/bin/gio", "open", "https://x.org"], ["/usr/bin/firefox", "u"]):
            self.assertEqual(dse.accessible_command(list(cmd)), cmd)

    def test_flatpak_chromium_gets_env_and_flag_inside_the_sandbox(self):
        cmd = dse.accessible_command(["/usr/bin/flatpak", "run", "com.brave.Browser", "https://x.org"])
        self.assertEqual(cmd, ["/usr/bin/flatpak", "run", "--env=ACCESSIBILITY_ENABLED=1", "com.brave.Browser",
                               "--force-renderer-accessibility", "https://x.org"])

    def test_flatpak_non_browser_unchanged(self):
        cmd = ["/usr/bin/flatpak", "run", "org.kde.kate", "a.txt"]
        self.assertEqual(dse.accessible_command(list(cmd)), cmd)


class RunningBrowserAccessibilityStateTests(unittest.TestCase):
    def _proc(self, tmp, pid, argv, environ):
        import pathlib
        d = pathlib.Path(tmp, str(pid))
        d.mkdir()
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
        (d / "environ").write_bytes(b"\0".join(e.encode() for e in environ) + b"\0")

    def test_states(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            self._proc(tmp, 10, ["/opt/brave-bin/brave", "https://x.org"], ["HOME=/h"])
            self._proc(tmp, 11, ["/opt/brave-bin/brave", "--force-renderer-accessibility", "u"],
                       ["HOME=/h", "ACCESSIBILITY_ENABLED=1"])
            self._proc(tmp, 12, ["/opt/brave-bin/brave", "--force-renderer-accessibility"], ["HOME=/h"])
            self._proc(tmp, 13, ["/usr/bin/kate"], ["HOME=/h"])
            self.assertEqual(dse.chromium_accessibility_state(10, tmp), "off")
            self.assertEqual(dse.chromium_accessibility_state(11, tmp), "on")
            self.assertEqual(dse.chromium_accessibility_state(12, tmp), "off")
            self.assertEqual(dse.chromium_accessibility_state(13, tmp), "")
            self.assertEqual(dse.chromium_accessibility_state(99, tmp), "")
            self.assertEqual(dse.chromium_accessibility_state(None, tmp), "")


class LaunchPathsUseAccessibleLaunchTests(unittest.TestCase):
    """Every path that starts a user app must request the accessible environment and command."""

    def _source(self, rel):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(here, "src", "yaver_linux", rel), encoding="utf-8") as fh:
            return fh.read()

    def test_open_url_and_app_launch_paths(self):
        control = self._source("agent/desktop_control.py")
        self.assertGreaterEqual(control.count("accessible=True)"), 3)
        self.assertGreaterEqual(control.count("accessible_command("), 3)
        actions = self._source("actions/desktop.py")
        self.assertIn("accessible=True", actions)
        self.assertIn("accessible_command(", actions)



class ScreenGateSuggestsAccessibilityFirstTests(unittest.TestCase):
    """Live THT run (2026-12-13): the model asked for a screen share at once although AT-SPI needs no share."""

    def test_gate_message_puts_atspi_before_the_share_request(self):
        from yaver_linux.agent.codex_runtime import screen_tools_gate_message
        msg = screen_tools_gate_message("desktop.capture_screen")
        self.assertLess(msg.index("desktop_get_app_state"), msg.index("desktop_screen_share_start"))
        self.assertIn("görmeden", msg)
        self.assertIn("Ekran paylaş", msg)


if __name__ == "__main__":
    unittest.main()

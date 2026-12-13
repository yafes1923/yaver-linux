"""Desktop apps (above all the user's browser) must start with the real desktop session environment.

Root cause (2026-12-13): every GUI launch path passed a trimmed environment without KDE_SESSION_VERSION.
Chromium-based browsers then treat the session as KDE4, look for the old org.kde.kwalletd service, fall back to the
built-in "basic" key and cannot decrypt the user's cookies and passwords (v11, KWallet 6): the user appears
logged out everywhere. Reproduced with temporary profiles: trimmed env -> v10 cookie, session env -> v11 cookie.
"""
import os
import unittest
from unittest import mock

from yaver_linux import desktop_session_env as dse


SESSION = {
    "HOME": "/home/u", "LANG": "tr_TR.UTF-8", "WAYLAND_DISPLAY": "wayland-0", "XDG_RUNTIME_DIR": "/run/user/1000",
    "XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "KDE", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
    "KDE_SESSION_VERSION": "6", "KDE_FULL_SESSION": "true", "DESKTOP_SESSION": "plasma",
    "XDG_DATA_DIRS": "/usr/local/share:/usr/share", "LC_TIME": "tr_TR.UTF-8",
}


class DesktopSessionEnvTests(unittest.TestCase):
    def test_keeps_kde_session_identity_needed_for_the_browser_keyring(self):
        with mock.patch.dict(os.environ, SESSION, clear=True), \
                mock.patch.object(dse, "_systemd_user_environment", return_value={}):
            env = dse.desktop_launch_env()
        self.assertEqual(env["KDE_SESSION_VERSION"], "6")
        self.assertEqual(env["XDG_CURRENT_DESKTOP"], "KDE")
        self.assertEqual(env["KDE_FULL_SESSION"], "true")
        self.assertEqual(env["LC_TIME"], "tr_TR.UTF-8")
        self.assertIn("/usr/bin", env["PATH"])

    def test_missing_session_values_come_from_the_user_session_manager(self):
        partial = {k: v for k, v in SESSION.items() if not k.startswith(("KDE_", "DESKTOP_"))}
        with mock.patch.dict(os.environ, partial, clear=True), \
                mock.patch.object(dse, "_systemd_user_environment",
                                  return_value={"KDE_SESSION_VERSION": "6", "KDE_FULL_SESSION": "true",
                                                "EVREN_API_KEY": "secret-value"}):
            env = dse.desktop_launch_env()
        self.assertEqual(env["KDE_SESSION_VERSION"], "6")
        self.assertNotIn("EVREN_API_KEY", env)

    def test_secrets_and_jarvis_internals_are_not_forwarded(self):
        polluted = dict(SESSION, OPENAI_API_KEY="sk-x", EVREN_API_KEY="k", GITHUB_TOKEN="t", PYTHONPATH="/x",
                        LD_PRELOAD="/evil.so", QT_QPA_PLATFORM="offscreen", VIRTUAL_ENV="/venv", YAVER_PROFILE="/p")
        with mock.patch.dict(os.environ, polluted, clear=True), \
                mock.patch.object(dse, "_systemd_user_environment", return_value={}):
            env = dse.desktop_launch_env()
        for key in ("OPENAI_API_KEY", "EVREN_API_KEY", "GITHUB_TOKEN", "PYTHONPATH", "LD_PRELOAD",
                    "QT_QPA_PLATFORM", "VIRTUAL_ENV", "YAVER_PROFILE"):
            self.assertNotIn(key, env)

    def test_redirected_profile_homes_of_the_jarvis_process_never_reach_the_browser(self):
        redirected = dict(SESSION, XDG_CONFIG_HOME="/tmp/test-profile/config", XDG_DATA_HOME="/tmp/x")
        with mock.patch.dict(os.environ, redirected, clear=True), \
                mock.patch.object(dse, "_systemd_user_environment", return_value={}):
            env = dse.desktop_launch_env()
        self.assertNotIn("XDG_CONFIG_HOME", env)
        self.assertNotIn("XDG_DATA_HOME", env)
        with mock.patch.dict(os.environ, redirected, clear=True), \
                mock.patch.object(dse, "_systemd_user_environment", return_value={"XDG_CONFIG_HOME": "/home/u/.config"}):
            self.assertEqual(dse.desktop_launch_env()["XDG_CONFIG_HOME"], "/home/u/.config")

    def test_extra_values_override(self):
        with mock.patch.dict(os.environ, SESSION, clear=True), \
                mock.patch.object(dse, "_systemd_user_environment", return_value={}):
            env = dse.desktop_launch_env({"QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1"})
        self.assertEqual(env["QT_LINUX_ACCESSIBILITY_ALWAYS_ON"], "1")

    def test_scoped_command_puts_the_app_in_its_own_scope(self):
        with mock.patch.object(dse, "_systemd_run", return_value="/usr/bin/systemd-run"):
            argv = dse.scoped_app_command(["/usr/bin/brave", "https://example.org"], "brave-browser.desktop")
        self.assertEqual(argv[0], "/usr/bin/systemd-run")
        self.assertIn("--scope", argv)
        self.assertIn("--user", argv)
        self.assertTrue(any(a.startswith("--unit=app-brave-browser-") and a.endswith(".scope") for a in argv))
        self.assertEqual(argv[-2:], ["/usr/bin/brave", "https://example.org"])
        with mock.patch.object(dse, "_systemd_run", return_value=""):
            self.assertEqual(dse.scoped_app_command(["/usr/bin/kate"], "org.kde.kate"), ["/usr/bin/kate"])


class LaunchPathsUseSessionEnvTests(unittest.TestCase):
    def test_no_gui_launch_path_builds_its_own_trimmed_environment(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1] / "src" / "yaver_linux"
        for rel in ("agent/desktop_control.py", "actions/desktop.py"):
            text = (root / rel).read_text(encoding="utf-8")
            self.assertIn("desktop_launch_env", text, rel)
            self.assertNotIn('"XDG_CURRENT_DESKTOP", "DBUS_SESSION_BUS_ADDRESS", "XAUTHORITY",\n            )', text, rel)


if __name__ == "__main__":
    unittest.main()

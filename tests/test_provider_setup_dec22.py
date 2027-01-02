"""Installing and connecting the subscription providers, and the system's own packages, from inside Yaver."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from yaver_linux import system_packages  # noqa: E402
from yaver_linux.providers import cli_setup  # noqa: E402

GOOD = b"""#!/bin/sh
echo "\033[1mDownloading\033[0m Codex"
mkdir -p "$HOME/.local/bin"
cp /usr/bin/true "$HOME/.local/bin/codex"
env > "$HOME/seen"
"""


class Home(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        patch = mock.patch.dict(os.environ, {"HOME": folder.name, "PATH": f"{folder.name}/npm:/usr/bin:/bin", "OPENAI_API_KEY": "gizli-deger"})
        patch.start()
        self.addCleanup(patch.stop)
        which = mock.patch.object(cli_setup.shutil, "which", side_effect=lambda name, **k: next(
            (str(p) for p in (self.home / "npm" / name, self.home / ".local/bin" / name) if p.is_file()), None))
        which.start()
        self.addCleanup(which.stop)
        have = mock.patch.object(system_packages, "present", return_value=True)
        have.start()
        self.addCleanup(have.stop)

    def install(self, script, cancelled=lambda: False, **more):
        self.said = []
        return cli_setup.install("codex", lambda part, text: self.said.append(text), cancelled, fetch=lambda *_: script, **more)


class ProviderProgram(Home):
    def test_installs_for_this_user_and_is_usable_at_once(self):
        self.assertFalse(cli_setup.state("codex")["usable"])
        ok, text = self.install(GOOD)
        self.assertTrue(ok, text)
        self.assertTrue(cli_setup.state("codex")["usable"])
        self.assertIn(str(self.home / ".local/bin"), os.environ["PATH"].split(":"))
        self.assertTrue(any("Downloading Codex" in s for s in self.said), self.said)

    def test_the_makers_script_sees_none_of_yavers_secrets(self):
        self.install(GOOD)
        self.assertNotIn("gizli-deger", (self.home / "seen").read_text())

    def test_npm_wrapper_is_named_and_does_not_hide_the_real_program(self):
        (self.home / "npm").mkdir()
        (self.home / "npm/codex").write_text("#!/usr/bin/env node\n")
        self.assertFalse(cli_setup.state("codex")["usable"])
        self.assertIn("npm", cli_setup.state("codex")["text"])
        self.assertTrue(self.install(GOOD)[0])

    def test_a_failure_says_what_the_installer_said(self):
        ok, text = self.install(b"#!/bin/sh\necho 'disk dolu' >&2\nexit 1\n")
        self.assertFalse(ok)
        self.assertIn("disk dolu", text)

    def test_cancel_stops_everything_the_script_started(self):
        begun = time.monotonic()
        ok, text = self.install(b"#!/bin/sh\nsleep 47.31 &\nsleep 47.31\n", cancelled=lambda: time.monotonic() - begun > 0.5)
        self.assertFalse(ok)
        self.assertIn("iptal", text)
        self.assertLess(time.monotonic() - begun, 8)
        self.assertEqual(subprocess.run(["pgrep", "-f", "sleep 47[.]31"], capture_output=True).returncode, 1)

    def test_a_script_that_fails_after_placing_the_program_is_not_a_success(self):
        ok, text = self.install(GOOD + b"\necho 'ozet uyusmadi'\nexit 3\n")
        self.assertFalse(ok)
        self.assertIn("ozet uyusmadi", text)

    def test_cancelled_while_downloading_never_runs_the_script(self):
        ok, text = self.install(b"#!/bin/sh\ntouch \"$HOME/calisti\"\n", cancelled=lambda: True)
        self.assertFalse(ok)
        self.assertIn("iptal", text)
        self.assertFalse((self.home / "calisti").exists())

    def test_a_child_that_ignores_the_first_signal_is_ended_too(self):
        begun = time.monotonic()
        self.install(b"#!/bin/sh\n(trap '' TERM; exec sleep 48.32) &\nsleep 48.32\n", cancelled=lambda: time.monotonic() - begun > 0.5)
        time.sleep(0.2)
        self.assertEqual(subprocess.run(["pgrep", "-f", "sleep 48[.]32"], capture_output=True).returncode, 1)

    def test_a_separate_profile_does_not_write_into_the_shared_folder(self):
        with mock.patch.dict(os.environ, {"YAVER_ISOLATED_PROFILE": str(self.home / "profil")}):
            self.assertFalse(self.install(GOOD)[0])
        self.assertFalse((self.home / ".local/bin/codex").exists())

    def test_only_the_makers_own_https_address(self):
        for url in ("http://chatgpt.com/x", "https://chatgpt.com.evil.example/x", "https://evil.example/x", "https://chatgpt.com:8443/x"):
            with self.assertRaises(ValueError):
                cli_setup._check_address(url, cli_setup.CLIS["codex"]["hosts"])


class SystemPackages(unittest.TestCase):
    def test_names_follow_the_distribution(self):
        self.assertEqual(system_packages.shown_command("keys", "apt"), "sudo apt install libsecret-tools")
        self.assertEqual(system_packages.shown_command("keys", "pacman"), "sudo pacman -S --needed libsecret")
        self.assertEqual(system_packages.shown_command("keys", ""), "")
        for need, (_, names) in system_packages.NEEDS.items():
            self.assertEqual(set(names), {"pacman", "apt", "dnf"}, need)

    def run_install(self, lines, code, there):
        calls = []

        def run(argv, **kwargs):
            calls.append((argv, kwargs["env"]))
            return SimpleNamespace(stdout=iter(lines), wait=lambda: code)
        with mock.patch.object(system_packages, "manager", return_value="apt"), \
                mock.patch.object(system_packages, "can_install", return_value=True), \
                mock.patch.object(system_packages.os, "access", return_value=True), \
                mock.patch.object(system_packages, "present", return_value=there):
            return system_packages.install("screen", lambda *_: None, run=run), calls

    def test_the_system_asks_and_only_fixed_names_are_installed(self):
        (ok, _), calls = self.run_install(["Setting up\n"], 0, True)
        self.assertTrue(ok)
        self.assertEqual(calls[0][0], ["/usr/bin/pkexec", "/usr/bin/apt-get", "install", "-y", "--", "gstreamer1.0-tools",
                                       "gstreamer1.0-plugins-base", "gstreamer1.0-pipewire"])
        self.assertEqual(calls[0][1]["PATH"], "/usr/bin:/bin")

    def test_refused_password_and_real_failure_are_told_apart(self):
        self.assertIn("yetkilendirmesi verilmedi", self.run_install([], 126, False)[0][1])
        self.assertIn("404 Not Found", self.run_install(["E: 404 Not Found\n"], 100, False)[0][1])
        self.assertFalse(self.run_install(["ok\n"], 0, False)[0][0])  # said yes, brought nothing


class SignInFollowsThrough(unittest.TestCase):
    def follow(self, **state):
        from yaver_linux.controller import Controller
        asked = []
        this = SimpleNamespace(_verify_after_sign_in="antigravity_acp", _closed=False, loginPending=False, _authenticated=False, _chat_provider="antigravity_acp",
                               acp_provider=SimpleNamespace(failure_category=""), testAccountConnection=lambda: None, loginAntigravityAcp=lambda: None)
        vars(this).update(state)
        with mock.patch("yaver_linux.controller.QTimer.singleShot", side_effect=lambda _, what: asked.append(what)):
            Controller._follow_sign_in(this)
            Controller._follow_sign_in(this)
        return this, asked

    def test_signed_in_is_checked_once_by_itself(self):
        this, asked = self.follow(_authenticated=True)
        self.assertEqual(asked, [this.testAccountConnection])

    def test_signed_out_google_account_opens_the_sign_in_once(self):
        this, asked = self.follow(acp_provider=SimpleNamespace(failure_category="auth"))
        self.assertEqual(asked, [this.loginAntigravityAcp])

    def test_nothing_while_signing_in_or_unasked(self):
        self.assertEqual(self.follow(loginPending=True, _authenticated=True)[1], [])
        self.assertEqual(self.follow(_verify_after_sign_in="codex", _authenticated=True)[1], [])


if __name__ == "__main__":
    unittest.main()

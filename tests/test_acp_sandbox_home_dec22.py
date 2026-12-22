"""The Antigravity sandbox shows the system runtime and agy's own settings, never the rest of the home directory."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider

HIDDEN = (".ssh/id", ".gnupg/k", ".aws/credentials", ".config/gh/hosts.yml", ".config/gcloud/adc.json", ".netrc",
          ".git-credentials", ".config/BraveSoftware/Brave-Browser/Default/Cookies", ".mozilla/firefox/p/logins.json",
          ".local/share/kwalletd/kdewallet.kwl", ".docker/config.json", ".claude/creds.json", ".codex/auth.json",
          "Belgeler/not.txt", "Projects/x/ayar.txt")


@unittest.skipUnless(shutil.which("bwrap"), "bwrap yok")
class AcpSandboxHomeTests(unittest.TestCase):
    def setUp(self):
        # Under $HOME, not /tmp: the sandbox replaces /tmp anyway and would hide a leak.
        base = Path.home() / ".cache"
        base.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(prefix="yaver-sentetik-ev-", dir=base)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for rel in (*HIDDEN, ".gemini/oauth-sentetik"):
            f = self.home / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("SENTETIK")
        self.agy = self.home / ".local/bin/agy"
        self.agy.parent.mkdir(parents=True)
        self.agy.write_text("#!/bin/sh\nexit 0\n")
        self.agy.chmod(0o755)
        cwd = tempfile.TemporaryDirectory()
        self.addCleanup(cwd.cleanup)
        self.cwd = cwd.name

    def _prefix(self):
        with mock.patch.object(Path, "home", return_value=self.home), mock.patch.dict(os.environ):
            os.environ.pop("YAVER_ISOLATED_PROFILE", None)
            prog, args = AntigravityAcpProvider._build_launch_command(self.agy, self.cwd)
        self.assertEqual(args[args.index("--chdir") + 2:][:2], [str(self.agy), "acp"])
        return [prog, *args[:args.index("--chdir") + 2]]

    def _sh(self, script):
        r = subprocess.run([*self._prefix(), "/bin/sh", "-c", script], capture_output=True, text=True, timeout=15)
        self.assertEqual(r.stderr.count("bwrap:"), 0, r.stderr)
        return r.stdout.split()

    def test_root_is_not_bound_wholesale(self):
        pairs = list(zip(self._prefix(), self._prefix()[1:]))
        for flag in ("--ro-bind", "--bind", "--ro-bind-try"):
            self.assertNotIn((flag, "/"), pairs)
            self.assertNotIn((flag, str(self.home)), pairs)

    def test_only_agy_and_its_own_settings_are_visible_in_home(self):
        seen = self._sh(f'cd "{self.home}" && find . -type f')
        self.assertEqual(sorted(seen), ["./.gemini/oauth-sentetik", "./.local/bin/agy"])

    def test_real_home_other_mounts_and_user_sockets_are_hidden(self):
        real = Path(os.path.expanduser("~"))
        self.assertEqual(self._sh(f'ls -A "{real}/.config" "{real}/.ssh" /mnt /media /run/media /var/lib 2>/dev/null'), [])
        self.assertLessEqual(set(self._sh(f"ls -A /run/user/{os.getuid()} 2>/dev/null")), {"bus"})

    def test_login_store_is_writable_and_home_is_not(self):
        out = self._sh(f'touch "{self.home}/.gemini/yeni" && echo gemini; touch "{self.home}/x" 2>/dev/null || echo ev-kapali; '
                       'test -r /etc/ssl/certs/ca-certificates.crt && echo tls; test -s /etc/resolv.conf && echo dns')
        self.assertEqual(out[:2], ["gemini", "ev-kapali"])
        if Path("/etc/ssl/certs/ca-certificates.crt").exists():
            self.assertIn("tls", out)
        if Path("/etc/resolv.conf").exists():
            self.assertIn("dns", out)
        self.assertTrue((self.home / ".gemini/yeni").exists())

    def test_isolated_profile_gets_neither_the_bus_nor_the_real_login(self):
        profile = self.home / "profil"
        with mock.patch.object(Path, "home", return_value=self.home), \
                mock.patch.dict(os.environ, {"YAVER_ISOLATED_PROFILE": str(profile)}):
            _prog, args = AntigravityAcpProvider._build_launch_command(self.agy, self.cwd)
        self.assertNotIn(str(self.home / ".gemini"), args)
        self.assertIn(str(profile / "provider-home/.gemini"), args)
        self.assertFalse([a for a in args if a.endswith("/bus")])


if __name__ == "__main__":
    unittest.main()

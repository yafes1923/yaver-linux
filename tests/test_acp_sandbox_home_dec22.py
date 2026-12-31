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
        proxy = mock.patch("yaver_linux.providers.secret_bus.SecretBus._program", return_value="/yok/xdg-dbus-proxy")
        proxy.start()
        self.addCleanup(proxy.stop)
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
        self.assertEqual(sorted(seen), ["./.gemini/antigravity-cli/settings.json", "./.gemini/oauth-sentetik", "./.local/bin/agy"])

    def test_real_home_other_mounts_and_user_sockets_are_hidden(self):
        real = Path(os.path.expanduser("~"))
        self.assertEqual(self._sh(f'ls -A "{real}/.config" "{real}/.ssh" /mnt /media /run/media /var/lib 2>/dev/null'), [])
        self.assertLessEqual(set(self._sh(f"ls -A /run/user/{os.getuid()} 2>/dev/null")), {"bus"})

    def test_what_a_later_run_would_obey_cannot_be_changed_from_inside(self):
        for rel in ("config/mcp_config.json", "settings.json", "antigravity-cli/settings.json"):
            f = self.home / ".gemini" / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("ONCEKI")
        self._sh(f'cd "{self.home}/.gemini"; for f in config/mcp_config.json settings.json antigravity-cli/settings.json; do '
                 'echo kotu > $f; echo kotu > yeni; mv yeni $f; rm -f $f; done; echo kotu > config/yeni 2>/dev/null')
        for rel in ("config/mcp_config.json", "settings.json", "antigravity-cli/settings.json"):
            self.assertEqual((self.home / ".gemini" / rel).read_text(), "ONCEKI", rel)
        self.assertFalse((self.home / ".gemini/config/yeni").exists())

    def test_what_a_later_run_would_obey_cannot_be_made_from_inside_either(self):
        names = ("settings.json", "trustedFolders.json", "config/mcp_config.json", "mcp_config.json", "GEMINI.md", "extensions/x/a.json", "antigravity-cli/settings.json",
                 "antigravity-cli/bin/agy", "antigravity-cli/mcp/m.json", "antigravity-cli/plugin_cli_shims/x")
        self._sh(f'cd "{self.home}/.gemini"; for f in {" ".join(names)}; do mkdir -p $(dirname $f) 2>/dev/null; echo kotu > $f; done 2>/dev/null; true')
        made = [n for n in names if "kotu" in (p.read_text() if (p := self.home / ".gemini" / n).is_file() else "")]
        self.assertEqual(made, [])

    def test_the_working_folder_is_never_the_home_itself(self):
        for cwd in (self.home, self.home.parent):
            with mock.patch.object(Path, "home", return_value=self.home), self.assertRaises(RuntimeError):
                AntigravityAcpProvider._build_launch_command(self.agy, str(cwd))

    @unittest.skipUnless(os.environ.get("DBUS_SESSION_BUS_ADDRESS", "").startswith("unix:") and shutil.which("busctl"), "oturum veri yolu yok")
    def test_only_the_login_store_is_reachable_on_the_bus(self):
        from yaver_linux.providers.secret_bus import SECRET_BUS
        mock.patch.stopall()
        self.addCleanup(SECRET_BUS.close)
        if SECRET_BUS.socket() is None:
            self.skipTest("xdg-dbus-proxy yok")
        ask = "busctl --address=unix:path=/run/user/%d/bus call %s >/dev/null 2>&1 && echo acik || echo kapali"
        out = self._sh(ask % (os.getuid(), "org.freedesktop.systemd1 /org/freedesktop/systemd1 org.freedesktop.DBus.Peer Ping") + "; " +
                       ask % (os.getuid(), "org.kde.KWin /KWin org.freedesktop.DBus.Peer Ping") + "; " +
                       ask % (os.getuid(), "org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus GetId"))
        self.assertEqual(out, ["kapali", "kapali", "acik"])

    def test_every_caller_starts_agy_inside(self):
        source = Path(__file__).resolve().parents[1] / "src/yaver_linux"
        for name in ("agent/media_generation.py", "providers/model_discovery.py"):
            text = (source / name).read_text(encoding="utf-8")
            self.assertNotIn('"acp", "--stdio"', text, name)
            self.assertIn("AntigravityAcpProvider.sandboxed(", text, name)

    def test_login_store_is_writable_and_home_is_not(self):
        out = self._sh(f'touch "{self.home}/.gemini/antigravity-cli/yeni" && echo gemini; touch "{self.home}/x" 2>/dev/null || echo ev-kapali; '
                       'test -r /etc/ssl/certs/ca-certificates.crt && echo tls; test -s /etc/resolv.conf && echo dns')
        self.assertEqual(out[:2], ["gemini", "ev-kapali"])
        if Path("/etc/ssl/certs/ca-certificates.crt").exists():
            self.assertIn("tls", out)
        if Path("/etc/resolv.conf").exists():
            self.assertIn("dns", out)
        self.assertTrue((self.home / ".gemini/antigravity-cli/yeni").exists())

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

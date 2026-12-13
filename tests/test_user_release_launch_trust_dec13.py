"""Yaver-installed user-space releases can be opened from their menu entry (2026-12-13 live LocalSend run).

Root cause: the secure launcher trusted only root-owned entries and binaries (plus Flatpak and Brave PWAs), so every
program installed by `packages_install_user_release` was refused: "Uygulama kaydının güvenli sahipliği veya izinleri
doğrulanamadı". A user-owned entry is now accepted only when it names its repo (X-Yaver-Release) and its program
resolves inside ~/.local/opt/yaver-releases/<owner-repo>/<tag>/ next to an install record for the same repo.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.actions.desktop import DesktopRegistry


class UserReleaseLaunchTrustTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.home = Path(self._td.name)
        os.chmod(self.home, 0o755)
        self._env = mock.patch.dict(os.environ, {"HOME": str(self.home), "XDG_DATA_HOME": str(self.home / ".local/share")})
        self._env.start()
        self.apps = self.home / ".local/share/applications"
        self.apps.mkdir(parents=True)
        self.tagdir = self.home / ".local/opt/yaver-releases/Owner-Demo/v1"
        (self.tagdir / "squashfs-root").mkdir(parents=True)
        self.binary = self.tagdir / "squashfs-root" / "AppRun"
        self.binary.write_bytes(b"\x7fELF")
        self.binary.chmod(0o755)
        (self.tagdir / ".yaver-release.json").write_text(json.dumps({"repo": "Owner/Demo", "tag": "v1"}))

    def tearDown(self):
        self._env.stop()
        self._td.cleanup()

    def _entry(self, repo="Owner/Demo", program=None, extra=""):
        program = program or self.binary
        path = self.apps / "yaver-release-owner-demo.desktop"
        path.write_text(f'[Desktop Entry]\nType=Application\nName=Demo\nExec="{program}" %U\n'
                        f"Path={program.parent}\nTerminal=false\n{extra}X-Yaver-Release={repo}\n")
        os.chmod(path, 0o644)
        return DesktopRegistry(root=self.apps).load("yaver-release-owner-demo.desktop", path)

    def test_verified_install_is_launchable(self):
        row = self._entry()
        self.assertTrue(row["launchable"], row["reason"])
        self.assertEqual(row["kind"], "user_release")
        self.assertEqual(row["program"], str(self.binary))

    def test_missing_record_or_wrong_repo_is_refused(self):
        self.assertFalse(self._entry(repo="Other/Thing")["launchable"])
        (self.tagdir / ".yaver-release.json").unlink()
        self.assertFalse(self._entry()["launchable"])

    def test_program_outside_install_root_is_refused(self):
        stray = self.home / "bin" / "tool"
        stray.parent.mkdir()
        stray.write_bytes(b"\x7fELF")
        stray.chmod(0o755)
        row = self._entry(program=stray)
        self.assertFalse(row["launchable"])
        self.assertIn("dışında", row["reason"])

    def test_group_writable_binary_is_refused(self):
        self.binary.chmod(0o775)
        self.assertFalse(self._entry()["launchable"])

    def test_user_entry_without_release_marker_still_refused(self):
        path = self.apps / "plain.desktop"
        path.write_text(f'[Desktop Entry]\nType=Application\nName=Plain\nExec="{self.binary}"\n')
        os.chmod(path, 0o644)
        self.assertFalse(DesktopRegistry(root=self.apps).load("plain.desktop", path)["launchable"])


if __name__ == "__main__":
    unittest.main()


class ReleaseLauncherExecIdentityTests(unittest.TestCase):
    """LocalSend's AppRun execs squashfs-root/localsend_app, so close_app refused: identity mismatch."""

    def test_process_from_same_release_tree_matches_launcher(self):
        from yaver_linux.actions.desktop import _same_executable
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            with mock.patch.dict(os.environ, {"HOME": str(home)}):
                tag = home / ".local/opt/yaver-releases/Owner-Demo/v1"
                (tag / "squashfs-root").mkdir(parents=True)
                apprun, real = tag / "squashfs-root/AppRun", tag / "squashfs-root/demo_app"
                for f in (apprun, real):
                    f.write_bytes(b"\x7fELF")
                other = home / ".local/opt/yaver-releases/Other-App/v2"
                other.mkdir(parents=True)
                (other / "x").write_bytes(b"\x7fELF")
                (other / ".yaver-release.json").write_text("{}")
                self.assertFalse(_same_executable(real, apprun))  # no install record yet
                (tag / ".yaver-release.json").write_text("{}")
                self.assertTrue(_same_executable(real, apprun))
                self.assertFalse(_same_executable(other / "x", apprun))
                self.assertFalse(_same_executable(Path("/usr/bin/true"), apprun))

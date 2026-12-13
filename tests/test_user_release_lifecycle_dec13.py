"""User-space release lifecycle: launcher, verification, removal (2026-12-12 live finding).

Live GUI: after `install_user_release` reported ASF as installed, `verify_installed` (pacman/PATH only)
failed and there was no launcher, so the agent started a screen share and typed the binary path into
a terminal. Removal had no path at all.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent import external_sources as ext


def _fake_install(home: Path, repo: str = "Owner/ToolX", tag: str = "1.2.3", gui: bool = False) -> Path:
    dest = ext.install_root(home) / repo.replace("/", "-") / tag
    dest.mkdir(parents=True)
    exe = dest / repo.split("/")[-1]
    exe.write_bytes(b"\x7fELF" + (b"libgtk-3.so.0" if gui else b"console-only"))
    exe.chmod(0o755)
    (dest / ".yaver-release.json").write_text(json.dumps({"repo": repo, "tag": tag}), encoding="utf-8")
    return dest


class UserReleaseLifecycleTests(unittest.TestCase):
    def test_launcher_for_console_program_opens_in_terminal(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            dest = _fake_install(home)
            info = ext.ensure_launcher("Owner/ToolX", dest, ext._executables(dest, "Owner/ToolX"), home=home)
            text = Path(info["launcher"]).read_text(encoding="utf-8")
            self.assertIn("Name=ToolX", text)
            self.assertIn("Terminal=true", text)
            self.assertIn(f'Exec="{dest / "ToolX"}"', text)
            self.assertIn("desktop_launch_app", ext._launcher_note(info))

    def test_launcher_for_graphical_program_has_no_terminal(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            dest = _fake_install(home, gui=True)
            info = ext.ensure_launcher("Owner/ToolX", dest, ext._executables(dest, "Owner/ToolX"), home=home)
            self.assertIn("Terminal=false", Path(info["launcher"]).read_text(encoding="utf-8"))

    def test_find_user_release_by_repo_or_project_name(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            _fake_install(home, repo="JustArchiNET/ArchiSteamFarm", tag="7.0.0.12")
            hit = ext.find_user_release("ArchiSteamFarm", home)
            self.assertEqual(hit["repo"], "JustArchiNET/ArchiSteamFarm")
            self.assertTrue(hit["executables"])
            self.assertIsNone(ext.find_user_release("asf", home))  # too short/ambiguous; no guessing
            self.assertIsNone(ext.find_user_release("firefox", home))

    def test_remove_moves_install_and_launcher_to_trash(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            dest = _fake_install(home)
            ext.ensure_launcher("Owner/ToolX", dest, ext._executables(dest, "Owner/ToolX"), home=home)
            trashed: list[Path] = []
            trash_dir = home / "trash"
            trash_dir.mkdir()

            def fake_trash(path: Path) -> None:
                trashed.append(path)
                path.rename(trash_dir / path.name)

            result = ext.remove_user_release("Owner/ToolX", home=home, trash=fake_trash)
            self.assertTrue(result["ok"])
            self.assertTrue(result["reversible"])
            self.assertEqual(len(trashed), 2)
            self.assertFalse(dest.exists())

    def test_remove_refuses_folder_without_jarvis_manifest_and_bad_repo(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            other = ext.install_root(home) / "Owner-Other" / "1.0"
            other.mkdir(parents=True)
            with self.assertRaises(ext.ExternalSourceError):
                ext.remove_user_release("Owner/Other", home=home, trash=lambda p: None)
            with self.assertRaises(ext.ExternalSourceError):
                ext.remove_user_release("../etc", home=home, trash=lambda p: None)
            self.assertTrue(other.exists())


if __name__ == "__main__":
    unittest.main()

"""Uygulama menüsündeki Yaver simgesi: eksikse eklenir, tamamsa dokunulmaz."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from yaver_linux import desktop_entry as D


class AppIconEnsureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "veri"
        self.entry = self.data / "applications/yaver-linux.desktop"
        self.home = Path(tmp.name) / "ev"  # gerçek masaüstüne dokunulmaz
        (self.home / ".config").mkdir(parents=True)
        p = mock.patch.dict(os.environ, {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.home / ".config")})
        p.start()
        self.addCleanup(p.stop)

    def test_missing_entry_is_installed_once(self):
        self.assertTrue(D.user_desktop_missing(self.data))
        self.assertTrue(D.ensure_user_desktop(self.data))
        self.assertTrue(self.entry.is_file())
        self.assertIn("Icon=yaver-linux", self.entry.read_text())
        self.assertTrue((self.data / "icons/hicolor/scalable/apps/yaver-linux.svg").is_file())
        self.assertFalse(D.ensure_user_desktop(self.data))

    def test_user_edited_entry_is_kept(self):
        D.install_user_desktop(self.data)
        text = self.entry.read_text() + "NoDisplay=true\n"
        self.entry.write_text(text)
        self.assertFalse(D.ensure_user_desktop(self.data))
        self.assertEqual(self.entry.read_text(), text)

    def test_missing_icon_or_vanished_program_is_repaired(self):
        D.install_user_desktop(self.data)
        for f in self.data.glob("icons/hicolor/*/apps/yaver-linux.*"):
            f.unlink()
        self.assertTrue(D.ensure_user_desktop(self.data))
        self.entry.write_text('[Desktop Entry]\nType=Application\nName=Yaver Linux\nExec="/yok/boyle bir/yaver"\nIcon=yaver-linux\n')
        self.assertTrue(D.ensure_user_desktop(self.data))
        self.assertTrue(D._entry_target(self.entry).exists())

    def test_startup_check_only_starts_a_process_when_missing(self):
        env = {k: v for k, v in os.environ.items() if k not in ("YAVER_ISOLATED_TEST", "YAVER_NO_DESKTOP_SIDE_EFFECTS", "YAVER_DESKTOP_SIDE_EFFECTS")}
        env["XDG_DATA_HOME"] = str(self.data)
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(D.subprocess, "Popen") as popen:
            self.assertTrue(D.ensure_user_desktop_in_background())
            self.assertEqual(popen.call_args.args[0][1:], ["-m", "yaver_linux.desktop_entry", "--ensure"])
        D.install_user_desktop(self.data)
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(D.subprocess, "Popen") as popen:
            self.assertFalse(D.ensure_user_desktop_in_background())
            popen.assert_not_called()
            os.environ["YAVER_ISOLATED_TEST"] = "1"
            self.entry.unlink()
            self.assertFalse(D.ensure_user_desktop_in_background())
            popen.assert_not_called()

    def test_desktop_shortcut_is_added_once_and_stays_deleted(self):
        masa = self.home / "Masaüstü"
        masa.mkdir()
        (self.home / ".config/user-dirs.dirs").write_text('XDG_DESKTOP_DIR="$HOME/Masaüstü"\n', encoding="utf-8")
        D.install_user_desktop(self.data)
        self.assertTrue(D.desktop_shortcut_pending(self.data))
        self.assertTrue(D.ensure_user_desktop(self.data))
        kisayol = masa / "yaver-linux.desktop"
        self.assertEqual(kisayol.read_text(), self.entry.read_text())
        self.assertTrue(os.access(kisayol, os.X_OK))
        kisayol.unlink()  # kullanıcı istemedi
        self.assertFalse(D.ensure_user_desktop(self.data))
        self.assertFalse(kisayol.exists())

    def test_no_shortcut_without_a_desktop_folder_or_over_a_users_file(self):
        D.install_user_desktop(self.data)
        self.assertFalse(D.ensure_user_desktop(self.data))
        (self.home / "Desktop").mkdir()
        (self.home / "Desktop/yaver-linux.desktop").write_text("benim")
        self.assertFalse(D.ensure_user_desktop(self.data))
        self.assertEqual((self.home / "Desktop/yaver-linux.desktop").read_text(), "benim")


if __name__ == "__main__":
    unittest.main()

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


if __name__ == "__main__":
    unittest.main()

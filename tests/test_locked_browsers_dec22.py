"""kur.sh puts a downloaded browser in place only when it matches the recorded digest (synthetic folders, no network)."""
import shutil
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import locked_browsers as lb  # noqa: E402


class LockedBrowserTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.new, self.to, self.record = self.base / "yeni", self.base / "yer", self.base / "kayit.json"
        for name in ("chromium-1", "ffmpeg-1"):
            (self.new / name / "bin").mkdir(parents=True)
            (self.new / name / "bin/program").write_text(name)
            (self.new / name / "bin/program").chmod(0o755)
        (self.new / ".links").mkdir()
        (self.new / ".links/abc").write_text("x")
        self.save()

    def save(self):
        self.record.write_text(json.dumps({"x": {f.name: lb.digest(f) for f in lb.folders(self.new)}}))

    def place(self):
        return lb.place(self.new, self.to, record=self.record, machine="x")

    def test_matching_folders_are_placed_and_existing_ones_kept(self):
        (self.new / "chromium-1/INSTALLATION_COMPLETE").touch()
        (self.to / "ffmpeg-1").mkdir(parents=True)  # half a download
        shutil.copytree(self.new / "chromium-1", self.to / "chromium-1")
        kept = (self.to / "chromium-1").stat().st_ino
        self.assertEqual(self.place(), 0)
        self.assertEqual((self.to / "chromium-1").stat().st_ino, kept)
        self.assertEqual((self.to / "chromium-1/bin/program").read_text(), "chromium-1")
        self.assertEqual((self.to / "ffmpeg-1/bin/program").read_text(), "ffmpeg-1")
        self.assertTrue((self.to / ".links/abc").is_file())

    def test_any_difference_places_nothing(self):
        program = self.new / "ffmpeg-1/bin/program"
        for change in (lambda: program.write_text("başka"), lambda: program.chmod(0o644), lambda: (self.new / "ffmpeg-1/ek.so").write_text(""),
                       lambda: (self.new / "ffmpeg-1/INSTALLATION_COMPLETE").write_text("dolu"), lambda: (self.new / "ffmpeg-1/l").symlink_to("/")):
            with self.subTest():
                self.setUp()
                program = self.new / "ffmpeg-1/bin/program"
                change()
                with self.assertRaises(SystemExit):
                    self.place()
                self.assertFalse(self.to.exists())

    def test_an_unrecorded_version_is_said_and_an_empty_download_refused(self):
        self.record.write_text("{}")
        self.assertEqual(self.place(), lb.NOT_RECORDED)
        self.assertTrue((self.to / "chromium-1").is_dir())
        (self.base / "bos").mkdir()
        with self.assertRaises(SystemExit):
            lb.place(self.base / "bos", self.to, record=self.record)

    def test_the_record_covers_what_the_installer_asks_for(self):
        record = json.loads(lb.RECORD.read_text())
        self.assertIn(f"playwright=={record['playwright']} ", (ROOT / "packaging/kilit/browser.txt").read_text(),
                      "Playwright kilidi değişti: tools/locked_browsers.py --record ile yeniden kaydet")
        kinds = {n.rpartition("-")[0] for n in record["x86_64"]}
        self.assertEqual(kinds, {"chromium", "chromium_headless_shell", "ffmpeg"})
        text = (ROOT / "kur.sh").read_text(encoding="utf-8")
        self.assertNotIn('PLAYWRIGHT_BROWSERS_PATH="$PW_DIR" "$VENV/bin/python" -m playwright install', text)


if __name__ == "__main__":
    unittest.main()

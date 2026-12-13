"""2026-12-13 live (acceptance 3): fixing a subtitle failed because .srt/.ass were refused as text, so Yaver
wrote a .txt and copied it to .srt. Subtitle formats are plain UTF-8 text."""
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.files import FileOperationService
from yaver_linux.security import PolicyError


class SubtitleTextFileTests(unittest.TestCase):
    def test_subtitle_formats_are_readable_and_writable_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            fs = FileOperationService(Path(tmp), allow_gio_trash=False)
            for name in ("a.srt", "a.vtt", "a.ass", "a.ssa"):
                fs.create_text_file(name, "1\n00:00:00,000 --> 00:00:01,000\nGStreamer 1.28.10\n")
                self.assertIn("1.28.10", fs.read_text_file(name)["content"])

    def test_binary_subtitle_container_stays_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            fs = FileOperationService(Path(tmp), allow_gio_trash=False)
            with self.assertRaises(PolicyError):
                fs.create_text_file("a.sub", "x")


if __name__ == "__main__":
    unittest.main()

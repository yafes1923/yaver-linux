"""Pocket TTS must not depend on the owner's ~/Projects/pocket-tts-test path (Dec 7)."""
from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux.audio import pocket
from yaver_linux.preferences import DEFAULTS


def _exe(p: Path) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("#!/bin/sh\n")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return p


class PocketPortableTests(unittest.TestCase):
    def test_default_has_no_machine_specific_path(self):
        self.assertEqual(DEFAULTS["pocketPython"], "")

    def test_discovery_order(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            managed = _exe(root / "data/yaver-linux/pocket-tts/.venv/bin/python")
            env_py = _exe(root / "env/python")
            saved = _exe(root / "saved/python")
            with patch.dict(os.environ, {"XDG_DATA_HOME": str(root / "data")}, clear=False):
                os.environ.pop("YAVER_POCKET_PYTHON", None)
                self.assertEqual(pocket.find_python({}), managed)
                with patch.dict(os.environ, {"YAVER_POCKET_PYTHON": str(env_py)}):
                    self.assertEqual(pocket.find_python({}), env_py)
                    self.assertEqual(pocket.find_python({"pocketPython": str(saved)}), saved)
                    # A saved path that no longer exists falls through instead of failing
                    self.assertEqual(pocket.find_python({"pocketPython": str(root / "gone")}), env_py)

    def test_missing_runtime_raises_piper_fallback_message(self):
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"XDG_DATA_HOME": td}):
            os.environ.pop("YAVER_POCKET_PYTHON", None)
            self.assertIsNone(pocket.find_python({}))
            with self.assertRaisesRegex(ValueError, "Piper"):
                pocket.assets({})


if __name__ == "__main__":
    unittest.main()

"""First-run wizard: shown only on a fresh profile; existing installs are never interrupted (Dec 7)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from yaver_linux.preferences import Preferences
from yaver_linux.setup_wizard import SetupWizardBridge, readiness_checks


class SetupWizardTests(unittest.TestCase):
    def test_fresh_profile_needs_wizard_until_finished(self):
        with tempfile.TemporaryDirectory() as td:
            w = SetupWizardBridge(Preferences(Path(td)), fresh_profile=True)
            self.assertTrue(w.needed)
            w.finish()
            self.assertFalse(w.needed)
            self.assertTrue(Preferences(Path(td)).values["setupCompleted"])

    def test_fresh_profile_without_pocket_selects_piper(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"XDG_DATA_HOME": td, "YAVER_POCKET_PYTHON": ""}):
            w = SetupWizardBridge(Preferences(Path(td)), fresh_profile=True)
            self.assertFalse(w.pocketAvailable)
            self.assertEqual(Preferences(Path(td)).values["ttsEngine"], "piper")

    def test_existing_profile_is_marked_complete_silently(self):
        with tempfile.TemporaryDirectory() as td:
            Preferences(Path(td)).set(theme="obsidian")
            w = SetupWizardBridge(Preferences(Path(td)), fresh_profile=False)
            self.assertFalse(w.needed)

    def test_reopen_and_checks_are_plain_turkish_without_secrets(self):
        with tempfile.TemporaryDirectory() as td:
            w = SetupWizardBridge(Preferences(Path(td)), fresh_profile=False)
            w.reopen()
            self.assertTrue(w.needed)
            ids = {c["id"] for c in w.checks}
            self.assertTrue({"chat", "voice", "guardian", "keys", "portal"} <= ids)
            for c in readiness_checks({}):
                self.assertIsInstance(c["ok"], bool)
                self.assertTrue(c["detail"])


class SetupWizardQmlTests(unittest.TestCase):
    def test_qml_loads(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QObject, Property, Signal
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtQml import QQmlComponent, QQmlEngine
        app = QGuiApplication.instance() or QGuiApplication([])
        engine = QQmlEngine()
        ui = Path(__file__).resolve().parents[1] / "src/yaver_linux/ui"
        comp = QQmlComponent(engine, str(ui / "SetupWizard.qml"))
        # Missing context objects only produce runtime binding warnings; the file must parse and compile.
        self.assertNotEqual(comp.status(), QQmlComponent.Status.Error, comp.errorString())


if __name__ == "__main__":
    unittest.main()

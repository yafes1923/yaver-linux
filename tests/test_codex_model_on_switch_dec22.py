"""An automatic switch to Codex keeps the model that the owner chose for it.

2026-12-22: the switch ignored the saved `gpt-6.1-terra` and took the newest model in the list, the one that empties the quota
fastest."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QGuiApplication

app = QGuiApplication.instance() or QGuiApplication([])
MODELS = [{"id": m, "model": m, "name": m} for m in ("gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna")]


class CodexModelTest(unittest.TestCase):
    def setUp(self):
        from yaver_linux.controller import Controller
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.ctrl = c = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
        self.addCleanup(c.close)
        c.preferences.set(chatProvider="antigravity_acp", selectedModel="gpt-6.1-terra", autoFallbackEnabled=True)

    def switch(self, models):
        c = self.ctrl
        c._preferred_provider_before_fallback = ("antigravity_acp", "gemini-4-hydrogen-medium")
        with patch.object(type(c), "connectCodex", lambda self: None):
            c.setChatProvider("codex", preserve_conversation=True, automatic=True)
            c._set_switch_model("")
        c._models_changed(models)
        return c._model

    def test_the_saved_model_is_used(self):
        self.assertEqual(self.switch(MODELS), "gpt-6.1-terra")

    def test_a_retired_model_does_not_stop_an_automatic_switch(self):
        self.assertIn(self.switch([m for m in MODELS if m["id"] != "gpt-6.1-terra"]), [m["id"] for m in MODELS])
        self.assertEqual(self.ctrl._model_unavailable_warning, "")
        self.assertEqual(self.ctrl.preferences.values.get("selectedModel"), "gpt-6.1-terra")


if __name__ == "__main__":
    unittest.main()

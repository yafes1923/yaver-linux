"""Automated runs must never launch the owner's real `agy` CLI with the real account (Dec 7 audit finding).

The full-suite audit showed 12 tests starting ~/.local/bin/agy in a PTY to read the account e-mail and
quota: real credentials, real network, outside the temp profile. Tests that need account metadata
inject it through _on_metadata_probe_finished instead.
"""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import patch

if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from yaver_linux.providers import antigravity_acp  # noqa: E402
from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider  # noqa: E402

app = QCoreApplication.instance() or QGuiApplication([])


class AgyMetadataProbeIsolationTests(unittest.TestCase):
    def setUp(self):
        self._prev = os.environ.pop("YAVER_SKIP_AGY_METADATA_PROBE", None)
        self.prov = AntigravityAcpProvider()
        self.prov.authenticated = True
        self.prov._auth_state = "idle"

    def tearDown(self):
        if self._prev is not None:
            os.environ["YAVER_SKIP_AGY_METADATA_PROBE"] = self._prev

    def _start(self, side_effects_allowed: bool):
        with patch.object(antigravity_acp, "find_agy_binary", return_value=Path("/usr/bin/true")), \
             patch.object(antigravity_acp, "probe_agy_account_metadata", return_value={}) as probe, \
             patch.object(antigravity_acp.threading, "Thread") as thread, \
             patch("yaver_linux.desktop_notifications.desktop_side_effects_allowed",
                   return_value=side_effects_allowed):
            self.prov._start_metadata_probe(force=True)
        return probe, thread

    def test_probe_is_not_started_from_an_automated_run(self):
        probe, thread = self._start(side_effects_allowed=False)
        thread.assert_not_called()
        probe.assert_not_called()
        self.assertFalse(self.prov._metadata_probe_running)

    def test_probe_still_starts_in_the_real_app(self):
        _probe, thread = self._start(side_effects_allowed=True)
        thread.assert_called_once()
        self.assertTrue(self.prov._metadata_probe_running)


if __name__ == "__main__":
    unittest.main()

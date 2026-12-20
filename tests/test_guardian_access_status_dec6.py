"""Dec 6 real install: pkexec's umask left /etc/yaver-linux at 0700, so the unprivileged client could not see the
config, reported 'kurulu değil' and never connected to a running monitor. Installed-ness must come from files the
owner can see: the root monitor binary and the world-readable systemd unit."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.agent import guardian_access_client as gc


class StatusTests(unittest.TestCase):
    def test_private_config_directory_still_counts_as_installed(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "monitor").write_text(""); (d / "unit.service").write_text(""); (d / "events.sock").write_text("")
            with mock.patch.multiple(gc, MONITOR_PATH=d / "monitor", UNIT_PATH=d / "unit.service",
                                     CONFIG_PATH=d / "private" / "cfg.json", SOCKET_PATH=d / "events.sock"):
                st = gc.monitor_status()
        self.assertTrue(st["installed"]); self.assertTrue(st["active"])
        self.assertIn("etkin", st["label_tr"])

    def test_missing_unit_means_not_installed(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "monitor").write_text("")
            with mock.patch.multiple(gc, MONITOR_PATH=d / "monitor", UNIT_PATH=d / "none.service",
                                     SOCKET_PATH=d / "none.sock",
                                     # This machine may really run the older service; the test must not see it.
                                     _verified_legacy_monitor_ready=lambda: (False, False)):
                self.assertFalse(gc.monitor_status()["installed"])

    def test_older_service_is_reported_as_older(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            with mock.patch.multiple(gc, MONITOR_PATH=d / "yok", UNIT_PATH=d / "none.service", SOCKET_PATH=d / "none.sock",
                                     _verified_legacy_monitor_ready=lambda: (True, True)):
                st = gc.monitor_status()
        self.assertTrue(st["legacy_service"]); self.assertTrue(st["outdated"])


if __name__ == "__main__":
    unittest.main()

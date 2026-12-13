"""Dec 6: the background tick runs every 60 s; it must not run a full Guardian scan (vulnerability feed
included) on every tick, only when the Guardian's own interval has elapsed since the last scan."""
from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest import mock

from yaver_linux.agent.automation import _guardian_scan_due


def _g(last_iso, interval=300):
    g = mock.Mock()
    g.get_config.return_value = {"interval_seconds": interval, "enabled": True}
    g.get_state.return_value = {"scanned_at": last_iso} if last_iso else None
    return g


NOW = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc).timestamp()


class ScanThrottleTests(unittest.TestCase):
    def test_recent_scan_skips(self):
        self.assertFalse(_guardian_scan_due(_g("2026-12-06T14:58:00+00:00"), now=NOW))

    def test_elapsed_interval_scans(self):
        self.assertTrue(_guardian_scan_due(_g("2026-12-06T14:54:00+00:00"), now=NOW))

    def test_never_scanned_scans(self):
        self.assertTrue(_guardian_scan_due(_g(None), now=NOW))


if __name__ == "__main__":
    unittest.main()

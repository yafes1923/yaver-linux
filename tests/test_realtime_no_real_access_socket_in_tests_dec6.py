"""Dec 6 full regression: a realtime guardian started by an earlier test attached to the REAL root access monitor
(/run/yaver-muhafiz-erisim/events.sock), kept running and fed real secret-store accesses into later tests
(test_dec3 test_11: 4 alerts instead of 1). Test runs must never attach to the system's helper."""
from __future__ import annotations

import os
import unittest
from unittest import mock

from yaver_linux.agent import realtime_guardian as rg


class NoRealAccessSocketInTests(unittest.TestCase):
    def test_access_client_not_started_without_desktop_side_effects(self):
        g = rg.RealtimeGuardianMonitor.__new__(rg.RealtimeGuardianMonitor)
        g._access_client = None
        g._access_state_file = None
        started = []
        with mock.patch("yaver_linux.agent.guardian_access_client.monitor_status", return_value={"installed": True}), \
                mock.patch("yaver_linux.agent.guardian_access_client.AccessEventClient",
                           side_effect=lambda *a, **k: started.append(1) or mock.Mock()), \
                mock.patch.dict(os.environ, {"YAVER_DESKTOP_SIDE_EFFECTS": "0"}):
            g._start_access_client()
        self.assertEqual(started, [])
        self.assertIsNone(g._access_client)

    def test_access_client_started_in_a_real_session(self):
        g = rg.RealtimeGuardianMonitor.__new__(rg.RealtimeGuardianMonitor)
        g._access_client = None
        g._access_state_file = None
        with mock.patch("yaver_linux.agent.guardian_access_client.monitor_status", return_value={"installed": True}), \
                mock.patch("yaver_linux.agent.guardian_access_client.AccessEventClient") as cls, \
                mock.patch.dict(os.environ, {"YAVER_DESKTOP_SIDE_EFFECTS": "1"}):
            g._start_access_client()
        cls.assert_called_once()


if __name__ == "__main__":
    unittest.main()

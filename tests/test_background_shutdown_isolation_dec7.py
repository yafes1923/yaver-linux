"""Dec 7 root cause of the intermittent "Dizin boş değil" in test_daily_completion.MemoryLocationTests:
every Controller started a background Guardian scan 1.5 s after startup (thread "jarvis-guardian-tick"). close()
neither stopped nor waited for it, so it kept running while TemporaryDirectory removed the profile; its
GuardianService._connect() re-created actions/ + tasks.sqlite3 mid-rmtree (ENOTEMPTY, or "no such table" on the
fresh empty DB). The same startup scan also downloaded security.archlinux.org/all.json from every test profile."""
from __future__ import annotations

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from yaver_linux.agent.guardian import GuardianService  # noqa: E402
from yaver_linux import automation_bridge as ab  # noqa: E402


class GuardianCloseTests(unittest.TestCase):
    def test_closed_guardian_never_recreates_its_database(self):
        with tempfile.TemporaryDirectory() as td:
            g = GuardianService(Path(td) / "rt")
            db = g.db_path
            g.close()
            for p in sorted(db.parent.rglob("*"), reverse=True):
                p.unlink() if p.is_file() else p.rmdir()
            db.parent.rmdir()
            with self.assertRaises(RuntimeError):
                with g._connect():
                    pass
            self.assertFalse(db.parent.exists())

    def test_scan_after_close_returns_without_touching_disk(self):
        with tempfile.TemporaryDirectory() as td:
            g = GuardianService(Path(td) / "rt")
            g.close()
            g.collect_snapshot = MagicMock(side_effect=AssertionError("must not scan after close"))
            self.assertEqual(g.run_scan(manual=False), {})


class BridgeBackgroundTests(unittest.TestCase):
    def _bridge(self, guardian):
        b = SimpleNamespace(_guardian=guardian, _closed=False, _bg_threads=[])
        b._start_background = lambda target, name: ab.AutomationBridge._start_background(b, target, name)
        return b

    def test_startup_scan_does_not_use_the_network(self):
        g = MagicMock()
        g.get_config.return_value = {"enabled": True}
        done = threading.Event()
        g.run_scan.side_effect = lambda **kw: done.set()
        b = self._bridge(g)
        ab.AutomationBridge._tick_guardian_async(b, startup=True)
        self.assertTrue(done.wait(2))
        self.assertIs(g.run_scan.call_args.kwargs.get("allow_network"), False)

    def test_periodic_scan_still_may_use_the_network(self):
        g = MagicMock()
        g.get_config.return_value = {"enabled": True}
        done = threading.Event()
        g.run_scan.side_effect = lambda **kw: done.set()
        b = self._bridge(g)
        ab.AutomationBridge._tick_guardian_async(b)
        self.assertTrue(done.wait(2))
        self.assertIsNot(g.run_scan.call_args.kwargs.get("allow_network"), False)

    def test_close_stops_guardian_and_waits_for_background_work(self):
        g = MagicMock()
        b = self._bridge(g)
        for name in ("_startup_due_timer", "_startup_guardian_timer", "_sched_timer", "_guardian_timer",
                     "_guardian_quick_timer", "_guardian_live_timer"):
            setattr(b, name, MagicMock())
        t = b._start_background(lambda: time.sleep(0.3), "jarvis-test-bg")
        ab.AutomationBridge.close(b)
        self.assertFalse(t.is_alive())
        g.close.assert_called_once()

    def test_no_background_work_starts_after_close(self):
        b = self._bridge(MagicMock())
        b._closed = True
        self.assertIsNone(b._start_background(lambda: None, "x"))


if __name__ == "__main__":
    unittest.main()

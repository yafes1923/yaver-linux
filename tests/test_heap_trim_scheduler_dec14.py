"""2026-12-14: Controller scheduled `QTimer.singleShot(N, trim_native_heap)` with no owner. Every
conversation switch/new chat/screen-share stop queued another full `gc.collect()` + `malloc_trim`, the
calls were never cancelled when the Controller closed, and queued ones ran back-to-back on the GUI thread
(full suite: 54 queued trims × ~0.1 s blocked one `qWait(10)` for 5.4 s → `test_budget_status` flake).
Trims are now coalesced into one owned timer per Controller and stopped on close."""
import os
import re
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QObject
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest

from yaver_linux import diagnostics

ROOT = Path(__file__).resolve().parents[1] / "src" / "yaver_linux"


class HeapTrimSchedulerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QGuiApplication([])

    def test_repeated_requests_coalesce_into_one_trim(self):
        owner = QObject()
        trim = mock.Mock()
        if True:
            sched = diagnostics.HeapTrimScheduler(owner, trim=trim)
            for delay in (150, 250, 300, 400, 150):
                sched.schedule(delay)
            deadline = time.monotonic() + 5
            while trim.call_count == 0 and time.monotonic() < deadline:
                QTest.qWait(20)
            QTest.qWait(500)  # a queued second trim would have fired by now (all delays ≤ 400 ms)
            self.assertEqual(trim.call_count, 1)

    def test_stop_cancels_pending_trim(self):
        owner = QObject()
        trim = mock.Mock()
        if True:
            sched = diagnostics.HeapTrimScheduler(owner, trim=trim)
            sched.schedule(50)
            sched.stop()
            sched.schedule(50)  # after stop the scheduler stays closed
            QTest.qWait(200)
            trim.assert_not_called()

    def test_controller_has_no_unowned_trim_timers_and_stops_on_close(self):
        for name in ("controller.py", "app.py"):
            source = (ROOT / name).read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"singleShot\(\s*\d+\s*,\s*trim_native_heap\s*\)", source), name)
        controller = (ROOT / "controller.py").read_text(encoding="utf-8")
        close_body = controller[controller.index("    def close(self):"):][:3000]
        self.assertIn("_heap_trim.stop()", close_body)


if __name__ == "__main__":
    unittest.main()

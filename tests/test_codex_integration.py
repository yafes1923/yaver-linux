"""Opt-in real binary check; never logs in or requests a model response."""
import os
from pathlib import Path
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from PySide6.QtCore import QCoreApplication, QProcess
from PySide6.QtTest import QTest
from yaver_linux.providers.codex import CodexProvider


@unittest.skipUnless(os.environ.get("YAVER_TEST_REAL_CODEX") == "1", "Set YAVER_TEST_REAL_CODEX=1 for the isolated CLI check")
class RealCodexTests(unittest.TestCase):
    def test_isolated_handshake_close_and_reconnect(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        provider = CodexProvider()
        errors = []
        provider.error.connect(errors.append)
        try:
            for _ in range(2):
                provider.connect_service()
                deadline = time.monotonic() + 10
                while not errors and (not provider.ready or provider.pending) and time.monotonic() < deadline:
                    QTest.qWait(10)
                self.assertEqual(errors, [])
                self.assertTrue(provider.ready)
                self.assertFalse(provider.pending)
                self.assertFalse(provider.authenticated, "The isolated server must not inherit host credentials")
                provider.close()
                self.assertEqual(provider.stage, "closed")
                self.assertEqual(provider.process.state(), QProcess.ProcessState.NotRunning)
        finally:
            provider.close()


if __name__ == "__main__":
    unittest.main()

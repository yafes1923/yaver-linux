"""Dec 6 real GUI: a Yaver approval that expired was denied from a threading.Timer thread, which
wrote the JSON-RPC reply straight into the Codex QProcess. QProcess is not thread-safe: the bytes
sat unflushed ("QSocketNotifier: Socket notifiers cannot be enabled or disabled from another
thread"), Codex never saw the denial and the model polled for minutes. Every provider write must
happen on the provider's own (GUI) thread."""
from __future__ import annotations

import json
import os
import threading
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QProcess, QThread

from yaver_linux.providers.codex import CodexProvider


class _FakeProcess:
    def __init__(self, owner_thread):
        self.writes = []
        self.owner_thread = owner_thread

    def state(self):
        return QProcess.ProcessState.Running

    def write(self, data):
        self.writes.append((QThread.currentThread() is self.owner_thread, bytes(data)))
        return len(data)


class OffThreadWriteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _provider(self):
        p = CodexProvider()
        p.process = _FakeProcess(p.thread())
        p.ready = True
        p._closing = False
        return p

    def test_reply_from_worker_thread_is_written_on_provider_thread(self):
        p = self._provider()
        p._in_flight_tool_req_ids.add(7)
        t = threading.Thread(target=lambda: p.reply_tool_call(7, success=False,
                                                              content_items=[{"type": "inputText", "text": "süre doldu"}]))
        t.start(); t.join()
        self.assertEqual(p.process.writes, [], "nothing may be written from the foreign thread")
        for _ in range(5):
            self.app.processEvents()
        self.assertEqual(len(p.process.writes), 1)
        on_owner, data = p.process.writes[0]
        self.assertTrue(on_owner)
        msg = json.loads(data)
        self.assertEqual(msg["id"], 7)
        self.assertFalse(msg["result"]["success"])

    def test_write_on_provider_thread_is_immediate(self):
        p = self._provider()
        p._in_flight_tool_req_ids.add(3)
        self.assertTrue(p.reply_tool_call(3, success=True, content_items=[]))
        self.assertEqual(len(p.process.writes), 1)


if __name__ == "__main__":
    unittest.main()

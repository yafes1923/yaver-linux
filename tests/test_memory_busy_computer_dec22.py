"""A busy computer is not a broken database: only the computing time of a query is limited."""
from pathlib import Path
import tempfile
import time
import types
import unittest
from unittest import mock

from yaver_linux import memory
from yaver_linux.memory_store import MemoryStore


def turn(i):
    return [{"role": "user", "text": f"Konu {i}"}, {"role": "assistant", "text": f"Yanıt {i} " + "uzun " * 200, "status": "Tamamlandı"}]


def counting(n):
    return lambda s: s.db.execute(
        f"WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<{n}) SELECT max(i) FROM n").fetchone()[0]


class BusyComputerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = MemoryStore(Path(tmp.name) / "hafiza")
        store.configure(enabled=False, history=True, voice=False)
        for i in range(51):
            store.append_turn(f"chat-{i:03d}", turn(i))
        store.close()
        self.worker, self.got = memory.MemoryWorker(Path(tmp.name) / "hafiza"), []
        self.worker.done.connect(lambda _i, result: self.got.append(result))
        self.addCleanup(lambda: self.worker.store and self.worker.store.close())

    def ask(self, clock, query=""):
        with mock.patch.object(memory, "time", clock):
            self.worker.execute(1, {"op": "append", "conversation": "yeni", "messages": turn(99), "historyQuery": query})
        return self.got[-1]

    def test_waiting_for_the_processor_does_not_lose_the_result(self):
        late = iter(range(0, 10**6, 5))  # five seconds pass between any two looks at the clock
        with mock.patch.object(MemoryStore, "memory_scope", counting(20000)):  # long enough to be looked at, far below the limit
            got = self.ask(types.SimpleNamespace(monotonic=lambda: next(late), thread_time=time.thread_time))
        self.assertNotIn("error", got)
        self.assertTrue(got["saved"])
        self.assertEqual(got["pruned"], ["chat-001"])

    def test_a_query_that_computes_too_long_is_still_ended(self):
        work = iter(range(0, 10**6, 5))
        with mock.patch.object(MemoryStore, "memory_scope", counting(3000000)):
            got = self.ask(types.SimpleNamespace(monotonic=time.monotonic, thread_time=lambda: next(work)))
        self.assertIn("error", got)


if __name__ == "__main__":
    unittest.main()

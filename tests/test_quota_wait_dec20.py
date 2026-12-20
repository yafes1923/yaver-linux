"""2026-12-20: when every allowed provider was at its quota limit a chat task ended with "Yenilenme: …" and was lost."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

app = QCoreApplication.instance() or QGuiApplication([])

from yaver_linux.controller import Controller  # noqa: E402
from yaver_linux.quota_wait import MAX_ATTEMPTS, QuotaWaitStore  # noqa: E402

TASK = "Rapor klasöründeki üç dosyayı birleştirip özetini çıkar"


class QuotaWaitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.c = self.make()

    def make(self):
        c = Controller(self.root / "rt", auto_connect=False, memory_directory=self.root / "mem")
        self.addCleanup(c.close)
        c.preferences.set(chatProvider="codex", autoFallbackEnabled=False)
        c._authenticated, c._models = True, [{"id": "m"}]
        return c

    def block(self, seconds=3600):
        self.c._quota_ledger.mark_exhausted("codex", reset_ts=time.time() + seconds)

    def persisted(self):
        """A stored task regardless of whether the test memory worker is already up."""
        with mock.patch.object(type(self.c._memory), "ready", True, create=True), \
                mock.patch.object(type(self.c._memory), "historyEnabled", True, create=True):
            return self.c._queue_quota_wait(TASK)

    def test_task_is_kept_until_the_reset_and_survives_a_restart(self):
        self.block()
        self.assertIn("kendiliğinden sürdüreceğim", self.persisted())
        again = QuotaWaitStore(self.c._quota_wait.path).next()
        self.assertEqual(again["query"], TASK)
        self.assertAlmostEqual(again["due"], time.time() + 3605, delta=10)
        self.assertEqual(self.c._quota_wait.path.stat().st_mode & 0o777, 0o600)

    def test_blocked_request_says_it_was_kept(self):
        self.block()
        self.c.sendMessage(TASK)
        self.assertEqual(len(self.c._quota_wait), 1)
        self.assertTrue(any("kendiliğinden sürdüreceğim" in m["text"] for m in self.c._messages))

    def test_nothing_is_sent_while_the_wall_stands_and_the_task_runs_once_after_it(self):
        self.block()
        self.persisted()
        task = self.c._quota_wait.next()
        self.c._quota_wait.update(task["id"], due=time.time() - 1)
        with mock.patch.object(self.c, "sendMessage") as send, \
                mock.patch.object(type(self.c._memory), "busy", False, create=True):
            self.c._quota_wait_tick()
            send.assert_not_called()
            self.c._quota_ledger.clear("codex")
            self.c._quota_wait.update(task["id"], due=time.time() - 1, handoff="ÖNCEKİ ADIMLAR")
            self.c._quota_wait_tick()
            send.assert_called_once_with(TASK)
        self.assertEqual(self.c._quota_wait_running, task["id"])
        self.finish("completed")
        self.assertEqual(len(self.c._quota_wait), 0)

    def finish(self, status, category=""):
        c = self.c
        c._messages = [{"role": "user", "text": TASK}, {"role": "assistant", "text": "", "status": ""}]
        c._assistant_index, c._busy, c._turn_id, c._turn_requested_provider = 1, True, "t1", "t1"
        c._turn_query = TASK
        c.provider.failure_category = category
        c._completed(status)

    def test_quota_failure_in_the_middle_keeps_finished_steps(self):
        self.block()
        self.c._turn_mutating_actions = ["files.write_text"]
        records = [SimpleNamespace(capability="files.write_text", ok=True, summary_tr="a.md yazıldı")]
        with mock.patch.object(type(self.c._runtime), "turn_records", records, create=True):
            self.finish("failed", "model_quota")
        task = self.c._quota_wait.next()
        self.assertIn("a.md yazıldı", task["handoff"])
        self.assertIn("tekrarlama", task["handoff"])
        self.assertIn("kendiliğinden sürdüreceğim", self.c._messages[1]["text"])

    def test_unknown_reset_time_does_not_block_codex_forever(self):
        from yaver_linux.providers.fallback import is_codex_quota_exhausted
        provider = self.c.codex_provider
        provider.failure_category, provider._quota_reset_at = "model_quota", 0.0
        self.c._quota_ledger.mark_exhausted("codex")
        self.assertTrue(is_codex_quota_exhausted(provider)[0])
        self.assertFalse(is_codex_quota_exhausted(provider, now=time.time() + 1000)[0])

    def test_stopping_a_resumed_task_ends_it(self):
        self.persisted()
        self.c._quota_wait_running = self.c._quota_wait.next()["id"]
        self.finish("interrupted")
        self.assertEqual(len(self.c._quota_wait), 0)

    def test_owner_can_cancel_and_unrelated_text_does_not(self):
        self.block()
        self.persisted()
        self.assertEqual(self.c._cancel_quota_wait("alarmı iptal et"), "")
        self.assertEqual(self.c._cancel_quota_wait("iptal"), "")
        self.assertTrue(self.c.sendMessage("bekleyen görevi iptal et"))
        self.assertEqual(len(self.c._quota_wait), 0)
        self.assertFalse(self.c._quota_wait.path.exists())

    def test_deleted_conversation_takes_its_waiting_task_along(self):
        self.persisted()
        self.c._drop_conversation_state({self.c._conversation_id})
        self.assertEqual(len(self.c._quota_wait), 0)

    def test_attempts_are_bounded(self):
        store = QuotaWaitStore(self.root / "q.json")
        task = store.add(TASK, "k", time.time())
        store.update(task["id"], attempts=MAX_ATTEMPTS)
        self.assertIsNone(store.add(TASK, "k", time.time()))
        self.assertEqual(len(store), 0)


if __name__ == "__main__":
    unittest.main()

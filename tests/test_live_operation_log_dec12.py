"""İşlem Kayıtları (2026-12-12): a long agent task is visible while it runs.

Root cause: `agent.turn` rows were written only in `_completed`, so the history stayed empty for the whole
duration of a multi-minute task. The live row is held in memory (never persisted, never deleted by
"Tümünü sil") and replaced by the real stored row when the turn ends.
"""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication


class LiveOperationRowTests(unittest.TestCase):
    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        self._td = tempfile.TemporaryDirectory(prefix="jarvis-live-")
        from yaver_linux.controller import Controller
        self.c = Controller(Path(self._td.name), auto_connect=False)

    def tearDown(self):
        self.c.close()
        self._td.cleanup()

    def _rec(self, cap, ok=True, summary="", verified=None):
        return SimpleNamespace(capability=cap, tool_name=cap, ok=ok, summary_tr=summary, elapsed_ms=120,
                               verified=verified, data={})

    def test_live_row_appears_updates_and_is_replaced_by_final_row(self):
        c = self.c
        c._turn_id = "abc123"
        c._turn_query = "Techolay için taslak hazırla"
        c._begin_live_turn("Techolay için taslak hazırla")
        rows = c._actions.operationHistory
        self.assertEqual(rows[0]["displayStatusKind"], "running")
        self.assertEqual(rows[0]["displayTitle"], "Techolay için taslak hazırla")
        self.assertTrue(rows[0]["isLive"])

        records = [self._rec("browser.open"), self._rec("desktop.screenshot"), self._rec("browser.fill", ok=False,
                                                                                            summary="Alan bulunamadı")]
        c._runtime = SimpleNamespace(turn_records=records)
        c._turn_continuation_round = 1
        c._update_live_turn(step=records[-1])
        live = c._actions.operationHistory[0]
        self.assertEqual(live["liveToolCalls"], 3)
        self.assertEqual(live["liveScreenshots"], 1)
        self.assertEqual(live["liveProviderTurns"], 2)
        self.assertEqual(live["liveFailures"], 1)
        self.assertIn("browser.fill", live["displayNote"])
        self.assertIn("Sağlayıcı turu: 2", live["technicalText"])
        self.assertNotIn("token", live["technicalText"].lower(), "unmeasured quota is never invented")

        # "Tümünü sil" removes completed rows only; the running task stays visible.
        c._actions.clearOperationHistory()
        self.assertTrue(c._actions.operationHistory[0]["isLive"])

        c._end_live_turn()
        self.assertFalse(any(r.get("isLive") for r in c._actions.operationHistory))

    def test_live_row_is_never_written_to_disk(self):
        c = self.c
        c._turn_id = "persist-check"
        c._begin_live_turn("uzun görev")
        self.assertFalse(any(r.get("id") == "turn-persist-check" for r in c._actions.store.recent(50)))
        c._end_live_turn()

    def test_elapsed_time_is_measured_from_turn_start(self):
        c = self.c
        c._turn_id = "t"
        c._begin_live_turn("x")
        c._live_turn["started_mono"] = time.monotonic() - 125
        c._update_live_turn()
        from yaver_linux.time_format import format_duration_ms
        self.assertEqual(c._actions.operationHistory[0]["displayDuration"], format_duration_ms(125000))
        c._end_live_turn()


if __name__ == "__main__":
    unittest.main()

"""Operation history 200-record retention cap and manual single/bulk delete tests (2026-12-08)."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from yaver_linux.actions.controller import ActionService
from yaver_linux.actions.store import (
    HISTORY_UI_LIMIT,
    MAX_HISTORY_RECORDS,
    TaskStore,
)


def _plan(ident: str, title: str = "", action: str = "files.list"):
    return SimpleNamespace(
        id=ident,
        public=lambda: {
            "id": ident,
            "title": title or f"İşlem {ident}",
            "action": action,
            "mode": "root",
            "risk": "R1",
            "command": "",
            "note": "",
            "permission": "",
            "files": "",
            "services": "",
        },
    )


class OperationHistoryLimitAndDeleteTests(unittest.TestCase):
    def test_constants_are_capped_at_200(self):
        self.assertEqual(MAX_HISTORY_RECORDS, 200)
        self.assertEqual(HISTORY_UI_LIMIT, 200)

    def test_fifo_pruning_keeps_newest_200_records(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "tasks.sqlite3"
            store = TaskStore(db_path)
            try:
                for i in range(235):
                    store.save(_plan(f"op-{i:03d}", f"Görev {i}"), "Tamamlandı", f"sonuç {i}")
                total = store.db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
                self.assertEqual(total, 200)
                ids = [row["id"] for row in store.all_entries()]
                self.assertEqual(len(ids), 200)
                self.assertEqual(ids[0], "op-234")
                self.assertEqual(ids[-1], "op-035")
                self.assertNotIn("op-000", ids)
                self.assertNotIn("op-034", ids)
            finally:
                store.close()

    def test_reopen_prunes_preexisting_over_limit_db(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "tasks.sqlite3"
            store = TaskStore(db_path)
            store.close()

            conn = sqlite3.connect(str(db_path))
            try:
                with conn:
                    for i in range(240):
                        meta = json.dumps({"id": f"old-{i:03d}", "title": f"Eski {i}", "action": "files.list"})
                        conn.execute(
                            "INSERT INTO tasks VALUES (?,?,?,?,?)",
                            (f"old-{i:03d}", f"2026-12-01T10:{i // 60:02d}:{i % 60:02d}+00:00", "Tamamlandı", meta, "ok"),
                        )
            finally:
                conn.close()

            reopened = TaskStore(db_path)
            try:
                total = reopened.db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
                self.assertEqual(total, 200)
                ids = [row["id"] for row in reopened.all_entries()]
                self.assertEqual(ids[0], "old-239")
                self.assertEqual(ids[-1], "old-040")
            finally:
                reopened.close()

    def test_single_delete_and_clear_preserve_active_rows_and_other_tables(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "tasks.sqlite3"
            store = TaskStore(db_path)
            try:
                store.fence("fence-keep-1")
                store.db.execute("CREATE TABLE IF NOT EXISTS sentinel_other (k TEXT PRIMARY KEY)")
                store.db.execute("INSERT INTO sentinel_other VALUES ('keep-me')")
                store.db.commit()

                store.save(_plan("op-a", "A"), "Tamamlandı", "done A")
                store.save(_plan("op-b", "B"), "Başarısız", "err B")
                store.save(_plan("op-active", "Süren"), "Çalışıyor", "running")

                # Active row cannot be deleted manually
                self.assertFalse(store.delete_entry("op-active"))
                # Finalized row deletes cleanly
                self.assertTrue(store.delete_entry("op-a"))
                self.assertFalse(store.delete_entry("op-a"))
                remaining_ids = [r["id"] for r in store.all_entries()]
                self.assertNotIn("op-a", remaining_ids)
                self.assertIn("op-b", remaining_ids)
                self.assertIn("op-active", remaining_ids)

                # Clear removes finalized rows only; keeps active row & other tables intact
                removed = store.clear_history()
                self.assertEqual(removed, 1)
                remaining_ids = [r["id"] for r in store.all_entries()]
                self.assertEqual(remaining_ids, ["op-active"])
                self.assertEqual(store.db.execute("SELECT COUNT(*) FROM effect_fences").fetchone()[0], 1)
                self.assertEqual(store.db.execute("SELECT COUNT(*) FROM sentinel_other").fetchone()[0], 1)
            finally:
                store.close()

    def test_action_service_slots_and_persistence(self):
        with tempfile.TemporaryDirectory() as td:
            svc = ActionService(td)
            try:
                self.assertEqual(svc.maxHistoryRecords, 200)
                svc.store.save(_plan("svc-1", "Birinci"), "Tamamlandı", "ok 1")
                svc.store.save(_plan("svc-2", "İkinci"), "Tamamlandı", "ok 2")
                svc.store.save(_plan("svc-3", "Üçüncü"), "Başarısız", "hata 3")
                svc._history = svc.store.recent(HISTORY_UI_LIMIT)

                changes = []
                svc.changed.connect(lambda: changes.append(1))

                self.assertEqual(len(svc.operationHistory), 3)
                self.assertTrue(svc.deleteOperation("svc-2"))
                self.assertEqual([r["id"] for r in svc.operationHistory], ["svc-3", "svc-1"])
                self.assertGreaterEqual(len(changes), 1)

                removed = svc.clearOperationHistory()
                self.assertEqual(removed, 2)
                self.assertEqual(svc.operationHistory, [])
            finally:
                svc.close()

            # Verify deletion persists across restart
            reloaded = ActionService(td)
            try:
                self.assertEqual(reloaded.operationHistory, [])
            finally:
                reloaded.close()

    def test_logs_page_qml_has_limit_hint_and_destructive_confirm_dialogs(self):
        qml_path = Path(__file__).resolve().parents[1] / "src/yaver_linux/ui/LogsPage.qml"
        src = qml_path.read_text(encoding="utf-8")
        for token in (
            'objectName: "clearAllOperationsButton"',
            'objectName: "deleteOperationButton"',
            'objectName: "operationRetentionHint"',
            'objectName: "deleteOneOperationDialog"',
            'objectName: "clearAllOperationsDialog"',
            'objectName: "confirmDeleteOneOperation"',
            'objectName: "confirmClearAllOperations"',
            "backend.actions.deleteOperation(",
            "backend.actions.clearOperationHistory()",
            "backend.actions.maxHistoryRecords",
        ):
            self.assertIn(token, src, f"Missing expected QML token: {token}")


if __name__ == "__main__":
    unittest.main()

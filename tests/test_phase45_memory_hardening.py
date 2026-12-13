"""Phase 4.5 SQLite Memory Hardening Tests (WAL, FTS5 Triggers, Temporal Validity, Supersession, Scopes, Provider Invalidation)."""
from __future__ import annotations

from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QCoreApplication

from yaver_linux.controller import Controller
from yaver_linux.memory_store import MemoryError, MemoryStore


class Phase45MemoryHardeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis_mem45_")
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_01_wal_mode_and_fts5_trigger_sync(self):
        ms = MemoryStore(self.root / "mem1")
        try:
            mode = ms.db.execute("PRAGMA journal_mode").fetchone()[0].lower()
            self.assertEqual(mode, "wal")
            self.assertTrue(ms._fts_ready)
            self.assertTrue(ms._fts_triggers)

            mid = ms.save_memory("Vulkan hızlandırmalı video kurgu projesi")
            fts_cnt = ms.db.execute("SELECT count(*) FROM memories_fts WHERE id=?", (mid,)).fetchone()[0]
            self.assertEqual(fts_cnt, 1)

            # Update syncs FTS5 via trigger
            ms.save_memory("Wayland hızlandırmalı ses kurgu projesi", ident=mid)
            self.assertEqual(ms.db.execute("SELECT count(*) FROM memories_fts WHERE memories_fts MATCH 'wayland'").fetchone()[0], 1)
            self.assertEqual(ms.db.execute("SELECT count(*) FROM memories_fts WHERE memories_fts MATCH 'vulkan'").fetchone()[0], 0)

            # Delete syncs FTS5 via trigger
            ms.delete_memory(mid)
            self.assertEqual(ms.db.execute("SELECT count(*) FROM memories_fts WHERE id=?", (mid,)).fetchone()[0], 0)
        finally:
            ms.close()

    def test_02_temporal_validity_supersession_and_scope_isolation(self):
        ms = MemoryStore(self.root / "mem2")
        try:
            # Expired fact is NEVER returned by memories() or context()
            ms.save_memory("Eski geçici plan: 2020 kampanyası", valid_from="2020-01-01T00:00:00+03:00", valid_until="2020-12-31T23:59:59+03:00")
            self.assertEqual(ms.memories("kampanyası"), [])
            self.assertEqual(ms.context("kampanyası ne durumda"), [])

            # Superseded fact is hidden from active recall while replacement is active
            old_id = ms.save_memory("Varsayılan düzenleyici: Nano")
            new_id = ms.supersede_memory(old_id, "Varsayılan düzenleyici: Kate")
            active = ms.memories("düzenleyici")
            self.assertEqual(len(active), 1)
            self.assertEqual(active[0]["id"], new_id)
            self.assertIn("Kate", active[0]["text"])
            ctx = ms.context("düzenleyici hangisi")
            self.assertTrue(any("Kate" in x["text"] for x in ctx))
            self.assertFalse(any("Nano" in x["text"] for x in ctx))

            # Scope isolation: conversation & project memories do not leak across scopes
            ms.save_memory("Proje A derleyici bayrağı: O3", scope_type="project", scope_id="proj-A")
            ms.save_memory("Sohbet özel notu: beta-9", scope_type="conversation", scope_id="conv-X")

            ctx_other = ms.context("derleyici bayrağı beta-9", conversation="conv-Y", project_id="proj-B")
            self.assertFalse(any("O3" in x["text"] or "beta-9" in x["text"] for x in ctx_other))

            ctx_match = ms.context("derleyici bayrağı beta-9", conversation="conv-X", project_id="proj-A")
            self.assertTrue(any("O3" in x["text"] for x in ctx_match))
            self.assertTrue(any("beta-9" in x["text"] for x in ctx_match))
        finally:
            ms.close()

    def test_03_backward_compatible_v3_to_v4_migration(self):
        mdir = self.root / "mem_v3"
        mdir.mkdir(mode=0o700)
        db_path = mdir / "memory.sqlite3"
        conn = sqlite3.connect(db_path)
        with conn:
            conn.execute("CREATE TABLE settings (id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL, history INTEGER NOT NULL, voice INTEGER NOT NULL, separate INTEGER NOT NULL DEFAULT 1)")
            conn.execute("INSERT INTO settings VALUES(1,1,1,0,1)")
            conn.execute(
                "CREATE TABLE memories (id TEXT PRIMARY KEY, text TEXT NOT NULL, norm TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL, "
                "trust_tier TEXT NOT NULL DEFAULT 'user_confirmed', source_origin TEXT NOT NULL DEFAULT 'user', quarantine_reason TEXT NOT NULL DEFAULT '', quarantined_at TEXT NOT NULL DEFAULT '', verified_at TEXT NOT NULL DEFAULT '')"
            )
            conn.execute("INSERT INTO memories VALUES('m1','Kayıtlı eski not','kayitli eski not','2026-11-01T10:00:00+03:00','2026-11-01T10:00:00+03:00','user_confirmed','user','','','2026-11-01T10:00:00+03:00')")
            conn.execute("CREATE TABLE conversations (id TEXT PRIMARY KEY, title TEXT NOT NULL, updated TEXT NOT NULL)")
            conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, conversation TEXT NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL, norm TEXT NOT NULL, stamp TEXT NOT NULL, status TEXT NOT NULL, source TEXT NOT NULL, sources TEXT NOT NULL)")
            conn.execute("PRAGMA user_version=3")
        conn.close()
        import os
        os.chmod(db_path, 0o600)

        ms = MemoryStore(mdir)
        try:
            self.assertEqual(ms.db.execute("PRAGMA user_version").fetchone()[0], 4)
            rows = ms.memories("eski not")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["scopeType"], "global")
            self.assertEqual(rows[0]["validFrom"], "2026-11-01T10:00:00+03:00")
        finally:
            ms.close()

    def test_04_memory_invalidation_resets_both_codex_and_acp_threads(self):
        ctrl = Controller(self.root / "rt", auto_connect=False, memory_directory=self.root / "mem_ctrl")
        try:
            ctrl.codex_provider._threads["chat"] = "codex-tid-stale"
            ctrl.acp_provider.session_id = "acp-sid-stale"
            ctrl._invalidate_memory()
            self.assertEqual(ctrl.codex_provider.thread_id, "")
            self.assertEqual(ctrl.acp_provider.session_id, "")
        finally:
            ctrl.close()

    def test_05_edited_then_deleted_memory_never_resurrects_from_paraphrased_chat_history(self):
        mdir = self.root / "mem_resurrect"
        ms1 = MemoryStore(mdir)
        try:
            mid = ms1.save_memory("CachyOS KDE Plasma kullanıyorum ve proje kodum KARTAL-42.")
            ms1.append_turn("c1", [
                {"role": "user", "text": "beni ne kadar tanıyorsun", "source": "typed"},
                {"role": "assistant", "text": "Önceki sohbetten proje kodunun KARTAL-42 olduğunu hatırlıyorum.", "source": "typed"},
            ])
            # Edit then delete
            ms1.save_memory("CachyOS KDE Plasma kullanıyorum ve proje kodum KARTAL-99.", ident=mid)
            ms1.delete_memory(mid)
        finally:
            ms1.close()

        ms2 = MemoryStore(mdir)
        try:
            self.assertEqual(ms2.memories("KARTAL-42"), [])
            self.assertEqual(ms2.memories("KARTAL-99"), [])
            ctx = ms2.context("KARTAL proje kodum ne", conversation="c2")
            self.assertFalse(any("kartal" in str(x.get("text", "")).lower() for x in ctx), ctx)
        finally:
            ms2.close()


if __name__ == "__main__":
    unittest.main()

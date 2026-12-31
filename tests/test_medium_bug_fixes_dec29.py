"""29 Aralık 2026'da bulunan beş orta önemli hatanın geri gelmediğini sınar."""
from __future__ import annotations

import errno
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication

from yaver_linux.agent.authorization import AuthorizationEngine, TaskAuthorizationStore
from yaver_linux.agent.guardian import GuardianService
from yaver_linux.agent.kde_personalize import KdeUndoStore
from yaver_linux.agent.operational_memory import OperationalMemoryStore
from yaver_linux.agent.task_context import TaskContextStore
from yaver_linux.agent.web_research import WebResearchToolService
from yaver_linux.learning.qt_bridge import LearningCenterBridge
from yaver_linux.learning.store import LearningStore
from yaver_linux.preferences import Preferences
from yaver_linux.providers.openai_usage import OpenAIUsageStore
from yaver_linux.security import Mode
from yaver_linux.storage import EventStore

APP = QCoreApplication.instance() or QCoreApplication([])
UI = Path(__file__).resolve().parents[1] / "src/yaver_linux/ui"
JUNK = b"BOZUK DOSYA " * 400

STORES = {
    "events.sqlite3": lambda p: EventStore(p.parent),
    "authorization.sqlite3": TaskAuthorizationStore,
    "kde-undo.db": KdeUndoStore,
    "operational-memory.db": OperationalMemoryStore,
    "task-context.db": TaskContextStore,
    "learning.sqlite3": LearningStore,
    "openai-api-usage.sqlite3": OpenAIUsageStore,
}


class Temp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def junk(self, name: str) -> Path:
        path = self.dir / name
        path.write_bytes(JUNK)
        return path

    def backups(self, path: Path) -> list[Path]:
        return [p for p in path.parent.glob(path.name + ".bozuk-*") if not p.name.endswith(("-wal", "-shm"))]


class CorruptDatabaseTests(Temp):
    def test_every_store_opens_and_keeps_the_broken_file(self):
        for name, build in STORES.items():
            with self.subTest(name):
                path = self.junk(name)
                store = build(path)
                getattr(store, "close", lambda: None)()
                (backup,) = self.backups(path)
                self.assertEqual(backup.read_bytes(), JUNK)
                self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                again = build(path)  # ikinci açılış yeni yedek üretmez
                getattr(again, "close", lambda: None)()
                self.assertEqual(len(self.backups(path)), 1)

    def test_healthy_file_is_untouched(self):
        for name, build in STORES.items():
            with self.subTest(name):
                path = self.dir / name
                getattr(build(path), "close", lambda: None)()
                getattr(build(path), "close", lambda: None)()
                self.assertEqual(self.backups(path), [])
                with sqlite3.connect(path) as conn:
                    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
                conn.close()
                self.assertNotIn("yaver_recovery", tables)

    def test_lock_is_not_corruption(self):
        from yaver_linux.db_recovery import open_or_recover
        path = self.dir / "x.db"
        first = sqlite3.connect(path)
        first.execute("CREATE TABLE t(a)")
        first.commit()
        first.execute("BEGIN EXCLUSIVE")

        def opener():
            conn = sqlite3.connect(path, timeout=0.05)
            try:
                conn.execute("INSERT INTO t VALUES (1)")
            finally:
                conn.close()

        with self.assertRaises(sqlite3.OperationalError):
            open_or_recover(path, opener, "Deneme")
        first.close()
        self.assertEqual(self.backups(path), [])

    def test_damaged_table_page_is_found_at_start(self):
        """Başlık ve şema sağlam, yalnız veri sayfası bozuk: açılış değil ilk okuma düşerdi."""
        tables = {"events.sqlite3": "events", "authorization.sqlite3": "task_scopes", "kde-undo.db": "kde_changes",
                  "operational-memory.db": "operational_lessons", "task-context.db": "task_contexts",
                  "learning.sqlite3": "learned_lessons", "openai-api-usage.sqlite3": "calls"}
        for name, table in tables.items():
            with self.subTest(name):
                path = self.dir / name
                getattr(STORES[name](path), "close", lambda: None)()
                with sqlite3.connect(path) as conn:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    page = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0]
                    size = conn.execute("PRAGMA page_size").fetchone()[0]
                conn.close()
                data = bytearray(path.read_bytes())
                data[(page - 1) * size:page * size] = b"\xa5" * size
                path.write_bytes(data)
                getattr(STORES[name](path), "close", lambda: None)()
                (backup,) = self.backups(path)
                self.assertEqual(backup.read_bytes(), bytes(data))
                with sqlite3.connect(path) as conn:
                    self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)
                conn.close()

    def test_damaged_search_index_loses_nothing(self):
        """Dizin tablonun kopyasıdır: yalnız o bozuksa bütün dersler kalır ve öğrenme kapatılmaz."""
        def index_page(conn):
            return conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'idx_learned_lessons_updated'").fetchone()[0]

        def key_page(conn):
            return conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'sqlite_autoindex_learned_lessons_1'").fetchone()[0]

        def fts_page(conn):
            return conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'learned_lessons_fts_word_data'").fetchone()[0]

        def fts_content(conn):
            conn.execute("UPDATE learned_lessons_fts_word_data SET block = x'00' WHERE id > 10")

        for damage in (index_page, key_page, fts_page, fts_content):
            with self.subTest(damage.__name__):
                folder = self.dir / damage.__name__
                folder.mkdir()
                path = folder / "learning.sqlite3"
                store = LearningStore(path)
                for key in ("dolphin", "firefox", "steam"):
                    store.upsert_lesson(kind="working_method", scope_key=key, title_tr=f"{key} yöntemi",
                                        lesson_tr=f"{key} uygulamasında önce ağaç görünümünü kullan")
                before = [dict(r) for r in store._conn.execute("SELECT rowid AS sira, * FROM learned_lessons ORDER BY id")]
                store.close()
                with sqlite3.connect(path) as conn:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    page = damage(conn)
                conn.close()
                if page:
                    data = bytearray(path.read_bytes())
                    data[(page - 1) * 4096:page * 4096] = b"\xff" * 4096
                    path.write_bytes(data)
                store = LearningStore(path)
                self.assertEqual([dict(r) for r in store._conn.execute("SELECT rowid AS sira, * FROM learned_lessons ORDER BY id")], before)
                self.assertTrue(store.get_settings()["enabled"])
                self.assertFalse(store.recovered_at)
                hits = store._conn.execute("SELECT COUNT(*) FROM learned_lessons_fts_word WHERE learned_lessons_fts_word MATCH 'firefox'")
                self.assertEqual(hits.fetchone()[0], 1)
                self.assertEqual(store._conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                store.close()
                self.assertEqual(len(self.backups(path)), 1)
                from yaver_linux.db_recovery import take_notices
                (notice,) = take_notices(folder)
                self.assertIn("tamamı kurtarıldı", notice)
                self.assertNotIn("kapalı", notice)

    def _broken_index(self, rows: int = 400) -> tuple[Path, bytes]:
        path = self.dir / "x.db"
        with sqlite3.connect(path) as conn:
            conn.execute("CREATE TABLE t(a)")
            conn.execute("CREATE INDEX i ON t(a)")
            conn.executemany("INSERT INTO t VALUES (?)", [(f"satır {n}",) for n in range(rows)])
            page = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'i'").fetchone()[0]
        conn.close()
        data = bytearray(path.read_bytes())
        data[(page - 1) * 4096:page * 4096] = b"\xff" * 4096
        path.write_bytes(data)
        return path, bytes(data)

    def _open_rows(self, path: Path) -> int:
        from yaver_linux.db_recovery import open_or_recover

        def opener():
            with sqlite3.connect(path, timeout=0.1) as conn:
                conn.execute("CREATE TABLE IF NOT EXISTS t(a)")
                rows = conn.execute("SELECT COUNT(*) FROM t NOT INDEXED").fetchone()[0]
            conn.close()
            return rows

        return open_or_recover(path, opener, "Deneme")

    def test_full_disk_or_lock_during_rebuild_leaves_the_file_alone(self):
        from yaver_linux import db_recovery
        path, data = self._broken_index()
        for code in (sqlite3.SQLITE_FULL, sqlite3.SQLITE_BUSY, sqlite3.SQLITE_IOERR):
            with self.subTest(code):
                error = sqlite3.OperationalError("geçici")
                error.sqlite_errorcode = code
                with mock.patch.object(db_recovery, "_copy_rows", side_effect=error):
                    self.assertEqual(self._open_rows(path), 400)
                self.assertEqual((path.read_bytes(), self.backups(path), path.stat().st_nlink), (data, [], 1))
        with mock.patch.object(db_recovery.os, "replace", side_effect=OSError(errno.ENOSPC, "yer yok")):
            self.assertEqual(self._open_rows(path), 400)
        self.assertEqual((path.read_bytes(), self.backups(path), path.stat().st_nlink), (data, [], 1))
        self.assertEqual(self._open_rows(path), 400)  # engel kalkınca dizin yeniden kurulur
        self.assertEqual(len(self.backups(path)), 1)

    def test_cut_error_list_is_not_trusted(self):
        """Hata listesi sınırda kesildiyse tablonun da bozuk olmadığı bilinemez."""
        from yaver_linux import db_recovery
        path, _ = self._broken_index()
        self.assertTrue(db_recovery._damage(path).only_indexes)
        with mock.patch.object(db_recovery, "_MAX_CHECK_LINES", 1):
            self.assertFalse(db_recovery._damage(path).only_indexes)

    def test_table_damage_behind_a_cut_error_list_is_found(self):
        from yaver_linux import db_recovery
        path, _ = self._broken_index()
        with sqlite3.connect(path) as conn:
            table = conn.execute("SELECT tbl_name FROM sqlite_master WHERE name = 'i'").fetchone()[0]
            page = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0]
        conn.close()
        with open(path, "r+b") as f:
            f.seek((page - 1) * 4096)
            f.write(b"\xff" * 4096)
        with mock.patch.object(db_recovery, "_MAX_CHECK_LINES", 1):
            self.assertFalse(db_recovery._damage(path).only_indexes)

    def test_rebuild_keeps_every_kind_of_row(self):
        from yaver_linux.db_recovery import _rebuild
        path, fresh = self.dir / "x.db", self.dir / "yeni.db"
        with sqlite3.connect(path) as conn:
            conn.executescript("""
                PRAGMA user_version = 7;
                CREATE TABLE "a b"(id INTEGER PRIMARY KEY AUTOINCREMENT, v, u TEXT UNIQUE, g AS (v || '!') STORED);
                CREATE TABLE w(k TEXT PRIMARY KEY, v) WITHOUT ROWID;
                CREATE TABLE r(v);
                CREATE INDEX i ON r(v);
                CREATE TABLE log(n);
                CREATE TRIGGER t AFTER INSERT ON r BEGIN INSERT INTO log VALUES (new.v); END;
                CREATE VIEW gor AS SELECT v FROM r;
                INSERT INTO "a b"(id, v, u) VALUES (5, 'ş', 'x'), (9, NULL, 'y');
                DELETE FROM "a b" WHERE id = 9;
                INSERT INTO w VALUES ('k', x'00ff');
                INSERT INTO r(rowid, v) VALUES (40, 1.5), (41, 'iki');
            """)
        conn.close()
        self.assertTrue(_rebuild(path, fresh))
        dump = lambda p: [sqlite3.connect(p).execute(q).fetchall() for q in (
            'SELECT * FROM "a b"', "SELECT * FROM w", "SELECT rowid, * FROM r", "SELECT * FROM log", "SELECT * FROM gor",
            "SELECT * FROM sqlite_sequence", "PRAGMA user_version", "SELECT type, name, sql FROM sqlite_master ORDER BY name")]
        self.assertEqual(dump(fresh), dump(path))

    def test_constraint_violation_is_not_corruption(self):
        from yaver_linux.db_recovery import _damage
        path = self.dir / "x.db"
        with sqlite3.connect(path) as conn:
            conn.execute("CREATE TABLE t(a)")
            conn.execute("INSERT INTO t VALUES (NULL)")
            conn.execute("PRAGMA writable_schema=ON")
            conn.execute("UPDATE sqlite_master SET sql = 'CREATE TABLE t(a NOT NULL)'")
        conn.close()
        with sqlite3.connect(path) as conn:
            self.assertIn("NULL value", conn.execute("PRAGMA quick_check").fetchone()[0])
        conn.close()
        self.assertIsNone(_damage(path))

    def test_emptied_file_is_recovered_but_a_new_one_is_not(self):
        for name, build in STORES.items():
            with self.subTest(name):
                path = self.dir / name
                path.touch()
                getattr(build(path), "close", lambda: None)()
                self.assertEqual(self.backups(path), [])
                path.write_bytes(b"")
                for side in ("-wal", "-shm"):
                    Path(f"{path}{side}").unlink(missing_ok=True)
                os.utime(path, ((4_000_000_000, 4_000_000_000) if name.startswith("e") else (1_700_000_000, 1_700_000_000)))
                getattr(build(path), "close", lambda: None)()
                self.assertEqual(len(self.backups(path)), 1)

    def test_interrupted_recovery_is_completed(self):
        """Elektrik, yedek adı verildikten sonra ve değişimden önce giderse sonraki açılış işi bitirir."""
        from yaver_linux import db_recovery
        for name, build in STORES.items():
            with self.subTest(name):
                path = self.junk(name)
                Path(f"{path}-journal").write_bytes(b"eski gunluk")
                with mock.patch.object(db_recovery.os, "replace", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                    build(path)
                self.assertEqual(path.stat().st_nlink, 2)
                getattr(build(path), "close", lambda: None)()
                self.assertEqual(path.stat().st_nlink, 1)
                (backup,) = [p for p in self.backups(path) if not p.name.endswith("-journal")]
                self.assertEqual(backup.read_bytes(), JUNK)

    def test_foreign_hard_link_is_left_alone(self):
        path = self.junk("openai-api-usage.sqlite3")
        other = self.dir / "kullanicinin-adi"
        os.link(path, other)
        with self.assertRaises(sqlite3.DatabaseError):
            OpenAIUsageStore(path)
        self.assertEqual((path.read_bytes(), other.read_bytes()), (JUNK, JUNK))

    def test_deleting_the_records_deletes_their_broken_copy(self):
        lessons = OperationalMemoryStore(self.junk("operational-memory.db"))
        lessons.clear()
        self.assertEqual(self.backups(lessons.db_path), [])
        contexts = TaskContextStore(self.junk("task-context.db"))
        contexts.clear_all()
        self.assertEqual(self.backups(contexts.db_path), [])

    def test_symlink_is_never_replaced(self):
        target = self.junk("hedef.db")
        link = self.dir / "operational-memory.db"
        link.symlink_to(target)
        with self.assertRaises(sqlite3.DatabaseError):
            OperationalMemoryStore(link)
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_bytes(), JUNK)

    def test_full_disk_leaves_the_broken_file_in_place(self):
        from yaver_linux import db_recovery
        path = self.junk("operational-memory.db")
        real = os.open

        def full(p, flags, *a, **k):
            if str(p).endswith(".yeni"):
                raise OSError(errno.ENOSPC, "Aygıtta yer kalmadı")
            return real(p, flags, *a, **k)

        with mock.patch.object(db_recovery.os, "open", full), self.assertRaises(OSError):
            OperationalMemoryStore(path)
        self.assertEqual(path.read_bytes(), JUNK)
        self.assertEqual(self.backups(path), [])

    def test_two_processes_make_one_backup(self):
        path = self.junk("operational-memory.db")
        code = ("import sys; from pathlib import Path; from yaver_linux.agent.operational_memory import OperationalMemoryStore as S;"
                "s = S(Path(sys.argv[1])); print(s.record_lesson(kind='capability', scope_key='a' + sys.argv[2], summary_tr='deneme'))")
        procs = [subprocess.Popen([sys.executable, "-c", code, str(path), str(i)], stderr=subprocess.PIPE) for i in range(3)]
        for proc in procs:
            _, err = proc.communicate(timeout=60)
            self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(len(self.backups(path)), 1)

    def test_write_log_is_used_before_giving_up(self):
        """Sağlam yazma günlüğü bozuk dosyayı onarabiliyorsa onarır; onaramıyorsa içindeki kayıt yedekte kalır."""
        for rows, healed in ((3, True), (900, False)):
            with self.subTest(rows=rows):
                folder = self.dir / str(rows)
                folder.mkdir()
                source, path = folder / "kaynak.db", folder / "operational-memory.db"
                conn = sqlite3.connect(source)
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA wal_autocheckpoint=0")
                conn.execute("CREATE TABLE eski(x)")
                conn.executemany("INSERT INTO eski VALUES (?)", [("v" * 50,)] * rows)
                conn.commit()
                if not healed:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.execute("INSERT INTO eski VALUES ('YENIKAYIT')")
                conn.commit()
                for suffix in ("", "-wal"):
                    Path(f"{path}{suffix}").write_bytes(Path(f"{source}{suffix}").read_bytes())
                conn.close()
                path.write_bytes(JUNK)
                OperationalMemoryStore(path)
                if healed:
                    self.assertEqual(self.backups(path), [])
                    with sqlite3.connect(path) as conn:
                        self.assertEqual(conn.execute("SELECT COUNT(*) FROM eski").fetchone()[0], rows + 1)
                    conn.close()
                else:
                    (backup,) = self.backups(path)
                    self.assertIn(b"YENIKAYIT", backup.read_bytes())

    def test_user_is_told_once_and_clearing_events_removes_the_copy(self):
        from yaver_linux.db_recovery import take_notices
        store = EventStore(self.junk("events.sqlite3").parent)
        (notice,) = take_notices(self.dir)
        self.assertIn("Sistem olayları kaydı", notice)
        self.assertIn("silinmedi", notice)
        self.assertEqual(take_notices(self.dir), [])
        store.clear()
        store.close()
        self.assertEqual(self.backups(self.dir / "events.sqlite3"), [])


class LostProtectionTests(Temp):
    """Kayıp bilgi hiçbir korumayı sessizce gevşetmez."""

    def test_unknown_conversation_asks_until_a_new_task(self):
        engine = AuthorizationEngine(db_path=self.junk("authorization.sqlite3"))
        scope = engine.begin_task_scope(conversation_id="eski", user_query="buna raporu da ekle", mode=Mode.ROOT, is_followup=True)
        self.assertTrue(scope.tainted)
        self.assertIn("önceki sınırları bilinmiyor", scope.taint_reason)
        self.assertTrue(engine.store.limits_lost("hic-gorulmemis"))
        fresh = engine.begin_task_scope(conversation_id="eski", user_query="Belgeler klasörünü listele", mode=Mode.ROOT, is_followup=False)
        self.assertFalse(fresh.tainted)
        reopened = AuthorizationEngine(db_path=self.dir / "authorization.sqlite3")
        self.assertTrue(reopened.store.limits_lost("baska-eski"))
        self.assertFalse(reopened.store.limits_lost("eski"))

    def test_mode_switch_and_restart_do_not_lift_the_mark(self):
        """Öneri moduna geçiş kapsamı iptal eder; okunan şüpheli içerik ise sohbette kalır."""
        path = self.dir / "authorization.sqlite3"
        for name, prepare in (("okunan içerik", lambda e: e.mark_tainted("s", "sayfa talimat veriyor")),):
            engine = AuthorizationEngine(db_path=path)
            engine.begin_task_scope(conversation_id="s", user_query="sayfayı özetle", mode=Mode.ROOT, is_followup=False)
            prepare(engine)
            engine.revoke_elevated_grants("mode_downgrade")
            for again in (engine, AuthorizationEngine(db_path=path)):
                self.assertTrue(again.conversation_taint("s"), name)
                self.assertTrue(again.begin_task_scope(conversation_id="s", user_query="devam et", mode=Mode.ROOT, is_followup=True).tainted)
                again.revoke_elevated_grants("mode_downgrade")
            fresh = again.begin_task_scope(conversation_id="s", user_query="Belgeler klasörünü listele", mode=Mode.ROOT, is_followup=False)
            self.assertFalse(fresh.tainted)
            self.assertEqual(AuthorizationEngine(db_path=path).conversation_taint("s"), "")

    def test_lost_limits_survive_a_mode_switch(self):
        path = self.junk("authorization.sqlite3")
        engine = AuthorizationEngine(db_path=path)
        engine.begin_task_scope(conversation_id="s", user_query="devam et", mode=Mode.ROOT, is_followup=True)
        engine.revoke_elevated_grants("mode_downgrade")
        for again in (engine, AuthorizationEngine(db_path=path)):
            self.assertIn("önceki sınırları bilinmiyor", again.conversation_taint("s"))

    def test_new_task_in_advice_mode_counts_as_new(self):
        engine = AuthorizationEngine(db_path=self.junk("authorization.sqlite3"))
        engine.begin_task_scope(conversation_id="yeni", user_query="hava nasıl", mode=Mode.ADVICE, is_followup=False)
        self.assertEqual(engine.conversation_taint("yeni"), "")
        engine.mark_tainted("yeni", "sayfa talimat veriyor")
        self.assertTrue(engine.conversation_taint("yeni"))

    def test_healthy_store_does_not_ask_more(self):
        engine = AuthorizationEngine(db_path=self.dir / "authorization.sqlite3")
        self.assertFalse(engine.store.limits_lost("herhangi"))
        self.assertFalse(engine.begin_task_scope(conversation_id="a", user_query="buna raporu da ekle", mode=Mode.ROOT, is_followup=True).tainted)

    def test_paid_calls_stop_until_budget_is_saved_again(self):
        path = self.junk("openai-api-usage.sqlite3")
        store = OpenAIUsageStore(path)
        self.assertTrue(store.summary(5.0)["budget_exceeded"])
        self.assertTrue(OpenAIUsageStore(path).summary(5.0)["budget_exceeded"])
        other = OpenAIUsageStore(path)
        store.accept_unknown_spend()
        self.assertFalse(other.summary(5.0)["budget_exceeded"])
        self.assertFalse(store.summary(5.0)["budget_exceeded"])
        self.assertFalse(OpenAIUsageStore(path).summary(5.0)["budget_exceeded"])

    def test_switched_off_learning_stays_off(self):
        store = LearningStore(self.junk("learning.sqlite3"))
        self.assertFalse(store.get_settings()["enabled"])
        prefs = Preferences(self.dir / "profil")
        prefs.set(learningAutoEnabled=False)
        bridge = LearningCenterBridge(store, preferences=prefs, workload_getter=lambda: ("idle", 5.0, 20.0))
        self.assertFalse(store.get_settings()["enabled"])
        self.assertFalse(bridge.learningAutoEnabled)
        bridge.close()
        store.close()

    def test_recovered_learning_waits_for_the_user(self):
        """Gizlilik Merkezi öğrenmeyi yalnız kaybolan kayıtta kapatır; tercih dosyasındaki "açık" kanıt değildir."""
        prefs = Preferences(self.dir / "profil")
        prefs.set(learningPauseInGames=False)
        store = LearningStore(self.junk("learning.sqlite3"))
        bridge = LearningCenterBridge(store, preferences=prefs, workload_getter=lambda: ("idle", 5.0, 20.0))
        self.assertFalse(store.get_settings()["enabled"])
        self.assertFalse(bridge.learningAutoEnabled)
        self.assertFalse(bridge.learningResourcePrefs["pauseInGames"])
        bridge.close()
        store.close()
        store = LearningStore(self.dir / "learning.sqlite3")
        bridge = LearningCenterBridge(store, preferences=Preferences(self.dir / "profil"), workload_getter=lambda: ("idle", 5.0, 20.0))
        self.assertFalse(store.get_settings()["enabled"])
        self.assertFalse(bridge.learningAutoEnabled)
        bridge.setLearningAutoEnabled(True)
        self.assertTrue(store.get_settings()["enabled"])
        bridge.close()
        store.close()

    def test_budget_message_points_at_a_button_that_exists(self):
        settings = (UI / "SettingsPage.qml").read_text()
        self.assertIn("AccountSettings", settings)
        page = (UI / "AccountSettings.qml").read_text()
        self.assertIn('text: "Harcamayı sıfırdan say"', page)
        self.assertIn("backend.acceptUnknownOpenAiSpend()", page)
        self.assertIn("«Harcamayı sıfırdan say»", (UI.parent / "providers/openai_api.py").read_text())


class ThresholdTests(Temp):
    def setUp(self):
        super().setUp()
        self.guardian = GuardianService(self.dir)
        self.addCleanup(self.guardian.close)

    def hot(self) -> set[str]:
        thr = self.guardian.get_config()["thresholds"]
        return {f["rule_id"] for f in self.guardian.evaluate_snapshot({"temps": {"cpu_c": 90.0}}, thresholds=thr)}

    def test_invalid_values_are_refused_and_warning_survives(self):
        for bad in (math.nan, math.inf, -5, 99999, "abc", None, True):
            with self.subTest(bad), self.assertRaises(ValueError):
                self.guardian.update_config({"thresholds": {"cpu_temp_warn_c": bad}})
        self.assertEqual(self.guardian.get_config()["thresholds"]["cpu_temp_warn_c"], 85.0)
        self.assertIn("cpu_temp_warn", self.hot())

    def test_one_bad_value_saves_nothing(self):
        with self.assertRaises(ValueError):
            self.guardian.update_config({"thresholds": {"disk_used_pct_warn": 70, "cpu_temp_warn_c": math.nan}})
        self.assertEqual(self.guardian.get_config()["thresholds"]["disk_used_pct_warn"], 85.0)

    def test_valid_values_are_saved(self):
        self.guardian.update_config({"thresholds": {"cpu_temp_warn_c": "91.5", "ram_avail_pct_warn": 8}})
        cfg = self.guardian.get_config()
        self.assertEqual((cfg["thresholds"]["cpu_temp_warn_c"], cfg["thresholds"]["ram_avail_pct_warn"]), (91.5, 8.0))
        self.assertNotIn("cpu_temp_warn", self.hot())

    def test_value_saved_by_the_old_version_is_healed(self):
        for old in ("NaN", "99999", "-5"):
            with self.subTest(old):
                with sqlite3.connect(self.guardian.db_path) as conn:
                    conn.execute("INSERT OR REPLACE INTO guardian_config VALUES ('thresholds', ?)",
                                 ('{"cpu_temp_warn_c": %s, "disk_used_pct_warn": 70.0}' % old,))
                    conn.execute("INSERT OR REPLACE INTO guardian_config VALUES ('custom_thresholds', ?)",
                                 (json.dumps(["cpu_temp_warn_c", "disk_used_pct_warn"]),))
                conn.close()
                self.guardian._config_cache = None
                cfg = self.guardian.get_config()
                self.assertEqual((cfg["thresholds"]["cpu_temp_warn_c"], cfg["thresholds"]["disk_used_pct_warn"]), (85.0, 70.0))
                self.assertEqual(cfg["custom_thresholds"], ["disk_used_pct_warn"])
                self.assertIn("cpu_temp_warn", self.hot())

    def test_defaults_are_inside_their_own_ranges(self):
        from yaver_linux.agent.guardian import DEFAULT_GUARDIAN_THRESHOLDS, valid_threshold
        for key, value in DEFAULT_GUARDIAN_THRESHOLDS.items():
            self.assertEqual(valid_threshold(key, value), value, key)

    def test_custom_rule_needs_a_number(self):
        with self.assertRaises(ValueError):
            self.guardian.add_custom_rule(title="x", metric="cpu_temp_c", threshold=math.nan)
        rule = self.guardian.add_custom_rule(title="x", metric="cpu_temp_c", threshold=80)
        self.assertFalse(self.guardian.update_custom_rule(rule["id"], {"threshold": math.nan}))
        self.assertEqual(self.guardian.get_config()["custom_rules"][0]["threshold"], 80.0)

    def test_stored_invalid_rule_is_reported_and_does_not_stop_the_others(self):
        good = self.guardian.add_custom_rule(title="saglam", metric="cpu_temp_c", threshold=80)
        bad = {**good, "id": "bozuk", "title": "bozuk kural", "threshold": math.nan}
        self.guardian._save_config_key("custom_rules", [bad, good]) if hasattr(self.guardian, "_save_config_key") else self._store_rules([bad, good])
        self.guardian._config_cache = None
        hits = self.guardian.evaluate_custom_rules({"cpu_temp_c": 95.0})
        self.assertEqual(len(hits), 1)
        (warning,) = self.guardian.config_warnings()
        self.assertIn("bozuk kural", warning)

    def _store_rules(self, rules):
        with sqlite3.connect(self.guardian.db_path) as conn:
            conn.execute("INSERT OR REPLACE INTO guardian_config VALUES ('custom_rules', ?)", (json.dumps(rules),))
        conn.close()

    def test_old_invalid_threshold_is_reported_once(self):
        with sqlite3.connect(self.guardian.db_path) as conn:
            conn.execute("INSERT OR REPLACE INTO guardian_config VALUES ('thresholds', '{\"cpu_temp_warn_c\": NaN, \"disk_used_pct_warn\": 70.0}')")
        conn.close()
        self.guardian._config_cache = None
        self.assertEqual(len(self.guardian.config_warnings()), 1)
        self.guardian.heal_thresholds()
        self.guardian._config_cache = None
        self.assertEqual(self.guardian.config_warnings(), [])
        thr = self.guardian.get_config()["thresholds"]
        self.assertEqual((thr["cpu_temp_warn_c"], thr["disk_used_pct_warn"]), (85.0, 70.0))

    def test_old_automation_with_invalid_threshold_is_reported(self):
        from yaver_linux.agent.automation import AutomationStore
        store = AutomationStore(self.dir / "gorevler.sqlite3")
        make = lambda title, cond: store.create_task(title=title, task_type="conditional", condition=cond)
        task = make("sıcaklık", {"metric": "cpu_temp_c", "op": ">=", "threshold": 80})
        make("ağ gelince", {"metric": "network_online", "threshold": True})
        make("dosya gelince", {"metric": "file_exists", "path": "/tmp/x", "threshold": "yok"})
        self.assertEqual(store.condition_warnings(), [])
        with sqlite3.connect(store.db_path) as conn:
            conn.execute("UPDATE automation_tasks SET condition_json = '{\"metric\": \"cpu_temp_c\", \"threshold\": NaN}' WHERE id = ?", (task["id"],))
        conn.close()
        (warning,) = store.condition_warnings()
        self.assertIn("sıcaklık", warning)

    def test_healthy_config_has_no_warning(self):
        self.assertEqual(self.guardian.config_warnings(), [])

    def test_automation_condition_needs_a_number(self):
        from yaver_linux.agent.automation import AutomationStore
        from yaver_linux.security import PolicyError
        store = AutomationStore(self.dir / "gorevler.sqlite3")
        make = lambda thr: store.create_task(title="Sıcaklık uyarısı", task_type="conditional",
                                             condition={"metric": "cpu_temp_c", "op": ">=", "threshold": thr})
        for bad in (math.nan, math.inf, "abc"):
            with self.subTest(bad), self.assertRaises(PolicyError):
                make(bad)
        task = make(80)
        with self.assertRaises(PolicyError):
            store.update_task(task["id"], {"condition": {"metric": "cpu_temp_c", "op": ">=", "threshold": math.nan}})
        self.assertEqual(store.get_task(task["id"])["condition"]["threshold"], 80)

    def test_page_does_not_accept_half_numbers(self):
        page = (UI / "HealthSecurityPage.qml").read_text()
        self.assertNotIn("parseFloat(", page)


class LearningSettingsTests(Temp):
    def test_every_switch_on_the_page_is_saved_shown_and_kept(self):
        settings = (UI / "SettingsPage.qml").read_text()
        self.assertIn("LearningPerformanceSettings", settings)
        page = (UI / "LearningPerformanceSettings.qml").read_text()
        names = list(dict.fromkeys(re.findall(r'_updateLearningPerfSetting\("(\w+)"', page)))
        self.assertEqual(len(names), 9)
        prefs = Preferences(self.dir / "profil")
        store = LearningStore(self.dir / "learning.sqlite3")
        bridge = LearningCenterBridge(store, preferences=prefs, workload_getter=lambda: ("idle", 5.0, 20.0))
        wanted = {}
        for name in names:
            self.assertIn(f"prefs.{name}", page)
            old = bridge.learningResourcePrefs[name]
            wanted[name] = 45 if "Days" in name else not old
            bridge.updateLearningPerfSetting(name, wanted[name])
            self.assertEqual(bridge.learningResourcePrefs[name], wanted[name], name)
        bridge.updateLearningPerfSetting("bilinmeyen", True)
        self.assertIn("kaydedilmedi", bridge.statusMessage)
        bridge.close()
        store.close()
        store = LearningStore(self.dir / "learning.sqlite3")
        bridge = LearningCenterBridge(store, preferences=Preferences(self.dir / "profil"), workload_getter=lambda: ("idle", 5.0, 20.0))
        self.assertEqual({n: bridge.learningResourcePrefs[n] for n in names}, wanted)
        bridge.close()
        store.close()


class RefreshButtonTests(unittest.TestCase):
    def test_refresh_is_callable_from_the_page(self):
        from yaver_linux.automation_bridge import AutomationBridge
        meta = AutomationBridge.staticMetaObject
        self.assertGreaterEqual(meta.indexOfSlot("refresh()"), 0)
        for called in set(re.findall(r"backend\.automation\.(\w+)\(", (UI / "AutomationPage.qml").read_text())):
            names = {bytes(meta.method(i).name()).decode() for i in range(meta.methodCount())}
            self.assertIn(called, names)


class _Broker:
    def __init__(self, **fail):
        self.fail, self.calls, self.lock = fail, [], threading.Lock()

    def search(self, query, *, provider, endpoint="", **_):
        with self.lock:
            self.calls.append((provider, endpoint))
        out = self.fail.get(provider)
        if isinstance(out, Exception):
            raise out
        return {"provider": provider, "hits": [] if out == [] else [
            {"url": f"https://ornek.org/{provider}", "title": "Linux çekirdeği sürümü", "snippet": "Linux çekirdeği sürümü"}]}


class SearchOrderTests(unittest.TestCase):
    ALL = dict(braveConfigured=True, serperConfigured=True, exaConfigured=True, tavilyConfigured=True,
               searchEndpoint="https://searx.ornek.org")

    def ask(self, broker, **prefs):
        values = {**self.ALL, **prefs}
        svc = WebResearchToolService(search_broker=broker, preferences_getter=lambda: values,
                                     public_search_fallback=lambda *a, **k: [])
        res = svc.web_search("Linux çekirdeği sürümü")
        return [c[0] for c in broker.calls], res

    MANUAL = dict(searchRoutingMode="manual", searchProviderOrder=["tavily", "brave", "exa", "serper"], searchProvider="tavily")

    def test_saved_order_is_used(self):
        calls, _ = self.ask(_Broker(), **self.MANUAL)
        self.assertEqual(calls, ["tavily"])

    def test_next_provider_in_the_saved_order_is_the_fallback(self):
        calls, _ = self.ask(_Broker(tavily=ValueError("kota doldu"), brave=[]), **self.MANUAL)
        self.assertEqual(calls, ["tavily", "brave", "exa"])

    def test_disabled_or_missing_provider_is_skipped(self):
        calls, _ = self.ask(_Broker(), **self.MANUAL, searchDisabledProviders=["tavily"])
        self.assertEqual(calls, ["brave"])
        calls, _ = self.ask(_Broker(), **{**self.MANUAL, "braveConfigured": False}, searchDisabledProviders=["tavily"])
        self.assertEqual(calls, ["exa"])

    def test_single_choice_does_not_reach_unchosen_providers(self):
        calls, _ = self.ask(_Broker(brave=ValueError("kapalı")), searchRoutingMode="manual", searchProvider="brave",
                            searchDisabledProviders=["tavily"])
        self.assertFalse({"exa", "tavily", "serper"} & set(calls))

    def test_empty_results_do_not_drain_every_quota(self):
        from yaver_linux.agent.web_research import MAX_ORDERED_CALLS
        calls, _ = self.ask(_Broker(tavily=[], brave=[], exa=[], serper=[]), **self.MANUAL)
        paid = [c for c in calls if c != "searxng"]
        self.assertLessEqual(len(paid), MAX_ORDERED_CALLS)

    def test_last_working_provider_is_reached_with_extra_queries(self):
        broker = _Broker(tavily=ValueError("kapalı"), brave=ValueError("kapalı"), exa=ValueError("kapalı"))
        svc = WebResearchToolService(search_broker=broker, preferences_getter=lambda: {**self.ALL, **self.MANUAL},
                                     public_search_fallback=lambda *a, **k: [])
        res = svc.web_search("Linux çekirdeği sürümü", extra_queries=["Linux çekirdeği yenilikleri", "çekirdek sürüm tarihi"])
        self.assertIn("serper", [c[0] for c in broker.calls])
        self.assertTrue(res.get("ok"), res)

    def test_request_limit_stops_the_chain(self):
        from yaver_linux.network.errors import ResearchError
        broker = _Broker(tavily=ResearchError("request_budget", "sınır"))
        self.ask(broker, **self.MANUAL)
        self.assertNotIn("brave", [c[0] for c in broker.calls])

    def test_automatic_mode_follows_the_order_on_the_screen(self):
        from yaver_linux.network.search_order import available_order
        shown = available_order({**self.ALL, "searchRoutingMode": "auto"})
        calls, _ = self.ask(_Broker(), searchRoutingMode="auto")
        self.assertEqual(calls, [shown[0]])
        calls, _ = self.ask(_Broker(**{shown[0]: ValueError("kapalı"), shown[1]: []}), searchRoutingMode="auto")
        self.assertEqual(calls, list(shown[:3]))

    def test_automatic_mode_skips_disabled_providers(self):
        calls, _ = self.ask(_Broker(), searchRoutingMode="auto", searchDisabledProviders=["exa", "serper"])
        self.assertEqual(calls, ["tavily"])

    def test_automatic_mode_without_keys_uses_the_free_server(self):
        calls, _ = self.ask(_Broker(), searchRoutingMode="auto", **{k: False for k in self.ALL if k != "searchEndpoint"})
        self.assertEqual(calls, ["searxng"])

    def test_missing_key_of_the_single_choice_does_not_pick_another_paid_provider(self):
        calls, _ = self.ask(_Broker(), searchRoutingMode="manual", searchProvider="exa", exaConfigured=False)
        self.assertEqual(calls, ["searxng"])

    def test_single_provider_without_a_saved_order_is_unchanged(self):
        calls, _ = self.ask(_Broker(brave=ValueError("kapalı")), searchRoutingMode="manual", searchProvider="brave")
        self.assertEqual(calls[0], "brave")
        self.assertFalse({"exa", "tavily", "serper"} & set(calls))


if __name__ == "__main__":
    unittest.main()

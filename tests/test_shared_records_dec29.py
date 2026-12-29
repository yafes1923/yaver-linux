"""Birden çok Yaver süreci aynı kaydı kullanırken kurtarma: yazıldı denilen hiçbir kayıt kaybolmamalı."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from yaver_linux import db_recovery
from yaver_linux.db_recovery import LiveConnection, connect, connect_readonly, open_or_recover, recovered_at
from yaver_linux.agent import operational_memory, task_context
from yaver_linux.storage import EventStore

SRC = str(Path(__file__).resolve().parents[1] / "src")
COMMON = """
import sys, time, sqlite3
from contextlib import closing
from pathlib import Path
from yaver_linux.db_recovery import LiveConnection, connect, open_or_recover, recovered_at
path, name = Path(sys.argv[1]), sys.argv[2]
def setup(c): c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA synchronous=NORMAL")
def opener():
    c = LiveConnection(path, setup, timeout=10.0)
    c.execute("CREATE TABLE IF NOT EXISTS t(a)"); c.execute("CREATE INDEX IF NOT EXISTS i ON t(a)"); c.commit()
    return c
"""
LIVE = COMMON + """
c = LiveConnection(path, setup, timeout=10.0); print("hazir", flush=True)
n, end, stop = 0, time.monotonic() + 60, path.with_name("dur")
while time.monotonic() < end and not stop.exists():
    try: c.execute("INSERT INTO t VALUES (?)", (f"{name}-{n}",)); c.commit(); print(f"{name}-{n}", flush=True)
    except sqlite3.DatabaseError as e: c.rollback(); print("HATA", type(e).__name__, e, file=sys.stderr)
    n += 1; time.sleep(0.002)
if len(sys.argv) > 3: import os; os._exit(0)
c.close()
"""
SHORT = COMMON + """
print("hazir", flush=True)
n, end, stop = 0, time.monotonic() + 60, path.with_name("dur")
while time.monotonic() < end and not stop.exists():
    try:
        with closing(connect(path)) as c: c.execute("INSERT INTO t VALUES (?)", (f"{name}-{n}",)); c.commit()
        print(f"{name}-{n}", flush=True)
    except sqlite3.DatabaseError as e: print("HATA", type(e).__name__, e, file=sys.stderr)
    n += 1; time.sleep(0.002)
"""
RECOVER = COMMON + """
sys.stdin.readline(); c = open_or_recover(path, opener, "Deneme"); print(c.execute("SELECT COUNT(*) FROM t NOT INDEXED").fetchone()[0], flush=True); c.close()
"""


def break_page(path: str, name: str, which: str) -> None:
    with closing(sqlite3.connect(path)) as conn:
        page = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = ?", (name,)).fetchone()[0]
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    with open(path, "r+b") as f:
        if which != "root":
            f.seek((page - 1) * 4096)
            root = f.read(4096)
            # Ortadaki yaprak: yazan süreçler yalnız baştaki ve sondaki yaprakları değiştirir. Değiştirdikleri sayfayı
            # önbellekten yeniden yazıp bozukluğu kendiliğinden giderirlerdi.
            middle = 0 if which == "first" else 12 + 2 * (int.from_bytes(root[3:5], "big") // 2)
            cell = int.from_bytes(root[middle or 12:(middle or 12) + 2], "big")
            page = int.from_bytes(root[cell:cell + 4], "big")
        f.seek((page - 1) * 4096)
        f.write(b"\xff" * 4096)


class SharedRecordTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "kayit.db"

    def start(self, code: str, *args: str) -> subprocess.Popen:
        proc = subprocess.Popen([sys.executable, "-c", code, str(self.path), *args], env={**os.environ, "PYTHONPATH": SRC},
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (proc.kill() if proc.poll() is None else None, proc.communicate() if not proc.stdout.closed else None))
        return proc

    def create(self, rows: int = 3000) -> None:
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("CREATE TABLE t(a)")
            conn.execute("CREATE INDEX i ON t(a)")
            conn.executemany("INSERT INTO t VALUES (?)", [(f"ilk-{n}",) for n in range(rows)])
            conn.commit()

    def damage(self, what: str, leaf: bool | str = True) -> None:
        """Ağacın kökünü ya da bir yaprağını bozar. Ayrı süreçte: aynı süreçte dosyayı kapatmak SQLite kilitlerini düşürür."""
        code = "import sys; sys.path.insert(0, sys.argv[1]); import test_shared_records_dec29 as t; t.break_page(*sys.argv[2:5])"
        subprocess.run([sys.executable, "-c", code, str(Path(__file__).parent), str(self.path), what, {True: "leaf", False: "root"}.get(leaf, leaf)],
                       env={**os.environ, "PYTHONPATH": SRC}, check=True)

    def rows(self, path: Path) -> set[str]:
        with closing(sqlite3.connect(path)) as conn:
            return {r[0] for r in conn.execute("SELECT a FROM t NOT INDEXED")}

    def recover_while_writing(self, what: str) -> tuple[set[str], set[str]]:
        self.create()
        writers = [self.start(LIVE, "surekli"), self.start(SHORT, "kisa"), self.start(LIVE, "ani", "kapatmadan-cik")]
        for proc in writers:
            self.assertEqual(proc.stdout.readline(), "hazir\n")
        time.sleep(0.5)
        self.damage(what)
        recoverers = [self.start(RECOVER, "a"), self.start(RECOVER, "b")]
        for proc in recoverers:
            proc.stdin.write("\n")
            proc.stdin.flush()
        for proc in recoverers:
            out, err = proc.communicate(timeout=40)
            self.assertEqual(proc.returncode, 0, err)
        time.sleep(1.0)  # yazanlar kurtarmadan sonra da yazsın
        self.path.with_name("dur").touch()
        said = set()
        for proc in writers:
            out, err = proc.communicate(timeout=40)
            self.assertEqual(proc.returncode, 0, err[-400:])
            said |= set(out.split())
        self.assertGreater(len(said), 60)
        backups = [p for p in db_recovery.backups(self.path) if not p.name.endswith(("-wal", "-shm", "-journal"))]
        self.assertEqual(len(backups), 1, "iki kurtaran birbirinin işini tekrarladı")
        return said, self.rows(self.path)

    def test_no_acknowledged_row_is_lost_when_an_index_is_rebuilt(self):
        said, now = self.recover_while_writing("i")
        self.assertEqual(said - now, set())
        self.assertEqual({r for r in now if r.startswith("ilk-")}, {f"ilk-{n}" for n in range(3000)})
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertFalse(recovered_at(self.path))

    def test_rows_written_after_a_table_recovery_reach_the_new_file(self):
        said, now = self.recover_while_writing("t")
        self.assertTrue(recovered_at(self.path))
        for name in ("surekli", "kisa", "ani"):
            numbers = sorted(int(r.split("-")[1]) for r in said if r.startswith(name))
            kept = sorted(int(r.split("-")[1]) for r in now if r.startswith(name))
            self.assertTrue(kept, name)
            # Yeni dosyaya geçtikten sonra arada tek boşluk yok: kurtarmadan sonra eskisine yazılan kayıt olmadı.
            self.assertEqual(kept, [n for n in numbers if n >= kept[0]], name)

    def test_open_connection_moves_to_the_new_file_and_keeps_its_journal(self):
        self.create(50)
        setup = lambda c: c.execute("PRAGMA journal_mode=WAL")
        old = LiveConnection(self.path, setup)
        idle = LiveConnection(self.path, setup)
        self.damage("i", leaf=False)
        new = open_or_recover(self.path, lambda: LiveConnection(self.path, setup), "Deneme")
        new.execute("INSERT INTO t VALUES ('yeni')")
        new.commit()
        idle.close()  # eski dosyanın son bağlantısı: adına göre silseydi yeni kaydın günlüğü giderdi
        self.assertTrue(Path(f"{self.path}-wal").stat().st_size)
        old.execute("INSERT INTO t VALUES ('eski bağlantı')")
        old.commit()
        old.close()
        with closing(connect(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM t WHERE a IN ('yeni', 'eski bağlantı')").fetchone()[0], 2)
        new.close()

    def test_recovery_waits_for_a_running_transaction(self):
        self.create(50)
        writer = LiveConnection(self.path, lambda c: None, check_same_thread=False)
        writer.execute("INSERT INTO t VALUES ('yarım işlem')")
        self.damage("i", leaf=False)
        proc = self.start(RECOVER, "a")
        proc.stdin.write("\n")
        proc.stdin.flush()
        time.sleep(1.0)
        self.assertIsNone(proc.poll())
        self.assertEqual(db_recovery.backups(self.path), [])
        writer.commit()
        out, err = proc.communicate(timeout=20)
        self.assertEqual((proc.returncode, out.strip()), (0, "51"), err)
        writer.close()

    def test_stuck_process_never_costs_data(self):
        self.create(50)
        holder = connect(self.path)
        self.addCleanup(holder.close)
        opener = lambda: self.rows(self.path)
        with mock.patch.object(db_recovery, "_LOCK_WAIT_S", 0.2):
            self.damage("i", leaf=False)
            self.assertEqual(len(open_or_recover(self.path, opener, "Deneme")), 50)
            self.damage("t", leaf=False)
            before = self.path.read_bytes()
            with self.assertRaises(sqlite3.OperationalError):
                open_or_recover(self.path, opener, "Deneme")
        self.assertEqual((self.path.read_bytes(), db_recovery.backups(self.path)), (before, []))

    def test_killed_recovery_releases_the_lock(self):
        self.create(50)
        code = COMMON + "import yaver_linux.db_recovery as r\nwith r._only_user(path): print('hazir', flush=True); time.sleep(60)"
        proc = self.start(code, "a")
        proc.stdout.readline()
        proc.send_signal(signal.SIGKILL)
        proc.wait()
        with closing(connect(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM t").fetchone()[0], 50)

    def test_recovery_killed_at_any_step_is_undone_before_anyone_writes(self):
        """Kurtaran süreç dosya değişiminin her adımında öldürülür; araya giren süreç yazar, sonra kayıt yeniden açılır."""
        kill = COMMON + """
import os, shutil, signal
import yaver_linux.db_recovery as r
step, count = int(sys.argv[3]), 0
def bomb(f):
    def run(*a, **k):
        global count
        count += 1
        if count == step: os.kill(os.getpid(), signal.SIGKILL)
        return f(*a, **k)
    return run
def no_link(*a, **k): raise OSError(95, "Operation not supported")
if sys.argv[4] == "kopya": os.link = no_link
real = r._write_plan
def write_plan(lock, plan):
    if plan is not None:
        for name in ("link", "chmod", "rename", "replace"): setattr(os, name, bomb(getattr(os, name)))
        shutil.copy2 = bomb(shutil.copy2)
    bomb(real)(lock, plan)
r._write_plan = write_plan
open_or_recover(path, opener, "Deneme").close()
print("bitti", flush=True)
"""
        wal_only = "import os, sqlite3, sys\nc = sqlite3.connect(sys.argv[1])\nc.executemany('INSERT INTO t VALUES (?)', [(f'zz-{n}',) for n in range(20)])\nc.commit(); os._exit(0)"
        for mode in ("bag", "kopya"):
            finished = False
            for step in range(1, 12):
                with self.subTest(mode=mode, step=step):
                    for item in self.path.parent.iterdir():
                        item.unlink()
                    self.create(2000)
                    self.damage("i")
                    self.assertEqual(self.start(wal_only).wait(20), 0)
                    proc = self.start(kill, "k", str(step), mode)
                    out, err = proc.communicate(timeout=30)
                    finished = "bitti" in out
                    self.assertEqual(proc.returncode, 0 if finished else -signal.SIGKILL, err)
                    with closing(connect(self.path)) as conn:
                        conn.execute("INSERT INTO t VALUES ('araya giren')")
                        conn.commit()
                    with closing(open_or_recover(self.path, lambda: LiveConnection(self.path, lambda c: None), "Deneme")) as conn:
                        self.assertEqual(conn.execute("SELECT COUNT(*) FROM t NOT INDEXED").fetchone()[0], 2021)
                        self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                    self.assertEqual(db_recovery._lock_path(self.path).stat().st_size, 0)
                    self.assertEqual(self.path.stat().st_nlink, 1)
                    self.assertEqual(sum(not p.name.endswith(("-wal", "-shm")) for p in db_recovery.backups(self.path)), 1)
                if finished:
                    break
            self.assertTrue(finished)
            self.assertGreater(step, 5)

    def test_unlocked_writer_in_a_half_finished_recovery_loses_nothing(self):
        """Kilit almayan biri araya girip yeni bir yazma günlüğü açtıysa eski günlük, kaydıyla birlikte yedekte kalır."""
        self.create(50)
        backup = self.path.with_name(f"{self.path.name}.bozuk-x")
        before = self.path.stat().st_ino
        os.link(self.path, backup)
        Path(f"{backup}-wal").write_bytes(b"eski")
        Path(f"{self.path}-wal").write_bytes(b"yeni")
        db_recovery._lock_path(self.path).write_text(f'{{"yedek": "{backup.name}", "yeni": 1}}')
        with db_recovery._only_user(self.path):
            pass
        self.assertEqual(Path(f"{backup}-wal").read_bytes(), b"eski")
        self.assertEqual(Path(f"{self.path}-wal").read_bytes(), b"yeni")
        self.assertEqual(backup.read_bytes(), self.path.read_bytes())
        self.assertEqual((backup.stat().st_nlink, self.path.stat().st_nlink), (1, 1))
        self.assertEqual(backup.stat().st_ino, before)  # asıl kayıt yeni dosyaya geçti; açık bağlantılar onu izler

    def test_reader_in_a_half_finished_recovery_does_not_divert_the_journal(self):
        """Kurtaran ölür; salt okuyan biri boş bir günlük bırakır. Açık duran süreç de sonrakiler de asıl kayda yazar."""
        kill = COMMON + """
import os, signal
import yaver_linux.db_recovery as r
name, real, count = sys.argv[3], getattr(os, sys.argv[3]), 0
def bomb(*a, **k):
    global count
    count += 1
    if count == int(sys.argv[4]): os.kill(os.getpid(), signal.SIGKILL)
    return real(*a, **k)
setattr(os, name, bomb); open_or_recover(path, opener, "Deneme")
"""
        live = COMMON + """
c = LiveConnection(path, setup)
for part in ("once", "sonra"):
    for n in range(20): c.execute("INSERT INTO t VALUES (?)", (f"{part}-{n}",)); c.commit()
    print(part, flush=True); sys.stdin.readline()
c.close()
"""
        read = "import sqlite3, sys; print(sqlite3.connect(f'file:{sys.argv[1]}?mode=ro', uri=True).execute('SELECT COUNT(*) FROM t NOT INDEXED').fetchone())"
        for call, count in (("rename", 2), ("replace", 1)):  # dizin dosyası taşındı / günlük de taşındı
            with self.subTest(call, count=count):
                for item in self.path.parent.iterdir():
                    item.unlink()
                self.create(2000)
                self.damage("i")
                other = self.start(live, "surekli")
                self.assertEqual(other.stdout.readline(), "once\n")
                self.assertEqual(self.start(kill, "k", call, str(count)).wait(20), -signal.SIGKILL)
                self.start(read).wait(20)
                self.assertTrue(db_recovery._lock_path(self.path).stat().st_size)
                other.stdin.write("\n")
                other.stdin.flush()
                self.assertEqual(other.stdout.readline(), "sonra\n")
                with closing(connect(self.path)) as conn:
                    conn.execute("INSERT INTO t VALUES ('kısa')")
                    conn.commit()
                out, err = other.communicate("\n", timeout=20)
                self.assertEqual(other.returncode, 0, err)
                with closing(open_or_recover(self.path, lambda: LiveConnection(self.path, lambda c: None), "Deneme")) as conn:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM t NOT INDEXED").fetchone()[0], 2041)
                    self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_reader_between_the_moves_leaves_nothing_to_the_new_file(self):
        """Salt okuyan biri dizin dosyası taşındıktan sonra, günlük taşınmadan açılır ve açık kalır."""
        setup = lambda c: c.execute("PRAGMA journal_mode=WAL")
        opener = lambda: LiveConnection(self.path, setup)
        self.create(1500)
        self.damage("i")
        live = "c = LiveConnection(path, setup)\nfor n in range(20): c.execute('INSERT INTO t VALUES (?)', (f'once-{n}',)); c.commit()\n"
        other = self.start(COMMON + live + "print('hazir', flush=True); sys.stdin.readline(); c.execute(\"INSERT INTO t VALUES ('sonra')\"); c.commit(); c.close()", "a")
        self.assertEqual(other.stdout.readline(), "hazir\n")
        read = ("import sqlite3, sys; c = sqlite3.connect(f'file:{sys.argv[1]}?mode=ro', uri=True); "
                "print(c.execute('SELECT COUNT(*) FROM t NOT INDEXED').fetchone()[0], flush=True); sys.stdin.readline()")
        readers, rename = [], os.rename

        def moved(source, target):
            rename(source, target)
            if str(source).endswith("-shm"):
                readers.append(self.start(read))
                self.assertEqual(readers[0].stdout.readline(), "1520\n")

        with mock.patch.object(os, "rename", moved):
            conn = open_or_recover(self.path, opener, "Deneme")
        self.assertEqual(len(readers), 1)
        out, err = other.communicate("\n", timeout=20)
        self.assertEqual(other.returncode, 0, err)
        for _ in range(2):  # okuyucu hâlâ açıkken yeniden açılış da sağlam kaydı kenara almaz
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM t NOT INDEXED").fetchone()[0], 1521)
            conn.close()
            conn = open_or_recover(self.path, opener, "Deneme")
        self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        conn.close()
        readers[0].communicate("\n", timeout=20)

    def test_unlocked_writer_between_the_moves_stops_the_recovery(self):
        self.create(50)
        self.damage("i", leaf=False)
        sync = db_recovery._sync

        def write_then_sync(target):
            if db_recovery.backups(self.path):
                Path(f"{self.path}-wal").write_bytes(b"yabanci")
            sync(target)

        with mock.patch.object(db_recovery, "_sync", write_then_sync):
            self.assertEqual(open_or_recover(self.path, lambda: "eski kayıt", "Deneme"), "eski kayıt")
        self.assertEqual(Path(f"{self.path}-wal").read_bytes(), b"yabanci")
        Path(f"{self.path}-wal").unlink()
        self.assertEqual(self.rows(self.path), {f"ilk-{n}" for n in range(50)})
        self.assertTrue(db_recovery._damage(self.path).only_indexes)  # dosya değişmedi; onarım sonraki açılışa kaldı

    def test_shared_page_behind_a_cut_error_list_is_not_trusted(self):
        """Liste, ağaçlar gezilmeden dolduysa iki tablonun aynı sayfayı kullanmadığı bilinemez."""
        self.create(50)
        text = "*** in database main ***\n" + "\n".join(["Freelist: invalid page number 9"] * db_recovery._MAX_CHECK_LINES)
        for last, trusted in (("Page 7: never used", True), ("Freelist: invalid page number 9", False)):
            conn = mock.Mock()
            conn.execute.side_effect = lambda sql: ([(f"{text}\n{last}",)] if sql == f"PRAGMA quick_check({db_recovery._MAX_CHECK_LINES})"
                                                    else mock.Mock(fetchall=lambda: [("main", "t", "table")]) if "table_list" in sql else [("ok",)])
            self.assertEqual(db_recovery._check_lines(conn)[1], trusted)

    def test_record_is_not_deleted_when_its_backups_cannot_be(self):
        store = EventStore(self.path.parent)
        self.addCleanup(store.close)
        store.add("deneme", "bir")
        with mock.patch("yaver_linux.storage.delete_backups", side_effect=sqlite3.OperationalError("meşgul")), self.assertRaises(sqlite3.OperationalError):
            store.clear()
        self.assertEqual(len(store.recent()), 1)

    def test_deleting_backups_first_finishes_a_half_done_recovery(self):
        self.create(50)
        backup = self.path.with_name(f"{self.path.name}.bozuk-x")
        os.link(self.path, backup)
        Path(f"{backup}-wal").write_bytes(b"")
        db_recovery._lock_path(self.path).write_text(f'{{"yedek": "{backup.name}", "yeni": 1}}')
        db_recovery.delete_backups(self.path)
        self.assertEqual(db_recovery.backups(self.path), [])
        self.assertTrue(Path(f"{self.path}-wal").exists())
        self.assertEqual(self.rows(self.path), {f"ilk-{n}" for n in range(50)})

    def test_plan_that_was_not_fully_written_touches_nothing(self):
        self.create(50)
        other = self.path.with_name("baska.db")
        other.write_bytes(b"x")
        before = self.path.read_bytes()
        own = '"kayit.db.bozuk-'
        for text in ('{"yedek": "kay', "[]", "null", "[" * 3000, f'{{"yedek": {own}x", "yeni": Infinity}}', f'{{"yedek": {own}\\u0000", "yeni": 1}}',
                     f'{{"yedek": {own}{"x" * 900}", "yeni": 1}}', '{"yedek": "baska.db", "yeni": 1}', '{"yedek": "kayit.db.bozuk-/../baska.db", "yeni": 1}'):
            db_recovery._lock_path(self.path).write_text(text)
            with closing(connect(self.path)) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM t").fetchone()[0], 50)
        self.assertEqual((self.path.read_bytes(), other.read_bytes()), (before, b"x"))

    def test_damaged_list_of_free_pages_is_repaired_with_all_rows(self):
        for text, free in ("", 4), ("x" * 3000, 2500):  # ikincisinde denetim listesi "never used" satırlarıyla dolup kesilir
            with self.subTest(free=free):
                for item in self.path.parent.iterdir():
                    item.unlink()
                self.repair_free_pages(text, free)

    def repair_free_pages(self, text: str, free: int) -> None:
        self.create(4000)
        code = f"""
import sqlite3, sys
c = sqlite3.connect(sys.argv[1]); c.execute("UPDATE t SET a = a || '{text}'"); c.execute("DELETE FROM t WHERE rowid <= 3000"); c.commit()
c.execute("PRAGMA wal_checkpoint(TRUNCATE)"); assert c.execute("PRAGMA freelist_count").fetchone()[0] >= {free}; c.close()
with open(sys.argv[1], "r+b") as f:
    f.seek(32); page = int.from_bytes(f.read(4), "big"); f.seek((page - 1) * 4096); f.write(b"\\xff" * 4096)
"""
        self.assertEqual(self.start(code).wait(20), 0)
        with closing(open_or_recover(self.path, lambda: LiveConnection(self.path, lambda c: None), "Deneme")) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM t").fetchone()[0], 1000)
            conn.executemany("INSERT INTO t VALUES (?)", [("yeni" * 9,)] * 3000)
            conn.commit()
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertFalse(recovered_at(self.path))

    def test_failed_statement_does_not_keep_the_lock(self):
        self.create(50)
        live = LiveConnection(self.path, lambda c: None)
        self.addCleanup(live.close)
        live.execute("CREATE UNIQUE INDEX tek ON t(a)")
        with self.assertRaises(sqlite3.IntegrityError):
            live.execute("INSERT INTO t VALUES ('ilk-1')")
        with mock.patch.object(db_recovery, "_LOCK_WAIT_S", 0.0), db_recovery._only_user(self.path):
            pass
        live.execute("INSERT INTO t VALUES ('a')")
        with self.assertRaises(sqlite3.IntegrityError):
            live.execute("INSERT INTO t VALUES ('ilk-1')")
        self.assertTrue(live.in_transaction)  # başarılı yazma, sonraki hata yüzünden geri alınmaz
        live.commit()
        self.assertEqual(live.execute("SELECT COUNT(*) FROM t").fetchone()[0], 51)

    def test_symbolic_link_in_place_of_the_lock_is_explained(self):
        self.create(50)
        os.symlink("/dev/null", db_recovery._lock_path(self.path))
        with self.assertRaisesRegex(OSError, "sembolik bağlantı var"):
            connect(self.path)

    def test_closed_connection_stays_closed_and_unused_record_holds_no_lock(self):
        store = EventStore(self.path.parent)
        store.add("deneme", "bir")
        with mock.patch.object(db_recovery, "_LOCK_WAIT_S", 0.0):
            with db_recovery._only_user(self.path.parent / "events.sqlite3"):
                pass
        store.db.close()
        with self.assertRaises(sqlite3.ProgrammingError):
            store.db.execute("SELECT 1")
        self.assertFalse(Path(f"{self.path.parent}/events.sqlite3-wal").exists())

    def test_reader_and_recovery_wait_for_each_other(self):
        self.create(50)
        reader = connect_readonly(self.path)
        with mock.patch.object(db_recovery, "_LOCK_WAIT_S", 0.0), self.assertRaises(sqlite3.OperationalError):
            with db_recovery._only_user(self.path):
                pass
        reader.close()
        with db_recovery._only_user(self.path):
            errors = []

            def read():
                try:
                    connect_readonly(self.path, timeout=0.1)
                except sqlite3.OperationalError as exc:
                    errors.append(exc.sqlite_errorcode)

            thread = threading.Thread(target=read)
            thread.start()
            thread.join()
        self.assertEqual(errors, [sqlite3.SQLITE_BUSY])
        with closing(connect_readonly(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM t").fetchone()[0], 50)
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("INSERT INTO t VALUES ('x')")
        with self.assertRaises(sqlite3.OperationalError):
            connect_readonly(self.path.with_name("yok.db"))
        self.assertFalse(self.path.with_name("yok.db").exists())

    def test_constant_readers_never_harm_a_record_being_recovered(self):
        """Doktor ve açılış özeti gibi salt okuyanlar aralıksız okurken kayıt art arda bozulup onarılır."""
        code = COMMON + """
from yaver_linux.db_recovery import connect_readonly
print("hazir", flush=True); n = 0
while not path.with_name("dur").exists():
    with closing(connect_readonly(path, timeout=10.0)) as c: c.execute("SELECT COUNT(*) FROM t NOT INDEXED").fetchone(); n += 1
    path.with_name("okundu").touch()
print(n, flush=True)
"""
        self.create(1500)
        others = [self.start(code, "a"), self.start(LIVE, "surekli")]
        for proc in others:
            self.assertEqual(proc.stdout.readline(), "hazir\n")
        for _ in range(12):
            with db_recovery._only_user(self.path):  # bozma sırasında kimse yazmasın
                self.damage("i")
            open_or_recover(self.path, lambda: LiveConnection(self.path, lambda c: None), "Deneme").close()
            # Onarımlar aralıksız dizilirse kilit hep tekelde kalır; gerçekte olduğu gibi okuyucuya sıra gelsin.
            seen, end = self.path.with_name("okundu"), time.monotonic() + 10
            seen.unlink(missing_ok=True)
            while not seen.exists() and time.monotonic() < end:
                time.sleep(0.002)
        self.path.with_name("dur").touch()
        read, err = others[0].communicate(timeout=30)
        self.assertEqual((others[0].returncode, err), (0, ""))
        self.assertGreaterEqual(int(read), 12)
        out, err = others[1].communicate(timeout=30)
        self.assertEqual((others[1].returncode, err), (0, ""))
        self.assertEqual(set(out.split()) - self.rows(self.path), set())
        self.assertFalse(recovered_at(self.path))

    def test_every_reader_of_these_records_uses_the_shared_lock(self):
        """Yeni bir çıplak okuyucu eklenirse düşer. Listedekiler kurtarılmayan başka kayıtları okur."""
        others = {"setup_wizard.py": 1, "network/budget_status.py": 1, "network/budget.py": 1, "network/serper_budget.py": 2,
                  "network/exa_budget.py": 1, "actions/store.py": 1, "learning/store.py": 1, "db_recovery.py": 2,
                  "learning/researcher.py": 1}  # immutable: yan dosya açmaz
        found = {}
        for file in (Path(SRC) / "yaver_linux").rglob("*.py"):
            text = file.read_text(encoding="utf-8")
            if "connect_readonly(" in text and file.name != "db_recovery.py":
                # Çağıranlar hataları yutar; unutulan bir içe aktarma özelliği sessizce kapatırdı.
                self.assertRegex(text, r"(?m)^from \.+db_recovery import .*\bconnect_readonly\b", file.name)
            count = sum("sqlite3.connect(" in line and "mode=ro" in line for line in text.splitlines())
            if count:
                found[file.relative_to(Path(SRC) / "yaver_linux").as_posix()] = count
        self.assertEqual(found, others)

    def test_content_deleted_during_another_recovery_is_not_left_in_a_backup(self):
        store = EventStore(self.path.parent)
        self.addCleanup(store.close)
        store.add("deneme", "gizli")
        real, calls = db_recovery.delete_backups, []

        def delete(path):
            calls.append(real(path))
            if len(calls) == 1:  # tam arada başka bir süreç kaydı kurtarıp yedekledi
                path.with_name(f"{path.name}.bozuk-yeni").write_bytes(b"gizli")
            return calls[-1]

        with mock.patch("yaver_linux.storage.delete_backups", delete):
            store.clear()
        self.assertEqual((calls, db_recovery.backups(self.path.parent / "events.sqlite3")), ([0, 1], []))

    def test_other_records_also_delete_backups_before_and_after(self):
        for module, make, clear in ((operational_memory, operational_memory.OperationalMemoryStore, "clear"),
                                    (task_context, task_context.TaskContextStore, "clear_all")):
            with self.subTest(module.__name__):
                path = self.path.with_name(f"{clear}.db")
                store, real, calls = make(path), db_recovery.delete_backups, []

                def delete(target):
                    calls.append(real(target))
                    if len(calls) == 1:
                        target.with_name(f"{target.name}.bozuk-yeni").write_bytes(b"gizli")
                    return calls[-1]

                with mock.patch.object(module, "delete_backups", delete):
                    getattr(store, clear)()
                self.assertEqual((calls, db_recovery.backups(path)), ([0, 1], []))

    def test_readonly_connections_are_closed(self):
        """Kapatılmayan bağlantı kilidi tutmayı sürdürür. Listedekiler `close()` çağrısını kendileri yapar."""
        others = {"doctor.py", "privacy_center.py", "conversation_search.py", "learning/researcher.py", "learning/store.py"}
        root = Path(SRC) / "yaver_linux"
        found = {file.relative_to(root).as_posix() for file in root.rglob("*.py") if file.name != "db_recovery.py"
                 for line in file.read_text(encoding="utf-8").splitlines()
                 if "connect_readonly(" in line and "closing(connect_readonly(" not in line}
        self.assertEqual(found, others)

    def test_every_writer_of_these_records_uses_the_shared_lock(self):
        """Yeni bir çıplak bağlantı eklenirse düşer: o bağlantı kurtarma sırasında eski dosyaya yazabilir."""
        stores = ("storage.py", "agent/authorization.py", "agent/operational_memory.py", "agent/task_context.py",
                  "agent/kde_personalize.py", "providers/openai_usage.py", "learning/store.py")
        for name in stores:
            text = (Path(SRC) / "yaver_linux" / name).read_text(encoding="utf-8")
            raw = [line.strip() for line in text.splitlines() if "sqlite3.connect(" in line and "mode=ro" not in line]
            self.assertEqual(raw, ["target = sqlite3.connect(str(dest))"] if name == "learning/store.py" else [], name)


if __name__ == "__main__":
    unittest.main()

"""Every record has a limit or a reason, and what is over a limit is moved, never lost."""
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import time
import unittest

from yaver_linux import retention
from yaver_linux.agent.automation import AutomationStore
from yaver_linux.agent.guardian import GuardianService
from yaver_linux.learning.store import LearningStore
from yaver_linux.retention import MOVES, RECORDS, RecordArchive, add_line

SOURCE = Path(retention.__file__).parent
TABLE_RE = re.compile(r"CREATE\s+(?:VIRTUAL\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"']?(\w+)", re.I)
APPEND_RE = re.compile(r"open\([^)\n]*[\"']a\+?b?[\"']|O_APPEND")
DAY = 86400.0


def tables_of(text):
    return {t for t in TABLE_RE.findall(text) if t not in ("if", "IF")}


class TheList(unittest.TestCase):
    def test_every_table_in_the_source_has_a_line(self):
        found = {t: p.name for p in SOURCE.rglob("*.py") for t in tables_of(p.read_text(encoding="utf-8"))}
        self.assertGreater(len(found), 50)
        self.assertEqual({t: f for t, f in found.items() if t not in RECORDS}, {}, "Yeni tabloya retention.RECORDS içinde bir sınır ya da gerekçe yaz.")

    def test_a_new_table_would_be_noticed(self):
        self.assertEqual(tables_of('db.execute("CREATE TABLE IF NOT EXISTS yeni_kayit (id TEXT)")') - set(RECORDS), {"yeni_kayit"})

    def test_every_file_that_only_grows_is_known(self):
        found = {str(p.relative_to(SOURCE)) for p in SOURCE.rglob("*.py") if APPEND_RE.search(p.read_text(encoding="utf-8"))}
        self.assertEqual(found - set(retention.APPENDS) - {"retention.py"}, set(), "Büyüyen dosyayı retention.FILES veya APPENDS içine yaz.")

    def test_the_list_says_the_same_as_the_rules(self):
        self.assertEqual({t for t, (kind, _) in RECORDS.items() if kind == retention.MOVED}, {m.table for m in MOVES})
        self.assertTrue(all(why for _kind, why in RECORDS.values()))


class Moving(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = time.time()
        (self.root / "actions").mkdir()
        self.tasks = AutomationStore(self.root / "actions" / "tasks.sqlite3")
        self.guardian = GuardianService(self.root / "actions")
        self.learning = LearningStore(self.root / "learning" / "learning.sqlite3")
        self.addCleanup(self.learning.close)
        self.archive = RecordArchive(self.root)

    def iso(self, days):
        return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(self.now - days * DAY))

    def db(self, name="actions/tasks.sqlite3"):
        conn = sqlite3.connect(self.root / name)
        self.addCleanup(conn.close)
        return conn

    def rows(self, table, name="actions/tasks.sqlite3"):
        return sorted(self.db(name).execute(f"SELECT * FROM {table}").fetchall(), key=repr)

    def issues(self, n, *, status="resolved", days=60, tag="k", domain="security"):
        with self.db() as conn:
            conn.executemany("INSERT INTO guardian_issues (key, rule_id, domain, severity, title_tr, status, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?)",
                             [(f"{tag}{i:05d}", "r", domain, "low", "ğüş", status, self.iso(days), self.iso(days + i / 1e4)) for i in range(n)])

    def test_only_what_is_over_the_limit_moves_and_all_of_it_comes_back(self):
        self.issues(1120)
        self.issues(40, status="active", days=400, tag="acik")
        self.issues(40, days=5, tag="yeni")
        before = self.rows("guardian_issues")
        self.assertEqual(self.archive.plan(now=self.now), {"guardian_issues": 160})
        self.assertFalse(self.archive.path.exists())  # looking makes nothing
        self.assertEqual(self.archive.sweep(now=self.now), {"guardian_issues": 160})
        left = self.rows("guardian_issues")
        self.assertEqual(len(left), len(before) - 160)
        self.assertEqual(sum(r[0].startswith("acik") for r in left), 40)
        self.assertEqual(sum(r[0].startswith("yeni") for r in left), 40)
        self.assertEqual(self.archive.count(), {"guardian_issues": 160})
        self.assertEqual(self.archive.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.archive.put_back("guardian_issues"), 160)
        self.assertEqual(self.rows("guardian_issues"), before)

    def test_a_login_of_a_living_task_stays(self):
        """Without its row an old login would count as new and start the automation again."""
        made = self.tasks.create_task(title="Açılışta", schedule={"kind": "every_login"}, task_type="recurring",
                                      steps=[{"capability": "reminder.notify", "arguments": {"message": "x"}}])
        with self.db() as conn:
            conn.executemany("INSERT INTO automation_login_events VALUES (?,?,?,0)",
                             [(t, f"e{i}", self.iso(500 + i)) for t in (made["id"], "silinmis") for i in range(30)])
        self.assertEqual(self.archive.sweep(now=self.now), {"automation_login_events": 30})
        self.assertEqual({r[0] for r in self.rows("automation_login_events")}, {made["id"]})
        self.archive.put_back("automation_login_events")
        self.assertEqual(len(self.rows("automation_login_events")), 60)

    def test_upkeep_runs_and_ended_permissions(self):
        for i in range(230):
            self.learning.record_maintenance_run(cadence="daily", status="completed", summary_tr=f"{i}")
        with self.db() as conn:
            conn.executemany("INSERT INTO guardian_permissions (id, app_name, exe_path, scope, grant_type, status, created_at) VALUES (?,?,?,?,?,?,?)",
                             [(f"{s}{i}", "a", "/a", "net", "once", s, self.iso(100 + i)) for s in ("active", "revoked") for i in range(210)])
        newest = self.learning.list_maintenance_runs(limit=5)
        self.assertEqual(self.archive.sweep(now=self.now), {"learning_maintenance_runs": 30, "guardian_permissions": 10})
        self.assertEqual(self.learning.list_maintenance_runs(limit=5), newest)
        self.assertEqual(sum(r[7] == "active" for r in self.rows("guardian_permissions")), 210)

    def test_nothing_leaves_when_the_archive_cannot_be_trusted(self):
        self.issues(1100)
        before = self.rows("guardian_issues")

        def broken(*_a):
            raise OSError("disk dolu")
        self.archive._write = broken
        self.assertEqual(self.archive.sweep(now=self.now), {})
        self.assertEqual(self.rows("guardian_issues"), before)
        real = RecordArchive(self.root)
        real.path.symlink_to(self.root / "baska")
        self.assertEqual(real.sweep(now=self.now), {})
        self.assertEqual(self.rows("guardian_issues"), before)

    def test_a_round_that_was_cut_is_simply_done_again(self):
        self.issues(1100)
        conn = self.db()
        conn.row_factory = sqlite3.Row
        rows = {r["key"]: dict(r) for r in conn.execute("SELECT * FROM guardian_issues ORDER BY last_seen LIMIT 7")}
        self.archive._write("guardian_issues", rows)  # written there, not yet gone from here
        self.assertEqual(self.archive.sweep(now=self.now), {"guardian_issues": 100})
        self.assertEqual(self.archive.count(), {"guardian_issues": 100})

    def test_a_later_record_under_the_same_name_does_not_push_the_first_out(self):
        for title in ("ilk", "ikinci"):
            self.issues(1001)
            with self.db() as conn:
                conn.execute("UPDATE guardian_issues SET title_tr = ? WHERE key = 'k01000'", (title,))
            self.archive.sweep(now=self.now)
            with self.db() as conn:
                conn.execute("DELETE FROM guardian_issues")
        self.assertEqual({r["title_tr"] for r in self.archive.rows("guardian_issues") if r["key"] == "k01000"}, {"ilk", "ikinci"})

    def test_what_a_changed_table_does_not_take_stays_in_the_archive(self):
        self.issues(1010)
        self.archive.sweep(now=self.now)
        with self.db() as conn:
            conn.execute("ALTER TABLE guardian_issues RENAME TO eski")
            conn.execute("CREATE TABLE guardian_issues (key TEXT PRIMARY KEY, status TEXT, last_seen TEXT, yeni TEXT NOT NULL)")
        self.assertEqual(self.archive.put_back("guardian_issues"), 0)
        with self.db() as conn:
            conn.execute("DROP TABLE guardian_issues")
            conn.execute("CREATE TABLE guardian_issues AS SELECT *, '' AS yeni FROM eski WHERE 0")
            conn.execute("CREATE TRIGGER sinir BEFORE INSERT ON guardian_issues WHEN NEW.key < 'k01004' BEGIN SELECT RAISE(ABORT, 'olmaz'); END")
        self.assertEqual(self.archive.put_back("guardian_issues"), 6)
        self.assertEqual(self.archive.count(), {"guardian_issues": 4})

    def test_a_return_that_was_cut_is_done_again_without_doubles(self):
        with self.db() as conn:
            conn.executemany("INSERT INTO automation_login_events VALUES ('silinmis',?,?,0)", [(f"e{i}", self.iso(500 + i)) for i in range(30)])
        before = self.rows("automation_login_events")
        self.archive.sweep(now=self.now)
        kept = self.archive.path.read_bytes()
        self.assertEqual(self.archive.put_back("automation_login_events"), 30)
        self.archive.path.write_bytes(kept)  # the rows are back, the archive did not hear of it any more
        self.assertEqual(self.archive.put_back("automation_login_events"), 0)
        self.assertEqual(self.archive.count(), {})
        self.assertEqual(self.rows("automation_login_events"), before)

    def test_a_permission_that_ended_lately_stays(self):
        with self.db() as conn:
            conn.executemany("INSERT INTO guardian_permissions (id, app_name, exe_path, scope, grant_type, status, created_at, revoked_at) VALUES (?,?,?,?,?,?,?,?)",
                             [(f"r{i}", "a", "/a", "net", "once", "revoked", self.iso(400 + i), self.iso(5)) for i in range(230)])
        self.assertEqual(self.archive.sweep(now=self.now), {})

    def test_no_other_table_is_touched(self):
        self.issues(1100)
        self.learning.record_maintenance_run(cadence="daily", status="completed", summary_tr="x")
        moved = {m.table for m in MOVES}

        def rest():
            out = {}
            for name in ("actions/tasks.sqlite3", "learning/learning.sqlite3"):
                conn = self.db(name)
                for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE '%fts%'").fetchall():
                    if t not in moved:
                        out[t] = conn.execute(f"SELECT * FROM {t}").fetchall()
            return out
        before = rest()
        self.archive.sweep(now=self.now)
        self.assertEqual(rest(), before)

    def test_what_the_owner_clears_goes_from_the_archive_too(self):
        self.issues(1100, domain="security")
        self.issues(1100, domain="health", tag="s", days=61)
        while self.archive.sweep(now=self.now):
            pass
        both = {r["domain"] for r in self.archive.rows("guardian_issues", limit=5000)}
        self.guardian.clear_history("health")
        self.assertEqual({r["domain"] for r in self.archive.rows("guardian_issues", limit=5000)}, both - {"health"})
        self.guardian.clear_history("all")
        self.assertEqual(self.archive.count(), {})

    def test_once_a_day_and_only_in_an_existing_profile(self):
        self.issues(1700)
        self.assertEqual(self.archive.due_sweep(now=self.now), {"guardian_issues": 500})
        self.assertEqual(self.archive.due_sweep(now=self.now + 60), {})
        self.assertEqual(self.archive.due_sweep(now=self.now + DAY + 1), {"guardian_issues": 200})
        with tempfile.TemporaryDirectory() as empty:
            self.assertEqual(RecordArchive(Path(empty)).sweep(), {})
            self.assertEqual(list(Path(empty).iterdir()), [])


class GrowingFiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "learning" / "observation_48h.jsonl"
        self.path.parent.mkdir()
        self.archive = RecordArchive(self.root)

    def test_the_first_and_the_newest_lines_stay(self):
        self.path.write_text("".join(f"{i} ğ\n" for i in range(2500)), encoding="utf-8")
        self.assertEqual(self.archive.sweep(), {"observation_48h.jsonl": 499})
        left = self.path.read_text(encoding="utf-8").splitlines()
        self.assertEqual((left[0], left[1], left[-1], len(left)), ("0 ğ", "500 ğ", "2499 ğ", 2001))
        kept = [x.strip() for part in self.archive.rows("observation_48h.jsonl") for x in part]
        self.assertEqual(sorted([*kept, *left]), sorted(f"{i} ğ" for i in range(2500)))

    def test_a_file_below_its_limit_is_left_alone(self):
        self.path.write_text("".join(f"{i}\n" for i in range(1999)), encoding="utf-8")
        before = self.path.read_bytes()
        self.assertEqual(self.archive._cut(retention.FILES[1]), 0)
        self.assertEqual(self.path.read_bytes(), before)

    def test_two_rounds_and_writers_at_once_lose_and_double_nothing(self):
        self.path.write_text("".join(f"eski{i}\n" for i in range(3000)), encoding="utf-8")

        def write(name):
            for i in range(300):
                add_line(self.path, f"{name}{i}")

        def cut():
            for _ in range(25):
                RecordArchive(self.root).sweep()
        threads = [threading.Thread(target=write, args=(n,)) for n in "ab"] + [threading.Thread(target=cut) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        kept = [x.strip() for part in self.archive.rows("observation_48h.jsonl", limit=9999) for x in part]
        self.assertEqual(sorted([*kept, *self.path.read_text(encoding="utf-8").splitlines()]),
                         sorted([*(f"eski{i}" for i in range(3000)), *(f"{n}{i}" for n in "ab" for i in range(300))]))

    def test_no_line_is_lost_while_others_write(self):
        self.path.write_text("".join(f"eski{i}\n" for i in range(3000)), encoding="utf-8")

        def write(name):
            for i in range(150):
                add_line(self.path, f"{name}{i}")
        writers = [threading.Thread(target=write, args=(n,)) for n in "abc"]
        for w in writers:
            w.start()
        while any(w.is_alive() for w in writers):
            self.archive.sweep()
        for w in writers:
            w.join()
        seen = self.path.read_text(encoding="utf-8").splitlines() + [x.strip() for part in self.archive.rows("observation_48h.jsonl", limit=9999) for x in part]
        self.assertEqual(sorted(seen), sorted([f"eski{i}" for i in range(3000)] + [f"{n}{i}" for n in "abc" for i in range(150)]))


if __name__ == "__main__":
    unittest.main()

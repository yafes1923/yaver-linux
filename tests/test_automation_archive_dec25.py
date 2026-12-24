"""The newest 200 runs of a task stay in the task database; older ones move to an archive, whole and readable."""
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from yaver_linux.agent import automation_archive as A
from yaver_linux.agent.automation import AutomationStore

STEPS = [{"capability": "agent.research_summary", "arguments": {"query": "linux"}}]


class Archive(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.db = Path(self._dir.name) / "tasks.sqlite3"
        self.store = AutomationStore(self.db)
        self.task = self.make_task("Haber")

    def make_task(self, title):
        return self.store.create_task(title=title, steps=STEPS, schedule={"kind": "interval", "interval_seconds": 300})["id"]

    def past(self, n, task=None, status="completed", start=0):
        """n runs from before, written straight into the database as an earlier Yaver would have left them."""
        task = task or self.task
        with sqlite3.connect(self.db) as c:
            for i in range(start, start + n):
                run = f"eski-{task[-4:]}-{i:05}"
                c.execute("INSERT INTO automation_runs(run_id,task_id,status,started_at,summary,result_json,error) VALUES(?,?,?,?,?,?,?)",
                          (run, task, status, f"2026-01-01T{i // 3600:02}:{i // 60 % 60:02}:{i % 60:02}+00:00", f"özet {i}", '{"n": %d}' % i, ""))
                c.execute("INSERT INTO automation_steps(run_id,step_index,step_id,capability,arguments_json,output_json,status)"
                          " VALUES(?,0,'s1','agent.research_summary','{\"query\": \"şöyle\"}','{\"n\": %d}','completed')" % i, (run,))
        c.close()

    def finish_one(self, task=None):
        run = self.store.create_run(task or self.task, STEPS)
        self.store.finish_run(run, status="completed", summary="yeni", result={"ok": True})
        return run

    def rows(self, sql="SELECT COUNT(*) FROM automation_runs"):
        c = sqlite3.connect(self.db)
        try:
            return c.execute(sql).fetchone()[0]
        finally:
            c.close()

    def test_exactly_200_stay_and_the_oldest_move(self):
        self.past(199)
        self.finish_one()
        self.assertEqual((self.rows(), self.store.archive.count()), (200, 0))
        self.assertFalse(self.store.archive.path.exists())  # nobody pays for an archive that is not needed
        self.finish_one()
        self.assertEqual((self.rows(), self.store.archive.count()), (200, 1))
        self.assertEqual(self.store.archive.index()[0][1][-5:], "00000")
        self.assertEqual(self.rows("SELECT COUNT(*) FROM automation_steps"), 200)

    def test_a_moved_run_comes_back_exactly_as_it_was(self):
        self.past(201)
        first = f"eski-{self.task[-4:]}-00000"
        c = sqlite3.connect(self.db)
        c.row_factory = sqlite3.Row
        row = dict(c.execute("SELECT * FROM automation_runs WHERE run_id=?", (first,)).fetchone())
        c.close()
        steps = self.store.get_run_steps(first)
        self.finish_one()
        whole = self.store.archive.get(first)
        self.assertEqual(whole["run"], row)
        self.assertEqual(self.store.get_run_steps(first), steps)
        self.assertEqual(steps[0]["arguments"], {"query": "şöyle"})

    def test_a_long_history_from_before_moves_in_parts_and_nothing_is_lost(self):
        self.past(1000)
        moved = []
        for _ in range(5):
            self.finish_one()
            moved.append(self.store.archive.count())
        self.assertEqual(moved, [200, 400, 600, 800, 805])
        self.assertEqual(self.rows(), 200)
        self.assertEqual(self.store.run_history()["total"], 1005)

    def test_every_run_can_be_paged_through_once_and_in_order(self):
        other = self.make_task("Yedek")
        self.past(450)
        self.past(30, other)
        self.finish_one()
        self.finish_one()
        for task, total in (("", 482), (self.task, 452), (other, 30)):
            seen, offset = [], 0
            while page := self.store.run_history(task_id=task, offset=offset, limit=70)["runs"]:
                seen += page
                offset += len(page)
            self.assertEqual(len(seen), total)
            self.assertEqual(len({r["run_id"] for r in seen}), total)
            self.assertEqual([r["started_at"] for r in seen], sorted((r["started_at"] for r in seen), reverse=True))
        last = self.store.run_history(task_id=self.task, offset=451)["runs"][0]
        self.assertEqual((last["summary"], last["result"], last["archived"], last["task_title"]), ("özet 0", {"n": 0}, True, "Haber"))

    def test_other_tasks_and_open_runs_stay(self):
        other = self.make_task("Yedek")
        self.past(5, status="awaiting_approval")
        self.past(5, status="running", start=5)
        self.past(210, start=10)
        self.past(150, other)
        self.finish_one()
        self.assertEqual(self.rows("SELECT COUNT(*) FROM automation_runs WHERE status IN ('running','awaiting_approval')"), 10)
        self.assertEqual(self.rows(f"SELECT COUNT(*) FROM automation_runs WHERE task_id='{other}'"), 150)

    def test_when_the_archive_cannot_be_written_nothing_is_deleted_and_the_run_is_saved(self):
        self.past(250)
        for problem in (OSError("disk dolu"), sqlite3.OperationalError("disk full")):
            with mock.patch.object(A.AutomationArchive, "_connect", side_effect=problem), self.assertLogs(level="WARNING"):
                run = self.finish_one()
            self.assertEqual(self.rows(f"SELECT status FROM automation_runs WHERE run_id='{run}'"), "completed")
        self.assertEqual(self.rows(), 252)
        self.finish_one()
        self.assertEqual((self.rows(), self.store.archive.count()), (200, 53))

    def test_a_link_in_place_of_the_archive_is_refused(self):
        target = Path(self._dir.name) / "baska"
        target.write_text("dokunma")
        self.store.archive.path.symlink_to(target)
        self.past(201)
        with self.assertLogs(level="WARNING"):
            self.finish_one()
        self.assertEqual((target.read_text(), self.rows()), ("dokunma", 202))

    def test_a_move_cut_after_writing_is_done_again_without_doubles(self):
        self.past(205)
        real = sqlite3.connect(self.db, isolation_level=None)
        real.row_factory = sqlite3.Row

        class Cut:
            """Loses power when the originals are about to go."""
            def execute(self, *a):
                return real.execute(*a)

            def executemany(self, *a):
                raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.store.archive.move_old_runs(Cut(), self.task)
        self.assertEqual((self.rows(), self.store.archive.count()), (205, 5))
        runs = [r["run_id"] for o in (0, 100, 200) for r in self.store.run_history(offset=o, limit=100)["runs"]]
        self.assertEqual((len(runs), len(set(runs))), (205, 205))
        real.close()
        self.finish_one()
        self.assertEqual((self.rows(), self.store.archive.count()), (200, 6))

    def test_two_writers_at_once(self):
        self.past(600)
        others = [AutomationStore(self.db) for _ in range(2)]
        def work(store):
            for _ in range(3):
                store.finish_run(store.create_run(self.task, STEPS), status="completed")
        threads = [threading.Thread(target=work, args=(s,)) for s in others]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual((self.rows(), self.store.archive.count(), self.store.run_history()["total"]), (200, 406, 606))

    def test_only_the_owner_reads_it_and_it_goes_with_its_task(self):
        other = self.make_task("Yedek")
        self.past(205)
        self.past(203, other)
        self.finish_one()
        self.finish_one(other)
        self.assertEqual(stat.S_IMODE(self.store.archive.path.stat().st_mode), 0o600)
        self.store.delete_task(self.task)
        self.assertEqual((self.store.archive.count(self.task), self.store.archive.count(other)), (0, 4))


class Shown(unittest.TestCase):
    def test_the_list_tool_reaches_the_archive(self):
        from yaver_linux.agent.automation import AutomationService
        with tempfile.TemporaryDirectory() as t:
            service = AutomationService(Path(t))
            helper = Archive()
            helper.store, helper.db = service.store, service.store.db_path
            helper.task = helper.make_task("Haber")
            helper.past(230)
            helper.finish_one()
            out = service._cap_list_tasks({"task_id": helper.task, "runs_offset": 220}, None, None)
            self.assertEqual((out["runs_total"], len(out["runs"]), out["runs"][-1]["summary"]), (231, 11, "özet 0"))
            self.assertTrue(out["runs"][-1]["archived"])

    def test_the_history_page_turns_to_the_oldest_run_and_back(self):
        code = (Path(__file__).with_name("automation_archive_page.py"))
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                   PYTHONPATH=str(code.parents[1] / "src") + os.pathsep + str(code.parent))
        out = subprocess.run([sys.executable, str(code)], env=env, capture_output=True, text=True, timeout=100)
        self.assertEqual(out.returncode, 0, out.stderr[-3000:])


if __name__ == "__main__":
    unittest.main()

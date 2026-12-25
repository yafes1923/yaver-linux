"""“Her şeyi sil”: shown first, nothing forgotten, nothing else touched, proven afterwards, and the owner's bans stay (2026-12-25)."""
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from yaver_linux import wipe
from yaver_linux.agent.authorization import AuthorizationEngine
from yaver_linux.agent.automation import AutomationStore
from yaver_linux.agent.guardian import GuardianService
from yaver_linux.learning.store import LearningStore
from yaver_linux.memory_store import MemoryStore
from yaver_linux.retention import RECORDS, RecordArchive

ROOT = Path(__file__).resolve().parents[1]
FOREVER, WORD = "Bluetooth servisine asla dokunma.", "KANARYA-7391"


class WipeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="yaver-sil-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.profile = self.root / "profil"
        for name in ("agent", "actions", "learning", "personal"):
            (self.profile / name).mkdir(parents=True)

    def fill(self, memory=None):
        p = self.profile
        engine = AuthorizationEngine(db_path=p / "agent/authorization.sqlite3")
        engine.owner_said("s", FOREVER)
        engine.owner.hear("s", f"{WORD} bunu yap")
        store = MemoryStore(memory or p / "personal")
        store.configure(True, False, False)
        store.db.execute("INSERT INTO conversations(id,title,updated,archived) VALUES('s',?,?,0)", (WORD, "2026"))
        store.db.commit()
        store.close()
        guardian = GuardianService(p / "actions")
        guardian.set_state("interval_seconds", 1234)
        guardian.set_state("last_scan", {"scanned_at": WORD})
        AutomationStore(p / "actions/tasks.sqlite3").create_task(title=WORD, description=WORD, schedule={"kind": "daily", "time": "08:00"}, task_type="recurring")
        learning = LearningStore(p / "learning/learning.sqlite3")
        learning.close()
        RecordArchive(p)._write("guardian_issues", {"k": {"title": WORD}})
        for name, text in {"rollbacks/rollbacks/t1/manifest.json": WORD, "agent/admin/audit.jsonl": WORD, "agent/browser-view/Cookies": WORD, "quota-wait.json": WORD,
                           "learning/backups/a.sqlite3": WORD, "preferences.json": '{"addressName":"Kaptan"}', "workspace/rapor.md": "rapor", "actions/quarantine/q/dosya": "zararlı",
                           "benim/not.txt": "yabancı"}.items():
            (p / name).parent.mkdir(parents=True, exist_ok=True)
            (p / name).write_text(text)
        return engine

    def bytes_with(self, word):
        return sorted(str(f.relative_to(self.root)) for f in self.root.rglob("*") if f.is_file() and word.encode() in f.read_bytes())

    def test_plan_only_counts(self):
        self.fill()
        before = {f: f.read_bytes() for f in self.profile.rglob("*") if f.is_file() and not f.name.endswith("-shm")}
        plan = wipe.plan(self.profile)
        self.assertEqual({f: f.read_bytes() for f in before}, before)
        self.assertEqual({g["id"] for g in plan["groups"]}, set(wipe.GROUPS) - {"knowledge"})
        self.assertEqual((plan["bans"], plan["unknown"], plan["unread"]), (1, ["benim/not.txt"], []))

    def test_everything_goes_and_the_word_is_in_no_byte(self):
        self.fill()
        self.assertGreater(len(self.bytes_with(WORD)), 7)
        result = wipe.wipe(self.profile)
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.bytes_with(WORD), [])
        self.assertEqual((result["bans"], result["left"], result["unknown"]), (1, [], ["benim/not.txt"]))
        for name in ("workspace/rapor.md", "actions/quarantine/q/dosya", "benim/not.txt", "preferences.json"):
            self.assertTrue((self.profile / name).is_file(), name)
        self.assertFalse((self.profile / "rollbacks").exists())

    def test_what_stays_works_afterwards(self):
        """The ban, the switched-off history and the guardian's interval: a wipe must not quietly turn anything back on."""
        self.fill()
        wipe.wipe(self.profile)
        engine = AuthorizationEngine(db_path=self.profile / "agent/authorization.sqlite3")
        self.assertEqual([b.text for b in engine.owner.standing()], [FOREVER])
        self.assertEqual(engine.owner_ban("admin.manage_service", {"unit": "bluetooth.service", "action": "stop"}, conversation_id="yeni")[0], "hard")
        store = MemoryStore(self.profile / "personal")
        self.addCleanup(store.close)
        self.assertEqual((store.settings()["history"], store.conversations()), (False, []))
        store.configure(True, True, False)
        guardian = GuardianService(self.profile / "actions")
        self.assertEqual((guardian.get_config()["interval_seconds"], guardian.get_state("last_scan")), (1234, None))
        self.assertEqual(AutomationStore(self.profile / "actions/tasks.sqlite3").list_tasks(), [])
        LearningStore(self.profile / "learning/learning.sqlite3").close()

    def test_files_only_when_ticked(self):
        self.fill()
        self.assertTrue(wipe.wipe(self.profile, files_too=True)["ok"])
        self.assertFalse((self.profile / "workspace").exists() or (self.profile / "actions/quarantine").exists())
        self.assertTrue((self.profile / "benim/not.txt").is_file())

    def test_chats_outside_the_profile(self):
        other = self.root / "veri"
        other.mkdir()
        self.fill(memory=other)
        (other / "baska.txt").write_text("başka programın")
        self.assertTrue(wipe.wipe(self.profile, other)["ok"])
        self.assertEqual(self.bytes_with(WORD), [])
        self.assertTrue((other / "baska.txt").is_file())

    def test_links_are_not_followed(self):
        self.fill()
        mine = self.root / "belgelerim"
        mine.mkdir()
        (mine / "tez.txt").write_text("tez")
        (self.profile / "rollbacks/dis").symlink_to(mine)
        (self.profile / "learning/dis.txt").symlink_to(mine / "tez.txt")
        self.assertTrue(wipe.wipe(self.profile)["ok"])
        self.assertEqual((mine / "tez.txt").read_text(), "tez")

    def test_nothing_is_deleted_while_another_process_works_here(self):
        self.fill()
        held = subprocess.Popen([sys.executable, "-c", "import sys,time; f=open(sys.argv[1]); print('x',flush=True); time.sleep(30)", str(self.profile / "quota-wait.json")], stdout=subprocess.PIPE)
        self.addCleanup(held.wait)
        self.addCleanup(held.stdout.close)
        self.addCleanup(held.kill)
        held.stdout.readline()
        with self.assertRaises(wipe.Busy):
            wipe.wipe(self.profile, wait_s=0.5)
        self.assertTrue((self.profile / "quota-wait.json").is_file())
        self.assertTrue((self.profile / "rollbacks").is_dir())

    def test_what_cannot_be_deleted_is_named(self):
        self.fill()
        real = Path.unlink
        with patch.object(Path, "unlink", lambda p, **k: (_ for _ in ()).throw(PermissionError()) if p.name == "audit.jsonl" else real(p, **k)):
            result = wipe.wipe(self.profile)
        self.assertEqual((result["ok"], result["left"]), (False, [{"name": "audit.jsonl", "why": "PermissionError"}]))
        self.assertIn("audit.jsonl", wipe.result_text(result))
        self.assertTrue(wipe.wipe(self.profile)["ok"])

    def test_a_broken_ban_record_is_left_alone_and_named(self):
        self.fill()
        db = self.profile / "agent/authorization.sqlite3"
        for tail in ("-wal", "-shm"):
            db.with_name(db.name + tail).unlink(missing_ok=True)
        db.write_bytes(b"SQLite format 3\x00" + b"\xff" * 5000)
        result = wipe.wipe(self.profile)
        self.assertFalse(result["ok"])
        self.assertTrue(db.is_file())

    def test_the_list_knows_every_name_in_the_source(self):
        """A new database or record file needs a line in wipe.PLACES."""
        names = set()
        for path in (ROOT / "src/yaver_linux").rglob("*.py"):
            names |= set(re.findall(r"/\s*f?[\"']([\w.-]+\.(?:sqlite3|db|jsonl))[\"']", path.read_text(encoding="utf-8")))
        elsewhere = {"portal-captures.jsonl", ".wizard-verify-probe.sqlite3"}  # of the separate control server; written and deleted at once
        known = {n for n in names if any(wipe.group_of(f"{folder}{n}") for folder in ("", "agent/", "actions/", "learning/", "personal/", "agent/admin/"))}
        self.assertEqual(names - known - elsewhere, set())

    def test_rows_that_stay_are_settings_or_the_owners_word(self):
        self.assertEqual(set(wipe.KEEP_ROWS) - set(RECORDS), set())
        with tempfile.TemporaryDirectory() as folder:
            config = GuardianService(Path(folder)).get_config()
        self.assertEqual(set(config) - set(wipe.GUARDIAN_SETTINGS), set())

    def test_nobody_else_can_start_it(self):
        run = subprocess.run([sys.executable, "-m", "yaver_linux.wipe"], capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 2)
        with open(self.root / "emir", "w+") as fh:
            json.dump({"profile": str(self.profile), "memory": "", "files_too": True, "again": []}, fh)
            fh.flush()
            fh.seek(0)
            run = subprocess.run([sys.executable, "-m", "yaver_linux.wipe"], capture_output=True, text=True, timeout=30, pass_fds=(fh.fileno(),), env={**os.environ, wipe.ORDER_FD: str(fh.fileno())})
        self.assertEqual(run.returncode, 2)
        callers = {str(p.relative_to(ROOT / "src/yaver_linux")) for p in (ROOT / "src").rglob("*.py") if re.search(r"wipe import hand_over|wipe_order|confirmWipe|_leave_to_wipe", p.read_text(encoding="utf-8"))}
        self.assertEqual(callers, {"app.py", "controller.py", "feature_bridges.py"})

    def test_background_work_waits_outside(self):
        self.assertFalse(wipe.running(self.profile))
        import fcntl
        with open(self.profile / wipe.LOCK, "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertTrue(wipe.running(self.profile))
            run = subprocess.run([sys.executable, "-m", "yaver_linux", "--run-due-jobs", "--profile", str(self.profile)], capture_output=True, text=True, timeout=60)
            self.assertEqual((run.returncode, list((self.profile / "actions").iterdir())), (0, []))
        self.assertFalse(wipe.running(self.profile))

    def test_the_real_window_from_the_press_to_the_proof(self):
        self.fill()
        run = subprocess.run([sys.executable, str(ROOT / "tests/fixtures/wipe_app.py"), str(self.profile)], capture_output=True, text=True, timeout=90)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr[-3000:])
        first, last = re.search(r"ILK (\d+)", run.stdout), json.loads(re.search(r"ACILDI (.*)", run.stdout)[1])
        self.assertEqual((last["pid"], last["ok"], last["chats"], last["bans"], last["category"]), (int(first[1]), True, 0, [FOREVER], 5), last)
        self.assertEqual(self.bytes_with(WORD), [])

    # --- found by the independent look of 25 December
    def test_a_linked_folder_keeps_even_its_empty_folders(self):
        self.fill()
        outside = self.root / "disarida"
        (outside / "bos").mkdir(parents=True)
        (outside / "browser-view").mkdir()
        (self.profile / "cache").symlink_to(outside)
        wipe.wipe(self.profile, wait_s=1)
        self.assertTrue((outside / "bos").is_dir())
        self.assertTrue((self.profile / "cache").is_symlink())

    def test_a_linked_database_tail_is_not_opened(self):
        self.fill()
        victim = self.root / "baska.txt"
        victim.write_text("dokunma")
        (self.profile / "actions/tasks.sqlite3-journal").symlink_to(victim)
        result = wipe.wipe(self.profile, wait_s=1)
        self.assertEqual(victim.read_text(), "dokunma")
        self.assertTrue(result["ok"], result)

    def test_the_chats_folder_elsewhere_is_waited_for_too(self):
        other = self.root / "hafiza"
        other.mkdir()
        self.fill(memory=other)
        code = f"import sqlite3,time;c=sqlite3.connect({str(other / 'memory.sqlite3')!r});c.execute('SELECT 1 FROM settings').fetchall();print('acik',flush=True);time.sleep(30)"
        with subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True) as holder:
            self.assertEqual(holder.stdout.readline().strip(), "acik")
            try:
                with self.assertRaises(wipe.Busy):
                    wipe.wipe(self.profile, other, wait_s=0.5)
            finally:
                holder.kill()
        self.assertTrue(self.bytes_with(WORD))

    def test_only_the_chats_themselves_go_in_a_folder_elsewhere(self):
        other = self.root / "hafiza"
        (other / "memory.sqlite3-notlarim").mkdir(parents=True)
        (other / "memory.sqlite3-notlarim/a.txt").write_text("benim")
        (other / "memory.sqlite3.yedegim").write_text("benim")
        self.fill(memory=other)
        wipe.plan(self.profile, other)
        self.assertTrue(wipe.wipe(self.profile, other, wait_s=1)["ok"])
        self.assertTrue((other / "memory.sqlite3.yedegim").exists() and (other / "memory.sqlite3-notlarim/a.txt").exists())

    def test_what_could_not_be_deleted_is_never_called_done(self):
        self.fill()
        base = self.profile / "learning/bos.sqlite3"
        with sqlite3.connect(base) as conn:
            conn.execute("CREATE VIRTUAL TABLE ara USING fts5(metin)")
            conn.execute("INSERT INTO ara VALUES(?)", (WORD,))
        conn.close()
        real = Path.unlink
        with patch.object(Path, "unlink", lambda f, missing_ok=False: (_ for _ in ()).throw(PermissionError()) if f == base else real(f, missing_ok=missing_ok)):
            result = wipe.wipe(self.profile, wait_s=1)
        self.assertFalse(result["ok"])
        self.assertIn("bos.sqlite3", [x["name"] for x in result["left"]])

    def test_a_folder_that_cannot_be_read_is_named(self):
        self.fill()
        closed = self.profile / "learning/kapali"
        closed.mkdir()
        (closed / "a.json").write_text(WORD)
        closed.chmod(0)
        self.addCleanup(lambda: closed.exists() and closed.chmod(0o700))
        result = wipe.wipe(self.profile, wait_s=1)
        self.assertFalse(result["ok"])
        self.assertIn("kapali", [x["name"] for x in result["left"]])

    def test_unknown_files_are_named_in_the_result(self):
        self.fill()
        result = wipe.wipe(self.profile, wait_s=1)
        self.assertEqual(result["unknown"], ["benim/not.txt"])
        self.assertIn("benim/not.txt", wipe.result_text(result))


if __name__ == "__main__":
    unittest.main()

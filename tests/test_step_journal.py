"""A task that dies in the middle leaves behind what was done, what is unknown and where it stopped (2026-12-25)."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from yaver_linux.agent import step_journal
from yaver_linux.agent.continuation import build_continuation_context_from_checkpoint
from yaver_linux.agent.step_journal import StepJournal, run_step
from yaver_linux.agent.task_context import TaskContextStore

ROOT = Path(__file__).resolve().parents[1]
GOAL = "Raporu üç bölüm hâlinde yaz ve arşivle."

# Two finished writes, one look, one refusal; the process dies inside the third write, after the file is already there.
DYING = '''
import os, signal, sys, time
from pathlib import Path
from types import SimpleNamespace as N
from yaver_linux.agent.step_journal import StepJournal, run_step
from yaver_linux.agent.task_context import TaskContextStore
db, work = Path(sys.argv[1]), Path(sys.argv[2])
store = TaskContextStore(db)
agent = N(task_context=store, step_journal=StepJournal(store))
store.begin_run("s1", run_id="t1", request=sys.argv[3], mode="root", workspace_root=str(work))
plan = [{"step": "Giriş", "status": "completed"}, {"step": "Gövde", "status": "in_progress"}, {"step": "Arşiv", "status": "pending"}]
def write(p, ctx, h):
    (work / p["path"]).write_text(p["path"])
    if p["path"] == "uc.md":
        print("ortada", flush=True); time.sleep(60)
    return {"ok": True, "summary": p["path"] + " yazıldı."}
def spec(name, title, fn, ro=False): return N(name=name, title_tr=title, handler=fn, read_only=ro)
ctx = {"conversation_id": "s1", "turn_id": "t1", "workspace_root": str(work), "mode": N(value="root")}
for name in ("bir.md", "iki.md"):
    run_step(agent, spec("files.write_text", "Dosya yaz", write), {"path": name}, ctx, None, plan=plan)
run_step(agent, spec("files.read_text", "Dosya oku", lambda p, c, h: {"ok": True, "summary": "bir.md okundu."}, True), {"path": "bir.md"}, ctx, None, plan=plan)
run_step(agent, spec("archive.create", "Arşivle", lambda p, c, h: {"ok": False, "error": "Yer yok."}), {"archive_path": "a.zip"}, ctx, None, plan=plan)
run_step(agent, spec("files.write_text", "Dosya yaz", write), {"path": "uc.md"}, ctx, None, plan=plan)
'''


class StepJournalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="yaver-gunluk-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "task-context.db"

    def agent(self):
        store = TaskContextStore(self.db)
        return SimpleNamespace(task_context=store, step_journal=StepJournal(store))

    def test_the_steps_of_old_chats_do_not_stay_for_ever(self):
        """The context keeps the newest chats; the steps of one that fell out had nobody left to delete them."""
        for n in range(45):
            agent = self.agent()
            agent.step_journal.begin(f"s{n}", turn_id="t", capability="files.read_text")
            agent.step_journal.release()
        agent = self.agent()
        with patch.object(step_journal, "_alive", return_value=True):
            agent.step_journal.recover()
        kept = {row["conversation_id"] for row in agent.step_journal._read("", ())}
        self.assertEqual(kept, {f"s{n}" for n in range(5, 45)})

    def die(self, sig=signal.SIGKILL, goal=GOAL):
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        with subprocess.Popen([sys.executable, "-c", DYING, str(self.db), str(self.root), goal], stdout=subprocess.PIPE, text=True, env=env) as child:
            self.assertEqual(child.stdout.readline().strip(), "ortada")
            child.send_signal(sig)
            child.wait(timeout=10)

    def step(self, agent, name="files.write_text", fn=lambda p, c, h: {"ok": True, "summary": "yazıldı"}, ro=False, turn="t1", cid="s1"):
        return run_step(agent, SimpleNamespace(name=name, title_tr="Dosya yaz", handler=fn, read_only=ro), {"path": str(self.root / "x.md")},
                        {"conversation_id": cid, "turn_id": turn, "workspace_root": str(self.root)}, None)

    def test_killed_in_the_middle(self):
        self.die()
        agent = self.agent()
        (made,) = agent.step_journal.recover()
        cp = agent.task_context.get_checkpoint(made)
        self.assertEqual((cp["goal"], cp["status"], cp["interruption_reason"]), (GOAL, "interrupted", "app_restart"))
        self.assertEqual(cp["completed_steps"], ["Giriş", "bir.md yazıldı.", "iki.md yazıldı."])
        self.assertIn("sonucu bilinmiyor", cp["pending_steps"][0])
        self.assertIn("uc.md", cp["pending_steps"][0])
        self.assertEqual(cp["pending_steps"][1:], ["Gövde", "Arşiv"])
        self.assertEqual([Path(s["target"]).name for s in cp["completed_side_effects"]], ["bir.md", "iki.md"])
        self.assertEqual([m["method"] for m in cp["failed_methods"]], ["archive.create"])
        self.assertNotIn("uc.md", json.dumps(cp["completed_steps"]))
        self.assertEqual(agent.step_journal.steps("s1"), [])

    def test_the_model_is_told_to_check_what_is_unknown(self):
        self.die()
        agent = self.agent()
        cp = agent.task_context.get_checkpoint(agent.step_journal.recover()[0])
        brief = build_continuation_context_from_checkpoint(cp, target_provider="codex")
        self.assertTrue(brief["can_resume"], brief)
        self.assertIn("sonucu bilinmiyor", brief["resume_brief"])
        self.assertIn("ASLA TEKRARLAMA", brief["resume_brief"])

    def test_recovered_once_and_by_one_process(self):
        self.die()
        self.assertEqual(len(self.agent().step_journal.recover()), 1)
        agent = self.agent()
        self.assertEqual(agent.step_journal.recover(), [])
        self.assertEqual(len(agent.task_context.list_resumable_checkpoints()), 1)

    def test_a_living_process_is_left_alone(self):
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        with subprocess.Popen([sys.executable, "-c", DYING, str(self.db), str(self.root), GOAL], stdout=subprocess.PIPE, text=True, env=env) as child:
            child.stdout.readline()
            try:
                agent = self.agent()
                self.assertEqual(agent.step_journal.recover(), [])
                self.assertEqual(len(agent.step_journal.steps("s1")), 5)
            finally:
                child.kill()

    def test_an_ordinary_end_leaves_nothing(self):
        agent = self.agent()
        self.step(agent)
        self.assertEqual(len(agent.step_journal.steps("s1")), 1)
        agent.step_journal.close("s1")
        self.assertEqual(agent.step_journal.steps("s1"), [])

    def test_a_stopped_change_is_in_doubt(self):
        agent = self.agent()
        seen = []
        self.step(agent, fn=lambda p, c, h: seen.extend(agent.step_journal.doubts("s1")) or {"ok": True})
        self.assertIn("sonucu bilinmiyor", seen[0])
        self.assertEqual(agent.step_journal.doubts("s1"), [])
        doc = agent.task_context.save_checkpoint_from_turn("s1", goal=GOAL, status="interrupted", rt_records=[], uncertain_steps=seen)
        self.assertEqual(doc["pending_steps"], seen)

    def test_an_exception_is_a_failure_and_goes_on_up(self):
        agent = self.agent()
        with self.assertRaises(OSError):
            self.step(agent, fn=lambda p, c, h: (_ for _ in ()).throw(OSError("disk")))
        self.assertEqual(agent.step_journal.steps("s1")[0]["state"], "failed")

    def test_a_look_or_two_is_no_unfinished_task(self):
        agent = self.agent()
        agent.task_context.begin_run("s1", run_id="t1", request="Hava nasıl?", mode="root")
        self.step(agent, name="web.search", ro=True)
        agent.step_journal._owner = "x"
        with agent.task_context._connect() as conn:
            conn.execute("UPDATE task_steps SET owner='eski:1:1'")
        self.assertEqual(agent.step_journal.recover(), [])
        self.assertEqual(agent.step_journal.steps("s1"), [])

    def test_the_task_does_not_stop_when_nothing_can_be_noted(self):
        agent = self.agent()
        agent.step_journal.begin = agent.step_journal.end = lambda *a, **k: (_ for _ in ()).throw(OSError("dolu"))
        self.assertTrue(self.step(agent)["ok"])

    def test_a_database_error_does_not_lock_up_and_the_next_step_is_noted(self):
        agent = self.agent()
        self.step(agent)
        with agent.task_context._connect() as conn:
            conn.execute("ALTER TABLE task_steps RENAME TO baska")
        self.assertTrue(self.step(agent)["ok"])
        with agent.task_context._connect() as conn:
            conn.execute("ALTER TABLE baska RENAME TO task_steps")
        self.step(agent)
        self.assertEqual([s["state"] for s in agent.step_journal.steps("s1")], ["done", "done"])

    def test_a_long_answer_costs_nothing(self):
        agent = self.agent()
        started = time.monotonic()
        for _ in range(10):
            self.step(agent, fn=lambda p, c, h: {"ok": True, "summary": "satır metni " * 40000}, ro=True)
        self.assertLess((time.monotonic() - started) / 10, 0.1)

    def test_deleting_a_chat_deletes_its_steps(self):
        agent = self.agent()
        self.step(agent, cid="s1")
        self.step(agent, cid="s2")
        agent.task_context.delete_conversation("s1")
        self.assertEqual((len(agent.step_journal.steps("s1")), len(agent.step_journal.steps("s2"))), (0, 1))
        agent.task_context.clear_all()
        self.assertEqual(agent.step_journal.steps("s2"), [])

    def test_secrets_are_not_kept(self):
        agent = self.agent()
        self.step(agent, fn=lambda p, c, h: {"ok": True, "summary": "api_key=" + "sk-" + "abcdefghijklmnopqrstuvwxyz123456 yazıldı"})
        self.assertNotIn(b"sk-" + b"abcdefghijklmnop", b"".join(f.read_bytes() for f in self.root.glob("task-context.db*")))

    def test_cost_of_a_step(self):
        agent = self.agent()
        started = time.monotonic()
        for _ in range(20):
            self.step(agent)
        each = (time.monotonic() - started) / 20 * 1000
        print(f"\nadım başına {each:.1f} ms")
        self.assertLess(each, 250)


class AfterTheRestartTests(unittest.TestCase):
    """The real controller and the real tool server, no model."""

    def setUp(self):
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory(prefix="yaver-gunluk-", ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "profil").mkdir()

    def controller(self):
        from yaver_linux.controller import Controller
        c = Controller(self.root / "profil", auto_connect=False, memory_directory=self.root / "hafiza")
        self.addCleanup(c.close)
        return c

    def cut_off(self, cid="s1"):
        first = self.controller()
        db = Path(first._agent.task_context.db_path)
        first.close()
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        with subprocess.Popen([sys.executable, "-c", DYING.replace('"s1"', repr(cid)), str(db), str(self.root), GOAL], stdout=subprocess.PIPE, text=True, env=env) as child:
            self.assertEqual(child.stdout.readline().strip(), "ortada")
            child.kill()

    def test_go_on_after_a_crash(self):
        self.cut_off()
        c = self.controller()
        (cp,) = c._agent.task_context.list_resumable_checkpoints()
        asked = []
        c.resumeTaskCheckpoint = lambda ident="": asked.append(ident) or True
        self.assertTrue(c.sendMessage("devam et"))
        self.assertEqual(asked, [cp["checkpoint_id"]])

    def test_another_chat_with_words_in_it_does_not_take_it_over(self):
        self.cut_off()
        c = self.controller()
        c._messages = [{"role": "user", "text": "Bana bir şiir yaz."}]
        self.assertEqual(c._cut_off_checkpoint(), "")
        c._conversation_id = "s1"
        self.assertTrue(c._cut_off_checkpoint())

    def test_an_old_or_paused_task_is_not_taken_by_itself(self):
        self.cut_off()
        c = self.controller()
        store = c._agent.task_context
        ident = store.list_resumable_checkpoints()[0]["checkpoint_id"]
        store.save_checkpoint("s1", checkpoint_id=ident, status="paused")
        self.assertEqual(c._cut_off_checkpoint(), "")

    def test_the_tool_server_notes_each_step(self):
        from yaver_linux.agent.service import AgentService
        from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
        from yaver_linux.security import Mode
        service = AgentService(runtime_dir=self.root / "rt", workspace_root=self.root)
        server = YaverCoreMcpServer(service)
        self.addCleanup(service.close)
        self.addCleanup(server.close)
        url = server.start()
        server.configure_turn(mode=Mode.ROOT, conversation_id="s9", turn_id="t9", workspace_root=str(self.root),
                              allow_approved_low_medium=True, user_query="not.md dosyasına merhaba yaz")
        from urllib.request import Request, urlopen
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "files_write_text", "arguments": {"path": "not.md", "content": "merhaba"}}}
        request = Request(url, data=json.dumps(body).encode(), method="POST",
                          headers={"Content-Type": "application/json", "Authorization": f"Bearer {server.bearer_token}"})
        result = json.loads(urlopen(request, timeout=15).read())
        self.assertEqual((self.root / "not.md").read_text(), "merhaba", result)
        (step,) = service.step_journal.steps("s9")
        self.assertEqual((step["capability"], step["state"], step["changes"], step["turn_id"]), ("files.write_text", "done", 1, "t9"))
        self.assertEqual(step["targets"], [str(self.root / "not.md")])



if __name__ == "__main__":
    unittest.main()

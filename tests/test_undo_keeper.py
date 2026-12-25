"""Before a change what was there is on the disk; afterwards it comes back, and "it is back" is measured (2026-12-25)."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

from yaver_linux.agent.service import AgentService
from yaver_linux.agent.step_journal import run_step
from yaver_linux.rollback_manager import RollbackManager
from yaver_linux.security import Mode

ROOT = Path(__file__).resolve().parents[1]

DYING = '''
import sys, time
from pathlib import Path
from PySide6.QtCore import QCoreApplication
app = QCoreApplication([])
from yaver_linux.agent.service import AgentService
from yaver_linux.agent.step_journal import run_step
from yaver_linux.security import Mode
profile, work, tool, stage = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
service = AgentService(profile / "agent", workspace_root=work)
spec = service.registry.get(tool)
real = spec.handler
def cut(p, ctx, h):
    if stage == "after": real(p, ctx, h)
    print("ortada", flush=True); time.sleep(60)
object.__setattr__(spec, "handler", cut)
import json
run_step(service, spec, json.loads(sys.argv[5]), {"conversation_id": "s1", "turn_id": "t1", "workspace_root": str(work), "mode": Mode.ROOT}, None)
'''


class UndoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="yaver-geri-", ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.profile, self.work = Path(tmp.name) / "profil", Path(tmp.name) / "is"
        self.profile.mkdir()
        self.work.mkdir()
        self.service = self.start()

    def start(self):
        service = AgentService(self.profile / "agent", workspace_root=self.work)
        self.addCleanup(service.close)
        return service

    def run_tool(self, name, _service=None, **params):
        service = _service or self.service
        ctx = {"conversation_id": "s1", "turn_id": "t1", "workspace_root": str(self.work), "mode": Mode.ROOT}
        return run_step(service, service.registry.get(name), params, ctx, SimpleNamespace(cancelled=False, cancel_event=None))

    def entries(self):
        return RollbackManager(self.profile).list_entries()

    def file(self, name, text):
        path = self.work / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text)
        return path

    def test_a_changed_file_comes_back_with_the_button(self):
        path = self.file("a.md", "ilk")
        self.run_tool("files.patch_text", path="a.md", old_text="ilk", new_text="son")
        (entry,) = self.entries()
        self.assertEqual((entry["status"], entry["can_rollback"], entry["tool"], path.read_text()), ("committed", True, "files.patch_text", "son"))
        self.assertTrue(RollbackManager(self.profile).rollback_entry(entry["tx_id"])["ok"])
        self.assertEqual((path.read_text(), self.entries()[0]["status"]), ("ilk", "rolled_back"))

    def test_the_named_way_back_works_and_is_measured(self):
        """For each change: the call the list gives brings the old state back, and only then it is called undone."""
        self.file("a.md", "ilk")
        self.file("b.md", "bee")
        self.file("eski/c.md", "cee")
        (self.work / "yeni").mkdir()
        before = {str(p.relative_to(self.work)): p.read_text() for p in self.work.rglob("*.md")}
        for name, params in (("files.patch_text", {"path": "a.md", "old_text": "ilk", "new_text": "son"}), ("files.write_text", {"path": "yeni.md", "content": "yeni"}),
                             ("files.move", {"source": "eski/c.md", "destination": "yeni"}), ("files.rename", {"source": "b.md", "new_name": "b2.md"}),
                             ("files.trash", {"path": "a.md"})):
            with self.subTest(name):
                done = self.run_tool(name, **params)
                self.assertTrue(done["ok"], done)
                (item, *_) = self.run_tool("files.list_changes")["changes"]
                self.assertIn(item["state"], ("Geri Alınabilir", "Yaver'den geri alınır"))
                way = item["undo_with"]
                back = self.run_tool(way["tool"], **way["args"])
                self.assertTrue(back["ok"], back)
                state = {e["tx_id"]: e["status"] for e in self.entries()}
                self.assertEqual(state[item["id"]], "rolled_back")
                if name == "files.patch_text":
                    self.assertEqual((self.work / "a.md").read_text(), "ilk")
        self.assertEqual({str(p.relative_to(self.work)): p.read_text() for p in self.work.rglob("*.md") if ".jarvis_trash" not in str(p)}, before)

    def test_organize_goes_back_as_a_whole(self):
        for name in ("bir.pdf", "iki.png", "uc.txt"):
            self.file(name, name)
        self.assertEqual(self.run_tool("files.organize", directory=".")["moved"], 3)
        (entry,) = self.entries()
        result = RollbackManager(self.profile).rollback_entry(entry["tx_id"])
        self.assertTrue(result["ok"], result)
        self.assertEqual(sorted(p.name for p in self.work.iterdir() if p.is_file()), ["bir.pdf", "iki.png", "uc.txt"])

    def test_moving_over_a_file_loses_neither(self):
        self.file("a.md", "taşınan")
        self.file("b.md", "ezilen")
        self.run_tool("files.move", source="a.md", destination="b.md", overwrite=True)
        self.assertEqual((self.work / "b.md").read_text(), "taşınan")
        (entry,) = self.entries()
        self.assertTrue(RollbackManager(self.profile).rollback_entry(entry["tx_id"])["ok"])
        self.assertEqual(((self.work / "a.md").read_text(), (self.work / "b.md").read_text()), ("taşınan", "ezilen"))

    def test_nothing_is_written_over_on_the_way_back(self):
        self.file("a.md", "taşınan")
        self.run_tool("files.rename", source="a.md", new_name="b.md")
        self.file("a.md", "sahibinin yeni dosyası")
        (entry,) = self.entries()
        for force in (False, True):
            self.assertFalse(RollbackManager(self.profile).rollback_entry(entry["tx_id"], allow_overwrite_external=force)["ok"])
        self.assertEqual(((self.work / "a.md").read_text(), (self.work / "b.md").read_text()), ("sahibinin yeni dosyası", "taşınan"))

    def test_a_folder_that_became_a_link_is_not_followed(self):
        self.file("kutu/a.md", "taşınan")
        self.run_tool("files.move", source="kutu/a.md", destination="b.md")
        outside = Path(tempfile.mkdtemp(dir=self.profile))
        (self.work / "kutu").rmdir()
        (self.work / "kutu").symlink_to(outside)
        (entry,) = self.entries()
        self.assertFalse(RollbackManager(self.profile).rollback_entry(entry["tx_id"])["ok"])
        self.assertEqual((list(outside.iterdir()), (self.work / "b.md").read_text()), ([], "taşınan"))

    def test_a_later_edit_is_not_lost(self):
        path = self.file("a.md", "ilk")
        self.run_tool("files.patch_text", path="a.md", old_text="ilk", new_text="son")
        path.write_text("sahibi değiştirdi")
        (entry,) = self.entries()
        self.assertEqual((entry["status"], entry["can_rollback"]), ("externally_modified", False))
        self.assertFalse(RollbackManager(self.profile).rollback_entry(entry["tx_id"])["ok"])
        self.assertEqual(path.read_text(), "sahibi değiştirdi")

    def test_what_did_nothing_leaves_no_record(self):
        self.file("a.md", "ilk")
        with self.assertRaises(Exception):
            self.run_tool("files.write_text", path="a.md", content="x")  # exists, no overwrite
        with self.assertRaises(Exception):
            self.run_tool("files.move", source="yok.md", destination="b.md")
        self.run_tool("files.organize", directory=".", dry_run=True)
        self.assertEqual(self.entries(), [])

    def cut(self, tool, stage, **params):
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "QT_QPA_PLATFORM": "offscreen"}
        with subprocess.Popen([sys.executable, "-c", DYING, str(self.profile), str(self.work), tool, stage, json.dumps(params)], stdout=subprocess.PIPE, text=True, env=env) as child:
            self.assertEqual(child.stdout.readline().strip(), "ortada")
            child.send_signal(signal.SIGKILL)

    def test_killed_after_the_change_it_can_still_be_undone(self):
        path = self.file("a.md", "ilk")
        self.cut("files.patch_text", "after", path="a.md", old_text="ilk", new_text="son")
        self.assertEqual((path.read_text(), self.entries()[0]["status"]), ("son", "prepared"))
        self.start()
        (entry,) = self.entries()
        self.assertEqual((entry["status"], entry["can_rollback"], entry["cut_off"]), ("committed", True, True))
        self.assertIn("yarıda", entry["warning_tr"])
        self.assertTrue(RollbackManager(self.profile).rollback_entry(entry["tx_id"])["ok"])
        self.assertEqual(path.read_text(), "ilk")

    def test_killed_before_the_change_nothing_is_offered(self):
        self.file("a.md", "ilk")
        self.cut("files.patch_text", "before", path="a.md", old_text="ilk", new_text="son")
        self.assertEqual(len(self.entries()), 1)
        self.start()
        self.assertEqual(self.entries(), [])

    def test_system_changes_name_their_own_way_back(self):
        spec = self.service.registry.get("admin.manage_service")
        with patch.object(type(spec), "handler", create=True):
            object.__setattr__(spec, "handler", lambda p, c, h: {"ok": True, "verified": True, "op_id": "op-7", "summary": "durduruldu"})
            self.run_tool("admin.manage_service", unit="cups.service", action="stop")
        (entry,) = self.entries()
        self.assertEqual((entry["status"], entry["undo"]), ("elsewhere", {"tool": "admin.rollback", "args": {"op_id": "op-7"}}))
        self.assertIn("cups.service", entry["path_masked"])
        self.assertFalse(RollbackManager(self.profile).rollback_entry(entry["tx_id"])["ok"])
        back = self.service.registry.get("admin.rollback")
        for verified, state in ((False, "elsewhere"), (True, "rolled_back")):
            object.__setattr__(back, "handler", lambda p, c, h, v=verified: {"ok": True, "verified": v})
            self.run_tool("admin.rollback", op_id="op-7")
            self.assertEqual(self.entries()[0]["status"], state)

    def test_no_system_change_without_a_record(self):
        called = []
        object.__setattr__(self.service.registry.get("admin.manage_service"), "handler", lambda p, c, h: called.append(p))
        with patch.object(RollbackManager, "begin_elsewhere", side_effect=OSError("dolu")):
            result = self.run_tool("admin.manage_service", unit="cups.service", action="stop")
        self.assertEqual((result["ok"], called), (False, []))

    def test_a_large_moved_file_that_was_edited_stays_where_it_is(self):
        """Over 64 MB no checksum is kept; the same file on the disk is still not the same content."""
        path = self.file("a.bin", "")
        os.truncate(path, 65 * 1024 * 1024)
        self.run_tool("files.move", source="a.bin", destination="b.bin")
        moved = self.work / "b.bin"
        self.assertTrue(self.entries()[0]["can_rollback"])
        with moved.open("r+b") as fh:
            fh.write(b"sahibi")
        (entry,) = self.entries()
        self.assertFalse(entry["can_rollback"])
        self.assertFalse(RollbackManager(self.profile).rollback_entry(entry["tx_id"])["ok"])
        self.assertTrue(moved.is_file())

    def test_a_file_that_was_there_is_never_called_new(self):
        from yaver_linux.agent import undo_keeper
        path = self.file("a.md", "ilk hâli")
        spec = self.service.registry.get("files.write_text")
        object.__setattr__(spec, "handler", lambda p, c, h: (path.write_text("son"), {"ok": True, "verified": True, "absolute_path": str(path)})[1])
        with patch.object(undo_keeper, "MAX_SNAPSHOT", 4):
            self.run_tool("files.write_text", path="a.md", content="son", overwrite=True)
        self.assertEqual([e for e in self.entries() if e["undo"].get("tool") == "files.trash"], [])

    def test_a_new_name_with_a_path_in_it_is_not_even_looked_at(self):
        self.file("is/a.md", "ilk")
        secret = self.profile / "disarida.txt"
        secret.write_text("sahibin dosyası")
        keeper = self.service.undo_keeper
        for name in (str(secret), "../../profil/disarida.txt", ".gizli"):
            self.assertEqual(keeper.before("files.rename", {"source": "is/a.md", "new_name": name}, title="Ad", root=str(self.work)).entries, [])
        self.assertEqual([p for p in (self.profile / "rollbacks").rglob("*")] if (self.profile / "rollbacks").exists() else [], [])

    def test_only_an_exact_way_back_is_offered(self):
        """"Undo the last one" from an older or half done change would take back a different one."""
        kde = self.service.registry.get("kde.undo_last_change").name.split(".")[0]
        manager = RollbackManager(self.profile)
        way = {"tool": f"{kde}.undo_last_change", "args": {}}
        rows = [manager.begin_elsewhere({"tool": "kde.x", "title_tr": str(n), "path": "", "target": "x", "at_ns": n, "undo": way}) for n in range(4)]
        manager.seal(rows[0], ok=True, op_id="k0")
        manager.seal(rows[1], ok=True, op_id="k1")
        manager.seal(rows[3], ok=True)  # it was already so: nothing was changed, nothing to take back
        offered = lambda: [c["id"] for c in self.run_tool("files.list_changes")["changes"] if "undo_with" in c]
        self.assertEqual(offered(), [rows[1]])
        manager.seal(rows[2], ok=False, cut_off=True)
        self.assertEqual(offered(), [])  # whether the newest one happened is not known, so "the last" is not known either
        lone = manager.begin_elsewhere({"tool": "admin.x", "title_tr": "s", "path": "", "target": "x", "at_ns": 9, "undo": {"tool": "admin.rollback", "args": {}}})
        manager.seal(lone, ok=True)
        self.assertNotIn(lone, offered())

    def test_the_records_do_not_grow_without_end(self):
        from yaver_linux.agent import undo_keeper
        with patch.object(undo_keeper, "MAX_ENTRIES", 5):
            for i in range(9):
                self.run_tool("files.write_text", path=f"{i}.md", content="x")
        self.assertEqual([Path(e["path_masked"]).name for e in self.entries()], ["8.md", "7.md", "6.md", "5.md", "4.md"])

    def test_the_privacy_center_reads_the_same_folder(self):
        self.file("a.md", "ilk")
        self.run_tool("files.patch_text", path="a.md", old_text="ilk", new_text="son")
        from yaver_linux.feature_bridges import PrivacyRollbackBridge
        import inspect
        names = inspect.signature(PrivacyRollbackBridge.__init__).parameters
        bridge = PrivacyRollbackBridge(self.profile, **{k: v for k, v in {"memory_dir": self.profile / "personal"}.items() if k in names})
        self.assertEqual(len(bridge.rollbackEntries), 1)
        bridge.rollbackEntry(bridge.rollbackEntries[0]["tx_id"])
        self.assertEqual((self.work / "a.md").read_text(), "ilk")


if __name__ == "__main__":
    unittest.main()

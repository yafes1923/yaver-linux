"""22 Aralık: adı ve uzantısı yazılmış tek dosya, modele sorulmadan bulunur ve klasörü açılır."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.quick_tasks import QuickTasks, parse_quick_task
from yaver_linux.security import PolicyError


class Parse(unittest.TestCase):
    def test_whole_requests(self):
        for text, name, action in (
            ("Bütçe 2026.ods dosyasını bul ve klasörünü aç", "Bütçe 2026.ods", "location"),
            ("yaver, rapor.pdf dosyasını bul", "rapor.pdf", "find"),
            ("'tatil planı.txt' belgesini bulup aç", "tatil planı.txt", "open"),
            ("rapor.pdf nerede?", "rapor.pdf", "find"),
            ("not.md dosyasını bul, bulunduğu klasörü göster", "not.md", "location"),
            ("kur.sh dosyasını bul ve klasörünü aç", "kur.sh", "location"),
        ):
            self.assertEqual(parse_quick_task(text), {"kind": "find_file", "name": name, "action": action}, text)

    def test_anything_else_goes_to_the_model(self):
        for text in ("kur.sh dosyasını bul ve aç", "oyun.desktop dosyasını bul ve aç", "rapor.pdf dosyasını bul ve sil",
                     "rapor.pdf dosyasını bul ve özetle", "rapor.pdf ve not.txt dosyalarını bul", "Bütçe dosyasını bul",
                     "Belgelerdeki rapor.pdf dosyasını bul", "../gizli.txt dosyasını bul", "rapor.pdf dosyasını bul ve Ali'ye gönder"):
            task = parse_quick_task(text)
            self.assertFalse(task and task["kind"] == "find_file", (text, task))


class Run(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / "a").mkdir()
        (self.root / "a" / "Rapor.pdf").write_text("x")
        self.desktop = Mock(file_service=FileOperationService(self.root))
        self.desktop.open_path.return_value = {"ok": True, "window_verified": True}
        self.quick = QuickTasks(self.desktop, Mock())

    def run_task(self, action, name="rapor.pdf"):
        return self.quick.run({"kind": "find_file", "name": name, "action": action}, root=self.root)

    def test_finds_and_shows_the_folder_only(self):
        done = self.run_task("location")
        self.assertTrue(done["verified"])
        self.assertIn("a/Rapor.pdf", done["summary"])
        self.desktop.open_path.assert_called_once()
        self.assertEqual(self.desktop.open_path.call_args.kwargs["purpose"], "location")

    def test_finding_opens_nothing(self):
        self.assertIn("a/Rapor.pdf", self.run_task("find")["summary"])
        self.desktop.open_path.assert_not_called()

    def test_the_latest_of_two_copies_is_opened_and_the_other_named(self):
        import os
        (self.root / "b").mkdir()
        (self.root / "b" / "rapor.pdf").write_text("yeni")
        os.utime(self.root / "a" / "Rapor.pdf", (1, 1))
        done = self.run_task("open")
        self.assertEqual(Path(self.desktop.open_path.call_args.args[0]), self.root / "b" / "rapor.pdf")
        self.assertIn("a/Rapor.pdf", done["summary"])

    def test_no_match_near_match_and_many_matches_stop_before_acting(self):
        for name in ("yok.pdf", "por.pdf"):
            with self.assertRaises(PolicyError):
                self.run_task("open", name)
        for i in range(4):
            (self.root / str(i)).mkdir()
            (self.root / str(i) / "rapor.pdf").write_text("y")
        with self.assertRaises(PolicyError):
            self.run_task("open")
        self.desktop.open_path.assert_not_called()

    def test_an_unseen_window_is_not_reported_as_opened(self):
        self.desktop.open_path.return_value = {"ok": True, "window_verified": False}
        done = self.run_task("location")
        self.assertFalse(done["verified"])
        self.assertIn("göremedim", done["summary"])


class HandOver(unittest.TestCase):
    def test_no_waiting_note_is_left_in_front_of_the_answer(self):
        from PySide6.QtCore import QCoreApplication
        from yaver_linux.agent.contracts import ExecutionState
        from yaver_linux.controller import Controller
        app = QCoreApplication.instance() or QCoreApplication([])
        for slug in ("", "hw_bluetooth_troubleshoot"):
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                ctrl = Controller(base, auto_connect=False, memory_directory=base / "memory", startup_greeting_allowed=False)
                try:
                    ctrl._messages = [{"role": "user", "text": "x", "turn_id": "t"},
                                      {"role": "assistant", "text": "İşlem yürütülüyor…", "turn_id": "t"}]
                    ctrl._assistant_index, ctrl._agent_chat_id, ctrl._busy = 1, "p1", True
                    ctrl._agent._state = ExecutionState.FAILED
                    ctrl._local_skill_pending["p1"] = {"slug": slug, "capability": "desktop.quick_task", "user_text": "x",
                                                       "started_at": 0.0, "domain_tags": [], "allow_ai_fallback": True}
                    ctrl._use_native_runtime = Mock(return_value=True)
                    ctrl._deliver_model = Mock()
                    ctrl._agent_result("p1", "olmadı")
                    ctrl._deliver_model.assert_called_once()
                    self.assertEqual(ctrl._messages[1]["status"], "Yanıt bekleniyor")
                    ctrl._delta("Dosyayı buldum.")
                    self.assertEqual(ctrl._messages[1]["text"], "Dosyayı buldum.")
                finally:
                    ctrl.close()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()

"""A shown step is not assumed to be done right, and rarely needed tools stay findable outside the fixed list."""
import json
from pathlib import Path
import tempfile
import unittest

from yaver_linux.agent import screen_guide
from yaver_linux.agent.codex_runtime import CORE_TOP_LEVEL_CAPABILITIES
from yaver_linux.agent.service import AgentService
from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from yaver_linux.security import Mode


class DeferredTools(unittest.TestCase):
    def test_rare_tools_are_found_by_what_they_do(self):
        with tempfile.TemporaryDirectory() as td:
            server = YaverCoreMcpServer(AgentService(Path(td) / "rt", workspace_root=Path(td)))
            server._mode = Mode.ROOT
            server._build_mcp_tools()
            for query, capability in (("uygulama çökme kaydı", "system.coredump_inspect"), ("toplu görsel üret", "media.generate_images_batch")):
                self.assertNotIn(capability, CORE_TOP_LEVEL_CAPABILITIES)
                found = json.dumps(server._discover_deferred({"query": query}), ensure_ascii=False)
                self.assertIn(capability.replace(".", "_"), found.replace(".", "_"), query)


class ShownStep(unittest.TestCase):
    def test_any_key_press_is_not_reported_as_the_right_step(self):
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        source = Path(__import__(DesktopBackendAdapter.__module__, fromlist=["x"]).__file__).read_text(encoding="utf-8")
        self.assertNotIn("bu adımı yeniden isteme", source)
        watch = screen_guide.StepWatch([0, 0, 100, 100])
        watch.sample(50, 50, "w", True, 0.0)
        self.assertEqual(watch.key_or_click(True, 10.0), "acted_on_target")

    def test_something_done_elsewhere_ends_the_wait_after_a_moment(self):
        watch = screen_guide.StepWatch([0, 0, 100, 100])
        watch.sample(500, 500, "w", True, 0.0)
        self.assertEqual(watch.sample(500, 500, "w", True, 60.0), "")
        self.assertEqual(watch.key_or_click(True, 60.0), "")
        self.assertEqual(watch.sample(500, 500, "w", True, 61.0), "")
        self.assertEqual(watch.sample(500, 500, "w", True, 63.0), "acted_elsewhere")

    def test_wayland_activation_grace_absorbs_initial_window_switch(self):
        watch = screen_guide.StepWatch([0, 0, 100, 100])
        self.assertEqual(watch.sample(50, 50, "id1|Yaver", True, 10.0), "")
        self.assertEqual(watch.sample(50, 50, "id2|KWrite", True, 10.2), "")
        self.assertEqual(watch.sample(50, 50, "id2|KWrite", True, 10.6), "")
        self.assertEqual(watch.sample(50, 50, "id3|Other", True, 10.8), "window_changed")

    def test_active_guide_survives_followup_question_to_next_turn(self):
        import tempfile
        from unittest.mock import patch
        from yaver_linux.controller import Controller

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            c = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
            try:
                c._chat_provider = "codex"
                c.provider = c.codex_provider
                c._runtime = c._codex_runtime
                c._authenticated = True
                c.codex_provider.ready = c.codex_provider.authenticated = True
                c._models = [{"id": "m", "name": "M", "default": True, "inputModalities": ["text"]}]
                c._model = "m"
                c._active_guide = {
                    "conversation_id": c._conversation_id,
                    "message_tr": "Görünüm menüsünden Satır Numaralarını Göster seçeneğine tıkla.",
                    "target_name": "Görünüm",
                    "app_id": "org.kde.kwrite",
                    "user_action": "acted_elsewhere",
                    "region": [10, 20, 80, 30],
                }
                sent = []
                c._messages += [{"role": "user", "text": "Bu ne işe yarıyor ki?"}, {"role": "assistant", "text": "", "turn_id": "t2"}]
                c._assistant_index = 1
                c._turn_start_index = 0
                c._busy = True
                c._turn_query = "Bu ne işe yarıyor ki?"
                with patch.object(c.codex_provider, "will_reuse_thread", return_value=True), \
                        patch.object(c._runtime, "start_turn", side_effect=lambda r: sent.append(r) or True):
                    c._deliver_model("Bu ne işe yarıyor ki?", [])
                self.assertEqual(len(sent), 1)
                self.assertIn("AKTİF EKRAN ÖĞRETİMİ DURUMU", sent[0].developer_context)
                self.assertIn("Satır Numaralarını Göster", sent[0].developer_context)
                self.assertIn("desktop_show_step", sent[0].developer_context)
            finally:
                c.close()


class ShorterWay(unittest.TestCase):
    def test_a_lesson_says_what_the_same_work_can_save(self):
        from yaver_linux.learning.procedures import shorter_way
        look = lambda cap: {"cap": cap, "ok": True, "read_only": True}
        plan, write = look("task.update_plan"), {"cap": "files.write_text", "ok": True, "read_only": False}
        text = shorter_way([plan, look("files.list"), look("files.read_text"), plan, write, look("files.read_text"), plan])
        self.assertIn("aynı anda", text)
        self.assertIn("planı", text)
        self.assertEqual(shorter_way([look("files.read_text"), write, look("files.read_text")]), "")


if __name__ == "__main__":
    unittest.main()

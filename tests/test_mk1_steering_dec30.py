"""MK v1 hazırken eski girdi araçları modele gösterilmez; hazır değilken liste değişmez."""
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from yaver_linux.agent.desktop_engine import LEGACY_INPUT_CAPABILITIES, desktop_engine_ready


class SteeringTests(unittest.TestCase):
    def test_ready_only_when_probe_says_true(self):
        self.assertFalse(desktop_engine_ready(None))
        self.assertFalse(desktop_engine_ready(SimpleNamespace()))
        self.assertFalse(desktop_engine_ready(SimpleNamespace(desktop_engine_ready=lambda: 1 / 0)))
        self.assertTrue(desktop_engine_ready(SimpleNamespace(desktop_engine_ready=lambda: True)))

    def test_legacy_input_hidden_only_when_ready(self):
        from yaver_linux.security import Mode
        from yaver_linux.agent.service import AgentService
        from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            agent = AgentService(Path(d))
            srv = YaverCoreMcpServer(agent)
            srv._mode = Mode.ROOT
            ad = lambda: {t["name"] for t in srv._build_mcp_tools(strict=False)[0]}
            eski = {n.replace(".", "_") for n in LEGACY_INPUT_CAPABILITIES}
            once = ad()
            agent.desktop_engine_ready = lambda: True
            sonra = ad()
            self.assertIn("desktop_click", once)
            self.assertFalse(eski & sonra)
            self.assertEqual(once - sonra, eski & once)
            self.assertIn("desktop_run_task", sonra)

    def test_engine_starts_while_the_chat_connection_is_open_but_idle(self):
        """31 Aralık: açık bağlantı "meşgul" sayılıyor, MK v1 hiç başlamıyordu."""
        import tempfile
        from unittest import mock
        from PySide6.QtCore import QProcess
        from PySide6.QtWidgets import QApplication
        from yaver_linux.controller import Controller
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as d:
            c = Controller(Path(d), auto_connect=False)
            asil = c.acp_provider
            try:
                for calisiyor, sohbet, yanit, hazir, beklenen in (
                        (True, False, False, True, True),  # bağlı ve boşta
                        (True, True, False, True, False),  # sohbet turu sürüyor
                        (True, False, True, True, False),  # model yanıt üretiyor
                        (True, False, False, False, False),  # bağlantı kuruluyor
                        (False, False, False, False, True)):  # süreç yok
                    durum = QProcess.ProcessState.Running if calisiyor else QProcess.ProcessState.NotRunning
                    c.acp_provider = SimpleNamespace(process=mock.Mock(state=lambda s=durum: s), stage="server" if calisiyor else "closed", busy=yanit, ready=hazir)
                    c._busy = sohbet
                    self.assertEqual(c._can_start_motor_agy()[0], beklenen, (calisiyor, sohbet, yanit, hazir))
            finally:
                c._busy = False
                c.acp_provider = asil
                c.close()
        self.assertIsNotNone(app)

    def test_real_controller_binds_engine_to_real_agent(self):
        """Sahte ajan kullanılmaz: bağlantı kurulmazsa modelin çağrısı motora hiç ulaşmaz."""
        import tempfile
        from PySide6.QtWidgets import QApplication
        from yaver_linux.controller import Controller
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as d:
            c = Controller(Path(d), auto_connect=False)
            try:
                self.assertTrue(callable(c._agent.on_desktop_task_requested))
                self.assertFalse(desktop_engine_ready(c._agent))
                c._mode = type(c._mode).ROOT
                c._turn_id, c._turn_query = "t1", "kwrite'ta merhaba yaz"
                c._agent.on_desktop_task_requested(conversation_id=c._conversation_id, turn_id="t1", user_query="başka metin")
                self.assertEqual(c._desktop_engine_turn_request[0], "kwrite'ta merhaba yaz")
            finally:
                c.close()
        app.processEvents()

    def test_stop_while_starting_is_not_lost(self):
        import tempfile
        from yaver_linux.agent.desktop_engine import DesktopEngine
        with tempfile.TemporaryDirectory() as d:
            eng = DesktopEngine(log_dir=Path(d))
            eng.set_mode("tam")
            yazilan, mesgul = [], []
            def ac(**_k):
                mesgul.append(eng.busy)
                eng._stop_requested = True  # kullanıcı açılış sürerken "dur" dedi
            eng.start, eng._write_line = ac, lambda o: yazilan.append(o) or True
            r = eng.run_task("kwrite'ta merhaba yaz", require_permission=False)
            self.assertEqual((mesgul, yazilan, r.status, r.stopped, eng.busy), ([True], [], "durduruldu", True, False))


if __name__ == "__main__":
    unittest.main()

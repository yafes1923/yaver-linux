import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QProcess
from PySide6.QtTest import QTest

from yaver_linux.providers.codex import CodexProvider


class CodexLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.provider = CodexProvider()
        self.errors, self.statuses, self.completions = [], [], []
        self.provider.error.connect(self.errors.append)
        self.provider.statusChanged.connect(self.statuses.append)
        self.provider.completed.connect(self.completions.append)
        self.scenario = "normal"
        self.commands = []
        self.fixture = Path(__file__).parent / "fixtures/codex_server.py"
        self.binary_patch = patch("yaver_linux.providers.codex.find_binary", return_value=Path(sys.executable))
        self.command_patch = patch("yaver_linux.providers.codex.sandbox_command", side_effect=self.command)
        self.binary_patch.start()
        self.command_patch.start()

    def tearDown(self):
        self.provider.close()
        self.assertEqual(self.provider.process.state(), QProcess.ProcessState.NotRunning)
        self.command_patch.stop()
        self.binary_patch.stop()

    def command(self, binary, arguments):
        self.commands.append(arguments)
        return [sys.executable, str(self.fixture), self.scenario, *arguments]

    def wait_for(self, predicate):
        deadline = time.monotonic() + 4
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(predicate(), (self.provider.stage, self.errors, self.statuses))

    def assert_closed(self):
        p = self.provider
        self.assertEqual(p.stage, "closed")
        self.assertFalse(p.ready or p.authenticated or p.busy)
        self.assertFalse(p.pending or p.buffer or p.login_id or p.thread_id or p.turn_id)
        self.assertFalse(p.watchdog.isActive() or p.startup_timer.isActive() or p.server_start_timer.isActive())

    def test_fragmented_handshake_and_reconnect(self):
        self.scenario = "fragmented"
        for _ in range(2):
            self.provider.connect_service()
            self.wait_for(lambda: self.provider.ready and not self.provider.pending)
            self.assertFalse(self.provider.authenticated)
            self.provider.close()
            self.assert_closed()
        self.assertEqual(self.errors, [])

    def test_close_between_version_and_server_does_not_restart(self):
        p = self.provider
        from PySide6.QtCore import QTimer
        p.process.finished.connect(lambda *_: QTimer.singleShot(0, p.close) if p.stage == "server" else None)
        p.connect_service()
        self.wait_for(lambda: p.stage == "closed")
        QTest.qWait(50)
        self.assert_closed()
        self.assertEqual(self.commands, [["--version"]])
        self.assertEqual(p.process.state(), QProcess.ProcessState.NotRunning)

    def test_previously_supported_versions_connect_by_protocol_capabilities(self):
        self.scenario = "version_0167"
        self.provider.connect_service()
        self.wait_for(lambda: self.provider.ready and not self.provider.pending)
        self.assertEqual(self.errors, [])

    def test_validated_0169_connects_with_existing_handshake(self):
        self.scenario = "version_0169"
        self.provider.connect_service()
        self.wait_for(lambda: self.provider.ready and not self.provider.pending)
        self.assertEqual(self.errors, [])

    def test_new_stable_compatible_version_connects_and_preview_is_not_trusted_by_name(self):
        for scenario in ("version_future", "version_preview"):
            self.scenario=scenario
            self.provider.connect_service()
            self.wait_for(lambda: self.provider.ready and not self.provider.pending)
            self.assertEqual(self.errors, [])
            self.provider.close()
            self.assert_closed()

    def test_missing_or_malformed_binary_identity_fails_closed(self):
        for scenario in ("malformed_version", "missing_version"):
            with self.subTest(scenario=scenario):
                self.scenario=scenario
                count=len(self.errors)
                self.provider.connect_service()
                self.wait_for(lambda: len(self.errors)>count and self.provider.stage=='closed')
                self.assertIn('sürüm bilgisi eksik veya bozuk',self.errors[-1])
                self.assert_closed()

    def test_security_capability_handshake_failures_explain_missing_feature(self):
        self.scenario="missing_user_agent"
        self.provider.connect_service()
        self.wait_for(lambda: self.provider.ready and not self.provider.pending)
        self.provider.close()
        self.assert_closed()
        for scenario, expected in (("wrong_home", "CODEx_HOME"), ("malformed_user_agent", "userAgent"), ("malformed_initialize", "biçimi geçersiz")):
            with self.subTest(scenario=scenario):
                self.scenario=scenario
                count=len(self.errors)
                self.provider.connect_service()
                self.wait_for(lambda: len(self.errors)>count and self.provider.stage=='closed')
                self.assertIn(expected,self.errors[-1])
                self.assert_closed()

    def test_separate_profile_accepts_only_its_own_codex_home(self):
        """2026-12-13 live: the profile keyring namespace was rejected as an isolation failure."""
        from yaver_linux.providers.sandbox import codex_state_home
        with patch.dict('os.environ', {'YAVER_ISOLATED_PROFILE': '/fixture/profile-a'}):
            expected = codex_state_home()
            self.provider._write = lambda *_: None
            self.provider._request = lambda *_args, **_kw: None
            self.provider._initialized({"codexHome": "/state"})
            self.assertFalse(self.provider.ready)
            self.assertIn("CODEx_HOME", self.errors[-1])
            self.provider._initialized({"codexHome": expected})
            self.assertTrue(self.provider.ready)

    def test_initialize_does_not_announce_login_before_account_is_read(self):
        """2026-12-13 live: waking a hibernated keyring session announced "girişi gerekli" right after
        initialize; the waiting message was closed as signed out, then sent again once the account read
        said signed in (duplicate question, false error)."""
        self.provider._write = lambda *_: None
        self.provider._request = lambda *_args, **_kw: None
        self.provider._initialized({"codexHome": "/state"})
        self.assertTrue(self.provider.ready)
        self.assertFalse(any('girişi gerekli' in s for s in self.statuses), self.statuses)
        self.provider._account({"account": None})
        self.assertIn('girişi gerekli', self.statuses[-1])

    def test_new_permission_and_human_command_requests_are_not_approvals(self):
        for method in ('item/permissions/requestApproval','item/commandExecution/requestApproval','mcpServer/elicitation/request'):
            with patch.object(self.provider,'_write') as write, patch.object(self.provider,'cancel') as cancel:
                self.provider._dispatch(dict(id=22,method=method,params={'kind':'humanCommand','command':'untrusted command'}))
                self.assertEqual(write.call_args.args[0]['error']['code'],-32601)
                self.assertNotIn('result',write.call_args.args[0])
                cancel.assert_called_once()

    def test_close_during_version_and_duplicate_connect(self):
        self.scenario = "version_timeout"
        self.provider.connect_service()
        self.provider.connect_service()
        self.provider.close()
        QTest.qWait(30)
        self.assert_closed()
        self.assertEqual(len(self.commands), 1)
        self.assertEqual(self.errors, [])

    def test_startup_failures_keep_reason_and_allow_retry(self):
        for scenario, expected in (
            ("sandbox_failure", "Bubblewrap"), ("server_exit", "beklenmedik"),
            ("initialize_error", "Kesin hata nedeni"),
            ("wrong_home", "izolasyonu"), ("malformed", "biçimi geçersiz"),
        ):
            with self.subTest(scenario=scenario):
                self.scenario = scenario
                count = len(self.errors)
                self.provider.connect_service()
                self.wait_for(lambda: len(self.errors) > count and self.provider.stage == "closed")
                self.assert_closed()
                self.assertIn(expected, self.errors[-1])
                self.assertEqual(self.statuses[-1], self.errors[-1])
                self.assertNotIn("secret-value", " ".join(self.errors + self.statuses))
        self.scenario = "normal"
        self.provider.connect_service()
        self.wait_for(lambda: self.provider.ready and not self.provider.pending)

    def test_failed_to_start_clears_state(self):
        with patch("yaver_linux.providers.codex.sandbox_command", return_value=["/jarvis-nonexistent-fixture"]):
            self.provider.connect_service()
            self.wait_for(lambda: bool(self.errors))
        self.assert_closed()

    def test_version_timeout_is_bounded(self):
        self.scenario = "version_timeout"
        self.provider.startup_timer.setInterval(100)
        self.provider.connect_service()
        self.wait_for(lambda: bool(self.errors))
        self.assert_closed()
        self.assertIn("zaman aşımı", self.errors[-1])

    def test_initialize_timeout_cleans_pending_requests(self):
        self.scenario = "initialize_timeout"
        self.provider.connect_service()
        self.wait_for(lambda: bool(self.provider.pending))
        with patch("yaver_linux.providers.codex.time.monotonic", return_value=time.monotonic() + 60):
            self.provider._timeouts()
        self.assert_closed()
        self.assertIn("zamanında yanıt vermedi", self.errors[-1])
        self.assertEqual(self.statuses[-1], self.errors[-1])

    def test_acknowledged_turn_without_activity_times_out_but_active_tool_does_not(self):
        provider = self.provider
        provider.busy = True
        provider.turn_id = "fixture-turn"
        provider._turn_started_mono = 100.0
        with patch("yaver_linux.providers.codex.time.monotonic", return_value=176.0), \
             patch.object(provider, "cancel") as cancel, patch.object(provider, "_abort") as abort:
            provider._got_turn_activity = True
            provider._timeouts()
            abort.assert_not_called()
            provider._got_turn_activity = False
            provider._timeouts()
            self.assertEqual(provider.failure_category, "model_timeout")
            cancel.assert_called_once()
            abort.assert_called_once()

    def test_completely_silent_turn_is_sent_again_once_but_a_thinking_one_is_left_alone(self):
        p = self.provider
        payload = {"text": "merhaba", "model": "m", "image_url": "", "image_urls": [], "scope": "chat"}

        def silent(**state):
            p.busy, p.turn_id, p._turn_started_mono, p._active_thread_id = True, "t1", 100.0, "eski"
            p._threads["chat"] = "eski"
            p._last_send_payload = dict(payload)
            p._got_turn_activity = p._turn_alive = p._cancel_requested = p._fresh_thread_retry_done = False
            for name, value in state.items():
                setattr(p, name, value)

        with patch.object(p, "send") as send, patch.object(p, "_request") as request, patch.object(p, "_abort") as abort:
            def at(now):
                with patch("yaver_linux.providers.codex.time.monotonic", return_value=now):
                    p._timeouts()
            silent(); at(110.0)
            for state in ({"_turn_alive": True}, {"_got_turn_activity": True}, {"_cancel_requested": True},
                          {"_fresh_thread_retry_done": True}):
                silent(**state); at(130.0)
            send.assert_not_called()
            silent(); at(130.0)
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0], "merhaba")
            self.assertTrue(send.call_args.kwargs["_is_fresh_retry"])
            self.assertEqual(request.call_args.args[0], "turn/interrupt")
            self.assertNotIn("chat", p._threads)
            abort.assert_not_called()
            silent()
            p.ready = p.authenticated = True
            self.assertTrue(p.steer_turn("başlığı kısalt"))
            at(130.0)
            self.assertIn("başlığı kısalt", send.call_args.args[0])

    def test_unexpected_exit_fails_active_turn_and_clears_ui_state(self):
        p = self.provider
        p.connect_service()
        self.wait_for(lambda: p.ready and not p.pending)
        models, login, auth, quota = [], [], [], []
        p.modelsChanged.connect(models.append)
        p.loginReady.connect(login.append)
        p.authenticatedChanged.connect(auth.append)
        p.quotaChanged.connect(quota.append)
        p.busy = p.authenticated = True
        p.thread_id, p.turn_id, p.login_id = "thread", "turn", "login"
        p.process.kill()
        self.wait_for(lambda: p.stage == "closed")
        self.assert_closed()
        self.assertEqual(self.completions, ["failed"])
        self.assertEqual(models[-1], [])
        self.assertEqual(login[-1], "")
        self.assertFalse(auth[-1])
        self.assertIn("bağlantıdan sonra", quota[-1])
        self.assertTrue(self.errors)

    def test_unknown_tool_request_is_denied(self):
        with patch.object(self.provider, "_write") as write:
            self.provider._dispatch({"id": "tool", "method": "item/commandExecution/requestApproval", "params": {}})
        self.assertEqual(write.call_args.args[0]["error"]["code"], -32601)
        self.assertTrue(self.provider._cancel_requested)

    def test_valid_cached_account_does_not_request_login_after_reconnect(self):
        self.scenario = 'authenticated'
        with patch.object(self.provider, '_request', wraps=self.provider._request) as request:
            for _ in range(2):
                self.provider.connect_service()
                self.wait_for(lambda: self.provider.authenticated and not self.provider.pending)
                self.provider.close()
            self.assertNotIn('account/login/start', [call.args[0] for call in request.call_args_list])

    def test_expired_auth_enables_login_but_transient_network_error_does_not(self):
        self.provider.authenticated = True
        self.provider._check_auth_error({'message': 'authentication server unreachable'})
        self.assertTrue(self.provider.authenticated)
        self.provider._check_auth_error({'message': 'HTTP 401: token expired'})
        self.assertFalse(self.provider.authenticated)

    def test_multiple_agent_messages_in_single_turn_insert_paragraph_separator(self):
        p = self.provider
        p.busy = True
        p._text = ""
        p._active_agent_item_id = ""
        p._needs_paragraph_sep = False
        chunks = []
        p.delta.connect(chunks.append)

        p._dispatch({"method": "item/started", "params": {"item": {"type": "agentMessage", "id": "msg_1"}}})
        p._dispatch({"method": "item/agentMessage/delta", "params": {"itemId": "msg_1", "delta": "İlk ara güncelleme."}})
        p._dispatch({"method": "item/started", "params": {"item": {"type": "agentMessage", "id": "msg_2"}}})
        p._dispatch({"method": "item/agentMessage/delta", "params": {"itemId": "msg_2", "delta": "**Sonuç:** Tamamlandı."}})

        self.assertEqual(p._text, "İlk ara güncelleme.\n\n**Sonuç:** Tamamlandı.")
        self.assertEqual("".join(chunks), "İlk ara güncelleme.\n\n**Sonuç:** Tamamlandı.")


if __name__ == "__main__":
    unittest.main()

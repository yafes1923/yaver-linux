"""Unit, security, quota-fallback, and runtime integration tests for Antigravity ACP Provider (Phase 4.3)."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QCoreApplication

from yaver_linux.agent.acp_runtime import AntigravityAcpRuntime
from yaver_linux.agent.runtime import RuntimeTurnRequest
from yaver_linux.agent.service import AgentService
from yaver_linux.controller import Controller
from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider, check_agy_availability
from yaver_linux.security import Mode


class AntigravityAcpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis_acp_test_")
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        (self.ws / "sample.txt").write_text("hello=jarvis\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_01_acp_provider_denies_builtin_tools_and_only_permits_yaver_core_mcp(self):
        prov = AntigravityAcpProvider()
        sent: list[dict] = []
        with patch.object(prov, "_write", side_effect=lambda d: sent.append(d)):
            # Built-in shell/fs permission request MUST be cancelled fail-closed
            prov._dispatch({
                "jsonrpc": "2.0",
                "id": 7,
                "method": "session/request_permission",
                "params": {
                    "toolCall": {"title": "run_command", "kind": "execute"},
                    "options": [{"optionId": "allow_once", "kind": "allow_once"}],
                },
            })
            self.assertEqual(sent[-1]["result"]["outcome"]["outcome"], "cancelled")

            # Yaver core MCP request is permitted to enter Yaver's host PermissionGate
            prov._dispatch({
                "jsonrpc": "2.0",
                "id": 8,
                "method": "session/request_permission",
                "params": {
                    "toolCall": {"title": "yaver_core:files_read_text", "kind": "mcp"},
                    "options": [{"optionId": "allow_once", "kind": "allow_once"}],
                },
            })
            self.assertEqual(sent[-1]["result"]["outcome"]["outcome"], "selected")
            self.assertEqual(sent[-1]["result"]["outcome"]["optionId"], "allow_once")

            # Unknown server request denied with -32601
            prov._dispatch({"jsonrpc": "2.0", "id": 9, "method": "fs/write_text_file", "params": {}})
            self.assertEqual(sent[-1]["error"]["code"], -32601)
        prov.close()

    def test_02_acp_streaming_cancellation_and_turkish_quota_error(self):
        prov = AntigravityAcpProvider()
        deltas: list[str] = []
        statuses: list[str] = []
        errors: list[str] = []
        prov.delta.connect(deltas.append)
        prov.completed.connect(statuses.append)
        prov.error.connect(errors.append)

        prov.ready = True
        prov.authenticated = True
        prov.session_id = "sid-1"
        prov.busy = True
        prov._dispatch({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": "sid-1",
                "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Merhaba "}},
            },
        })
        prov._dispatch({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": "sid-1",
                "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "dünya!"}},
            },
        })
        prov._prompt_completed({"stopReason": "end_turn", "usage": {"totalTokens": 1234}})
        self.assertEqual("".join(deltas), "Merhaba dünya!")
        self.assertEqual(statuses, ["completed"])

        # Quota error maps cleanly to Turkish & model_quota category
        msg = prov._map_acp_error("session/prompt", {"message": "RESOURCE_EXHAUSTED: quota exceeded"})
        self.assertEqual(prov.failure_category, "model_quota")
        self.assertIn("sınırına", msg)
        prov.close()

    def test_03_controller_codex_quota_offers_gemini_never_silently_switches_and_revokes_attachment_consent(self):
        ctrl = Controller(self.root / "rt", auto_connect=False, memory_directory=self.root / "mem")
        try:
            # Attach a file and grant consent for Codex
            f = self.ws / "private.txt"
            f.write_text("Özel proje notu\n", encoding="utf-8")
            self.assertEqual(ctrl.attachFiles([f.as_uri()]), 1)
            ctrl._attachments.store.set_external_consent(ctrl._conversation_id, True)
            self.assertTrue(ctrl._attachments.store.has_external_consent(ctrl._conversation_id))

            # Simulate Codex quota exhaustion -> MUST offer Gemini, MUST NOT silently switch!
            ctrl.codex_provider.failure_category = "model_quota"
            with patch("yaver_linux.controller.check_agy_availability", return_value=(True, "/usr/bin/agy")):
                ctrl._provider_error("Kullanım sınırına ulaşıldı.")
            self.assertEqual(ctrl.chatProvider, "codex")  # NEVER silently switched!
            self.assertIn("Gemini", ctrl.quotaFallbackOffer)

            # User explicitly accepts Gemini fallback -> switches provider, revokes old provider's attachment consent!
            with patch.object(ctrl.acp_provider, "connect_service") as mock_conn:
                ctrl.acceptGeminiFallback()
                mock_conn.assert_called_once()
            self.assertEqual(ctrl.chatProvider, "antigravity_acp")
            self.assertEqual(ctrl.quotaFallbackOffer, "")
            self.assertIs(ctrl._runtime, ctrl._acp_runtime)
            # Attachment external consent MUST be revoked when switching providers!
            self.assertFalse(ctrl._attachments.store.has_external_consent(ctrl._conversation_id))
        finally:
            ctrl.close()

    def test_04_acp_runtime_shares_yaver_core_mcp_and_mode_isolation(self):
        svc = AgentService(runtime_dir=self.root / "rt_acp", workspace_root=self.ws)
        prov = AntigravityAcpProvider()
        rt = AntigravityAcpRuntime(prov, svc)
        try:
            prov.ready = True
            prov.authenticated = True
            with patch.object(prov, "send") as mock_send:
                ok = rt.start_turn(RuntimeTurnRequest(
                    conversation_id="conv-acp-1",
                    turn_id="t1",
                    user_text="sample.txt oku",
                    mode=Mode.ADVICE,
                    workspace_root=str(self.ws),
                    model="gemini-3.8-flash-medium",
                ))
                self.assertTrue(ok)
                self.assertTrue(rt.mcp.running)
                mock_send.assert_called_once()
            # Mode & conversation changes propagate cleanly to yaver-cekirdek-mcp
            rt.on_mode_changed(Mode.ROOT)
            rt.on_conversation_changed("conv-acp-2")
            self.assertFalse(rt.active)
        finally:
            rt.close()
            prov.close()
            svc.close()


if __name__ == "__main__":
    unittest.main()

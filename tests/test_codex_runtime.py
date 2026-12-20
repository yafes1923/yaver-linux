"""Unit, protocol, approval-lifecycle, and security tests for Native Codex App-Server Runtime."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QCoreApplication, QObject, Signal
from PySide6.QtTest import QTest

from yaver_linux.agent.codex_runtime import (
    CodexAppServerRuntime,
    build_dynamic_tools,
)
from yaver_linux.agent.runtime import RuntimeTurnRequest
from yaver_linux.agent.service import AgentService
from yaver_linux.providers.codex import CodexProvider
from yaver_linux.providers.sandbox import config_overrides, sandbox_command
from yaver_linux.security import Mode


class _FakeCodexProvider(QObject):
    """Minimal in-process double of CodexProvider supporting dynamicTools & item/tool/call."""

    toolActivity = Signal(dict)
    supports_dynamic_tools = True

    def __init__(self):
        super().__init__()
        self.ready = True
        self.authenticated = True
        self.busy = False
        self._handler = None
        self.sent_calls: list[dict] = []
        self.replies: list[dict] = []
        self.cancelled = 0
        self.compacted = 0

    def set_dynamic_tool_handler(self, handler):
        self._handler = handler

    def send(self, text, model="", image_url="", image_urls=None, **kwargs):
        self.busy = True
        self.sent_calls.append({"text": text, "model": model, "image_urls": image_urls, **kwargs})

    def reply_tool_call(self, req_id, *, success: bool, content_items: list[dict]) -> bool:
        self.replies.append({"id": req_id, "success": success, "contentItems": content_items})
        return True

    def cancel(self):
        self.cancelled += 1
        self.busy = False

    def compact_thread(self, scope="chat", callback=None) -> bool:
        self.compacted += 1
        return True

    def inject_tool_call(self, req_id, tool: str, arguments: dict, *, namespace: str | None = None, thread_id: str = "t1", turn_id: str = "u1"):
        assert callable(self._handler)
        self._handler(req_id, {
            "threadId": thread_id,
            "turnId": turn_id,
            "callId": f"call-{req_id}",
            "tool": tool,
            "namespace": namespace,
            "arguments": arguments,
        })


class CodexRuntimeSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_recovery_context_follows_actual_thread_rotation(self):
        provider = CodexProvider()
        provider.ready = provider.authenticated = True
        requests = []
        def request(method, params, callback, **options):
            requests.append((method, params))
            if method == "thread/start":
                callback({"thread": {"id": f"thread-{len(requests)}", "ephemeral": True}})
        with patch.object(provider, "_request", side_effect=request):
            provider.send("ilk tur", "model", developer_instructions="ilk ortam")
            provider.busy = False
            provider._thread_completed_turns["chat"] = 1
            provider.send("devam", "model", developer_instructions="ilk ortam", recovery_context="Yalnızca soğuk aktarım")
            self.assertNotIn("Yalnızca soğuk aktarım", requests[-1][1]["input"][0]["text"])
            provider.busy = False
            self.assertTrue(provider.will_reuse_thread(model="model", web_search_mode="disabled"))
            provider.send("devam", "model", developer_instructions="yeni ortam", recovery_context="Yalnızca soğuk aktarım")
            self.assertEqual(requests[-2][0], "thread/start")
            self.assertIn("Yalnızca soğuk aktarım", requests[-1][1]["input"][0]["text"])
        provider.close()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis_rt_test_")
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        (self.ws / "demo.txt").write_text("port=8080\n", encoding="utf-8")
        self.svc = AgentService(runtime_dir=self.root / "rt", workspace_root=self.ws)
        self.svc.set_active_conversation("conv-1")
        self.prov = _FakeCodexProvider()
        self.rt = CodexAppServerRuntime(self.prov, self.svc)
        self.svc.bind_runtime(self.rt)
        self.rt.events.approvalRequired.connect(self.svc.present_runtime_approval)
        self.rt.events.approvalResolved.connect(self.svc.resolve_runtime_approval)

    def tearDown(self):
        self.rt.close()
        self.svc.close()
        self._tmp.cleanup()

    def _wait_replies(self, count: int, timeout_s: float = 3.0):
        deadline = time.monotonic() + timeout_s
        while len(self.prov.replies) < count and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertGreaterEqual(len(self.prov.replies), count, self.prov.replies)

    def test_advice_mode_hides_and_blocks_mutating_tools(self):
        dyn_adv, lookup_adv = build_dynamic_tools(self.svc.registry, mode=Mode.ADVICE)
        self.assertNotIn("files_patch_text", lookup_adv)
        self.assertNotIn("files_write_text", lookup_adv)
        self.assertIn("files_read_text", lookup_adv)

        dyn_root, lookup_root = build_dynamic_tools(self.svc.registry, mode=Mode.ROOT)
        self.assertIn("files_patch_text", lookup_root)
        self.assertTrue(any(t.get("type") == "namespace" for t in dyn_root))

        req = RuntimeTurnRequest(
            conversation_id="conv-1", turn_id="u1", user_text="dosyayı değiştir",
            mode=Mode.ADVICE, workspace_root=str(self.ws), model="gpt-6.2-sol",
        )
        self.assertTrue(self.rt.start_turn(req))
        # Even if model hallucinates a mutating tool call, host rejects immediately!
        self.prov.inject_tool_call(1, "files_patch_text", {"path": "demo.txt", "old_text": "8080", "new_text": "9999"})
        self._wait_replies(1)
        self.assertFalse(self.prov.replies[0]["success"])
        self.assertEqual((self.ws / "demo.txt").read_text(encoding="utf-8"), "port=8080\n")

    def test_readonly_tool_executes_and_wraps_untrusted_content(self):
        req = RuntimeTurnRequest(
            conversation_id="conv-1", turn_id="u1", user_text="demo.txt oku",
            mode=Mode.ADVICE, workspace_root=str(self.ws), model="gpt-6.2-sol",
        )
        self.assertTrue(self.rt.start_turn(req))
        self.prov.inject_tool_call(10, "files_read_text", {"path": "demo.txt"})
        self._wait_replies(1)
        rep = self.prov.replies[0]
        self.assertTrue(rep["success"])
        body = json.loads(rep["contentItems"][0]["text"])
        self.assertIn("untrusted_content", body)
        self.assertIn("port=8080", json.dumps(body))

    def test_mutating_tool_requires_approval_then_executes_once_and_non_replayable(self):
        self.svc.set_mode(Mode.ROOT)
        req = RuntimeTurnRequest(
            conversation_id="conv-1", turn_id="u1", user_text="portu değiştirme, önce incele",
            mode=Mode.ROOT, workspace_root=str(self.ws), model="gpt-6.2-sol",
        )
        self.assertTrue(self.rt.start_turn(req))
        self.prov.inject_tool_call(20, "files_patch_text", {"path": "demo.txt", "old_text": "8080", "new_text": "9090"})
        QTest.qWait(30)
        # MUST NOT execute before approval!
        self.assertEqual(len(self.prov.replies), 0)
        self.assertEqual((self.ws / "demo.txt").read_text(encoding="utf-8"), "port=8080\n")
        self.assertTrue(self.svc.canApprove)
        digest = self.svc.plan["digest"]
        # Mismatched digest is rejected!
        self.svc.approvePlan("wrong-digest")
        self.assertEqual(len(self.prov.replies), 0)
        self.assertTrue(self.svc.canApprove)
        # Matching digest authorizes execution ONCE
        self.svc.approvePlan(digest)
        self._wait_replies(1)
        self.assertTrue(self.prov.replies[0]["success"])
        self.assertEqual((self.ws / "demo.txt").read_text(encoding="utf-8"), "port=9090\n")
        record = self.rt.turn_records[-1]
        self.assertEqual(record.targets, (str(self.ws / "demo.txt"),))
        self.assertEqual(record.produced_targets, record.targets)
        # Replay attempt does nothing
        self.assertFalse(self.rt.approve_pending())

    def test_mode_downgrade_and_conversation_switch_revoke_pending_approval(self):
        self.svc.set_mode(Mode.ROOT)
        req = RuntimeTurnRequest(
            conversation_id="conv-1", turn_id="u1", user_text="portu değiştirme, önce incele",
            mode=Mode.ROOT, workspace_root=str(self.ws), model="gpt-6.2-sol",
        )
        self.assertTrue(self.rt.start_turn(req))
        self.prov.inject_tool_call(30, "files_patch_text", {"path": "demo.txt", "old_text": "8080", "new_text": "7777"})
        QTest.qWait(20)
        self.assertTrue(self.svc.canApprove)
        # Downgrade to Advice MUST immediately revoke pending approval!
        self.svc.set_mode(Mode.ADVICE)
        self._wait_replies(1)
        self.assertFalse(self.prov.replies[0]["success"])
        self.assertFalse(self.svc.canApprove)
        self.assertEqual((self.ws / "demo.txt").read_text(encoding="utf-8"), "port=8080\n")

    def test_cancel_revokes_pending_and_prevents_stale_execution(self):
        self.svc.set_mode(Mode.ROOT)
        req = RuntimeTurnRequest(
            conversation_id="conv-1", turn_id="u1", user_text="portu değiştirme, önce incele",
            mode=Mode.ROOT, workspace_root=str(self.ws), model="gpt-6.2-sol",
        )
        self.assertTrue(self.rt.start_turn(req))
        self.prov.inject_tool_call(40, "files_patch_text", {"path": "demo.txt", "old_text": "8080", "new_text": "6666"})
        QTest.qWait(20)
        self.assertTrue(self.svc.canApprove)
        self.rt.cancel_turn()
        self._wait_replies(1)
        self.assertFalse(self.prov.replies[0]["success"])
        self.assertFalse(self.rt.approve_pending())
        self.assertEqual((self.ws / "demo.txt").read_text(encoding="utf-8"), "port=8080\n")

    def test_web_search_activity_collects_deduplicated_sources(self):
        req = RuntimeTurnRequest(
            conversation_id="conv-1", turn_id="u1", user_text="araştır",
            mode=Mode.ADVICE, workspace_root=str(self.ws), model="gpt-6.2-sol",
        )
        self.assertTrue(self.rt.start_turn(req))
        self.prov.toolActivity.emit({
            "phase": "completed",
            "type": "webSearch",
            "item": {
                "results": [
                    {"url": "https://obsidian.md/download", "title": "Download Obsidian", "domain": "obsidian.md", "snippet": "Linux AppImage"},
                    {"url": "https://obsidian.md/download", "title": "Duplicate", "domain": "obsidian.md", "snippet": "dup"},
                    {"url": "https://joplinapp.org/help/", "title": "Joplin Help", "domain": "joplinapp.org", "snippet": "Sync docs"},
                ]
            },
        })
        self.assertEqual(len(self.rt.turn_sources), 2)
        self.assertEqual(self.rt.turn_sources[0]["url"], "https://obsidian.md/download")

    def test_codex_provider_rejects_non_dynamic_tool_server_requests_even_when_dynamic_tools_active(self):
        p = CodexProvider()
        p.ready = True
        p.authenticated = True
        p.busy = True
        p._active_thread_id = "tid-1"
        p.turn_id = "turn-1"
        p._active_turn_has_dynamic_tools = True
        p.set_dynamic_tool_handler(lambda req_id, params: None)
        for bad_method in (
            "item/commandExecution/requestApproval",
            "item/fileChange/requestApproval",
            "applyPatchApproval",
            "execCommandApproval",
            "mcpServer/elicitation/request",
            "item/permissions/requestApproval",
        ):
            p.busy = True
            with patch.object(p, "_write") as write, patch.object(p, "cancel") as cancel:
                p._dispatch({"id": 99, "method": bad_method, "params": {"threadId": "tid-1"}})
                self.assertEqual(write.call_args.args[0]["error"]["code"], -32601)
                cancel.assert_called_once()

    def test_sandbox_mounts_code_mode_host_readonly_only_when_elf_exists(self):
        opts = config_overrides("keyring", enable_dynamic_tools=True)
        self.assertIn("features.code_mode_host=true", opts)
        self.assertIn("features.shell_tool=false", opts)
        self.assertIn("features.computer_use=false", opts)
        self.assertIn("features.browser_use=false", opts)
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td)
            codex_bin = bdir / "codex"
            host_bin = bdir / "codex-code-mode-host"
            codex_bin.write_bytes(b"\x7fELFdummy")
            host_bin.write_bytes(b"\x7fELFhost")
            with patch("yaver_linux.providers.sandbox.shutil.which", return_value="/usr/bin/bwrap"):
                cmd = sandbox_command(codex_bin, ["app-server"])
            self.assertIn("/codex-bin/codex-code-mode-host", cmd)
            self.assertIn("--cap-drop", cmd)
            self.assertIn("--unshare-all", cmd)

    def test_playwright_pinned_proxy_port_allows_public_url_but_blocks_other_loopback_ports(self):
        from yaver_linux.agent.playwright_worker import _validate_actual_server_addr
        ok_proxy, _ = _validate_actual_server_addr(
            {"ipAddress": "127.0.0.1", "port": 41234},
            "https://example.com",
            False,
            pinned_proxy_port=41234,
        )
        self.assertTrue(ok_proxy)
        ok_other, _ = _validate_actual_server_addr(
            {"ipAddress": "127.0.0.1", "port": 8080},
            "https://example.com",
            False,
            pinned_proxy_port=41234,
        )
        self.assertFalse(ok_other)
        ok_loop_url, _ = _validate_actual_server_addr(
            {"ipAddress": "127.0.0.1", "port": 41234},
            "http://127.0.0.1:8080/",
            False,
            pinned_proxy_port=41234,
        )
        self.assertFalse(ok_loop_url)

    def test_forget_intent_handles_natural_turkish_notunu_suffix(self):
        from yaver_linux.memory_store import forget_intent
        self.assertEqual(forget_intent("Helix notunu unut."), "Helix")
        self.assertEqual(forget_intent("kahve tercihimi hafızandan unut"), "kahve")

    def test_research_news_digest_uses_news_feeds_collect(self):
        from yaver_linux.agent.web_research import WebResearchToolService
        svc = WebResearchToolService()
        sample_rows = [
            {
                "title": "Linux 7.4 yayınlandı",
                "url": "https://example.org/linux-7-4",
                "publisher_name": "LWN",
                "published": "2026-11-27",
                "text": "Yeni çekirdek sürümü yayımlandı.",
            }
        ]
        with patch("yaver_linux.network.news_feeds.collect", return_value=(sample_rows, {})), \
             patch("yaver_linux.network.news_feeds.cluster", return_value=([sample_rows], {})), \
             patch("yaver_linux.network.news_feeds.select_events", return_value=[sample_rows]):
            res = svc.research_news_digest(topic="teknoloji", max_items=5)
        self.assertTrue(res["ok"])
        self.assertEqual(res["scope"], "technology")
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["items"][0]["source"], "LWN")
        self.assertEqual(res["items"][0]["url"], "https://example.org/linux-7-4")


if __name__ == "__main__":
    unittest.main()

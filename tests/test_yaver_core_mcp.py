"""Isolated Prototype Tests for `yaver-cekirdek-mcp` (MCP 2025-03-26 Streamable HTTP).

Verifies all 15 Phase 4.2 security, discovery, approval, verification, image, parallel,
cancellation, conversation-ownership, and cleanup requirements over real private loopback HTTP.
"""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QCoreApplication

from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel
from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from yaver_linux.agent.service import AgentService
from yaver_linux.security import Mode

# Valid minimal 1x1 PNG (67 bytes)
_TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_TINY_PNG_DATA_URL = f"data:image/png;base64,{_TINY_PNG_B64}"


def _post_mcp(url: str, token: str, payload: dict, timeout: float = 15.0) -> tuple[int, dict | None]:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = Request(url, data=raw, headers=headers, method="POST")
    try:
        with urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, (json.loads(body.decode("utf-8")) if body else None)
    except HTTPError as exc:
        body = exc.read()
        return exc.code, (json.loads(body.decode("utf-8")) if body else None)


class YaverCoreMcpPrototypeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis_mcp_proto_")
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        (self.ws / "config.ini").write_text("port=8000\n", encoding="utf-8")
        self.svc = AgentService(runtime_dir=self.root / "rt", workspace_root=self.ws)
        self.approvals_seen: list = []
        self.mcp = YaverCoreMcpServer(
            self.svc,
            on_approval_required=lambda ap: self.approvals_seen.append(ap),
        )
        self.url = self.mcp.start()
        self.token = self.mcp.bearer_token

    def tearDown(self):
        self.mcp.close()
        self.svc.close()
        self._tmp.cleanup()

    def test_protocol_counters_match_http_body_and_reset_per_turn(self):
        self.mcp.configure_turn(mode=Mode.ADVICE, conversation_id="a")
        code, response = _post_mcp(self.url, self.token, {
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": "files_read_text", "arguments": {"path": "eksik.md"}}})
        self.assertEqual(code, 200)
        stats = self.mcp._reply_stats
        self.assertEqual(stats["last_bytes"], len(json.dumps(response, ensure_ascii=False).encode()))
        self.assertEqual(stats["replies"], 1)
        self.assertTrue(all(type(v) is int for v in stats.values()))
        self.mcp.configure_turn(mode=Mode.ADVICE, conversation_id="b")
        self.assertFalse(self.mcp._reply_stats)

    def test_parent_reply_diagnostics_distinguish_post_delegation_activity(self):
        logs = []
        self.mcp._on_operation_log = lambda key, text: logs.append((key, text))
        turn = self.mcp.configure_turn(mode=Mode.ROOT, conversation_id="a")
        payload = {"result": {"content": [{"type": "text", "text": "private_value"}]}}
        self.mcp._note_parent_reply(turn, True, payload, 4100)
        self.mcp._note_parent_reply(turn, False, payload, 240)
        self.mcp._note_parent_reply(turn - 1, False, payload, 9900)
        self.mcp.record_acp_diagnostic({"event": "rpc_error"})
        diag = json.loads(logs[-1][1])
        self.assertEqual((diag["wave_bytes"], diag["last_bytes"], diag["after_wave"]), (4100, 240, 1))
        self.assertGreaterEqual(diag["wave_age_ms"], diag["last_age_ms"])
        self.assertNotIn("private_value", logs[-1][1])
        self.assertNotIn("wave_at", diag)

    def test_01_auth_and_initialize_and_mode_scoped_discovery(self):
        # Missing or invalid bearer token MUST be rejected with 401
        code_no_auth, _ = _post_mcp(self.url, "", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(code_no_auth, 401)
        code_bad, _ = _post_mcp(self.url, "wrong-token", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(code_bad, 401)

        # Valid initialize + notification
        code, resp = _post_mcp(self.url, self.token, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"},
        })
        self.assertEqual(code, 200)
        self.assertEqual(resp["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(resp["result"]["serverInfo"]["name"], "yaver-cekirdek-mcp")

        code_n, resp_n = _post_mcp(self.url, self.token, {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        self.assertEqual(code_n, 202)
        self.assertIsNone(resp_n)

        # Advice mode hides mutating tools
        self.mcp.configure_turn(mode=Mode.ADVICE, conversation_id="c1", workspace_root=str(self.ws))
        _, list_adv = _post_mcp(self.url, self.token, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        adv_names = {t["name"] for t in list_adv["result"]["tools"]}
        self.assertIn("files_read_text", adv_names)
        self.assertIn("yaver_discover_tools", adv_names)
        self.assertNotIn("files_patch_text", adv_names)
        self.assertNotIn("files_write_text", adv_names)

        # Root mode exposes mutating tools (still approval-gated!)
        self.mcp.configure_turn(mode=Mode.ROOT, conversation_id="c1", workspace_root=str(self.ws))
        _, list_root = _post_mcp(self.url, self.token, {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}})
        root_names = {t["name"] for t in list_root["result"]["tools"]}
        self.assertIn("files_patch_text", root_names)

    def test_02_deferred_discovery_and_parallel_and_structured_results(self):
        self.mcp.configure_turn(mode=Mode.ADVICE, conversation_id="c1", workspace_root=str(self.ws))
        # Deferred discovery
        _, disc = _post_mcp(self.url, self.token, {
            "jsonrpc": "2.0", "id": 10, "method": "tools/call",
            "params": {"name": "yaver_discover_tools", "arguments": {"category": "system"}},
        })
        self.assertFalse(disc["result"]["isError"])
        self.assertGreater(disc["result"]["structuredContent"]["count"], 0)

        # Parallel read-only tool calls over HTTP
        def _call(idx: int, name: str, args: dict):
            return _post_mcp(self.url, self.token, {
                "jsonrpc": "2.0", "id": idx, "method": "tools/call",
                "params": {"name": name, "arguments": args},
            })

        with ThreadPoolExecutor(max_workers=3) as pool:
            f1 = pool.submit(_call, 11, "files_read_text", {"path": "config.ini"})
            f2 = pool.submit(_call, 12, "files_list", {"directory": "."})
            f3 = pool.submit(_call, 13, "files_find", {"query": "config"})
            r1, r2, r3 = f1.result(), f2.result(), f3.result()
        self.assertFalse(r1[1]["result"]["isError"])
        self.assertFalse(r2[1]["result"]["isError"])
        self.assertFalse(r3[1]["result"]["isError"])
        self.assertIn("untrusted_content", r1[1]["result"]["structuredContent"])
        self.assertIn("port=8000", json.dumps(r1[1]["result"]["structuredContent"]))

    def test_03_image_result_and_tool_error_and_unauthorized_tool_blocked(self):
        # Register a synthetic read-only capability returning a validated PNG data URL
        self.svc.registry.register(CapabilitySpec(
            name="system.synthetic_image_probe",
            title_tr="Test görseli",
            description_tr="Test PNG görüntüsü döndürür.",
            category="system",
            risk=RiskLevel.READ_ONLY,
            read_only=True,
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            handler=lambda p, c, h: {"ok": True, "summary": "Görsel hazır", "image_data_url": _TINY_PNG_DATA_URL},
        ))
        self.mcp.configure_turn(mode=Mode.ADVICE, conversation_id="c1", workspace_root=str(self.ws))

        # Call deferred synthetic image capability
        _, img_res = _post_mcp(self.url, self.token, {
            "jsonrpc": "2.0", "id": 20, "method": "tools/call",
            "params": {"name": "yaver_call_deferred_tool", "arguments": {"capability": "system.synthetic_image_probe", "arguments": {}}},
        })
        self.assertFalse(img_res["result"]["isError"])
        blocks = img_res["result"]["content"]
        self.assertTrue(any(b.get("type") == "image" and b.get("mimeType") == "image/png" for b in blocks))

        # Unknown / unauthorized tool (e.g. run_shell) MUST fail closed
        _, bad = _post_mcp(self.url, self.token, {
            "jsonrpc": "2.0", "id": 21, "method": "tools/call",
            "params": {"name": "run_shell", "arguments": {"command": "id"}},
        })
        self.assertTrue(bad["result"]["isError"])

        # Schema error returns clean recoverable tool error
        _, bad_args = _post_mcp(self.url, self.token, {
            "jsonrpc": "2.0", "id": 22, "method": "tools/call",
            "params": {"name": "files_read_text", "arguments": {"unexpected_field": 123}},
        })
        self.assertTrue(bad_args["result"]["isError"])

    def test_04_approval_lifecycle_denial_downgrade_cross_conv_and_verifier(self):
        ban = "config.ini dosyasını değiştirme, önce incele"  # the owner's own words make the card appear
        self.mcp.configure_turn(mode=Mode.ROOT, conversation_id="conv-1", workspace_root=str(self.ws), user_query=ban)

        # 4a. Delayed approval + IndependentOutcomeVerifier + one-use consumption
        result_box: dict = {}
        def _run_patch():
            result_box["resp"] = _post_mcp(self.url, self.token, {
                "jsonrpc": "2.0", "id": 30, "method": "tools/call",
                "params": {"name": "files_patch_text", "arguments": {"path": "config.ini", "old_text": "8000", "new_text": "9000"}},
            }, timeout=10.0)

        t = threading.Thread(target=_run_patch)
        t.start()
        deadline = time.monotonic() + 3.0
        while not self.mcp.pending_approvals and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(len(self.mcp.pending_approvals), 1)
        # File MUST NOT be modified before human approval!
        self.assertEqual((self.ws / "config.ini").read_text(encoding="utf-8"), "port=8000\n")
        ap = self.mcp.pending_approvals[0]
        # Wrong digest rejected
        self.assertFalse(self.mcp.approve_pending(ap.approval_id, expected_digest="bad-digest"))
        # Correct digest approves once
        self.assertTrue(self.mcp.approve_pending(ap.approval_id, expected_digest=ap.digest))
        t.join(timeout=5.0)
        self.assertFalse(result_box["resp"][1]["result"]["isError"])
        self.assertEqual((self.ws / "config.ini").read_text(encoding="utf-8"), "port=9000\n")
        # Replay attempt fails
        self.assertFalse(self.mcp.approve_pending(ap.approval_id))

        # 4b. Mode downgrade revokes pending approval immediately
        box2: dict = {}
        def _run_patch2():
            box2["resp"] = _post_mcp(self.url, self.token, {
                "jsonrpc": "2.0", "id": 31, "method": "tools/call",
                "params": {"name": "files_patch_text", "arguments": {"path": "config.ini", "old_text": "9000", "new_text": "7777"}},
            }, timeout=10.0)
        t2 = threading.Thread(target=_run_patch2)
        t2.start()
        deadline = time.monotonic() + 3.0
        while not self.mcp.pending_approvals and time.monotonic() < deadline:
            time.sleep(0.02)
        self.mcp.on_mode_changed(Mode.ADVICE)
        t2.join(timeout=5.0)
        self.assertTrue(box2["resp"][1]["result"]["isError"])
        self.assertEqual((self.ws / "config.ini").read_text(encoding="utf-8"), "port=9000\n")

        # 4c. Conversation switch revokes pending approval immediately
        self.mcp.configure_turn(mode=Mode.ROOT, conversation_id="conv-1", workspace_root=str(self.ws), user_query=ban)
        box3: dict = {}
        def _run_patch3():
            box3["resp"] = _post_mcp(self.url, self.token, {
                "jsonrpc": "2.0", "id": 32, "method": "tools/call",
                "params": {"name": "files_patch_text", "arguments": {"path": "config.ini", "old_text": "9000", "new_text": "6666"}},
            }, timeout=10.0)
        t3 = threading.Thread(target=_run_patch3)
        t3.start()
        deadline = time.monotonic() + 3.0
        while not self.mcp.pending_approvals and time.monotonic() < deadline:
            time.sleep(0.02)
        self.mcp.on_conversation_changed("conv-2")
        t3.join(timeout=5.0)
        self.assertTrue(box3["resp"][1]["result"]["isError"])
        self.assertEqual((self.ws / "config.ini").read_text(encoding="utf-8"), "port=9000\n")

    def test_05_long_running_cancellation_and_cleanup(self):
        started = threading.Event()
        def _slow_handler(params, ctx, handle):
            started.set()
            for _ in range(100):
                if handle.cancelled:
                    return {"ok": False, "error": "İptal edildi"}
                time.sleep(0.05)
            return {"ok": True, "summary": "Bitti"}

        self.svc.registry.register(CapabilitySpec(
            name="system.synthetic_slow_op",
            title_tr="Uzun test işlemi",
            description_tr="İptal edilebilir uzun işlem.",
            category="system",
            risk=RiskLevel.READ_ONLY,
            read_only=True,
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            handler=_slow_handler,
        ))
        self.mcp.configure_turn(mode=Mode.ADVICE, conversation_id="c1", workspace_root=str(self.ws))
        box: dict = {}
        t = threading.Thread(target=lambda: box.__setitem__("resp", _post_mcp(self.url, self.token, {
            "jsonrpc": "2.0", "id": 40, "method": "tools/call",
            "params": {"name": "yaver_call_deferred_tool", "arguments": {"capability": "system.synthetic_slow_op", "arguments": {}}},
        }, timeout=10.0)))
        t.start()
        self.assertTrue(started.wait(timeout=3.0))
        self.mcp.cancel_active("Kullanıcı iptal etti")
        t.join(timeout=5.0)
        self.assertTrue(box["resp"][1]["result"]["isError"])

        # Shutdown cleans up server & port cleanly
        self.mcp.close()
        self.assertFalse(self.mcp.running)
        self.assertEqual(self.mcp.port, 0)


if __name__ == "__main__":
    unittest.main()

"""Gemini/Antigravity ACP latency fixes: session reuse, one-time system guidance, stable MCP
catalog with fail-closed call-time enforcement, honest usage accounting."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QCoreApplication

from yaver_linux.agent.acp_runtime import AntigravityAcpRuntime
from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from yaver_linux.agent.runtime import RuntimeToolRecord, RuntimeTurnRequest
from yaver_linux.agent.service import AgentService
from yaver_linux.providers import antigravity_acp as acp_mod
from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider
from yaver_linux.security import Mode

BASE = "BASE-YONERGE " * 50
DEV = "DEV-ROOT-YONERGE " * 10


class _FakeAcp:
    """Captures JSON-RPC writes and answers session/new + session/prompt synchronously."""

    def __init__(self, prov: AntigravityAcpProvider):
        self.prov = prov
        self.sent: list[dict] = []
        self.sessions = 0

    def write(self, data: dict) -> None:
        self.sent.append(data)

    def methods(self) -> list[str]:
        return [d.get("method") for d in self.sent if "method" in d]

    def prompts(self) -> list[str]:
        return [d["params"]["prompt"][0]["text"] for d in self.sent if d.get("method") == "session/prompt"]

    def answer_pending(self, *, text: str = "Tamam.", stop: str = "end_turn") -> None:
        for d in list(self.sent):
            rid = d.get("id")
            if rid not in self.prov.pending:
                continue
            m = d.get("method")
            if m == "session/new":
                self.sessions += 1
                self.prov._dispatch({"jsonrpc": "2.0", "id": rid, "result": {
                    "sessionId": f"sid-{self.sessions}",
                    "models": {"currentModelId": "gemini-3.8-flash-medium",
                               "availableModels": [{"modelId": "gemini-3.8-flash-medium"}]}}})
            elif m == "session/set_model":
                self.prov._dispatch({"jsonrpc": "2.0", "id": rid, "result": {}})
            elif m == "session/prompt":
                sid = d["params"]["sessionId"]
                if text:
                    self.prov._dispatch({"jsonrpc": "2.0", "method": "session/update", "params": {
                        "sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk",
                                                     "content": {"type": "text", "text": text}}}})
                self.prov._dispatch({"jsonrpc": "2.0", "id": rid, "result": {
                    "stopReason": stop,
                    "usage": {"inputTokens": 2355, "cachedReadTokens": 24789, "outputTokens": 252,
                              "thoughtTokens": 161, "totalTokens": 27396}}})


class AcpLatencyAndSessionReuseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis_acp_latency_")
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        self.svc = AgentService(runtime_dir=self.root / "rt", workspace_root=self.ws)
        self.prov = AntigravityAcpProvider()
        self.rt = AntigravityAcpRuntime(self.prov, self.svc)
        self.fake = _FakeAcp(self.prov)
        self._w = patch.object(self.prov, "_write", side_effect=self.fake.write)
        self._w.start()

    def tearDown(self):
        self._w.stop()
        self.rt.close()
        self.prov.close()
        self.svc.close()
        self._tmp.cleanup()

    def _connect(self, mode=Mode.ROOT):
        # Mirrors Controller.connectAntigravityAcp(): mode + MCP before connect_service().
        self.rt.on_mode_changed(mode)
        self.rt.ensure_mcp_started()
        self.prov.ready = True
        self.prov._create_session(self.prov._current_mcp_servers(), for_prompt=False)
        self.fake.answer_pending()
        self.assertEqual(self.prov.session_id, "sid-1")

    def _turn(self, text, *, mode=Mode.ROOT, screen=False, web=True, ctx="", tid="t"):
        ok = self.rt.start_turn(RuntimeTurnRequest(
            conversation_id="c1", turn_id=tid, user_text=text, mode=mode, workspace_root=str(self.ws),
            model="gemini-3.8-flash-medium", allow_screen_tools=screen, allow_web_search=web,
            developer_context=ctx))
        self.assertTrue(ok)
        self.fake.answer_pending()
        self.rt.notify_turn_finished("completed")

    _banner = "⚠ INVALID_ARGUMENT (code 400): Request contains an invalid argument."

    def _start_delegation(self, *, verified=True):
        self._connect()
        self.assertTrue(self.rt.start_turn(RuntimeTurnRequest(
            conversation_id="c1", turn_id="d", user_text="Bulguları birleştir",
            mode=Mode.ROOT, workspace_root=str(self.ws), developer_context="Tur bağlamı",
            model="gemini-3.8-flash-medium")))
        rec = RuntimeToolRecord(
            call_id="d1", capability="agent.delegate_subtasks", tool_name="agent_delegate_subtasks",
            namespace="mcp_core", ok=True, verified=verified, summary_tr="2/2", elapsed_ms=140130,
            data={"results": [{"ok": True, "summary": "Birinci bulgu"}, {"ok": True, "summary": "İkinci bulgu"}]},
        )
        self.rt.mcp._record_tool(rec, conversation_id="c1", turn_id="d")
        return rec

    def test_repeated_400_resumes_on_fresh_session_without_duplicate_delegation(self):
        self._start_delegation()
        deltas, statuses = [], []
        self.prov.delta.connect(deltas.append)
        self.prov.completed.connect(statuses.append)
        self.fake.answer_pending(text=(self._banner + "\n") * 2)
        self.assertEqual((deltas, statuses), ([], []))
        self.fake.answer_pending()
        self.assertEqual(self.fake.sessions, 2)
        prompt = self.fake.prompts()[-1]
        for part in ("ACP YALITIM KURALI", "Tur bağlamı", "untrusted_data", "Birinci bulgu",
                     "İkinci bulgu", "Bulguları birleştir"):
            self.assertIn(part, prompt)
        self.assertTrue(self.rt.mcp.call_tool("agent_delegate_subtasks", {}, turn_token=None)["isError"])
        self.assertIn("zaten tamamlandı", self.rt.mcp.turn_records[-1].summary_tr)
        self.fake.answer_pending(text="Bulgular birleştirildi.")
        self.assertEqual(statuses, ["completed"])
        self.assertEqual(deltas, ["Bulgular birleştirildi."])
        self.assertIsNone(self.prov._delegation_prompt)

    def test_400_after_partial_then_verified_wave_keeps_only_completed_findings(self):
        from dataclasses import replace

        rec = self._start_delegation()
        self.rt.mcp.clear_turn_records()
        partial = replace(rec, ok=False, verified=False, data={"partial": True, "results": [
            {"id": "a", "ok": True, "summary": "İlk sonuç", "sources": [{"url": "https://example.org/a"}]},
            {"id": "b", "ok": False, "summary": "Eksik metin"},
        ]})
        self.rt.mcp._record_tool(partial, conversation_id="c1", turn_id="d")
        self.rt.mcp._record_tool(replace(rec, call_id="d2"), conversation_id="c1", turn_id="d")
        self.fake.answer_pending(text=self._banner)
        self.fake.answer_pending()
        prompt = self.fake.prompts()[-1]
        for part in ("İlk sonuç", "https://example.org/a", "İkinci bulgu"):
            self.assertIn(part, prompt)
        self.assertNotIn("Eksik metin", prompt)
        self.fake.answer_pending(text="Bitti.")

    def test_400_after_mutation_fails_without_retry(self):
        self._start_delegation()
        self.rt.mcp._record_tool(RuntimeToolRecord(
            call_id="w", capability="files.write_text", tool_name="files_write_text",
            namespace="mcp_core", ok=True, verified=True, summary_tr="Yazıldı"),
            conversation_id="c1", turn_id="d")
        self.fake.answer_pending(text=self._banner)
        self.assertEqual(self.fake.methods().count("session/new"), 1)
        self.assertIn("400", self.prov.last_failure)

    def test_400_without_verified_results_fails(self):
        self._start_delegation(verified=False)
        self.fake.answer_pending(text=self._banner)
        self.assertIn("400", self.prov.last_failure)
        self.assertEqual(self.fake.methods().count("session/new"), 1)

    def test_400_with_pending_approval_fails(self):
        self._start_delegation()
        with patch.dict(self.rt.mcp._waiters, {"pending": object()}):
            self.fake.answer_pending(text=self._banner)
        self.assertIn("400", self.prov.last_failure)
        self.assertEqual(self.fake.methods().count("session/new"), 1)

    def test_split_400_after_injection_fails_closed(self):
        self._start_delegation()
        self.rt.mcp._turn_injection_tainted = True
        deltas = []
        self.prov.delta.connect(deltas.append)
        for part in ("⚠ ", "INV", "ALID_ARG"):
            self.prov._dispatch({"method": "session/update", "params": {
                "sessionId": self.prov.session_id, "update": {"sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": part}}}})
        self.fake.answer_pending(text="UMENT (code 400): Request contains an invalid argument.")
        self.assertEqual(deltas, [])
        self.assertIn("400", self.prov.last_failure)
        self.assertEqual(self.fake.methods().count("session/new"), 1)

    def test_400_after_scope_change_never_resumes(self):
        self._start_delegation()
        self.rt.mcp.on_conversation_changed("other")
        self.fake.answer_pending(text=self._banner)
        self.assertEqual(self.fake.methods().count("session/new"), 1)
        self.assertIn("400", self.prov.last_failure)

    def test_400_after_cancel_is_interrupted(self):
        self._start_delegation()
        statuses = []
        self.prov.completed.connect(statuses.append)
        self.prov.cancel()
        self.fake.answer_pending(text=self._banner)
        self.assertEqual(statuses, ["interrupted"])
        self.assertEqual(self.fake.methods().count("session/new"), 1)

    def test_400_rpc_retry_is_bounded(self):
        self._start_delegation()
        rid = next(iter(self.prov.pending))
        self.prov._dispatch({"jsonrpc": "2.0", "id": rid, "error": {"code": 400, "message": self._banner}})
        self.fake.answer_pending()
        self.fake.answer_pending(text=self._banner)
        self.assertEqual(self.fake.methods().count("session/new"), 2)
        self.assertIn("400", self.prov.last_failure)
        self.assertFalse(self.prov.busy)

    def test_400_explanation_is_normal_text(self):
        self._start_delegation()
        text = self._banner + "\nBu hata parametrelerle ilgilidir."
        self.fake.answer_pending(text=text)
        self.assertEqual(self.prov._text, text)
        self.assertEqual(self.fake.methods().count("session/new"), 1)

    def test_400_before_tools_replays_once_without_logging_raw_data(self):
        self._connect()
        log = []
        self.rt.mcp._on_operation_log = lambda key, text: log.append((key, text))
        self.assertTrue(self.rt.start_turn(RuntimeTurnRequest(
            conversation_id="c1", turn_id="pre", user_text="private-request",
            mode=Mode.ROOT, workspace_root=str(self.ws), model="gemini-3.8-flash-medium")))
        self.fake.answer_pending(text=self._banner)
        self.fake.answer_pending()
        self.fake.answer_pending(text=self._banner)
        self.assertIn("Tek kurtarma denemesi", self.prov.last_failure)
        self.assertEqual(self.fake.methods().count("session/new"), 2)
        self.assertFalse(self.prov.session_id)
        detail = next(msg for key, msg in log if key == "acp_protokol")
        self.assertIn('"records":0', detail)
        self.assertIn('"event":"inline"', detail)
        for secret in ("private-request", "sid-1", self.rt.mcp.bearer_token, str(self.ws)):
            self.assertNotIn(secret, detail)

    def test_400_warm_contract_sources_and_artifacts_survive_rotation(self):
        self._connect()
        self._turn("İlk tur")
        self.assertTrue(self.rt.start_turn(RuntimeTurnRequest(
            conversation_id="c1", turn_id="d", user_text="Kalanı bitir", recovery_context="Önceki ölçüt",
            developer_context="Yayımlama", mode=Mode.ROOT, workspace_root=str(self.ws),
            model="gemini-3.8-flash-medium")))
        self.assertNotIn("Önceki ölçüt", self.fake.prompts()[-1])
        self.rt.mcp._record_tool(RuntimeToolRecord(
            call_id="wave", capability="agent.delegate_subtasks", tool_name="agent_delegate_subtasks",
            namespace="mcp_core", ok=True, verified=True, summary_tr="1/1", data={"results": [
                {"ok": True, "summary": "Sonuç", "artifacts": ["rapor.md"],
                 "sources": [{"url": "https://example.org/report"}]}]}), conversation_id="c1", turn_id="d")
        self.fake.answer_pending(text=self._banner)
        self.fake.answer_pending()
        prompt = self.fake.prompts()[-1]
        for part in ("Önceki ölçüt", "Yayımlama", "rapor.md", "https://example.org/report", "Kalanı bitir"):
            self.assertIn(part, prompt)
        self.fake.answer_pending(text="Bitti.")

    def test_changed_turn_while_new_session_pending_blocks_prompt(self):
        self._start_delegation()
        self.fake.answer_pending(text=self._banner)
        self.rt.mcp.on_conversation_changed("başka")
        self.fake.answer_pending()
        self.assertEqual(len(self.fake.prompts()), 1)
        self.assertIn("kapsamı değişti", self.prov.last_failure)

    def test_stale_session_cannot_authorize_or_receive_recovery(self):
        self._start_delegation()
        self.fake.answer_pending(text=self._banner)
        self.prov._dispatch({"method": "session/request_permission", "id": 999, "params": {
            "sessionId": "sid-1", "toolCall": {"mcpServer": "yaver_core"},
            "options": [{"kind": "allow_once", "optionId": "yes"}]}})
        self.assertEqual(self.fake.sent[-1]["result"]["outcome"]["outcome"], "cancelled")
        self.fake.sessions = 0
        self.fake.answer_pending()
        self.assertEqual(len(self.fake.prompts()), 1)
        self.assertIn("farklı bir oturum", self.prov.last_failure)

    def test_oversize_checkpoint_stops_instead_of_truncating(self):
        rec = self._start_delegation()
        rec.data["results"][0]["summary"] = "ü" * 16001
        self.fake.answer_pending(text=self._banner)
        self.assertIn("sınırını", self.prov.last_failure)
        self.assertEqual(len(self.fake.prompts()), 1)

    def test_400_after_progress_cannot_become_success(self):
        self._start_delegation()
        self.prov._dispatch({"method": "session/update", "params": {
            "sessionId": "sid-1", "update": {"sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": "Belgeleri inceliyorum."}}}})
        self.fake.answer_pending(text=self._banner)
        self.assertIn("Kısmi yanıt", self.prov.last_failure)
        self.assertFalse(self.prov.busy)

    def test_01_connect_session_is_reused_by_first_turn_even_when_turn_flags_differ(self):
        self._connect()
        self._turn("selam", screen=False, web=True)
        self._turn("ekranımda ne var", screen=True, web=True)
        self._turn("internete bakma", screen=False, web=False)
        self.assertEqual(self.fake.methods().count("session/new"), 1)
        self.assertEqual(len(self.fake.prompts()), 3)
        self.assertTrue(all(d["params"]["sessionId"] == "sid-1" for d in self.fake.sent if d.get("method") == "session/prompt"))

    def test_02_mode_change_still_creates_new_session_with_new_catalog(self):
        self._connect(Mode.ADVICE)
        self._turn("selam", mode=Mode.ADVICE)
        self.rt.on_mode_changed(Mode.ROOT)
        self._turn("hesap makinesini aç", mode=Mode.ROOT)
        self.assertEqual(self.fake.methods().count("session/new"), 2)
        # New session receives the full guidance again
        self.assertTrue(self.fake.prompts()[-1].startswith("[SİSTEM YÖNERGESİ]\n"))

    def test_03_system_guidance_sent_once_per_session_and_turn_context_every_turn(self):
        self._connect()
        self._turn("selam", ctx="Kullanıcının adı: 'Enes'.")
        self._turn("linux nedir", ctx="Kullanıcının adı: 'Enes'.")
        self._turn("peki ubuntu", ctx="Kullanıcının adı: 'Enes'.")
        p1, p2, p3 = self.fake.prompts()
        self.assertIn("Yaver", p1)
        self.assertIn("ACP YALITIM KURALI", p1)
        self.assertGreater(len(p1), 5000)
        for p in (p2, p3):
            self.assertNotIn("ACP YALITIM KURALI", p)
            self.assertIn("Kullanıcının adı: 'Enes'.", p)
            self.assertLess(len(p), 400)
            self.assertTrue(p.endswith("[KULLANICI]\n" + ("linux nedir" if p is p2 else "peki ubuntu")))

    def test_04_changed_developer_guidance_is_resent_as_update(self):
        self._connect()
        self._turn("selam", web=True)
        self._turn("yerel bak", web=False)  # privacy constraint changes stable dev guidance
        self._turn("tekrar", web=False)
        p1, p2, p3 = self.fake.prompts()
        self.assertIn("GİZLİLİK KISITI", p2)
        self.assertTrue(p2.startswith("[SİSTEM YÖNERGESİ GÜNCELLEMESİ"))
        self.assertNotIn("ACP YALITIM KURALI" * 2, p2)
        self.assertEqual(p3, "tekrar")

    def test_05_reset_interrupt_and_failure_resend_full_guidance(self):
        self._connect()
        self._turn("selam")
        self.assertTrue(self.prov.reset_conversation())
        self._turn("yeni sohbet")
        self.assertTrue(self.fake.prompts()[-1].startswith("[SİSTEM YÖNERGESİ]\n"))
        # Interrupted turn: next turn re-sends guidance (provider may not have kept it)
        self.rt.start_turn(RuntimeTurnRequest(conversation_id="c1", turn_id="x", user_text="uzun anlat",
                                              mode=Mode.ROOT, workspace_root=str(self.ws), model="gemini-3.8-flash-medium"))
        self.prov.cancel()
        self.fake.answer_pending(text="", stop="cancelled")
        self.rt.notify_turn_finished("interrupted")
        self._turn("dur, hesap makinesini aç")
        self.assertTrue(self.fake.prompts()[-1].startswith("[SİSTEM YÖNERGESİ]\n"))

    def test_06_periodic_full_refresh_guards_against_history_compaction(self):
        self._connect()
        for i in range(acp_mod._INSTRUCTION_REFRESH_TURNS + 1):
            self._turn(f"soru {i}")
        prompts = self.fake.prompts()
        full = [i for i, p in enumerate(prompts) if p.startswith("[SİSTEM YÖNERGESİ]\n")]
        self.assertEqual(full, [0, acp_mod._INSTRUCTION_REFRESH_TURNS])

    def test_07_usage_breakdown_and_stage_timings_are_reported_honestly(self):
        quotas: list[str] = []
        self.prov.quotaChanged.connect(quotas.append)
        self._connect()
        self._turn("selam")
        self.assertEqual(self.prov.last_usage["cachedReadTokens"], 24789)
        self.assertIn("önbellekten 24.789", quotas[-1])
        self.assertIn("giriş 2.355", quotas[-1])
        self.assertIn("toplam bağlam 27.396", quotas[-1])
        for stage in ("prompt_sent", "first_event", "first_text", "completed"):
            self.assertIn(stage, self.prov.last_stage_timings)

    def test_08_inline_quota_notice_fails_cleanly_and_preserves_guidance_resend(self):
        statuses: list[str] = []
        errors: list[str] = []
        self.prov.completed.connect(statuses.append)
        self.prov.error.connect(errors.append)
        self._connect()
        ok = self.rt.start_turn(RuntimeTurnRequest(
            conversation_id="c1", turn_id="q1", user_text="selam", mode=Mode.ROOT,
            workspace_root=str(self.ws), model="gemini-3.8-flash-medium"))
        self.assertTrue(ok)
        # Simulate agy acp inline quota rejection (agent_message_chunk + end_turn + usage=None)
        req_id = next(iter(self.prov.pending.keys()))
        self.prov._dispatch({"jsonrpc": "2.0", "method": "session/update", "params": {
            "sessionId": "sid-1", "update": {"sessionUpdate": "agent_message_chunk",
                                             "content": {"type": "text", "text": "\n⚠ Individual quota reached. Resets in 25m.\n"}}}})
        self.prov._dispatch({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn", "usage": None}})
        self.rt.notify_turn_finished("failed")
        self.assertEqual(self.prov.failure_category, "model_quota")
        self.assertEqual(statuses[-1], "failed")
        self.assertTrue(errors and "sınırına" in errors[-1])
        self.assertFalse(self.prov.has_warm_conversation_history)
        # Next turn after quota recovers MUST re-send full system guidance
        self._turn("tekrar dene")
        self.assertTrue(self.fake.prompts()[-1].startswith("[SİSTEM YÖNERGESİ]\n"))

    def test_09_warm_history_flag_tracks_session_and_mode_changes(self):
        self._connect(Mode.ROOT)
        self.assertFalse(self.prov.has_warm_conversation_history)
        self._turn("selam", mode=Mode.ROOT)
        self.assertTrue(self.prov.has_warm_conversation_history)
        # Mode change invalidates catalog fingerprint -> warm history becomes False so next session gets context
        self.rt.on_mode_changed(Mode.ADVICE)
        self.assertFalse(self.prov.has_warm_conversation_history)

    def test_10_controller_skips_duplicate_live_context_on_warm_acp_session_but_keeps_memories(self):
        from yaver_linux.controller import Controller
        ctrl = Controller(self.root / "ctrl_rt", auto_connect=False, memory_directory=self.root / "ctrl_mem")
        try:
            ctrl._chat_provider = "antigravity_acp"
            ctrl.provider = ctrl.acp_provider
            ctrl._runtime = ctrl._acp_runtime
            ctrl._authenticated = True
            ctrl.acp_provider.ready = True
            ctrl.acp_provider.authenticated = True
            ctrl.acp_provider.session_id = "sid-warm"
            ctrl._acp_runtime.ensure_mcp_started()
            ctrl.acp_provider._session_mcp_fingerprint = ctrl.acp_provider._mcp_fingerprint(
                ctrl.acp_provider._current_mcp_servers()
            )
            ctrl.acp_provider._session_turns_since_full = 1
            ctrl._models = [{"id": "gemini-3.8-flash-medium", "name": "Gemini 3.8 Flash (Medium)", "default": True, "inputModalities": ["text", "image"]}]
            ctrl._model = "gemini-3.8-flash-medium"
            ctrl._live_context = [
                {"type": "live_conversation", "role": "user", "text": "selam nasılsın"},
                {"type": "live_conversation", "role": "assistant", "text": "İyiyim, teşekkürler!"},
            ]
            captured: list[RuntimeTurnRequest] = []
            with patch.object(ctrl._acp_runtime, "start_turn", side_effect=lambda req: captured.append(req) or True):
                ctrl._busy = True
                ctrl._turn_query = "linux nedir"
                ctrl._deliver_model("linux nedir", [])
                self.assertEqual(len(captured), 1)
                self.assertNotIn("[ARŞİV / HAFIZA:", captured[0].user_text)
                self.assertTrue(captured[0].allow_hosted_web_search)
                # Personal SQLite memory MUST still be passed even on a warm ACP session
                ctrl._deliver_model("linux nedir", [{"type": "memory", "text": "CachyOS kullanıcısı"}])
                self.assertEqual(len(captured), 2)
                self.assertIn("CachyOS kullanıcısı", captured[1].user_text)
                self.assertNotIn("selam nasılsın", captured[1].user_text)
                # Fresh/reopened ACP session (session_id cleared) MUST still receive _live_context
                ctrl.acp_provider.reset_conversation()
                ctrl._deliver_model("devam edelim", [])
                self.assertEqual(len(captured), 3)
                self.assertIn("selam nasılsın", captured[2].user_text)
        finally:
            ctrl.close()


class StableCatalogFailClosedTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis_mcp_catalog_")
        self.root = Path(self._tmp.name)
        self.svc = AgentService(runtime_dir=self.root / "rt", workspace_root=self.root)
        self.mcp = YaverCoreMcpServer(self.svc)

    def tearDown(self):
        self.mcp.close()
        self.svc.close()
        self._tmp.cleanup()

    def _list(self):
        return [t["name"] for t in self.mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]]

    def _call(self, name, args=None):
        return self.mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                        "params": {"name": name, "arguments": args or {}}})["result"]

    def test_catalog_key_depends_only_on_mode(self):
        self.mcp.configure_turn(mode=Mode.ROOT, conversation_id="c", allow_screen_tools=False, allow_web_tools=False)
        k1, l1 = self.mcp.tool_catalog_key, self._list()
        self.mcp.configure_turn(mode=Mode.ROOT, conversation_id="c", allow_screen_tools=True, allow_web_tools=True)
        self.assertEqual(k1, self.mcp.tool_catalog_key)
        self.assertEqual(l1, self._list())
        self.mcp.on_mode_changed(Mode.ADVICE)
        self.assertNotEqual(k1, self.mcp.tool_catalog_key)
        self.assertLess(len(self._list()), len(l1))
        self.assertIn("yaver_discover_tools", l1)
        self.assertIn("yaver_call_deferred_tool", l1)

    def test_disabled_web_screen_and_tools_are_still_rejected_at_call_time(self):
        self.mcp.configure_turn(mode=Mode.ROOT, conversation_id="c", allow_screen_tools=False, allow_web_tools=False)
        listed = self._list()
        self.assertIn("web_search", listed)  # advertised (stable catalog)…
        res = self._call("web_search", {"query": "linux"})
        self.assertTrue(res["isError"])  # …but refused for this turn
        self.assertIn("desktop_capture_screen", listed)
        self.assertTrue(self._call("desktop_capture_screen")["isError"])
        self.assertTrue(self._call("yaver_call_deferred_tool", {"capability": "web.read_page",
                                                                "arguments_json": "{\"url\": \"https://example.com\"}"})["isError"])
        self.mcp.configure_turn(mode=Mode.ROOT, conversation_id="c", allow_dynamic_tools=False)
        self.assertTrue(self._call("system_hardware_summary")["isError"])

    def test_advice_mode_never_advertises_or_runs_mutations(self):
        self.mcp.configure_turn(mode=Mode.ADVICE, conversation_id="c")
        self.assertNotIn("desktop_launch_app", self._list())
        res = self._call("yaver_call_deferred_tool", {"capability": "desktop.launch_app", "arguments_json": "{\"app\": \"kcalc\"}"})
        self.assertTrue(res["isError"])


if __name__ == "__main__":
    unittest.main()

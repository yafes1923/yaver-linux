"""Codex workers get their tools from the running Codex turn, never from an older ACP turn (2026-12-19)."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from yaver_linux.agent.multi_agent import SubtaskOutcome
from yaver_linux.agent.policy import Mode
from yaver_linux.agent.service import AgentService


class CodexSubagentContext(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ws = Path(tmp.name) / "ws"
        ws.mkdir()
        self.agent = AgentService(Path(tmp.name) / "rt", workspace_root=ws)
        self.addCleanup(self.agent.close)
        self.orch = self.agent.multi_agent
        self.request = SimpleNamespace(
            mode=Mode.ROOT, conversation_id="k1", turn_id="t1", workspace_root=str(ws), allow_web_search=False,
            allow_browser_tools=False, allow_dynamic_tools=True, allow_screen_tools=False,
            allow_approved_low_medium=True, scope="chat")
        self.runtime = SimpleNamespace(_current_request=self.request, _active=True, _turn_injection_tainted=False)
        self.orch.bind_context(provider="codex", model="m", codex_runtime=self.runtime)
        self.seen = {}

    def run_tasks(self, worker, **kw):
        self.orch._run_codex_subagent = worker
        args = {"conversation_id": "k1", "turn_id": "t1", "mode": Mode.ROOT, **kw}
        return self.orch.delegate_subtasks(subtasks=[
            {"id": "a", "role": "Araştırmacı", "objective": "kaynak bul", "tool_profile": "research"},
            {"id": "b", "role": "Araştırmacı", "objective": "kaynak doğrula", "tool_profile": "research"}], **args)

    def done(self, spec, **_kw):
        return SubtaskOutcome(id=spec.id, role=spec.role, agent_label=spec.agent_label, ok=True, summary="tamam")

    def test_starts_without_the_acp_server_and_keeps_the_turn_limits(self):
        def worker(spec, *, mcp, sub_token, **kw):
            self.seen.update(web=mcp._allow_web_tools, port=mcp.port, cid=mcp._conversation_id, mode=mcp._mode, mcp=mcp)
            self.seen["names"] = {t["name"] for t in mcp.build_dynamic_tools_for_subagent(sub_token)}
            self.seen["nested"] = mcp.call_tool("agent_delegate_subtasks", {}, turn_token=None, subagent_token=sub_token)
            self.seen["bogus"] = mcp.call_tool("web_search", {"query": "x"}, turn_token=None, subagent_token="sahte")
            return self.done(spec)
        res = self.run_tasks(worker)
        self.assertEqual((res["ok"], res["completed_count"]), (True, 2))
        self.assertEqual((self.seen["web"], self.seen["port"], self.seen["cid"], self.seen["mode"]), (False, 0, "k1", Mode.ROOT))
        self.assertTrue(self.seen["nested"]["isError"] and self.seen["bogus"]["isError"])
        self.assertFalse(any("web" in n or "delegate" in n for n in self.seen["names"]), self.seen["names"])
        self.assertFalse(self.seen["mcp"]._turn_active)
        self.assertIsNone(self.orch._codex_turn_mcp)

    def test_advice_turn_is_not_raised(self):
        self.request.mode = Mode.ADVICE
        def worker(spec, *, mcp, **kw):
            self.seen["mode"] = mcp._mode
            return self.done(spec)
        self.run_tasks(worker)
        self.assertEqual(self.seen["mode"], Mode.ADVICE)

    def test_injection_mark_travels_both_ways(self):
        self.runtime._turn_injection_tainted = True
        def inherits(spec, *, mcp, **kw):
            self.seen["in"] = mcp._turn_injection_tainted
            return self.done(spec)
        self.run_tasks(inherits)
        self.assertTrue(self.seen["in"])
        self.runtime._turn_injection_tainted = False
        def reads_bad_page(spec, *, mcp, **kw):
            mcp._turn_injection_tainted = True
            return self.done(spec)
        self.run_tasks(reads_bad_page)
        self.assertTrue(self.runtime._turn_injection_tainted)

    def test_no_turn_means_no_worker_and_the_reason_is_told(self):
        for change in ({"_active": False}, {"_current_request": SimpleNamespace(**{**vars(self.request), "conversation_id": "baska"})}):
            self.orch.bind_context(codex_runtime=SimpleNamespace(**{**vars(self.runtime), **change}))
            res = self.run_tasks(lambda spec, **kw: self.done(spec))
            self.assertEqual(res["completed_count"], 0)
            self.assertIn("alt ajan başlatılmadı", res["summary"])

    def test_cancel_closes_the_gate(self):
        def worker(spec, *, mcp, **kw):
            self.orch.cancel_all("dur")
            self.seen["active"] = mcp._turn_active
            return self.done(spec)
        self.run_tasks(worker)
        self.assertFalse(self.seen["active"])


if __name__ == "__main__":
    unittest.main()

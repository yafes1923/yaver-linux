"""Unit tests for Yaver Linux general-purpose Multi-Agent Architecture (2026-12-16)."""
from __future__ import annotations

import threading
import time
import unittest
from unittest.mock import MagicMock

from yaver_linux.actions.controller import format_live_turn
from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel
from yaver_linux.agent.multi_agent import (
    MultiAgentOrchestrator,
    SharedResourceBudget,
    SubtaskOutcome,
    SubtaskSpec,
    _is_yaver_mcp_permission,
)
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from yaver_linux.security import Mode


def _make_fake_agent():
    reg = CapabilityRegistry()
    reg.register(CapabilitySpec(
        name="web.search",
        title_tr="Web araması",
        description_tr="Salt okunur web araması",
        category="web",
        risk=RiskLevel.READ_ONLY,
        read_only=True,
        reversible=True,
        idempotent=True,
        input_schema={"type": "object", "properties": {"query": {"type": "string"}}},
        handler=lambda p, ctx, h: {"ok": True, "verified": True, "results": [{"url": "https://example.org", "title": "Test"}]},
    ))
    reg.register(CapabilitySpec(
        name="files.write_text",
        title_tr="Dosya yaz",
        description_tr="Dosyaya metin yaz",
        category="files",
        risk=RiskLevel.LOW,
        read_only=False,
        reversible=True,
        idempotent=False,
        input_schema={"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}},
        handler=lambda p, ctx, h: {"ok": True, "verified": True, "path": p.get("path", "")},
    ))
    reg.register(CapabilitySpec(
        name="agent.delegate_subtasks",
        title_tr="Alt görev dağıt",
        description_tr="Alt görev dağıt",
        category="agent",
        risk=RiskLevel.READ_ONLY,
        read_only=True,
        reversible=True,
        idempotent=False,
        input_schema={"type": "object", "properties": {}},
        handler=lambda p, ctx, h: {"ok": True},
    ))
    agent = MagicMock()
    agent.registry = reg
    agent.workspace_root = "/tmp"
    agent.task_context = MagicMock()
    agent.preference_contracts = None
    agent.gate = MagicMock()
    agent.verifier = MagicMock()
    agent.verifier.verify_step.return_value = None
    return agent


class MultiAgentArchitectureTests(unittest.TestCase):
    def test_shared_resource_budget_caps_subagents_and_shares_with_images(self):
        budget = SharedResourceBudget(max_concurrent_subagents=2, max_concurrent_image_workers=3, max_total_workers=4)
        self.assertEqual(budget.recommended_image_workers(3), 3)

        with budget.acquire("subagent"):
            with budget.acquire("subagent"):
                snap = budget.snapshot()
                self.assertEqual(snap["active_subagents"], 2)
                self.assertEqual(snap["total_active"], 2)
                # While 2 subagents are running, image pool adapts to remaining 2 slots (2 + 2 = 4 max_total)
                self.assertEqual(budget.recommended_image_workers(3), 2)

                # Third subagent must time out cleanly rather than exceeding limit=2
                with self.assertRaises(TimeoutError):
                    with budget.acquire("subagent", timeout_s=0.15):
                        pass

                # Meanwhile 2 image workers CAN share the remaining 2 slots
                with budget.acquire("image"):
                    with budget.acquire("image"):
                        self.assertEqual(budget.snapshot()["total_active"], 4)
                        self.assertEqual(budget.snapshot()["peak_total"], 4)

        # All slots cleanly released (0 idle workers)
        end = budget.snapshot()
        self.assertEqual(end["active_subagents"], 0)
        self.assertEqual(end["active_image_workers"], 0)
        self.assertEqual(end["total_active"], 0)

    def test_orchestrator_dag_parallel_max_two_and_shared_board_handoff(self):
        agent = _make_fake_agent()
        budget = SharedResourceBudget(max_concurrent_subagents=2, max_concurrent_image_workers=3, max_total_workers=4)
        seen_briefs: dict[str, str] = {}
        concurrent_now = 0
        peak_concurrent = 0
        lock = threading.Lock()

        def runner(*, spec: SubtaskSpec, brief: str, allowed_capabilities, mode, provider, model, board, cancel_event):
            nonlocal concurrent_now, peak_concurrent
            with lock:
                concurrent_now += 1
                peak_concurrent = max(peak_concurrent, concurrent_now)
                seen_briefs[spec.id] = brief
            try:
                time.sleep(0.08)
                if spec.id == "arastirma":
                    board.record_redirection("Özet kısa ve kaynaklı olsun")
                    return SubtaskOutcome(
                        id=spec.id, role=spec.role, agent_label=spec.agent_label,
                        ok=True, summary="Btrfs/Snapper çekirdek belgeleri doğrulandı.",
                        tool_calls=2, provider=provider, model=model,
                        sources=[{"url": "https://btrfs.readthedocs.io/en/latest/"}],
                    )
                if spec.id == "gorsel":
                    return SubtaskOutcome(
                        id=spec.id, role=spec.role, agent_label=spec.agent_label,
                        ok=True, summary="3 özgün görsel üretildi.",
                        tool_calls=1, provider=provider, model=model,
                        artifacts=["/tmp/kapak.png"],
                    )
                return SubtaskOutcome(
                    id=spec.id, role=spec.role, agent_label=spec.agent_label,
                    ok=True, summary="Kalite denetimi tamamlandı.",
                    tool_calls=1, provider=provider, model=model,
                )
            finally:
                with lock:
                    concurrent_now -= 1

        orch = MultiAgentOrchestrator(agent, budget=budget, worker_runner=runner)
        orch.bind_context(provider="antigravity_acp", model="test-model")
        res = orch.delegate_subtasks(
            goal_summary="Genel amaçlı çok bileşenli rehber hazırlama",
            conversation_id="conv-1",
            turn_id="turn-1",
            mode=Mode.ROOT,
            subtasks=[
                {"id": "arastirma", "role": "Araştırmacı", "objective": "Güncel kaynakları doğrula", "tool_profile": "research"},
                {"id": "gorsel", "role": "Görsel Üreticisi", "objective": "Özgün şema üret", "tool_profile": "media", "allow_mutations": True},
                {"id": "denetim", "role": "Kalite Denetçisi", "objective": "Sonuçları karşılaştır ve denetle", "tool_profile": "audit", "depends_on": ["arastirma", "gorsel"]},
            ],
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["completed_count"], 3)
        self.assertEqual(peak_concurrent, 2)
        self.assertEqual(orch.active_subagent_count(), 0)
        # Dependent auditor received verified outputs + live redirection from SharedTaskBoard
        self.assertIn("Btrfs/Snapper çekirdek belgeleri doğrulandı.", seen_briefs["denetim"])
        self.assertIn("/tmp/kapak.png", seen_briefs["denetim"])
        self.assertIn("Özet kısa ve kaynaklı olsun", seen_briefs["denetim"])

    def test_orchestrator_rejects_cycles_and_unknown_dependencies(self):
        agent = _make_fake_agent()
        orch = MultiAgentOrchestrator(agent)
        with self.assertRaisesRegex(ValueError, "döngü"):
            orch.delegate_subtasks(subtasks=[
                {"id": "a", "role": "A", "objective": "Görev A açıklaması", "depends_on": ["b"]},
                {"id": "b", "role": "B", "objective": "Görev B açıklaması", "depends_on": ["a"]},
            ])
        with self.assertRaisesRegex(ValueError, "bilinmeyen bağımlılık"):
            orch.delegate_subtasks(subtasks=[
                {"id": "a", "role": "A", "objective": "Görev A açıklaması", "depends_on": ["yok"]},
            ])

    def test_orchestrator_cancel_all_and_provider_switch(self):
        agent = _make_fake_agent()
        started = threading.Event()

        def slow_runner(*, spec, brief, allowed_capabilities, mode, provider, model, board, cancel_event):
            started.set()
            for _ in range(40):
                if cancel_event.is_set():
                    return SubtaskOutcome(
                        id=spec.id, role=spec.role, agent_label=spec.agent_label,
                        ok=False, summary="", error="İptal edildi.", cancelled=True,
                        provider=provider, model=model,
                    )
                time.sleep(0.02)
            return SubtaskOutcome(id=spec.id, role=spec.role, agent_label=spec.agent_label, ok=True, summary="Bitti")

        orch = MultiAgentOrchestrator(agent, worker_runner=slow_runner)
        orch.bind_context(provider="antigravity_acp", model="m1")
        out_box: dict = {}

        def _bg():
            out_box["res"] = orch.delegate_subtasks(
                subtasks=[{"id": "s1", "role": "Araştırmacı", "objective": "Uzun süren araştırma görevi"}]
            )

        t = threading.Thread(target=_bg)
        t.start()
        self.assertTrue(started.wait(timeout=2.0))
        orch.on_provider_switched("codex", "gpt-5")
        t.join(timeout=3.0)
        self.assertFalse(t.is_alive())
        self.assertTrue(out_box["res"]["cancelled"])
        self.assertEqual(orch.active_subagent_count(), 0)

    def test_mcp_subagent_scoped_token_least_privilege_and_revocation(self):
        agent = _make_fake_agent()
        mcp = YaverCoreMcpServer(agent)
        tok = mcp.configure_turn(mode=Mode.ROOT, conversation_id="c1", turn_id="t1")

        sub_tok = mcp.register_subagent_token(
            "Alt ajan · Araştırmacı",
            allowed_capabilities=frozenset({"web.search", "files.write_text"}),
            allow_mutations=False,
        )
        # tools/list exposes ONLY read-only web.search (files.write_text hidden, delegate_subtasks hidden)
        listed = mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, subagent_token=sub_tok)
        names = [t["name"] for t in listed["result"]["tools"]]
        self.assertIn("web_search", names)
        self.assertNotIn("files_write_text", names)
        self.assertNotIn("agent_delegate_subtasks", names)

        # Attempting mutating tool is blocked even in ROOT mode because allow_mutations=False
        denied = mcp.call_tool("files_write_text", {"path": "x.txt", "content": "hi"}, turn_token=tok, subagent_token=sub_tok)
        self.assertTrue(denied["isError"])
        self.assertIn("salt okunur", denied["content"][0]["text"].casefold())

        # Attempting recursive subagent delegation is blocked
        rec_denied = mcp.call_tool("agent_delegate_subtasks", {}, turn_token=tok, subagent_token=sub_tok)
        self.assertTrue(rec_denied["isError"])

        # Revoking token immediately blocks further calls
        mcp.revoke_subagent_token(sub_tok)
        revoked = mcp.call_tool("web_search", {"query": "test"}, turn_token=tok, subagent_token=sub_tok)
        self.assertTrue(revoked["isError"])
        self.assertIn("geçerli değil", revoked["content"][0]["text"].casefold())

    def test_acp_permission_gate_is_fail_closed(self):
        self.assertTrue(_is_yaver_mcp_permission({"toolCall": {"mcpServer": "yaver_core", "name": "mcp__yaver_core__web_search"}}))
        self.assertTrue(_is_yaver_mcp_permission({"toolCall": {"name": "mcp__yaver_core__files_read_text"}}))
        self.assertFalse(_is_yaver_mcp_permission({"toolCall": {"kind": "execute", "name": "bash"}}))
        self.assertFalse(_is_yaver_mcp_permission({"toolCall": {"kind": "write", "name": "write_file"}}))
        self.assertFalse(_is_yaver_mcp_permission({"toolCall": {"name": "invoke_subagent", "title": "yaver_core"}}))

    def test_format_live_turn_displays_turkish_multi_agent_roles(self):
        row = format_live_turn({
            "id": "turn-42",
            "title": "Kapsamlı araştırma ve içerik görevi",
            "started_at": "2026-12-16T18:40:00+03:00",
            "elapsed_ms": 4200,
            "provider": "antigravity_acp",
            "model": "gemini-4",
            "subagents": [
                {"id": "a1", "role": "Araştırmacı", "agent_label": "Alt ajan · Araştırmacı", "state": "çalışıyor", "detail_tr": "Kaynakları tarıyor"},
                {"id": "a2", "role": "Görsel", "agent_label": "Alt ajan · Görsel", "state": "tamamlandı", "detail_tr": "3 görsel hazır"},
            ],
            "records": [
                {"capability": "web.search", "agent_name": "Alt ajan · Araştırmacı", "ok": True, "verified": True, "elapsed_ms": 620, "summary": "OK"},
            ],
        })
        self.assertIn("Çoklu ajan:", row["displayNote"])
        self.assertIn("[Araştırmacı] çalışıyor", row["displayNote"])
        self.assertIn("[Görsel] tamamlandı", row["displayNote"])
        self.assertIn("[Alt ajan · Araştırmacı] web.search", row["technicalText"])
        self.assertIn("Aktif / kayıtlı alt ajan sayısı: 2", row["technicalText"])


if __name__ == "__main__":
    unittest.main()

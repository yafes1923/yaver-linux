"""Targeted unit and integration tests for Yaver Linux architectural consolidation."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QCoreApplication

from yaver_linux.agent.contracts import (
    ExecutionOutcome,
    ExecutionPlan,
    ExecutionState,
    RiskLevel,
    StepResult,
    StepState,
    TrustBoundary,
)
from yaver_linux.agent.service import AgentService
from yaver_linux.agent.task_context import TaskContextStore
from yaver_linux.agent.web_research import WebResearchToolService, sanitize_external_query
from yaver_linux.network.ranking import classify_source_authority, rrf_merge, score_and_rank_hits
from yaver_linux.network.ready_agenda import _extract_project_subject
from yaver_linux.network.subscription_limits import (
    fetch_subscription_limit_evidence,
    format_subscription_limit_section,
)
from yaver_linux.providers.codex import CodexProvider
from yaver_linux.security import Mode


class RankingAndResearchConsolidationTests(unittest.TestCase):
    def test_bm25_authority_ranks_official_docs_above_unrelated_turkish_noise(self):
        query = "cachyos güncellemesi yapmadan önce güvenlik kontrolü"
        hits = [
            {
                "url": "https://www.google.com/goto?url=https://example.com/a",
                "title": "Google Redirect",
                "snippet": "cachyos güncellemesi güvenlik",
            },
            {
                "url": "https://www.opentech.fund/about/security/",
                "title": "Open Technology Fund — Internet Freedom Security",
                "snippet": "security grants for open technology projects",
            },
            {
                "url": "https://wiki.cachyos.org/cachyos_basic/faq/",
                "title": "CachyOS Wiki — System Update & Troubleshooting FAQ",
                "snippet": "Before running pacman -Syu on CachyOS check Arch news and kernel updates.",
            },
            {
                "url": "https://wiki.archlinux.org/title/System_maintenance",
                "title": "System maintenance - ArchWiki",
                "snippet": "Upgrading the system safely, checking news before pacman -Syu updates.",
            },
        ]
        ranked = score_and_rank_hits(query, hits)
        urls = [h["url"] for h in ranked]
        self.assertIn(urls[0], {
            "https://wiki.cachyos.org/cachyos_basic/faq/",
            "https://wiki.archlinux.org/title/System_maintenance",
        })
        self.assertEqual(urls[-1], "https://www.google.com/goto?url=https://example.com/a")
        self.assertLess(
            urls.index("https://wiki.cachyos.org/cachyos_basic/faq/"),
            urls.index("https://www.opentech.fund/about/security/"),
        )
        self.assertEqual(classify_source_authority("https://wiki.archlinux.org/title/System_maintenance")[0], "official_docs")
        self.assertEqual(classify_source_authority("https://www.google.com/goto?url=x")[0], "redirect_unfetchable")

    def test_rrf_merge_combines_ranked_lists(self):
        l1 = [{"url": "https://a.example/1", "title": "A"}, {"url": "https://b.example/2", "title": "B"}]
        l2 = [{"url": "https://b.example/2", "title": "B"}, {"url": "https://c.example/3", "title": "C"}]
        merged = rrf_merge([l1, l2])
        self.assertEqual(merged[0]["url"], "https://b.example/2")
        self.assertEqual(len(merged), 3)

    def test_rss_release_subject_extracts_dxvk_not_wayland(self):
        subj = _extract_project_subject("DXVK 3.2 Released with Improved Frame Pacing on Wayland")
        self.assertEqual(subj, "DXVK")

    def test_subscription_limits_dynamic_formatting_no_hardcoded_gemini(self):
        fake_ev = {
            "GPT": {
                "family": "GPT",
                "verified": True,
                "rolling_window": "5 saatlik yenilenen oturum penceresi",
                "has_weekly_cap": True,
                "has_daily_cap": False,
                "dynamic_workload_based": True,
                "shared_quota_pool": False,
                "model_and_effort_dependent": True,
                "tiers_found": ["ChatGPT Plus", "ChatGPT Pro"],
                "coding_agent_note": "",
                "evidence_excerpts": ["Usage limits vary by model and task complexity."],
                "sources": [{"url": "https://help.openai.com/en/articles/11369540", "title": "OpenAI"}],
            },
            "Claude": {
                "family": "Claude",
                "verified": True,
                "rolling_window": "5 saatlik yenilenen oturum penceresi",
                "has_weekly_cap": True,
                "has_daily_cap": False,
                "dynamic_workload_based": True,
                "shared_quota_pool": True,
                "model_and_effort_dependent": True,
                "tiers_found": ["Pro", "Max"],
                "coding_agent_note": "Ortak kota havuzu.",
                "evidence_excerpts": ["Usage resets every five hours across Claude products."],
                "sources": [{"url": "https://support.claude.com/en/articles/11647753", "title": "Claude"}],
            },
        }
        lines, sources, ok = format_subscription_limit_section(["GPT", "Claude"], fake_ev)
        rendered = "\n".join(lines)
        self.assertTrue(ok)
        self.assertEqual(len(sources), 2)
        self.assertIn("GPT", rendered)
        self.assertIn("Claude", rendered)
        self.assertNotIn("Gemini", rendered)

    def test_subscription_limits_supports_unlisted_provider_via_search_broker(self):
        broker = MagicMock()
        broker.search.return_value = {
            "hits": [{"url": "https://docs.mistral.ai/usage/limits", "title": "Mistral Limits"}]
        }
        fake_reader = lambda u: {
            "url": u,
            "title": "Mistral Usage Limits",
            "text": "Mistral Pro subscription has daily limits and dynamic usage limits depending on model complexity. " * 4,
            "retrieved": "2026-11-27T07:00:00+03:00",
        }
        ev = fetch_subscription_limit_evidence(
            ["Mistral"], reader=fake_reader, force=True, search_broker=broker, endpoint="http://127.0.0.1:8888"
        )
        self.assertIn("Mistral", ev)
        self.assertTrue(ev["Mistral"]["verified"])
        self.assertTrue(ev["Mistral"]["has_daily_cap"])
        broker.search.assert_called_once()


class WebResearchToolServiceTests(unittest.TestCase):
    def test_sanitize_external_query_blocks_secrets_and_redacts_local_paths(self):
        from yaver_linux.security import PolicyError

        safe, redactions = sanitize_external_query(
            "systemd error in /home/alice/secret_project/app.conf for user@example.com on 192.168.1.45"
        )
        self.assertNotIn("/home/alice", safe)
        self.assertNotIn("user@example.com", safe)
        self.assertNotIn("192.168.1.45", safe)
        self.assertEqual(set(redactions), {"local_path", "email", "private_ip"})

        with self.assertRaises(PolicyError):
            sanitize_external_query("how to use token sk-proj-abcdefghijklmnopqrstuvwxyz123456")

        with self.assertRaises(PolicyError):
            sanitize_external_query("login error password=SuperSecretValue123")

    def test_web_research_capabilities_registered_and_record_task_context(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        with tempfile.TemporaryDirectory() as td:
            svc = AgentService(runtime_dir=Path(td) / "rt", workspace_root=Path(td))
            try:
                for cap in (
                    "web.search",
                    "web.read_page",
                    "web.read_pages",
                    "research.software_release",
                    "research.evidence_inspect",
                ):
                    spec = svc.registry.get(cap)
                    self.assertIsNotNone(spec, f"Missing registered capability: {cap}")
                    self.assertEqual(spec.risk, RiskLevel.READ_ONLY)
                    self.assertEqual(spec.category, "research")

                # Single canonical observer check
                self.assertIs(svc.observer, svc.unified_observer)
                snap = svc.observer.capture()
                self.assertIsInstance(snap.user_app_pids, dict)
                diff = snap.diff_from(snap)
                self.assertEqual(diff["started_apps"], [])
            finally:
                svc.close()

    def test_web_read_page_wraps_untrusted_content_and_persists_citation(self):
        with tempfile.TemporaryDirectory() as td:
            store = TaskContextStore(Path(td) / "ctx.db")
            fake_reader = lambda url, **kw: {
                "url": url,
                "title": "Systemd Service Unit Docs",
                "text": "Restart=on-failure configures automatic restart on non-zero exit.",
                "published": "2026-01-10",
                "retrieved": "2026-11-27T07:00:00+03:00",
            }
            wsvc = WebResearchToolService(
                task_context_store=store,
                conversation_id_getter=lambda: "conv-web-1",
                page_reader=fake_reader,
            )
            res = wsvc.web_read_page("https://www.freedesktop.org/software/systemd/man/systemd.service.html")
            self.assertTrue(res["ok"])
            self.assertEqual(res["untrusted"].source, TrustBoundary.EXTERNAL_WEB)
            ev = wsvc.research_evidence_inspect()
            self.assertTrue(ev["ok"])
            self.assertGreaterEqual(len(ev.get("citations") or ()), 1)
            self.assertIn("freedesktop.org", ev["citations"][0]["url"])


class PlannerAndLifecycleConsolidationTests(unittest.TestCase):
    def test_codex_multi_thread_isolation_and_v2_turn_options(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        p = CodexProvider()
        p.ready = True
        p.authenticated = True
        sent = []
        tid_counter = {"n": 0}

        def fake_request(method, params, cb, **kw):
            sent.append((method, params))
            if method == "thread/start":
                tid_counter["n"] += 1
                cb({"thread": {"ephemeral": True, "id": f"th-{tid_counter['n']}"}})
            elif method == "turn/start":
                cb({"turn": {"id": f"turn-{tid_counter['n']}"}})

        p._request = fake_request

        # 1. Start main chat turn -> thread th-1
        p.send("Merhaba", model="gpt-6.2-sol")
        self.assertEqual(p.thread_id, "th-1")
        p._dispatch({"method": "item/agentMessage/delta", "params": {"threadId": "th-1", "delta": "Selam"}})
        p._dispatch({"method": "turn/completed", "params": {"threadId": "th-1", "turn": {"id": "turn-1", "status": "completed"}}})
        self.assertEqual(p.thread_id, "th-1")
        self.assertFalse(p.busy)

        # 2. Run research turn on scope="research" with effort & output_schema -> thread th-2
        schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}
        self.assertTrue(p.reset_conversation(scope="research"))
        self.assertEqual(p.thread_id, "th-1")  # Main chat thread NOT wiped!
        p.send("Araştır", model="gpt-6.2-sol", scope="research", reasoning_effort="low", output_schema=schema)
        turn_call = [m for m in sent if m[0] == "turn/start"][-1][1]
        self.assertEqual(turn_call["threadId"], "th-2")
        self.assertEqual(turn_call["effort"], "low")
        self.assertEqual(turn_call["outputSchema"], schema)
        p._dispatch({"method": "item/agentMessage/delta", "params": {"threadId": "th-2", "delta": '{"ok":true}'}})
        p._dispatch({"method": "turn/completed", "params": {"threadId": "th-2", "turn": {"id": "turn-2", "status": "completed"}}})

        # 3. After research completes, chat thread is STILL th-1 and reused without new thread/start!
        self.assertEqual(p.thread_id, "th-1")
        thread_starts_before = sum(1 for m, _ in sent if m == "thread/start")
        p.send("Devam edelim", model="gpt-6.2-sol")
        thread_starts_after = sum(1 for m, _ in sent if m == "thread/start")
        self.assertEqual(thread_starts_before, thread_starts_after)
        last_turn = [m for m in sent if m[0] == "turn/start"][-1][1]
        self.assertEqual(last_turn["threadId"], "th-1")
        self.assertNotIn("outputSchema", last_turn)
        self.assertNotIn("effort", last_turn)
        p.close()


if __name__ == "__main__":
    unittest.main()

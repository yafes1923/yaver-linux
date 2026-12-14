"""Regression tests for Faz 6 final bug fixes:
1. Source isolation & relevance filtering (no stale links from prior turns or non-web tools).
2. Tam Yetki direct-execution audit logging in İşlem Geçmişi (tasks.sqlite3) & Sistem Olayları.
3. YaverPage live steering button wiring.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from yaver_linux.actions.store import TaskStore
from yaver_linux.agent.acp_runtime import AntigravityAcpRuntime
from yaver_linux.agent.contracts import ActionPlanStep, ExecutionPlan, RiskLevel
from yaver_linux.agent.runtime import (
    RuntimeToolRecord,
    collect_runtime_sources,
    filter_turn_sources,
)
from yaver_linux.agent.service import AgentService
from yaver_linux.security import Mode


class Phase6FinalBugFixTests(unittest.TestCase):
    def test_collect_runtime_sources_ignores_non_web_capabilities(self) -> None:
        target: list[dict[str, str]] = []
        seen: set[str] = set()
        payload = {
            "items": [
                {"title": "Linux Kernel", "url": "https://www.kernel.org/", "snippet": "7.3.8"}
            ]
        }
        self.assertFalse(collect_runtime_sources(target, seen, payload, "tasks.history"))
        self.assertFalse(collect_runtime_sources(target, seen, payload, "memory.search"))
        self.assertFalse(collect_runtime_sources(target, seen, payload, "desktop.capture_screen"))
        self.assertEqual(target, [])
        # Legitimate web capability IS collected
        self.assertTrue(collect_runtime_sources(target, seen, payload, "web.read_page"))
        self.assertEqual(len(target), 1)
        self.assertEqual(target[0]["url"], "https://www.kernel.org/")

    def test_filter_turn_sources_drops_unrelated_search_leads_but_keeps_cited_and_read(self) -> None:
        sources = [
            {
                "title": "The Linux Kernel Archives",
                "url": "https://www.kernel.org/",
                "domain": "www.kernel.org",
                "snippet": "Latest stable Linux kernel 7.3.8",
                "provenance": "search_lead",
            },
            {
                "title": "lite-xl/lite-xl releases",
                "url": "https://github.com/lite-xl/lite-xl/releases/tag/v2.1.8",
                "domain": "github.com",
                "snippet": "Lite XL v2.1.8 portable tar.gz",
                "provenance": "page_read",
            },
        ]
        filtered = filter_turn_sources(
            sources,
            answer="Lite XL (lite-xl/lite-xl v2.1.8) tar.gz arşivi ev dizinine kuruldu.",
            query="GitHub'da tar.gz olarak dağıtılan grafik metin düzenleyici kur",
        )
        urls = [s["url"] for s in filtered]
        self.assertIn("https://github.com/lite-xl/lite-xl/releases/tag/v2.1.8", urls)
        self.assertNotIn("https://www.kernel.org/", urls)

    def test_acp_runtime_drops_stale_queued_tool_record_from_prior_turn(self) -> None:
        agent = MagicMock()
        agent.registry = MagicMock()
        provider = MagicMock()
        rt = AntigravityAcpRuntime(provider, agent)
        rt._active = True
        rt._turn_token = 2
        stale_rec = RuntimeToolRecord(
            call_id="c-old",
            capability="web.read_page",
            tool_name="web_read_page",
            namespace="mcp_core",
            ok=True,
            summary_tr="Eski tur",
            data={"url": "https://www.kernel.org/", "title": "Kernel"},
        )
        emitted: list = []
        rt.events.sourcesUpdated.connect(lambda srcs: emitted.append(srcs))
        # Stale token 1 must be ignored when current turn token is 2
        rt._emit_tool_on_gui(stale_rec, 1)
        self.assertEqual(rt.turn_sources, [])
        self.assertEqual(emitted, [])
        # Current token 2 is accepted
        rt._emit_tool_on_gui(stale_rec, 2)
        self.assertEqual(len(rt.turn_sources), 1)
        self.assertEqual(rt.turn_sources[0]["url"], "https://www.kernel.org/")

    def test_direct_root_plan_persists_to_task_store_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = TaskStore(Path(tmp) / "tasks.sqlite3")
            try:
                svc = AgentService.__new__(AgentService)
                svc._task_store = store
                svc._approved_tool_plans = {}
                step = ActionPlanStep(
                    step_id="s1",
                    capability="packages.install_user_release",
                    title_tr="Resmî sürümü kullanıcı alanına kur",
                    params={"repo": "dail8859/NotepadNext"},
                )
                plan = ExecutionPlan(
                    plan_id="mcp-direct-test-1",
                    title_tr="Resmî sürümü kullanıcı alanına kur",
                    objective="NotepadNext kurulumu",
                    mode=Mode.ROOT.value,
                    steps=(step,),
                    max_risk=RiskLevel.MEDIUM,
                    created_monotonic=1.0,
                )
                import threading
                err: list[BaseException] = []
                def _worker() -> None:
                    try:
                        svc.register_direct_root_plan("call-direct-1", plan, persist=True)
                    except BaseException as exc:
                        err.append(exc)
                th = threading.Thread(target=_worker)
                th.start()
                th.join(5)
                self.assertEqual(err, [])
                self.assertIn("call-direct-1", svc._approved_tool_plans)

                rec = RuntimeToolRecord(
                    call_id="call-direct-1",
                    capability="packages.install_user_release",
                    tool_name="packages_install_user_release",
                    namespace="mcp_core",
                    ok=True,
                    summary_tr="NotepadNext v0.15 SHA-256 doğrulandı ve kuruldu.",
                    elapsed_ms=1420,
                    verified=True,
                )
                self.assertTrue(svc.record_runtime_tool(rec))
                done = store.recent(10)
                self.assertEqual(len(done), 1)
                self.assertEqual(done[0]["id"], "mcp-direct-test-1")
                self.assertEqual(done[0]["state"], "Tamamlandı")
                self.assertIn("NotepadNext v0.15", done[0]["result"])
            finally:
                store.close()

    def test_yaver_page_exposes_live_steer_and_stop_controls(self) -> None:
        qml = (Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui" / "YaverPage.qml").read_text(encoding="utf-8")
        self.assertIn("yaverSteerButton", qml)
        self.assertIn("backend.canRedirectTurn", qml)
        self.assertIn("backend.packages.cancel", qml)


if __name__ == "__main__":
    unittest.main()

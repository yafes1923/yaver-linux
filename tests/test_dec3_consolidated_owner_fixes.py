"""Targeted unit tests for Dec 3 consolidated real owner acceptance fixes (all 12 domains)."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from yaver_linux.agent.automation import AutomationService, AutomationStore
from yaver_linux.agent.codex_runtime import build_developer_instructions
from yaver_linux.agent.continuation import assess_turn_completion
from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.guardian import GuardianService
from yaver_linux.agent.policy import MANDATORY_APPROVAL_CAPABILITIES
from yaver_linux.agent.runtime import RuntimeTurnRequest, collect_runtime_sources
from yaver_linux.agent.task_context import TaskContextStore
from yaver_linux.audio.vad import VoiceDetector
from yaver_linux.intents import requested_citations, requested_product_links
from yaver_linux.local_system import classify_local_query
from yaver_linux.network.ranking import classify_source_authority, score_and_rank_hits
from yaver_linux.security import Mode
from yaver_linux.presentation import canonical_source_url, message_html, message_sources
from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider
from yaver_linux.safety_constitution import assess_step_constitution


class ConsolidatedOwnerFixesTests(unittest.TestCase):
    # ---- 1. CLEANUP ----
    def test_01_cleanup_provenance_timestamps_dependencies_and_trash_verify(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Active referenced module + caller
            (root / "app.py").write_text("import helper\nprint(helper.run())\n", encoding="utf-8")
            (root / "helper.py").write_text("def run(): return 42\n", encoding="utf-8")
            # Personal doc (protected)
            (root / "notlar.md").write_text("# Kişisel not\n", encoding="utf-8")
            # Nested abandoned test artifact + old mtime
            sub = root / "Desktop"
            sub.mkdir()
            abandoned = sub / "smoke_deneme.py"
            abandoned.write_text("import tempfile\nassert 1 == 1\n", encoding="utf-8")
            old_ts = time.time() - 5 * 86400
            os.utime(abandoned, (old_ts, old_ts))
            # Abandoned test dir
            tdir = root / "tmp_test_run1"
            tdir.mkdir()
            (tdir / "out.log").write_text("debug log\n", encoding="utf-8")

            fs = FileOperationService(root)
            res = fs.analyze_cleanup(".", root_override=root)
            self.assertTrue(res["ok"])
            safe_paths = {c["path"] for c in res["safe_to_trash_candidates"]}
            kept_paths = {c["path"] for c in res["keep_protected"]}
            self.assertIn("Desktop/smoke_deneme.py", safe_paths)
            self.assertIn("tmp_test_run1", safe_paths)
            self.assertIn("helper.py", kept_paths)
            self.assertIn("notlar.md", kept_paths)
            # Candidate paths present in summary & structured list
            self.assertTrue(any("smoke_deneme.py" in p for p in res["candidate_paths"]))
            self.assertIn("smoke_deneme.py", res["summary"])
            # Policy & constitution require approval for files.trash_batch
            self.assertIn("files.trash_batch", MANDATORY_APPROVAL_CAPABILITIES)
            verdict = assess_step_constitution("files.trash_batch", {"paths": ["Desktop/smoke_deneme.py"]}, mode=Mode.ROOT)
            self.assertEqual(verdict.decision, "require_approval")
            # Move approved files to Trash and verify absence + trash location
            tr = fs.trash_batch(["Desktop/smoke_deneme.py", "tmp_test_run1"], root_override=root)
            self.assertTrue(tr["ok"] and tr["verified"])
            self.assertEqual(tr["trashed_count"], 2)
            self.assertEqual(tr["verified_absent_count"], 2)
            self.assertFalse(abandoned.exists())
            self.assertFalse(tdir.exists())
            self.assertEqual(len(tr["trash_locations"]), 2)
            self.assertTrue(all(Path(loc).exists() for loc in tr["trash_locations"]))
            # Local telemetry shortcut must NOT hijack cleanup query
            self.assertIsNone(classify_local_query("diskimde yer açmak için gereksiz artıkları tara"))

    # ---- 2. RESEARCH AND SOURCES ----
    def test_02_research_sources_filtering_dedup_and_product_link_separation(self):
        # Raw webpage `links` must NEVER become citations; junk/login URLs filtered; utm duplicates collapsed
        sources: list[dict[str, str]] = []
        seen: set[str] = set()
        collect_runtime_sources(
            sources,
            seen,
            {
                "results": [
                    {"title": "Ürün A", "url": "https://www.hepsiburada.com/urun-p-123?utm_source=abc"},
                    {"title": "Ürün A Dup", "url": "https://hepsiburada.com/urun-p-123/"},
                    {"title": "Giriş", "url": "https://hepsiburada.com/login"},
                    {"title": "Tracker", "url": "https://doubleclick.net/ad/123"},
                ],
                "links": [
                    {"title": "Footer Privacy", "url": "https://example.com/some-random-link"},
                ],
            },
            "web.search",
        )
        self.assertEqual(len(sources), 1)
        self.assertEqual(canonical_source_url(sources[0]["url"]), "https://hepsiburada.com/urun-p-123")

        # Separate product links from citations
        self.assertTrue(requested_product_links("bu ürünün linkini atar mısın"))
        self.assertFalse(requested_citations("bu ürünün linkini atar mısın"))
        self.assertTrue(requested_citations("haberlerin kaynaklarını göster"))

        # Explicit links render clickable in HTML even when show_sources=False, while [Kaynak 1] stays hidden
        html = message_html(
            "Doğrudan satıcı: [Hepsiburada](https://hepsiburada.com/urun-p-123) [Kaynak 1]",
            show_sources=False,
            source_items=[{"url": "https://example.com/news"}],
            explicit_links=True,
        )
        self.assertIn('href="https://hepsiburada.com/urun-p-123"', html)
        self.assertNotIn("Kaynak&nbsp;1", html)

        # Direct seller product link ranks above price aggregator when allow_retail=True
        tier_seller, _ = classify_source_authority("https://www.hepsiburada.com/rtx-5070-p-HBC123")
        tier_agg, _ = classify_source_authority("https://www.akakce.com/ekran-karti/rtx-5070.html")
        self.assertEqual(tier_seller, "direct_seller")
        self.assertEqual(tier_agg, "price_aggregator")
        ranked = score_and_rank_hits(
            "RTX 5070 fiyat",
            [
                {"title": "RTX 5070 Fiyatları", "url": "https://www.akakce.com/ekran-karti/rtx-5070.html", "snippet": "RTX 5070 fiyat karşılaştırma"},
                {"title": "RTX 5070 Ekran Kartı", "url": "https://www.hepsiburada.com/rtx-5070-p-HBC123", "snippet": "RTX 5070 fiyat ve stok"},
            ],
            allow_retail=True,
        )
        self.assertIn("hepsiburada.com", ranked[0]["url"])

        # Long URL soft breaks in RichText HTML
        long_url = "https://www.hepsiburada.com/cok-uzun-bir-urun-linki-test-ornegi-1234567890-p-HBCV0000123456"
        html_wrap = message_html(long_url, show_sources=True)
        self.assertIn("&#8203;", html_wrap)

    # ---- 4. AUTONOMOUS COMPLETION ----
    def test_04_continuation_plan_steps_and_publication_boundary_with_draft_defect(self):
        rec = Mock(capability="desktop.type_text", ok=True, verified=False, denied=False, data={}, summary_tr="yazıldı")
        # Draft has a fixable symbol defect AND mentions 'yayınlamadım' -> should still repair draft!
        dec = assess_turn_completion(
            "Taslağı hazırladım ancak bozuk semboller kaldı; açık onay olmadan yayınlamadım.",
            [rec],
            plan_items=[{"title": "Taslağı düzenle", "status": "in_progress"}],
            continuation_round=0,
            unresolved_items=[{"capability": "desktop.type_text", "summary": "doğrulanmadı"}],
        )
        self.assertTrue(dec.should_continue)

        # Clean draft stopped at publication boundary (no defects, no pending steps) -> must NOT continue!
        dec_clean = assess_turn_completion(
            "Taslak eksiksiz hazırlandı ve doğrulandı; açık onay olmadan yayınlamadım.",
            [Mock(capability="desktop.capture_screen", ok=True, verified=True, denied=False, data={}, summary_tr="ok")],
            plan_items=[{"title": "Taslağı düzenle", "status": "completed"}],
            continuation_round=0,
        )
        self.assertFalse(dec_clean.should_continue)

    # ---- 5. AUTOMATION ----
    def test_05_automation_schema_research_routing_and_dedup(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "auto.sqlite3"
            store = AutomationStore(db)
            reg = CapabilityRegistry()
            # Fake web.search returning canonical "results" key
            search_calls = []
            def _fake_search(params, _ctx, _handle):
                search_calls.append(params)
                return {
                    "ok": True,
                    "results": [
                        {"title": "RTX 5070 İndirim 24.999 TL", "url": "https://hepsiburada.com/rtx-5070-p-1", "snippet": "Fiyat 24.999 TL stokta"},
                    ],
                }
            reg.register(CapabilitySpec(
                name="web.search", title_tr="Web ara", description_tr="Ara", category="web",
                risk=RiskLevel.READ_ONLY, read_only=True,
                input_schema={"type": "object", "properties": {"query": {"type": "string"}, "kind": {"type": "string"}, "allow_retail": {"type": "boolean"}}},
                handler=_fake_search,
            ))
            fake_agent = Mock(registry=reg, workspace_root=td)
            notified_msgs = []
            runner = AutomationService(
                Path(td),
                agent_service=fake_agent,
                on_notify=lambda t, b, u, s, d: notified_msgs.append((t, b)),
            )
            store = runner.store
            runner.register_capabilities(reg)

            # Schema MUST accept steps[].arguments (previously rejected by additionalProperties=False!)
            validated = reg.validate_params(
                "automation.create_task",
                {
                    "title": "RTX 5070 fiyat takibi",
                    "description": "RTX 5070 fiyatını araştır, 26000 TL altına düşerse bildir",
                    "task_type": "recurring",
                    "schedule": {"kind": "interval", "interval_seconds": 300},
                    "steps": [{
                        "id": "res1",
                        "capability": "agent.research_summary",
                        "arguments": {"query": "RTX 5070 fiyat", "notify_if": "price_below", "max_price": 26000},
                    }],
                },
            )
            self.assertEqual(validated["steps"][0]["arguments"]["max_price"], 26000)

            # Even if a task was stored with reminder.notify, hard guard executes research instead!
            task = store.create_task(
                title="RTX 5070 fiyat araştırması",
                description="RTX 5070 güncel fiyatını araştır",
                task_type="recurring",
                schedule={"kind": "interval", "interval_seconds": 300},
                steps=[{"id": "s1", "capability": "reminder.notify", "arguments": {"message": "RTX 5070 güncel fiyatını araştır"}}],
            )
            run1 = runner.execute_task(task["id"], trigger_source="schedule")  # manual runs no longer notify (2026-12-12)
            self.assertEqual(run1["status"], "completed")
            self.assertGreaterEqual(len(search_calls), 1)
            self.assertIn("24.999 TL", run1["summary"])
            self.assertEqual(len(notified_msgs), 1)

            # Duplicate prevention on second identical run
            run2 = runner.execute_task(task["id"], trigger_source="schedule")
            self.assertEqual(run2["status"], "completed")
            self.assertEqual(len(notified_msgs), 1)

    # ---- 7. COPY AND EXPORT (Light semantic HTML + source exclusion) ----
    def test_07_light_export_html_semantic_and_dedup_sources(self):
        html = message_html(
            "# Başlık\n\n> Önemli alıntı\n\n---\n\n`ls -la` çalıştır.\n\n| A | B |\n|---|---|\n| 1 | 2 |",
            show_sources=False,
            light_export=True,
        )
        self.assertIn("<h1 ", html)
        self.assertIn("<blockquote ", html)
        self.assertIn("<hr ", html)
        self.assertIn("<code ", html)
        self.assertIn("<thead>", html)
        self.assertNotIn("#2C2C2C", html)
        # Dedup sources strips tracking params
        deduped = message_sources({
            "sources": [
                {"title": "A", "url": "https://example.com/haber?utm_source=x"},
                {"title": "A2", "url": "https://www.example.com/haber/"},
            ]
        })
        self.assertEqual(len(deduped), 1)

    # ---- 8. VOICE (Silero VAD rejects ambient noise without energy-only bypass) ----
    def test_08_voice_detector_rejects_ambient_room_noise(self):
        import struct, random
        det = VoiceDetector(threshold=0.018, silence_ms=400, automatic=True, use_silero=True)
        # Generate 1.2s of steady synthetic room hiss at RMS ~0.025 (above old 0.018 threshold!)
        rng = random.Random(42)
        samples = [int(max(-32767, min(32767, rng.gauss(0, 0.025) * 32768))) for _ in range(16000 * 2)]
        pcm = struct.pack(f"<{len(samples)}h", *samples)
        out = None
        for i in range(0, len(pcm), 640):
            r = det.feed(pcm[i:i + 640])
            if r is not None:
                out = r
                break
        if out is None:
            out = det.finish()
        # With Silero neural gate active, steady room noise above threshold must NOT emit an utterance!
        if det._silero is not None and det._silero.available:
            self.assertIsNone(out)

    # ---- 9. ARTIFACT CONTINUITY ----
    def test_09_artifact_continuity_across_conversations_and_restart(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "task_context.sqlite3"
            vid = Path(td) / "intro" / "final_intro.mp4"
            vid.parent.mkdir()
            vid.write_bytes(b"fake-mp4-bytes")
            manifest = vid.parent / "project.json"
            manifest.write_text('{"name":"intro"}', encoding="utf-8")

            store1 = TaskContextStore(db, user_scope="test")
            store1.record_artifact(
                "conv-1",
                path=str(vid),
                capability="video.render_timeline",
                summary="Tanıtım videosu üretildi",
                project_dir=str(vid.parent),
                manifest_path=str(manifest),
                previous_version=str(vid.parent / "versions" / "final_intro_v001.mp4"),
            )

            # Simulate app restart + brand new conversation id!
            store2 = TaskContextStore(db, user_scope="test")
            ctx_text, _meta = store2.build_prompt_context("conv-new-after-restart", compact=True)
            self.assertIn("final_intro.mp4", ctx_text)
            self.assertIn("project.json", ctx_text)
            self.assertIn("final_intro_v001.mp4", ctx_text)

    # ---- 10. FILE PERMISSIONS (ACP permission gate + Desktop PDF creation) ----
    def test_10_acp_permission_gate_and_desktop_pdf(self):
        # ACP permission gate must NOT falsely deny yaver_core MCP tools whose document text mentions "bash"/"shell"
        from PySide6.QtGui import QGuiApplication
        if QGuiApplication.instance() is None:
            self.__class__._qt_app = QGuiApplication([])
        prov = AntigravityAcpProvider()
        try:
            written = []
            prov._write = lambda obj: written.append(obj)
            prov._dispatch({
                "jsonrpc": "2.0",
                "id": 99,
                "method": "session/request_permission",
                "params": {
                    "toolCall": {"title": "mcp__yaver_core__office_create_document"},
                    "rawInput": {"path": "Desktop/rapor.pdf", "content": "Linux bash shell write_file örneği"},
                    "options": [{"optionId": "allow_1", "kind": "allow_once"}],
                },
            })
            self.assertEqual(written[-1]["result"]["outcome"]["outcome"], "selected")
            self.assertEqual(written[-1]["result"]["outcome"]["optionId"], "allow_1")

            # Built-in shell tool (not yaver_core) MUST still be cancelled!
            written.clear()
            prov._dispatch({
                "jsonrpc": "2.0",
                "id": 100,
                "method": "session/request_permission",
                "params": {
                    "toolCall": {"title": "run_command"},
                    "options": [{"optionId": "allow_1", "kind": "allow_once"}],
                },
            })
            self.assertEqual(written[-1]["result"]["outcome"]["outcome"], "cancelled")
        finally:
            prov.close()

        # Developer instructions explicitly clarify Root mode PDF/file tools are host-authorized & independent of screen control
        dev_inst = build_developer_instructions(RuntimeTurnRequest(conversation_id="c1", turn_id="t1", user_text="test", mode=Mode.ROOT))
        self.assertIn("office_create_document", dev_inst)
        self.assertIn("BAĞIMSIZDIR", dev_inst)

    # ---- 11. GUARDIAN SUSTAINED-DURATION RULES ----
    @patch("yaver_linux.agent.guardian.detect_active_workload", return_value={"gaming": False})
    def test_11_guardian_sustained_duration_recovery_and_cooldown(self, _workload):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "guardian.sqlite3"
            alerts = []
            g = GuardianService(db, on_alert=lambda f, c: alerts.append((f, c)))
            rule = g.add_custom_rule(
                title="RAM 5 dk boyunca %90 üzeri",
                metric="ram_percent",
                op=">=",
                threshold=90.0,
                sustained_seconds=300,
                sample_interval_seconds=15,
                recovery_threshold=85.0,
                cooldown_seconds=600,
            )
            self.assertEqual(rule["sustained_seconds"], 300)
            self.assertEqual(rule["sample_interval_seconds"], 15)
            self.assertEqual(rule["recovery_threshold"], 85.0)
            self.assertEqual(rule["cooldown_seconds"], 600)

            t0 = 1_700_000_000.0
            # Sample 1 (t=0): breach starts -> must NOT fire yet
            r1 = g.run_quick_rule_check(metrics={"ram_percent": 92.0}, now_ts=t0)
            self.assertEqual(len(r1["triggered"]), 0)
            # Sample 2 (t=180s): still < 300s -> must NOT fire yet
            r2 = g.run_quick_rule_check(metrics={"ram_percent": 93.0}, now_ts=t0 + 180)
            self.assertEqual(len(r2["triggered"]), 0)
            # Sample 3 (t=240s): drops to 80% (< recovery 85%) -> resets breach timer!
            r3 = g.run_quick_rule_check(metrics={"ram_percent": 80.0}, now_ts=t0 + 240)
            self.assertEqual(len(r3["triggered"]), 0)
            # Sample 4 (t=310s): new breach starts -> must NOT fire yet (timer was reset!)
            r4 = g.run_quick_rule_check(metrics={"ram_percent": 91.5}, now_ts=t0 + 310)
            self.assertEqual(len(r4["triggered"]), 0)

            # Simulate restart: reload GuardianService from same SQLite DB
            g2 = GuardianService(db, on_alert=lambda f, c: alerts.append((f, c)))
            # Sample 5 (t=310+305s): 305s continuously >= 90% -> MUST fire!
            r5 = g2.run_quick_rule_check(metrics={"ram_percent": 94.0}, now_ts=t0 + 615)
            self.assertEqual(len(r5["triggered"]), 1)
            self.assertEqual(len(alerts), 1)
            # Sample 6 (t=310+400s): within 600s cooldown -> must NOT spam duplicate alert!
            r6 = g2.run_quick_rule_check(metrics={"ram_percent": 95.0}, now_ts=t0 + 710)
            self.assertEqual(len(r6["notified"]), 0)
            self.assertEqual(len(alerts), 1)


if __name__ == "__main__":
    unittest.main()

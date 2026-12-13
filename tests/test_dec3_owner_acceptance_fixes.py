"""Unit & integration tests for 2026-12-03 owner acceptance fixes.

Covers:
  - Automation Turkish scheduling (immediate, once, daily, weekly, monthly, interval, conditional)
  - Duplicate desktop notification elimination & spoken notification dispatch
  - Proactive monitoring NL routing -> persistent Guardian rules
  - Multilingual pronunciation dictionary & Video Studio configured TTS + subtitle preservation + versioning
  - Pocket TTS idle model unloading
  - General intent routing (local video/file/desktop tasks never hijacked by web search),
    hibernated provider wake-up, and Auto search mode Exa fallback.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from yaver_linux.agent.automation import (
    AutomationService,
    AutomationStore,
    compute_next_run,
    describe_schedule_tr,
)
from yaver_linux.agent.guardian import GuardianService
from yaver_linux.agent.video_studio import VideoStudioService, _build_ass_style_line
from yaver_linux.audio.pronunciation import (
    load_pronunciation_dictionary,
    normalize_for_speech,
    save_user_pronunciation_entry,
)
from yaver_linux.intents import network_intent
from yaver_linux.local_system import classify_local_query
from yaver_linux.network.search import SearchBroker


class Dec3OwnerAcceptanceFixesTests(unittest.TestCase):
    def test_1_automation_schedules_and_turkish_labels(self) -> None:
        ref = datetime(2026, 2, 15, 10, 0, tzinfo=timezone.utc)
        # Immediate
        nxt_imm = compute_next_run({"kind": "immediate"}, after_utc=ref)
        self.assertEqual(nxt_imm, ref)
        self.assertIn("Hemen", describe_schedule_tr({"kind": "immediate"}))
        # Monthly clamping (Feb 31 -> Feb 28)
        nxt_m = compute_next_run({"kind": "monthly", "day_of_month": 31, "time_hhmm": "09:00"}, after_utc=ref)
        self.assertIsNotNone(nxt_m)
        self.assertEqual(nxt_m.day, 28)
        self.assertIn("Aylık", describe_schedule_tr({"kind": "monthly", "day_of_month": 31, "time_hhmm": "09:00"}))
        # Conditional Turkish metric label (no raw internal identifier)
        cond_lbl = describe_schedule_tr({"kind": "interval"}, {"metric": "cpu_temp_c", "op": ">=", "threshold": 80})
        self.assertIn("İşlemci sıcaklığı", cond_lbl)
        self.assertNotIn("cpu_temp_c", cond_lbl)

    def test_2_no_duplicate_desktop_notifications_and_independent_spoken(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            events: list[tuple[str, str, str, bool, bool]] = []
            svc = AutomationService(
                Path(td),
                mode_getter=lambda: "Sadece Öneri",
                on_notify=lambda t, b, u, sp, desk=True: events.append((t, b, u, sp, desk)),
            )
            task = svc.store.create_task(
                title="Su iç",
                description="Bir bardak su içmeyi unutma.",
                task_type="one_time",
                schedule={"kind": "immediate"},
                notify_desktop=True,
                notify_spoken=True,
            )
            res = svc.execute_task(task["id"], trigger_source="manual")
            self.assertTrue(res["ok"])
            # MUST fire ONCE, never twice!
            self.assertEqual(len(events), 1)
            self.assertTrue(events[0][3])  # spoken=True
            self.assertTrue(events[0][4])  # desktop=True

            # Spoken-only task (notify_desktop=False, notify_spoken=True)
            events.clear()
            task2 = svc.store.create_task(
                title="Sadece Sesli",
                description="Sesli bildirim denemesi.",
                task_type="one_time",
                schedule={"kind": "immediate"},
                notify_desktop=False,
                notify_spoken=True,
            )
            res2 = svc.execute_task(task2["id"], trigger_source="manual")
            self.assertTrue(res2["ok"])
            self.assertEqual(len(events), 1)
            self.assertTrue(events[0][3])   # spoken=True
            self.assertFalse(events[0][4])  # desktop=False

    def test_3_proactive_monitoring_not_hijacked_and_guardian_custom_rules(self) -> None:
        # Must NOT be intercepted as instant telemetry
        for phrase in (
            "CPU sıcaklığı 80 dereceyi geçerse beni uyar",
            "Ekran kartı 85 derece olursa haber ver",
            "Disk %90 dolarsa sesli bildir",
            "RAM kullanımı %85'i aşarsa takip et ve uyar",
        ):
            self.assertIsNone(classify_local_query(phrase), f"Should not hijack: {phrase}")

        with tempfile.TemporaryDirectory() as td:
            g = GuardianService(Path(td))
            res = g._cap_configure(
                {
                    "enabled": True,
                    "add_rule": {
                        "title": "CPU 80°C Üstü Uyarısı",
                        "metric": "cpu_temp_c",
                        "op": ">=",
                        "threshold": 80,
                        "severity": "high",
                        "notify_desktop": True,
                        "notify_spoken": True,
                    },
                },
                {},
                None,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(g.get_config()["enabled"])
            self.assertEqual(len(g.get_config()["custom_rules"]), 1)
            # Re-open from disk to prove persistence
            g2 = GuardianService(Path(td))
            self.assertTrue(g2.get_config()["enabled"])
            self.assertEqual(len(g2.get_config()["custom_rules"]), 1)
            # Trigger custom rule against synthetic high-temp snapshot
            snap = {
                "collected_at": "2026-12-03T10:00:00+00:00",
                "cpu_percent": 30.0,
                "ram_avail_pct": 55.0,
                "disk_root_pct": 40.0,
                "temps": {"available": True, "cpu_c": 84.5, "gpu_edge_c": 45.0, "nvme_c": 38.0, "hw_limits": {}},
                "gpu": {"available": True},
                "psi": {},
                "smart": {"available": False},
                "ssd_io": {"available": False},
                "failed_services": [],
                "journal": {"available": True, "oom": [], "amdgpu_errors": [], "kwin_errors": [], "auth_failures": []},
                "vulnerabilities": {"available": True, "matched": [], "advisory_fresh": True},
                "ports": [],
                "persistence": [],
                "workload": {"gaming": False, "compiling": False, "rendering": False},
                "jarvis_pss_mib": 190.0,
                "jarvis_procs": 2,
            }
            findings = g2.evaluate_snapshot(snap)
            custom_hits = [f for f in findings if str(f.get("rule_id", "")).startswith("custom_")]
            self.assertEqual(len(custom_hits), 1)
            self.assertTrue(custom_hits[0]["notify_spoken"])

    def test_4_multilingual_pronunciation_and_subtitle_preservation(self) -> None:
        spoken_tr = normalize_for_speech("CachyOS'te KDE Plasma Wayland ve PySide6 ile çalışır.", language="tr")
        self.assertIn("Keşiyos'te", spoken_tr)
        self.assertIn("Veylend", spoken_tr)
        self.assertIn("Paysayd altı", spoken_tr)

        # User-extensible JSON dictionary
        with tempfile.TemporaryDirectory() as td:
            dpath = Path(td) / "pronunciation.json"
            save_user_pronunciation_entry("Hyprland", "Haypırlend", language="tr", custom_dict_path=dpath)
            loaded = load_pronunciation_dictionary("tr", custom_dict_path=dpath)
            self.assertEqual(loaded["Hyprland"], "Haypırlend")
            self.assertEqual(loaded["CachyOS"], "Keşiyos")
            spoken_custom = normalize_for_speech("Hyprland ve CachyOS", language="tr", custom_dict_path=dpath)
            self.assertIn("Haypırlend", spoken_custom)
            self.assertIn("Keşiyos", spoken_custom)

        # Safe area margins at 1080p
        style = _build_ass_style_line("youtube_clean", width=1920, height=1080)
        parts = style.split(",")
        self.assertGreaterEqual(int(parts[19]), 100)  # MarginL
        self.assertGreaterEqual(int(parts[20]), 100)  # MarginR
        self.assertGreaterEqual(int(parts[21]), 80)   # MarginV

    def test_5_video_version_preservation_and_configured_tts_subtitles(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            proj = ws / "demo_vid"
            out_dir = proj / "output"
            out_dir.mkdir(parents=True)
            v1 = out_dir / "final.mp4"
            v1.write_bytes(b"fake-mp4-v1-content")

            svc = VideoStudioService(
                workspace_root_fn=lambda: str(ws),
                preferences_getter=lambda: {"ttsEngine": "pocket", "pocketVoice": "male_1", "speechRate": 0.95},
            )
            archived = svc._preserve_existing_version(v1, proj, ws)
            self.assertTrue(archived.startswith("demo_vid/versions/final_v001_"))
            self.assertEqual((ws / archived).read_bytes(), b"fake-mp4-v1-content")

            # Verify tts_export preserves written spelling in subtitles while normalizing spoken text
            fake_pcm = b"\x00\x00" * 24000
            with patch("yaver_linux.audio.configured_tts.ConfiguredTTSSynthesizer.synthesize", return_value=(fake_pcm, 24000, "Keşiyos üzerinde Carvis.")) as mock_syn:
                with patch("yaver_linux.audio.configured_tts.ConfiguredTTSSynthesizer.close"):
                    res = svc.tts_export(
                        segments=[{"id": "intro", "text": "CachyOS üzerinde Yaver."}],
                        output_wav="demo_vid/audio/narration.wav",
                        project_dir="demo_vid",
                        ctx={"workspace_root": str(ws)},
                    )
            self.assertTrue(res["ok"])
            self.assertEqual(mock_syn.call_count, 1)
            srt_txt = (ws / res["srt_path"]).read_text(encoding="utf-8")
            ass_txt = (ws / res["ass_path"]).read_text(encoding="utf-8")
            self.assertIn("CachyOS üzerinde Yaver.", srt_txt)
            self.assertIn("CachyOS üzerinde Yaver.", ass_txt)
            self.assertNotIn("Keşiyos", srt_txt)
            self.assertEqual(res["segments"][0]["spoken_text"], "Keşiyos üzerinde Carvis.")

    def test_6_local_media_intent_never_hijacked_and_auto_search_uses_exa(self) -> None:
        # Local video revision + screen recording containing "güncel", "canlı", "yeni sürüm" must NOT route to web search!
        for prompt in (
            "Önceki tanıtım videosunu revize et, güncel özellikleri ekle ve canlı ekran kaydı al.",
            "Yaver videosunu güncelle, yeni sürüm özelliklerini göster ve tekrar render et.",
            "Masaüstü ekran görüntüsü al ve proje dosyasını bugün için düzenle.",
        ):
            self.assertIsNone(network_intent(prompt), f"Misrouted local task to web search: {prompt}")

        # Explicit web search still routes properly
        self.assertIsNotNone(network_intent("internette CachyOS son sürümünü araştır"))
        self.assertIsNotNone(network_intent("/ara CachyOS kernel"))

        # Auto search mode respects configured Exa when Brave & Serper are not configured
        class _FakeExa:
            def search(self, query, **kwargs):
                return {
                    "hits": [{"title": "Exa Hit", "url": "https://example.org/a", "snippet": "ok", "provider": "Exa"}],
                    "images": [],
                    "provider": "Exa",
                }
        broker = SearchBroker(exa=_FakeExa())
        res = broker.search(
            "linux kernel release",
            provider="auto",
            configured=False,
            serper_configured=False,
            exa_configured=True,
            exa_mode="lite",
        )
        self.assertEqual(res["routing"]["selected"], "exa")
        self.assertEqual(len(res["hits"]), 1)

    def test_7_bounded_autonomous_continuation_and_blocker_boundaries(self) -> None:
        from types import SimpleNamespace
        from yaver_linux.agent.continuation import assess_turn_completion

        ok_rec = SimpleNamespace(capability="files.write_text", ok=True, denied=False, data={}, summary_tr="Yazıldı")
        # 1. Self-reported broken symbols / unfinished formatting WITHOUT blocker -> auto-continue!
        dec1 = assess_turn_completion(
            "Taslağı hazırladım ancak bozuk semboller ve eksik biçimlendirme tespit ettim.",
            [ok_rec],
            continuation_round=0,
            max_rounds=2,
        )
        self.assertTrue(dec1.should_continue)
        self.assertIn("OTONOM DOĞRULAMA", dec1.continuation_prompt)

        # 2. Unfinished plan items WITHOUT blocker -> auto-continue!
        dec2 = assess_turn_completion(
            "İlk bölümü yazdım.",
            [ok_rec],
            plan_items=[
                {"title": "Başlık ekle", "status": "completed"},
                {"title": "Görsel ve kaynakları ekle", "status": "in_progress"},
            ],
            continuation_round=0,
            max_rounds=2,
        )
        self.assertTrue(dec2.should_continue)

        # 3. Genuine publication / permission approval boundary -> NEVER bypass, STOP!
        dec3 = assess_turn_completion(
            "Taslağı hazırladım; yayınlama onayı olmadan yayınlamadım, onayınız gerekiyor.",
            [ok_rec],
            continuation_round=0,
            max_rounds=2,
        )
        self.assertFalse(dec3.should_continue)
        self.assertTrue(dec3.blocker_detected)

        # 4. Budget exhausted -> STOP and report unresolved issues honestly!
        dec4 = assess_turn_completion(
            "Hâlâ bozuk karakterler görünüyor.",
            [ok_rec],
            continuation_round=2,
            max_rounds=2,
        )
        self.assertFalse(dec4.should_continue)
        self.assertEqual(dec4.reason, "budget_exhausted")
        self.assertTrue(dec4.detected_issues)

    def test_8_rich_copy_utf8_export_and_scheduled_research(self) -> None:
        from types import SimpleNamespace
        from yaver_linux.controller import Controller

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # Test HTML + UTF-8 export helpers directly on a lightweight stub
            stub = SimpleNamespace(
                _messages=[
                    {"role": "user", "text": "CachyOS **performans** özeti", "time": "2026-12-03T10:00:00+00:00", "status": ""},
                    {
                        "role": "assistant",
                        "text": "### Başlık\n- **Madde 1**: Türkçe karakterler (ğüşıöçİ)\n- [KDE](https://kde.org)",
                        "time": "2026-12-03T10:00:05+00:00",
                        "status": "",
                        "sources": [{"title": "KDE", "url": "https://kde.org"}],
                    },
                ],
                formatDateTime=lambda t: "03.12.2026 13:00",
                _record=lambda *_a, **_k: None,
            )
            stub._conversation_export = lambda msgs: Controller._conversation_export(stub, msgs)
            html_out = Controller._conversation_export_html(stub, stub._messages)
            self.assertIn("<b>Madde 1</b>", html_out)
            self.assertIn("<h3", html_out)
            self.assertIn("https://kde.org", html_out)
            self.assertIn("ğüşıöçİ", html_out)

            txt_path = tmp / "sohbet_cikti"
            ok = Controller.exportConversation(stub, str(txt_path))
            self.assertTrue(ok)
            written = (tmp / "sohbet_cikti.txt").read_text(encoding="utf-8")
            self.assertIn("Türkçe karakterler (ğüşıöçİ)", written)
            self.assertIn("https://kde.org", written)

            # Test scheduled research step execution (`web.fetch_news`)
            fake_digest = SimpleNamespace(
                handler=lambda args, ctx, h: {
                    "ok": True,
                    "items": [{"title": "CachyOS Aralık Güncellemesi", "url": "https://cachyos.org", "published": "2026-12-03"}],
                    "summary": "1 doğrulanmış Linux haberi derlendi.",
                }
            )
            fake_agent = SimpleNamespace(
                workspace_root=str(tmp),
                registry={"research.news_digest": fake_digest},
            )
            svc = AutomationService(tmp / "rt", agent_service=fake_agent, mode_getter=lambda: "Sadece Öneri")
            t = svc.store.create_task(
                title="Günlük Linux Özeti",
                task_type="recurring",
                schedule={"kind": "daily", "time_hhmm": "09:00"},
                steps=[{"id": "news", "capability": "web.fetch_news", "arguments": {"query": "Linux CachyOS haberleri"}}],
                workspace_root=str(tmp),
                notify_desktop=False,
            )
            res = svc.execute_task(t["id"], trigger_source="manual")
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "completed")
            reports = list((tmp / "automation_reports").glob("*.md"))
            self.assertEqual(len(reports), 1)
            self.assertIn("CachyOS Aralık Güncellemesi", reports[0].read_text(encoding="utf-8"))

    def test_9_web_fallback_clickable_links_and_portal_permission_tool(self) -> None:
        from yaver_linux.agent.codex_runtime import CORE_TOP_LEVEL_CAPABILITIES
        from yaver_linux.agent.runtime import collect_runtime_sources

        self.assertIn("desktop.screen_share_start", CORE_TOP_LEVEL_CAPABILITIES)
        self.assertIn("desktop.request_control_permission", CORE_TOP_LEVEL_CAPABILITIES)

        sources: list[dict[str, str]] = []
        seen: set[str] = set()
        # Harvest verified clickable links from browser fallback and visible browser open_url
        collect_runtime_sources(
            sources, seen,
            {"ok": True, "final_url": "https://kde.org/announcements/plasma/6/6.8.2/", "title": "KDE Plasma 6.8.2"},
            "browser.navigate",
        )
        collect_runtime_sources(
            sources, seen,
            {"ok": True, "url": "https://cachyos.org/blog/", "title": "CachyOS Blog"},
            "desktop.open_url",
        )
        urls = [s["url"] for s in sources]
        self.assertIn("https://kde.org/announcements/plasma/6/6.8.2/", urls)
        self.assertIn("https://cachyos.org/blog/", urls)

    def test_10_executable_scheduled_research_conditional_verification_and_dedup(self) -> None:
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            notifs: list[tuple[str, str]] = []
            search_state = {
                "hits": [
                    {"title": "Ürün X Mağaza A", "url": "https://example.org/urun-x", "snippet": "Güncel fiyat 24.500 TL stokta"},
                ]
            }
            fake_search = SimpleNamespace(
                handler=lambda args, ctx, h: {"ok": True, "hits": list(search_state["hits"])}
            )
            fake_agent = SimpleNamespace(
                workspace_root=str(tmp),
                registry={"web.search": fake_search},
            )
            ai_calls = []
            svc = AutomationService(
                tmp / "rt",
                agent_service=fake_agent,
                mode_getter=lambda: "Sadece Öneri",
                on_notify=lambda t, b, u, sp, desk=True: notifs.append((t, b)),
                ai_summarizer=lambda goal, items: (ai_calls.append(goal), f"AI Özet ({len(items)} kaynak): {items[0]['title']}")[1],
            )
            # 1. Auto-upgrade research task created WITHOUT explicit steps (never plain reminder.notify!)
            auto_task = svc.store.create_task(
                title="Günlük Linux Haber Araştırması",
                description="Her gün Linux ve CachyOS haberlerini araştırıp özetle",
                task_type="recurring",
                schedule={"kind": "daily", "time_hhmm": "09:00"},
                workspace_root=str(tmp),
            )
            self.assertEqual(auto_task["steps"][0]["capability"], "agent.research_summary")

            # 2. Conditional price_below research task: first run price 24.500 > 20.000 -> NO notification!
            cond_task = svc.store.create_task(
                title="Ürün X Fiyat Takibi",
                task_type="recurring",
                schedule={"kind": "interval", "interval_seconds": 300},
                steps=[{
                    "id": "research",
                    "capability": "agent.research_summary",
                    "arguments": {
                        "query": "Ürün X fiyat",
                        "goal": "Ürün X 20.000 TL altına düşerse bildir",
                        "notify_if": "price_below",
                        "max_price": 20000,
                        "allow_retail": True,
                        "use_ai_summary": True,
                    },
                }],
                workspace_root=str(tmp),
                notify_desktop=True,
            )
            r1 = svc.execute_task(cond_task["id"], trigger_source="schedule")
            self.assertTrue(r1["ok"])
            self.assertEqual(len(notifs), 0)  # Condition NOT met -> suppressed!

            # 3. Price drops to 18.900 TL -> AI summary runs + 1 notification emitted!
            search_state["hits"] = [
                {"title": "Ürün X İndirimli", "url": "https://example.org/urun-x-indirim", "snippet": "Kampanya 18.900 TL"},
            ]
            r2 = svc.execute_task(cond_task["id"], trigger_source="schedule")
            self.assertTrue(r2["ok"])
            self.assertEqual(len(ai_calls), 1)
            self.assertEqual(len(notifs), 1)
            self.assertIn("AI Özet", notifs[0][1])

            # 4. Recurring 3rd run sees IDENTICAL verified result -> duplicate notification prevented!
            r3 = svc.execute_task(cond_task["id"], trigger_source="schedule")
            self.assertTrue(r3["ok"])
            self.assertEqual(len(notifs), 1)  # Still 1 — duplicate suppressed!
            self.assertIn("mükerrer bildirim engellendi", r3["summary"].lower())

    def test_11_files_analyze_cleanup_provenance_duplicates_and_references(self) -> None:
        from yaver_linux.agent.files import FileOperationService

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            code = "import util\nprint(util.val())\n"
            (ws / "main.py").write_text(code, encoding="utf-8")
            (ws / "util.py").write_text("def val(): return 42\n", encoding="utf-8")
            (ws / "main_copy.py").write_text(code, encoding="utf-8")
            (ws / "tmp_smoke_test.py").write_text("import tempfile\nwith tempfile.TemporaryDirectory(): assert True\n", encoding="utf-8")
            (ws / "notes.md").write_text("# Personal notes\n", encoding="utf-8")
            (ws / ".pytest_cache").mkdir()
            (ws / ".pytest_cache" / "v").write_text("x", encoding="utf-8")
            (ws / "empty_dir").mkdir()

            svc = FileOperationService(ws)
            res = svc.analyze_cleanup(".", root_override=ws)
            self.assertTrue(res["ok"])
            self.assertTrue(res["read_only"])
            safe_paths = {x["path"] for x in res["safe_to_trash_candidates"]}
            keep_paths = {x["path"] for x in res["keep_protected"]}
            self.assertEqual(safe_paths, {"main_copy.py", "tmp_smoke_test.py", ".pytest_cache", "empty_dir"})
            self.assertEqual(keep_paths, {"main.py", "util.py", "notes.md"})
            # Zero files deleted!
            self.assertTrue((ws / "main_copy.py").is_file())


if __name__ == "__main__":
    unittest.main()

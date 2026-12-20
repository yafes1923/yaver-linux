# SPDX-License-Identifier: GPL-3.0-or-later
"""Odaklı regresyon testleri: Bildirim hijyeni & Codex notify yalıtımı (Alan 4),
video araştırması tıklanabilir bağlantılar (Alan 5), güncelleme zekâsı (Alan 6),
öğrenme A/B yavaşlama düzeltmeleri ve görsel source_url tekilleştirme (Alan 8).
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from yaver_linux.agent.codex_runtime import (
    CORE_TOP_LEVEL_CAPABILITIES,
    build_base_instructions,
    build_dynamic_tools,
)
from yaver_linux.agent.domain_guides import guides_for
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.response_format import (
    build_response_format_directive,
    detect_response_format,
)
from yaver_linux.agent.runtime import (
    collect_runtime_images,
    collect_runtime_sources,
    filter_turn_sources,
)
from yaver_linux.agent.system_ops import (
    build_structured_updates,
    classify_package_reboot_impact,
    classify_version_jump,
)
from yaver_linux.agent.video_research import search_videos
from yaver_linux.agent.web_research import WebResearchToolService
from yaver_linux.desktop_notifications import (
    _set_parent_death_signal,
    create_qt_notification_router,
    notification_category_allowed,
    send_desktop_notification,
)
from yaver_linux.learning.distiller import EpisodeInput
from yaver_linux.learning.guard import LearningSecurityGuard
from yaver_linux.learning.procedures import shorter_way
from yaver_linux.learning.shared_runtime import SharedLearningRuntimeBridge
from yaver_linux.learning.store import LearningStore
from yaver_linux.local_answers import chat_answer
from yaver_linux.operation_notifications import (
    OperationEvent,
    build_operation_notification,
)
from yaver_linux.presentation import message_html
from yaver_linux.providers import model_discovery
from yaver_linux.providers.sandbox import config_overrides
from yaver_linux.security import Mode


class Area4NotificationsAndCodexNotifyTests(unittest.TestCase):
    def test_sandbox_config_overrides_disables_codex_notify(self) -> None:
        args = config_overrides("ephemeral")
        joined = " ".join(args)
        self.assertIn("-c notify=[]", joined)

    def test_model_discovery_probe_passes_notify_empty_and_no_hooks(self) -> None:
        captured: dict[str, object] = {}

        class _FakeProc:
            def __init__(self, cmd, **kwargs):
                captured["cmd"] = list(cmd)
                captured["env"] = dict(kwargs.get("env") or {})
                self.stdin = MagicMock()
                self.stdout = MagicMock()
                self.stdout.readline.return_value = b""

            def poll(self):
                return 0

            def terminate(self):
                pass

            def wait(self, timeout=None):
                return 0

            def kill(self):
                pass

        with tempfile.TemporaryDirectory() as td:
            fake_bin = Path(td) / "codex"
            fake_bin.write_text("#!/bin/sh\n")
            with patch.object(model_discovery.subprocess, "Popen", side_effect=_FakeProc), \
                 patch.object(model_discovery.select, "select", return_value=([], [], [])):
                model_discovery.probe_codex_protocol(codex_bin=str(fake_bin), timeout_s=0.3)

        cmd = captured.get("cmd") or []
        self.assertIn("notify=[]", cmd)
        self.assertIn("features.hooks=false", cmd)
        self.assertIn("app-server", cmd)

    def test_notification_category_policy_suppresses_routine_and_keeps_high_signal(self) -> None:
        for suppressed in ("chat_routine", "intermediate", "jarvis.chat_routine", "yaver.intermediate"):
            self.assertFalse(notification_category_allowed(suppressed), suppressed)
        for allowed in ("jarvis.security", "jarvis.guardian", "jarvis.approval", "yaver.automation", "yaver.reminder", "jarvis.updates"):
            self.assertTrue(notification_category_allowed(allowed), allowed)

        with patch("yaver_linux.desktop_notifications.desktop_side_effects_allowed", return_value=True), \
             patch("yaver_linux.desktop_notifications.subprocess.run") as mock_run:
            self.assertFalse(send_desktop_notification("Sohbet", "Yanıt hazır", category="chat_routine"))
            self.assertFalse(send_desktop_notification("Ara adım", "Dosya okundu", category="intermediate"))
            mock_run.assert_not_called()

    def test_qt_notification_router_binds_parent_death_signal(self) -> None:
        from PySide6.QtCore import QCoreApplication

        _ = QCoreApplication.instance() or QCoreApplication([])
        captured: dict[str, object] = {}

        class _FakeNotifyProc:
            def __init__(self, cmd, **kwargs):
                captured["cmd"] = list(cmd)
                captured["preexec_fn"] = kwargs.get("preexec_fn")
                self.stdout = MagicMock()
                self.stdout.readline.return_value = ""

            def communicate(self, timeout=None):
                return ("", "")

            def poll(self):
                return 0

            def terminate(self):
                pass

        router = create_qt_notification_router(lambda _p, _d: None)
        try:
            with patch("yaver_linux.desktop_notifications.desktop_side_effects_allowed", return_value=True), \
                 patch("yaver_linux.desktop_notifications.shutil.which", return_value="/usr/bin/notify-send"), \
                 patch("yaver_linux.desktop_notifications.subprocess.Popen", side_effect=_FakeNotifyProc):
                self.assertFalse(router.send("Rutin", "Ara işlem", category="chat_routine"))
                self.assertTrue(router.send("Güvenlik", "Erişim uyarısı", category="jarvis.security"))
            self.assertIs(captured.get("preexec_fn"), _set_parent_death_signal)
        finally:
            router.close()

    def test_routine_operation_notification_avoids_robotic_boilerplate(self) -> None:
        ev = OperationEvent(
            op_id="op-clean-1",
            kind="action",
            title="Dosya yedekleme",
            phase="completed",
            summary="Rapor Belgeler klasörüne kopyalandı",
            duration_s=1.2,
        )
        payload = build_operation_notification(ev)
        self.assertEqual(payload["natural_summary"], "Rapor Belgeler klasörüne kopyalandı.")
        self.assertNotIn("başarıyla tamamlandı", payload["spoken_text"].lower())
        self.assertNotIn("Başarıyla tamamlandı", payload["markdown"])


class Area5VideoResearchAndLinksTests(unittest.TestCase):
    def test_video_sources_collected_and_preserved_in_filter_turn_sources(self) -> None:
        sources: list[dict[str, str]] = []
        seen: set[str] = set()
        data = {
            "ok": True,
            "videos": [
                {
                    "title": "KDE Plasma Wayland Kısayolları",
                    "url": "https://www.youtube.com/watch?v=zJVs3Xq--s0",
                    "channel": "LinuxTR",
                    "duration": "10:25",
                    "thumbnail_url": "https://i.ytimg.com/vi/zJVs3Xq--s0/hqdefault.jpg",
                    "snippet": "LinuxTR · 10:25 · Kısayol rehberi",
                }
            ],
        }
        changed = collect_runtime_sources(sources, seen, data, "web.search_videos")
        self.assertTrue(changed)
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["provenance"], "video_result")
        self.assertEqual(sources[0]["channel"], "LinuxTR")
        self.assertEqual(sources[0]["duration"], "10:25")

        kept = filter_turn_sources(sources, "İşte bulduğum videolar.", "KDE kısayolları videoları bul")
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["url"], "https://www.youtube.com/watch?v=zJVs3Xq--s0")

    def test_search_videos_extracts_structured_channel_duration_thumbnail_description(self) -> None:
        fake_yt_html = (
            '<script>var ytInitialData = {"contents":{"twoColumnSearchResultsRenderer":{"primaryContents":'
            '{"sectionListRenderer":{"contents":[{"itemSectionRenderer":{"contents":[{"videoRenderer":'
            '{"videoId":"pubYT987654","title":{"runs":[{"text":"CachyOS Kurulum Rehberi"}]},'
            '"ownerText":{"runs":[{"text":"AcikKaynakTR"}]},"lengthText":{"simpleText":"14:20"},'
            '"thumbnail":{"thumbnails":[{"url":"https://i.ytimg.com/vi/pubYT987654/hqdefault.jpg"}]},'
            '"detailedMetadataSnippets":[{"snippetText":{"runs":[{"text":"Adım adım disk bölümleme ve Limine kurulumu."}]}}]}}]}}]}}}}};</script>'
        )
        res = search_videos(
            "CachyOS kurulum",
            search_fn=lambda _q, _lim: [],
            prefer_turkish=True,
            max_results=4,
            fetch_fn=lambda _u: fake_yt_html,
        )
        self.assertTrue(res["ok"])
        v = res["videos"][0]
        self.assertEqual(v["channel"], "AcikKaynakTR")
        self.assertEqual(v["duration"], "14:20")
        self.assertEqual(v["thumbnail_url"], "https://i.ytimg.com/vi/pubYT987654/hqdefault.jpg")
        self.assertIn("Limine", v["description"])

    def test_response_format_distinguishes_videos_only_general_video_request_and_production(self) -> None:
        only_req = detect_response_format("Bana sadece internetten bulduğun videolarla cevap ver: KDE kısayolları")
        self.assertTrue(only_req.has("videos_only"))
        self.assertFalse(only_req.has("video_request"))
        only_dir = build_response_format_directive("Bana sadece internetten bulduğun videolarla cevap ver: KDE kısayolları")
        self.assertIn("[Başlık](URL)", only_dir)
        self.assertIn("Giriş, kapanış", only_dir)

        gen_req = detect_response_format("CachyOS kurulumu hakkında Türkçe videolar bul")
        self.assertTrue(gen_req.has("video_request"))
        self.assertFalse(gen_req.has("videos_only"))
        gen_dir = build_response_format_directive("CachyOS kurulumu hakkında Türkçe videolar bul")
        self.assertIn("[Başlık](URL)", gen_dir)

        prod_req = detect_response_format("Yaver için 30 saniyelik tanıtım videosu oluştur")
        self.assertFalse(prod_req.has("video_request"))
        self.assertFalse(prod_req.has("videos_only"))

    def test_presentation_keeps_named_video_links_clickable_without_exposing_ordinary_sources(self) -> None:
        vid_html = message_html("- [KDE Kısayolları](https://www.youtube.com/watch?v=zJVs3Xq--s0)", show_sources=False)
        self.assertIn('href="https://www.youtube.com/watch?v=zJVs3Xq--s0"', vid_html)
        self.assertIn("KDE Kısayolları", vid_html)

        plain_html = message_html("Bakınız [Makale](https://example.org/post)", show_sources=False)
        self.assertNotIn("href=", plain_html)
        explicit_html = message_html("Bakınız [Makale](https://example.org/post)", show_sources=False, explicit_links=True)
        self.assertIn('href="https://example.org/post"', explicit_html)


class Area6UpdateIntelligenceTests(unittest.TestCase):
    def test_version_jump_and_reboot_impact_classification(self) -> None:
        self.assertEqual(classify_version_jump("6.12.1-1", "6.12.1-2"), "pkgrel")
        self.assertEqual(classify_version_jump("6.12.1-1", "6.12.2-1"), "patch")
        self.assertEqual(classify_version_jump("6.12.1-1", "6.13.0-1"), "minor")
        self.assertEqual(classify_version_jump("6.12.1-1", "7.0.0-1"), "major")
        self.assertEqual(classify_version_jump("1:1.2.0-1", "2:1.2.0-1"), "major")

        rb_k, sess_k, _ = classify_package_reboot_impact("linux-cachyos")
        self.assertTrue(rb_k)
        self.assertFalse(sess_k)
        rb_kw, sess_kw, _ = classify_package_reboot_impact("kwin")
        self.assertFalse(rb_kw)
        self.assertTrue(sess_kw)

        built = build_structured_updates(
            [
                {"name": "linux-cachyos", "old": "6.12.1-1", "new": "6.12.2-1"},
                {"name": "kwin", "old": "6.3.1-1", "new": "6.3.2-1"},
                {"name": "fzf", "old": "0.60.0-1", "new": "0.60.0-2"},
            ],
            fetch_local_meta=False,
        )
        self.assertTrue(built["reboot_required"])
        self.assertTrue(built["session_restart_recommended"])
        self.assertEqual(built["structured_updates"][2]["version_jump"], "pkgrel")

    def test_local_updates_answer_shows_version_diffs_and_reboot_notice(self) -> None:
        ans = chat_answer(
            "system.check_updates",
            {
                "ok": True,
                "pending_count": 2,
                "pending_sample": ["linux-cachyos 6.12.1-1 -> 6.12.2-1", "fzf 0.60.0-1 -> 0.60.0-2"],
                "critical_pending": ["linux-cachyos 6.12.1-1 -> 6.12.2-1"],
                "reboot_required": True,
            },
        )
        self.assertIn("Önemli olanlar: linux-cachyos.", ans)
        self.assertIn("6.12.1-1 → 6.12.2-1", ans)
        self.assertIn("yeniden başlatma gerekir", ans)

    def test_package_release_notes_tool_handles_pkgrel_verified_and_unverified_honestly(self) -> None:
        reg = CapabilityRegistry()
        svc = WebResearchToolService()
        svc.register_capabilities(reg)
        spec = reg.get("research.package_release_notes")
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertTrue(spec.read_only)
        self.assertNotIn("research.package_release_notes", CORE_TOP_LEVEL_CAPABILITIES)

        calls: list[str] = []

        def fake_fetch(url: str, **_kwargs):
            calls.append(url)
            if "security.archlinux.org/package/foo" in url:
                return (
                    200,
                    {},
                    json.dumps({
                        "issues": [
                            {"name": "AVG-1", "issues": ["CVE-2026-1234"], "severity": "High", "status": "Fixed", "fixed": "2.1.0-1"}
                        ]
                    }).encode("utf-8"),
                )
            if "api.github.com/repos/example/foo/releases" in url:
                return (
                    200,
                    {},
                    json.dumps([
                        {
                            "tag_name": "v2.1.0",
                            "html_url": "https://github.com/example/foo/releases/tag/v2.1.0",
                            "body": (
                                "- Added Wayland fractional scaling support for HiDPI monitors\n"
                                "- Fixed crash when closing floating panel on multi-monitor setups\n"
                                "- Improved startup performance and reduced memory usage by 18%\n"
                                "- Security fix for CVE-2026-1234 privilege validation\n"
                            ),
                        }
                    ]).encode("utf-8"),
                )
            return 404, {}, b""

        with patch.object(svc, "web_search", return_value={"ok": True, "results": []}):
            res = svc.research_package_release_notes(
                packages=[
                    {"name": "bar", "old_version": "1.0.0-1", "new_version": "1.0.0-2", "upstream_url": "https://github.com/example/bar"},
                    {"name": "foo", "old_version": "2.0.0-1", "new_version": "2.1.0-1", "upstream_url": "https://github.com/example/foo"},
                    {"name": "mysterypkg", "old_version": "1.0-1", "new_version": "1.1-1", "upstream_url": ""},
                ],
                http_fetch=fake_fetch,
            )

        self.assertTrue(res["ok"])
        by_name = {item["name"]: item for item in res["items"]}
        self.assertEqual(by_name["bar"]["status"], "pkgrel_only")
        self.assertFalse(any("bar" in u for u in calls))

        self.assertEqual(by_name["foo"]["status"], "verified")
        self.assertTrue(by_name["foo"]["highlights"])
        self.assertTrue(by_name["foo"]["bugfixes"])
        self.assertTrue(by_name["foo"]["performance"])
        self.assertTrue(by_name["foo"]["security"])
        self.assertEqual(by_name["mysterypkg"]["status"], "unverified")

    def test_packages_domain_guide_activates_on_update_tools(self) -> None:
        g = guides_for("system.check_updates", set())
        self.assertIn("research_package_release_notes", g)
        self.assertIn("eski→yeni", g)


class Area8LearningEfficiencyAndImageDedupTests(unittest.TestCase):
    def test_guard_preserves_shorter_way_in_long_working_method_lessons(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            guard = LearningSecurityGuard(key_dir=Path(td))
            long_body = (
                "Belge, dosya dönüştürme veya güvenlik taraması görevinde doğrulanmış adım sırası: "
                "dosya içeriğini okuma → dosya yazma → belge oluşturma → belge içeriğini okuma. "
                "Hedef dosya ve beklenen biçim için aracın bağımsız doğrulaması başarılı olmalı. "
                "Daha kısa yol: birbirini beklemeyen okumaları ve son denetimleri aynı anda iste; "
                "planı yalnız başta ve bitişte güncelle."
            )
            block = guard.wrap_advisory_context(
                [{"kind": "working_method", "title_tr": "Belge yöntemi", "lesson_tr": long_body}],
                [],
                max_chars=1200,
            )
            self.assertIn("Daha kısa yol:", block)
            self.assertIn("aynı anda iste", block)

    def test_shorter_way_detects_patch_storm_and_repeated_local_preview(self) -> None:
        recs = [
            {"cap": "files.patch_text", "ok": True, "read_only": False, "params": {"path": "rapor.html"}},
            {"cap": "files.patch_text", "ok": True, "read_only": False, "params": {"path": "rapor.html"}},
            {"cap": "files.patch_text", "ok": True, "read_only": False, "params": {"path": "rapor.html"}},
            {"cap": "browser.open_local_preview", "ok": True, "read_only": True, "params": {"path": "rapor.html"}},
            {"cap": "browser.open_local_preview", "ok": True, "read_only": True, "params": {"path": "rapor.html"}},
        ]
        advice = shorter_way(recs)
        self.assertIn("tek toplu güncelleme", advice)
        self.assertIn("tek seferde aç", advice)

    def test_distiller_blocks_bloated_turn_promotion_and_learns_research_report_workflow(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                br = SharedLearningRuntimeBridge(store)
                # 1. Bloated 2-round patch-storm turn MUST NOT become an active "fast method"
                bloated_chain = (
                    [{"cap": "web.search", "ok": True, "verified": True, "read_only": True}]
                    + [{"cap": "files.patch_text", "ok": True, "verified": True, "read_only": False}] * 6
                )
                r_bloat = br.on_turn_completed(EpisodeInput(
                    provider="codex", model_id="m", mode="root",
                    goal_signature="Btrfs raporu yaz", domain_tags=["web", "files"],
                    tool_chain=bloated_chain, outcome_class="first_attempt_success",
                    verified=True, had_untrusted_input=True, continuation_rounds=1,
                ))
                self.assertTrue(r_bloat["ok"])
                active_after_bloat = store.list_lessons(status="active", kind="working_method")
                self.assertEqual(active_after_bloat, [])

                # 2. Clean recovered research+report turn produces active research:web_to_report_workflow
                clean_chain = [
                    {"cap": "web.search", "ok": False, "verified": False, "read_only": True},
                    {"cap": "web.read_pages", "ok": True, "verified": True, "read_only": True},
                    {"cap": "files.write_text", "ok": True, "verified": True, "read_only": False},
                    {"cap": "browser.open_local_preview", "ok": True, "verified": True, "read_only": True},
                ]
                br.on_turn_completed(EpisodeInput(
                    provider="codex", model_id="m", mode="root",
                    goal_signature="PipeWire quantum ayarlarını araştır ve rapor yaz",
                    domain_tags=["web", "files"],
                    tool_chain=clean_chain,
                    superseded_failures=[{"cap": "web.search", "category": "empty_results", "alternative": "web.read_pages"}],
                    outcome_class="recovered_success",
                    verified=True, had_untrusted_input=True, continuation_rounds=0,
                ))
                active_methods = store.list_lessons(status="active", kind="working_method")
                self.assertTrue(any(m["scope_key"] == "research:web_to_report_workflow" for m in active_methods))
                active_alts = store.list_lessons(status="active", kind="alternative_strategy")
                self.assertTrue(active_alts)

                # 3. Follow-up research turn receives relevant research/web strategy, NOT unrelated skills,
                #    and continuation round does not blindly re-inject the same block.
                adv1 = br.build_per_turn_advisory_context(
                    provider="codex",
                    user_query="Linux'ta Btrfs anlık görüntüleri (snapshots) ve zstd sıkıştırma kullanımını güvenilir kaynaklardan araştır. Bulguları ab_arastir2/rapor.md ve ab_arastir2/rapor.html dosyalarına yaz; geri okuyarak doğrula.",
                    conversation_id="conv-ab-2",
                )
                self.assertTrue(adv1["injected"])
                for bad_slug in ("sec_snapshot_backup_status", "doc_translate_preserve", "pkg_integrity_verify"):
                    self.assertNotIn(bad_slug, adv1["skill_slugs"])
                self.assertTrue(adv1["lesson_ids"])

                adv2 = br.build_per_turn_advisory_context(
                    provider="codex",
                    user_query="Otonom düzeltme: önceki turda tamamlanmayan eksik kriterleri tamamla.",
                    conversation_id="conv-ab-2",
                )
                self.assertFalse(adv2["injected"])
                self.assertEqual(adv2["reason"], "continuation_dedup")
            finally:
                store.close()

    def test_collect_runtime_images_deduplicates_per_source_url(self) -> None:
        imgs: list[dict] = []
        seen_urls: set[str] = set()
        seen_srcs: set[str] = set()
        added = collect_runtime_images(
            imgs,
            seen_urls,
            seen_srcs,
            [
                {"image_url": "https://images.pling.com/img/a1.png", "source_url": "https://store.kde.org/p/1398840/", "title": "Sweet 1"},
                {"image_url": "https://images.pling.com/img/a2.png", "source_url": "https://store.kde.org/p/1398840?utm_source=x", "title": "Sweet 2"},
                {"image_url": "https://images.pling.com/img/b1.png", "source_url": "https://store.kde.org/p/1294604", "title": "Nordic"},
            ],
        )
        self.assertEqual(added, 2)
        self.assertEqual([i["title"] for i in imgs], ["Sweet 1", "Nordic"])

    def test_instruction_budget_stays_strictly_under_36k(self) -> None:
        reg = CapabilityRegistry()
        WebResearchToolService().register_capabilities(reg)
        dyn_tools, _ = build_dynamic_tools(reg, mode=Mode.ROOT)
        total_chars = len(build_base_instructions()) + len(json.dumps(dyn_tools, ensure_ascii=False))
        self.assertLess(total_chars, 36000)


if __name__ == "__main__":
    unittest.main()

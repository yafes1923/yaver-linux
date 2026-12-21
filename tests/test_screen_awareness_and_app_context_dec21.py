"""Unit tests for Bölüm 3 (screen_awareness + desktop_backend staleness) & Bölüm 4 (AppContextHub)."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from yaver_linux.agent import kwin_native
from yaver_linux.agent.automation import AutomationStore
from yaver_linux.agent.codex_runtime import CORE_TOP_LEVEL_CAPABILITIES
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.app_context import (
    AppContextHub,
    DOMAINS,
    detect_profile_isolation,
    sanitize_context_value,
)
from yaver_linux.learning.store import LearningStore
from yaver_linux.screen_awareness import (
    build_screen_turn_directive,
    classify_screen_intent,
    gather_screen_awareness,
)


def _make_sample_jpeg(color=(36, 110, 196), size=(128, 96)) -> bytes:
    img = Image.new("RGB", size, color)
    px = img.load()
    for y in range(0, size[1], 6):
        for x in range(0, size[0], 6):
            px[x, y] = (235, 235, 235)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


class ScreenIntentClassificationTests(unittest.TestCase):
    def test_turkish_deictic_and_screen_queries_classify_accurately(self) -> None:
        c1 = classify_screen_intent("Bu ne?")
        self.assertEqual(c1["kind"], "cursor_point")
        self.assertTrue(c1["is_simple_screen_question"])
        self.assertFalse(c1["needs_fresh_capture"])
        self.assertTrue(c1["uses_cursor"])

        c2 = classify_screen_intent("Şu düğme ne işe yarıyor?")
        self.assertEqual(c2["kind"], "cursor_point")
        self.assertTrue(c2["is_simple_screen_question"])
        self.assertTrue(c2["uses_cursor"])

        c3 = classify_screen_intent("Buraya mı basacağım?")
        self.assertEqual(c3["kind"], "how_to_guide")
        self.assertTrue(c3["wants_visual_guidance"])
        self.assertTrue(c3["is_simple_screen_question"])
        self.assertTrue(c3["uses_cursor"])

        c4 = classify_screen_intent("Bunu nasıl yaparım?")
        self.assertEqual(c4["kind"], "how_to_guide")
        self.assertTrue(c4["wants_visual_guidance"])

        c5 = classify_screen_intent("Bana burayı göster")
        self.assertEqual(c5["kind"], "how_to_guide")
        self.assertTrue(c5["wants_visual_guidance"])

        c6 = classify_screen_intent("Şu hatayı çöz")
        self.assertEqual(c6["kind"], "error_fix")
        self.assertTrue(c6["needs_fresh_capture"])
        self.assertFalse(c6["is_simple_screen_question"])

        c7 = classify_screen_intent("Ekranda ne var?")
        self.assertEqual(c7["kind"], "screen_summary")
        self.assertTrue(c7["needs_fresh_capture"])
        self.assertTrue(c7["is_simple_screen_question"])

    def test_ordinary_non_screen_chat_returns_none_with_zero_backend_calls(self) -> None:
        backend = Mock()
        for q in (
            "Merhaba, nasılsın?",
            "Python'da sözlükleri nasıl birleştiririm?",
            "Bugün hava durumu nasıl?",
            "Muhafız'da açık var mı?",
            "Bu hafta dolar ne kadar oldu?",
            "Kısa bir şiir yaz",
        ):
            intent = classify_screen_intent(q)
            self.assertEqual(intent["kind"], "none", f"Yanlış sınıflandırma: {q!r} -> {intent}")
            awareness = gather_screen_awareness(backend, q)
            self.assertFalse(awareness["active"])
            self.assertEqual(awareness["steps_taken"], [])
            self.assertEqual(build_screen_turn_directive(awareness), "")
        backend.get_cursor_context.assert_not_called()
        backend.get_app_state.assert_not_called()
        backend.capture_authorized_screen.assert_not_called()


class ScreenAwarenessPipelineAndDirectiveTests(unittest.TestCase):
    def test_fast_kwin_cursor_and_atspi_skips_screenshot_for_simple_pointer_question(self) -> None:
        call_order: list[str] = []

        class _FastBackend:
            portal_session = SimpleNamespace(active=True)

            def get_cursor_context(self, *, include_crop=True, cancel_event=None):
                call_order.append(f"cursor(crop={include_crop})")
                return {
                    "ok": True,
                    "verified": True,
                    "screen_verified": False,
                    "cursor": {"x": 420, "y": 190},
                    "window_under_cursor": {
                        "window_id": 11,
                        "app_id": "org.kde.kate",
                        "title": "notlar.txt — /home/testuser/Belgeler — Kate",
                        "pid": 2222,
                    },
                    "active_window": {"window_id": 11, "app_id": "org.kde.kate", "title": "Kate"},
                    "element_under_cursor": {"role": "push button", "name": "Kaydet"},
                    "captured_at": time.time(),
                }

            def capture_authorized_screen(self, **_kw):
                call_order.append("capture")
                raise AssertionError("KWin+AT-SPI yeterliyken gereksiz ekran görüntüsü alınmamalı!")

        awareness = gather_screen_awareness(_FastBackend(), "Şu düğme ne işe yarıyor?")
        self.assertEqual(call_order, ["cursor(crop=False)"])
        self.assertTrue(awareness["screen_verified"])
        self.assertFalse(awareness["visual_frame_verified"])
        self.assertEqual(awareness["observation_source"], "kwin_atspi")
        self.assertEqual(awareness["capture_skipped_reason"], "kwin_atspi_sufficient")
        self.assertEqual(awareness["steps_taken"], ["kwin_cursor_context", "atspi_cursor_element"])
        # Path must be masked to ~
        self.assertNotIn("/home/testuser", awareness["window"]["title"])
        self.assertIn("~/Belgeler", awareness["window"]["title"])

        directive = build_screen_turn_directive(awareness)
        self.assertLessEqual(len(directive), 600)
        self.assertIn("DOĞRULANDI", directive)
        self.assertIn("Kaydet", directive)
        self.assertIn("tek turda", directive)
        self.assertNotIn("/home/testuser", directive)

    def test_how_to_guide_directive_recommends_desktop_show_step(self) -> None:
        class _GuideBackend:
            portal_session = SimpleNamespace(active=False)

            def get_cursor_context(self, *, include_crop=True, cancel_event=None):
                return {
                    "ok": True,
                    "verified": True,
                    "cursor": {"x": 300, "y": 210},
                    "window_under_cursor": {"window_id": 7, "app_id": "org.kde.dolphin", "title": "Dolphin"},
                    "element_under_cursor": {"role": "push button", "name": "Yeni Klasör"},
                    "captured_at": time.time(),
                }

        awareness = gather_screen_awareness(_GuideBackend(), "Buraya mı basacağım?")
        self.assertTrue(awareness["screen_verified"])
        directive = build_screen_turn_directive(awareness)
        self.assertLessEqual(len(directive), 600)
        self.assertIn("desktop.show_step", directive)

    def test_error_fix_follows_kwin_atspi_then_fresh_frame_order(self) -> None:
        order: list[str] = []

        class _FullBackend:
            portal_session = SimpleNamespace(active=True)

            def get_cursor_context(self, *, include_crop=True, cancel_event=None):
                order.append("kwin_cursor")
                return {
                    "ok": True,
                    "cursor": {"x": 500, "y": 350},
                    "window_under_cursor": {"window_id": 3, "app_id": "brave-browser", "title": "Hata Sayfası"},
                    "element_under_cursor": None,
                }

            def get_app_state(self, **_kw):
                order.append("atspi")
                return {
                    "ok": True,
                    "accessibility_unavailable": True,
                    "safe_alternatives": ["browser.aria_snapshot", "desktop.capture_screen"],
                    "state": {"accessibility_tree": []},
                }

            def capture_authorized_screen(self, *, fresh=False, run_ocr=False, max_frame_age_s=4.0, cancel_event=None):
                order.append(f"capture(fresh={fresh},ocr={run_ocr},max_age={max_frame_age_s})")
                return {
                    "ok": True,
                    "screen_verified": True,
                    "is_stale": False,
                    "captured_at": time.time(),
                    "frame_age_s": 0.12,
                    "ocr_text": "ERR_CONNECTION_REFUSED localhost:8080",
                    "image_data_url": "data:image/jpeg;base64,AAA",
                }

        awareness = gather_screen_awareness(_FullBackend(), "Şu hatayı çöz", max_frame_age_s=3.5)
        self.assertEqual(order, ["kwin_cursor", "atspi", "capture(fresh=True,ocr=False,max_age=3.5)"])
        self.assertTrue(awareness["screen_verified"])
        self.assertTrue(awareness["visual_frame_verified"])
        self.assertFalse(awareness["is_stale"])
        self.assertIn("ERR_CONNECTION_REFUSED", awareness["ocr_text"])
        directive = build_screen_turn_directive(awareness)
        self.assertIn("taze kare (0.12 sn)", directive)
        self.assertLessEqual(len(directive), 600)

        # Non-image-capable model still requests OCR fallback
        order.clear()
        gather_screen_awareness(_FullBackend(), "Şu hatayı çöz", max_frame_age_s=3.5, model_supports_image=False)
        self.assertEqual(order, ["kwin_cursor", "atspi", "capture(fresh=True,ocr=True,max_age=3.5)"])

    def test_unverified_screen_never_claims_vision_and_lists_safe_alternatives(self) -> None:
        class _NoShareBackend:
            portal_session = SimpleNamespace(active=False)

            def get_cursor_context(self, *, include_crop=True, cancel_event=None):
                return {
                    "ok": True,
                    "cursor": {"x": 120, "y": 140},
                    "window_under_cursor": {"window_id": 4, "app_id": "brave-browser", "title": "Belirsiz Sekme"},
                    "element_under_cursor": None,
                }

            def get_app_state(self, **_kw):
                return {"ok": True, "accessibility_unavailable": True, "state": {"accessibility_tree": []}}

            def capture_authorized_screen(self, **_kw):
                return {
                    "ok": False,
                    "screen_verified": False,
                    "authorization_required": True,
                    "safe_alternatives": ["desktop.get_app_state", "browser.aria_snapshot"],
                    "error": "Etkin KDE ekran paylaşımı yok.",
                }

        awareness = gather_screen_awareness(_NoShareBackend(), "Ekranda ne var?")
        self.assertFalse(awareness["screen_verified"])
        self.assertIn("browser.aria_snapshot", awareness["safe_alternatives"])
        directive = build_screen_turn_directive(awareness)
        self.assertLessEqual(len(directive), 600)
        self.assertIn("screen_verified=False", directive)
        self.assertIn("ASLA iddia etme", directive)
        self.assertIn("browser.aria_snapshot", directive)

    def test_sensitive_window_blocks_capture_and_enforces_policy(self) -> None:
        class _SensitiveBackend:
            portal_session = SimpleNamespace(active=True)

            def get_cursor_context(self, **_kw):
                return {
                    "ok": True,
                    "blocked_by_policy": True,
                    "screen_verified": False,
                    "cursor": {"x": 200, "y": 200},
                    "window_under_cursor": {"app_id": "org.keepassxc.KeePassXC", "sensitive": True},
                }

            def capture_authorized_screen(self, **_kw):
                raise AssertionError("Hassas pencerede kare alınmamalı!")

        awareness = gather_screen_awareness(_SensitiveBackend(), "Bu ne?")
        self.assertTrue(awareness["blocked_by_policy"])
        self.assertFalse(awareness["screen_verified"])
        directive = build_screen_turn_directive(awareness)
        self.assertIn("GÜVENLİK ENGELİ", directive)
        self.assertIn("screen_verified=False", directive)


class DesktopBackendFreshnessAndStaleRefreshTests(unittest.TestCase):
    def test_stale_frame_triggers_single_consumer_safe_refresh_and_verifies(self) -> None:
        jpeg = _make_sample_jpeg()
        recover_calls: list[bool] = []
        oneshot_reads: list[bool] = []

        class _StaleThenFreshPortal:
            active = True
            locked = False
            generation = 5
            streams = [(10, {"logical_size": [1280, 720], "position": [0, 0]})]
            _live_stream = SimpleNamespace(running=True, has_active_consumer=True, _adaptive_ondemand=False)

            def __init__(self):
                self._refreshed = False

            def latest_frame(self, *, max_age_s=0.9, wait_after_seq=None, wait_timeout_s=0.35, cancel=None):
                if self._refreshed:
                    return (12, time.monotonic() - 0.05, jpeg)
                # Return a stale frame (8 seconds old) before recovery
                return (11, time.monotonic() - 8.0, jpeg)

            def recover_stream(self):
                recover_calls.append(True)
                self._refreshed = True
                return True

            def capture(self, target=None):
                oneshot_reads.append(True)
                return jpeg

        adapter = DesktopBackendAdapter(portal_session=_StaleThenFreshPortal(), enable_mcp=False)
        adapter.focused_window = lambda **_k: {
            "ok": True,
            "window": {"app_id": "org.kde.kate", "title": "not.txt", "bounds": {"x": 0, "y": 0, "width": 800, "height": 600}},
        }
        res = adapter.capture_authorized_screen(fresh=True, max_frame_age_s=4.0)
        self.assertTrue(res["ok"])
        self.assertTrue(res["screen_verified"])
        self.assertFalse(res["is_stale"])
        self.assertTrue(res["stale_refresh_attempted"])
        self.assertIsNotNone(res["captured_at"])
        self.assertLess(res["frame_age_s"], 1.0)
        self.assertEqual(recover_calls, [True])
        self.assertEqual(oneshot_reads, [], "Tekil PipeWire tüketici kuralı korunmalı; 2. okuyucu açılmamalı!")

    def test_persistently_stale_frame_reports_screen_verified_false_and_alternatives(self) -> None:
        jpeg = _make_sample_jpeg()

        class _AlwaysStalePortal:
            active = True
            locked = False
            generation = 6
            streams = [(10, {"logical_size": [1280, 720], "position": [0, 0]})]
            _live_stream = SimpleNamespace(running=True, has_active_consumer=True, _adaptive_ondemand=False)

            def latest_frame(self, **_kw):
                return (11, time.monotonic() - 9.5, jpeg)

            def recover_stream(self):
                return False

        adapter = DesktopBackendAdapter(portal_session=_AlwaysStalePortal(), enable_mcp=False)
        adapter.focused_window = lambda **_k: {
            "ok": True,
            "window": {"app_id": "brave-browser", "title": "Sayfa", "bounds": {"x": 0, "y": 0, "width": 800, "height": 600}},
        }
        res = adapter.capture_authorized_screen(fresh=True, max_frame_age_s=4.0)
        self.assertTrue(res["ok"])
        self.assertTrue(res["is_stale"])
        self.assertFalse(res["screen_verified"])
        self.assertGreater(res["frame_age_s"], 4.0)
        self.assertIn("browser.aria_snapshot", res["safe_alternatives"])

    def test_cursor_context_exposes_freshness_metadata_and_alternatives(self) -> None:
        adapter = DesktopBackendAdapter(enable_mcp=False, screen_allowed=lambda: False)
        fake_pos = {
            "x": 150,
            "y": 160,
            "window_under_cursor": {
                "window_id": 2,
                "app_id": "brave-browser",
                "title": "Test",
                "bounds": {"x": 0, "y": 0, "width": 1000, "height": 700},
                "relative_x": 150,
                "relative_y": 160,
            },
            "active_window": None,
            "duration_ms": 1.1,
        }
        with patch.object(kwin_native, "cursor_position", return_value=fake_pos), \
                patch.object(adapter, "get_app_state", return_value={"ok": False}):
            ctx = adapter.get_cursor_context(include_crop=True)
        self.assertTrue(ctx["ok"])
        self.assertFalse(ctx["screen_verified"])
        self.assertFalse(ctx["is_stale"])
        self.assertIsNotNone(ctx["captured_at"])
        self.assertIsNone(ctx["frame_age_s"])
        self.assertIn("browser.aria_snapshot", ctx["safe_alternatives"])


class _FakeGuardian:
    def __init__(self, runtime_dir: Path, *, cached_kernel: str = "6.12.1-cachyos", cached_py_ver: str = "3.10.0-1"):
        self.runtime_dir = runtime_dir
        self._cached_kernel = cached_kernel
        self._cached_py_ver = cached_py_ver
        self._last_snap = {"captured_at": time.time() - 120}

    def build_dashboard_summary(self):
        return {
            "overall_tier": "attention",
            "overall_label_tr": "İncelenmesi gereken kayıtlar var",
            "updated_at": "2026-12-21T04:00:00+00:00",
            "running_kernel": {"package": "linux-cachyos", "release": self._cached_kernel},
            "by_id": {
                "verified_vulnerabilities": {
                    "id": "verified_vulnerabilities",
                    "title_tr": "Doğrulanmış Açıklar",
                    "tier": "attention",
                    "count": 1,
                    "headline_tr": "1 doğrulanmış güvenlik açığı kaydı",
                    "detail_tr": "79 Python paketinden 1'i (python-orjson; 78 temiz)",
                }
            },
        }

    def build_report_manifest(self):
        return {
            "counts": {
                "active_issues": 2,
                "confirmed_vulnerabilities": 1,
                "standby_kernel_vulnerabilities": 1,
                "python_deps_total": 79,
                "python_deps_affected": 1,
                "unverified_packages": 3,
                "pending_security_updates": 1,
                "pending_total": 4,
            }
        }

    def list_issues(self, status="active"):
        return [
            {
                "key": "sec:demo-issue",
                "domain": "security",
                "severity": "medium",
                "rule_id": "suspicious_launcher",
                "title_tr": "Şüpheli başlatıcı (/home/testuser/.local/share/app.desktop)",
                "summary_tr": "Token=sk-proj-1234567890abcdef1234567890 ve kwallet://secret_wallet_entry bulundu.",
            },
            {
                "key": "health:high-temp",
                "domain": "health",
                "severity": "low",
                "rule_id": "thermal_notice",
                "title_tr": "NVMe sıcaklığı normal sınırda",
            },
        ]

    def _current_vulnerabilities_view(self):
        return {
            "available": True,
            "running_kernel_package": "linux-cachyos",
            "running_kernel_release": self._cached_kernel,
            "matched": [
                {
                    "package": "openssl",
                    "installed": "3.4.0-1",
                    "fix_available": True,
                    "severity_tier": "attention",
                    "impact_scope": "active_system",
                }
            ],
            "standby_kernel_vulnerabilities": [
                {
                    "package": "linux-cachyos-lts",
                    "installed": "6.6.60-1",
                    "impact_scope": "standby_kernel",
                }
            ],
        }

    def _read_raw_extended_coverage(self):
        return {
            "categories": {
                "python_deps": {
                    "total_count": 79,
                    "affected_count": 1,
                    "clean_count": 78,
                    "items": [
                        {
                            "name": "orjson",
                            "pacman_package": "python-orjson",
                            "installed": self._cached_py_ver,
                            "fix_available": False,
                            "managed_by": "pacman",
                            "advisory_ids": ["GHSA-demo-1234"],
                        }
                    ],
                }
            }
        }

    def _pending_security_summary(self):
        return {
            "total_pending": 4,
            "counts": {
                "confirmed_security_fix": 1,
                "security_sensitive_unverified": 1,
                "regular_update": 2,
            },
            "confirmed_security_fixes": [
                {"name": "openssl", "old_version": "3.4.0-1", "new_version": "3.4.1-1"}
            ],
            "summary_tr": "1 doğrulanmış güvenlik güncellemesi, 1 güvenlik-hassas, 2 olağan güncelleme.",
        }

    def get_state(self, key, default=None):
        return default


class AppContextHubTests(unittest.TestCase):
    def test_ordinary_chat_adds_zero_characters_and_core_budget_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            hub = AppContextHub(profile_root=Path(td) / "iso-profile")
            for msg in (
                "Merhaba!",
                "Ankara Türkiye'nin başkenti mi?",
                "Python'da decorator nasıl yazılır?",
                "Bana iki cümlelik motivasyon yaz.",
            ):
                ctx = hub.build_turn_context(msg)
                self.assertFalse(ctx["included"])
                self.assertEqual(ctx["domains"], [])
                self.assertEqual(ctx["developer_context"], "")
                self.assertEqual(ctx["char_count"], 0)
        # Ensure we didn't bloat CORE_TOP_LEVEL_CAPABILITIES
        self.assertNotIn("app_context.read", CORE_TOP_LEVEL_CAPABILITIES)
        self.assertNotIn("screen_awareness.gather", CORE_TOP_LEVEL_CAPABILITIES)

    def test_all_six_domains_selected_card_and_issue_read_without_screenshot(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "isolated-test"
            rt = root / "runtime"
            rt.mkdir(parents=True)
            (root / "preferences.json").write_text(
                json.dumps({"startupBriefing": {"enabled": True, "scheduled_time": "08:45", "frequency": "once_daily"}}),
                encoding="utf-8",
            )
            guardian = _FakeGuardian(rt, cached_kernel="6.12.1-cachyos", cached_py_ver="3.10.0-1")
            auto_store = AutomationStore(rt / "automation.db")
            task = auto_store.create_task(
                title="Günlük Sistem Kontrolü",
                description="Sağlık özeti üret",
                task_type="recurring",
                schedule={"kind": "daily", "time": "09:00"},
                enabled=True,
            )
            run_id = auto_store.create_run(task["id"], [{"id": "s1", "capability": "reminder.notify"}])
            auto_store.finish_run(run_id, status="failed", error="Test ağ zaman aşımı")
            learn_store = LearningStore(rt / "learning.db")

            hub = AppContextHub(
                profile_root=root,
                guardian_service=guardian,
                automation_store=auto_store,
                learning_store=learn_store,
                live_kernel_getter=lambda: "6.12.1-cachyos",
                live_package_versions_getter=lambda _pkgs: {"openssl": "3.4.0-1", "python-orjson": "3.10.0-1"},
            )
            try:
                # 1. Security + selected card + selected issue
                hub.set_ui_state(
                    active_page="security",
                    active_tab="vulnerabilities",
                    selected_card_id="verified_vulnerabilities",
                    selected_issue_key="python-orjson",
                )
                sec_ctx = hub.build_turn_context("Muhafız'daki doğrulanmış açıklar ve Python paket durumu ne?")
                self.assertTrue(sec_ctx["included"])
                self.assertIn("security", sec_ctx["domains"])
                sec_data = sec_ctx["data"]["security"]
                self.assertEqual(sec_data["python_deps"]["ratio_label"], "1/79")
                self.assertEqual(sec_data["python_deps"]["clean"], 78)
                self.assertEqual(len(sec_data["standby_kernels"]), 1)
                self.assertEqual(sec_data["selected_card"]["id"], "verified_vulnerabilities")
                self.assertEqual(sec_data["selected_issue"]["pacman_package"], "python-orjson")
                self.assertFalse(sec_ctx["cache_stale"])
                self.assertLessEqual(sec_ctx["char_count"], 2400)
                self.assertIn("Ekran Görüntüsü Gerekmez", sec_ctx["developer_context"])

                # 2. Health
                health_ctx = hub.build_turn_context("Sistem sağlığı ve sıcaklık durumu nasıl?")
                self.assertIn("health", health_ctx["domains"])
                self.assertTrue(health_ctx["data"]["health"]["available"])
                self.assertIn("temperatures_c", health_ctx["data"]["health"])

                # 3. Hardware (with separate component PSS)
                hw_ctx = hub.build_turn_context("Donanım, RAM ve Yaver/Muhafız PSS kaynak tüketimi ne kadar?")
                self.assertIn("hardware", hw_ctx["domains"])
                self.assertIn("component_pss", hw_ctx["data"]["hardware"])
                self.assertIn("yaver", hw_ctx["data"]["hardware"]["component_pss"])
                self.assertIn("muhafiz", hw_ctx["data"]["hardware"]["component_pss"])

                # 4. Software
                sw_ctx = hub.build_turn_context("Bekleyen yazılım ve paket güncellemeleri neler?")
                self.assertIn("software", sw_ctx["domains"])
                self.assertEqual(sw_ctx["data"]["software"]["pending_total"], 4)
                self.assertEqual(sw_ctx["data"]["software"]["pending_classification"]["confirmed_security_fix"], 1)

                # 5. Automation + morning briefing
                auto_ctx = hub.build_turn_context("Etkin otomasyon rutinlerim ve sabah brifingi durumu ne?")
                self.assertIn("automation", auto_ctx["domains"])
                self.assertEqual(auto_ctx["data"]["automation"]["active_count"], 1)
                self.assertEqual(auto_ctx["data"]["automation"]["failed_recent_count"], 1)
                self.assertTrue(auto_ctx["data"]["automation"]["morning_briefing"]["enabled"])
                self.assertEqual(auto_ctx["data"]["automation"]["morning_briefing"]["scheduled_time"], "08:45")

                # 6. Learning + real A/B summary
                learn_ctx = hub.build_turn_context("Öğrenme merkezi ders sayısı ve A/B ölçüm özeti nedir?")
                self.assertIn("learning", learn_ctx["domains"])
                self.assertIn("counts", learn_ctx["data"]["learning"])
                self.assertFalse(learn_ctx["data"]["learning"]["ab_summary"]["sufficient_data"])
                self.assertIn("Yeterli karşılaştırma verisi", learn_ctx["data"]["learning"]["ab_summary"]["message_tr"])
            finally:
                if hasattr(auto_store, "close"):
                    auto_store.close()
                learn_store.close()

    def test_profile_isolation_separates_main_and_isolated_profiles(self) -> None:
        main_root = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")) / "yaver-linux"
        self.assertFalse(detect_profile_isolation(main_root))
        with tempfile.TemporaryDirectory() as td:
            iso_root = Path(td) / "yaver-isolated"
            self.assertTrue(detect_profile_isolation(iso_root))
            main_hub = AppContextHub(profile_root=main_root, is_isolated=False)
            iso_hub = AppContextHub(profile_root=iso_root)
            self.assertFalse(main_hub.is_isolated)
            self.assertTrue(iso_hub.is_isolated)
            self.assertNotEqual(main_hub.profile_id, iso_hub.profile_id)
            self.assertFalse(main_hub.matches_profile(iso_root))
            self.assertFalse(iso_hub.matches_profile(main_root))
            # Profile metadata must NEVER leak raw /home/<user>
            meta = main_hub.profile_metadata()
            self.assertNotIn(str(Path.home()), json.dumps(meta))
            self.assertTrue(meta["profile_path_masked"].startswith("~"))

    def test_stale_cache_and_live_kernel_or_pacman_drift_sets_warning(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / "rt"
            rt.mkdir()
            # Write an old package-coverage.json timestamp (3 hours old)
            (rt / "package-coverage.json").write_text(
                json.dumps({"updated_at": time.time() - 10800}),
                encoding="utf-8",
            )
            guardian = _FakeGuardian(rt, cached_kernel="6.12.1-cachyos", cached_py_ver="3.10.0-1")
            hub = AppContextHub(
                profile_root=Path(td),
                guardian_service=guardian,
                cache_max_age_s=3600.0,
                live_kernel_getter=lambda: "6.13.4-cachyos",
                live_package_versions_getter=lambda _pkgs: {"openssl": "3.4.0-1", "python-orjson": "3.10.15-1"},
            )
            ctx = hub.build_turn_context("Muhafız güvenlik durumu nedir?")
            self.assertTrue(ctx["cache_stale"])
            warn = ctx["cache_mismatch_warning_tr"]
            self.assertIn("6.12.1-cachyos", warn)
            self.assertIn("6.13.4-cachyos", warn)
            self.assertIn("python-orjson", warn)
            self.assertIn("3.10.15-1", warn)
            self.assertIn("UYARI (Önbellek/Sistem Farkı)", ctx["developer_context"])

    def test_zero_secret_cookie_kwallet_or_home_path_leakage(self) -> None:
        raw_payload = {
            "path": "/home/testuser/.local/share/yaver-linux/secret.txt",
            "api_key": "sk-proj-supersecret1234567890abcdef",
            "kwallet_entry": "my-wallet-pass-999",
            "session_cookie": "SID=abcdef1234567890",
            "note": "Cookie: session=xyz987654321\nBearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcd1234\nDosya: /home/alice/docs",
        }
        cleaned = sanitize_context_value(raw_payload)
        dumped = json.dumps(cleaned, ensure_ascii=False)
        for forbidden in (
            "/home/testuser",
            "/home/alice",
            "sk-proj-supersecret",
            "my-wallet-pass-999",
            "SID=abcdef",
            "xyz987654321",
            "eyJhbGciOiJIUzI1NiJ9",
        ):
            self.assertNotIn(forbidden, dumped)
        self.assertIn("~/.local/share/yaver-linux/secret.txt", dumped)
        self.assertIn("~/docs", dumped)

        # Verify end-to-end through AppContextHub with FakeGuardian containing secrets & /home/testuser
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / "rt"
            rt.mkdir()
            guardian = _FakeGuardian(rt)
            hub = AppContextHub(
                profile_root=Path(td),
                guardian_service=guardian,
                live_kernel_getter=lambda: "6.12.1-cachyos",
                live_package_versions_getter=lambda _p: {},
            )
            ctx = hub.build_turn_context(
                "Bu uyarı ne?",
                explicit_focus={"page": "security", "issue_key": "sec:demo-issue"},
            )
            text = ctx["developer_context"] + json.dumps(ctx["data"], ensure_ascii=False)
            self.assertNotIn("/home/testuser", text)
            self.assertNotIn("sk-proj-1234567890", text)
            self.assertNotIn("secret_wallet_entry", text)
            self.assertIn("~/.local/share/app.desktop", text)

    def test_deictic_page_question_uses_active_page_and_respects_max_chars(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            hub = AppContextHub(
                profile_root=Path(td),
                providers={
                    "learning": lambda **_k: {
                        "available": True,
                        "big_list": [f"item-{i}-" + ("x" * 120) for i in range(40)],
                    }
                },
            )
            hub.set_ui_state(active_page="learning", active_tab="stats")
            ctx = hub.build_turn_context("Bu sayfada ne var?", max_chars=520)
            self.assertTrue(ctx["included"])
            self.assertEqual(ctx["domains"], ["learning"])
            self.assertLessEqual(len(ctx["developer_context"]), 520)
            self.assertEqual(ctx["char_count"], len(ctx["developer_context"]))

    def test_flat_briefing_preference_is_used_for_structured_settings(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "preferences.json").write_text(json.dumps({
                "startupBriefingEnabled": True,
                "startupBriefingScheduledTime": "09:10",
                "startupBriefingNotifyDesktop": False,
                "startupBriefing": {"enabled": False},
            }), encoding="utf-8")
            hub = AppContextHub(profile_root=root)
            ctx = hub.build_turn_context("Bu ayarı açıkla", explicit_focus={"page": "settings"})
            self.assertEqual(ctx["domains"], ["settings"])
            brief = ctx["data"]["settings"]["morning_briefing"]
            self.assertTrue(brief["enabled"])
            self.assertFalse(brief["notify_desktop"])
            self.assertEqual(brief["scheduled_time"], "09:10")

    def test_fault_tolerant_provider_errors_never_crash_turn_context(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            def _boom(**_kw):
                raise RuntimeError("beklenmeyen disk hatası /home/testuser/gizli")

            hub = AppContextHub(profile_root=Path(td), providers={"health": _boom})
            ctx = hub.build_turn_context("Sistem sağlığı nasıl?")
            self.assertTrue(ctx["included"])
            self.assertFalse(ctx["data"]["health"]["available"])
            self.assertNotIn("/home/testuser", ctx["developer_context"])
            self.assertEqual(set(DOMAINS), {
                "security", "health", "hardware", "software", "automation", "learning",
                "logs", "knowledge", "settings", "performance",
            })


if __name__ == "__main__":
    unittest.main()

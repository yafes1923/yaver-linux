"""Comprehensive tests for Root Permission Architecture V2, Accurate Metadata Disk Sizing,
Wayland Portal Persistence V2, Opened App Lifecycle, and Smart Learning V2 + Automatic Maintenance.
"""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from yaver_linux.actions.screen_restore import ScreenRestoreStore, remote_device_options
from yaver_linux.agent.continuation import CompletionLedger, _policy_limited
from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel
from yaver_linux.agent.runtime import RuntimeToolRecord
from yaver_linux.agent.desktop_control import DesktopControlService
from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.policy import (
    DenialSource,
    ORDINARY_AUTHORIZED_DESKTOP_CAPABILITIES,
    ORDINARY_REVERSIBLE_KDE_CAPABILITIES,
    classify_error_denial_source,
    format_denial_tr,
    is_root_portal_direct_operation,
    is_routine_direct_root_operation,
    is_routine_isolated_browser_interaction,
    should_bypass_redundant_root_approval,
    user_explicitly_authorized_social_action,
    user_explicitly_authorized_user_release,
)
from yaver_linux.agent.turn_outcome import assess_turn_outcome, failed_observation
from yaver_linux.controller import _agent_opened_share_to_close
from yaver_linux.learning.distiller import EpisodeInput, LearningDistiller
from yaver_linux.learning.maintenance import LearningMaintenanceEngine
from yaver_linux.learning.shared_runtime import SharedLearningRuntimeBridge
from yaver_linux.learning.skills import SkillCompiler
from yaver_linux.learning.store import LearningStore
from yaver_linux.safety_constitution import assess_step_constitution
from yaver_linux.security import Mode


class RootPermissionV2Tests(unittest.TestCase):
    def test_denial_source_taxonomy_and_formatting(self) -> None:
        self.assertEqual(classify_error_denial_source("PolicyError: erişim kapalı"), DenialSource.YAVER_POLICY)
        self.assertEqual(classify_error_denial_source("Polkit yetkilendirme iptal edildi"), DenialSource.OS_SECURITY)
        self.assertEqual(classify_error_denial_source("HTTP 429 rate limit exceeded"), DenialSource.PLATFORM_RESTRICTION)
        self.assertEqual(classify_error_denial_source("model_quota exhausted"), DenialSource.PROVIDER)
        self.assertEqual(classify_error_denial_source("desteklenmiyor: araç yok"), DenialSource.TOOL_LIMITATION)
        formatted = format_denial_tr(DenialSource.OS_SECURITY, "Polkit reddedildi.")
        self.assertIn("İşletim sistemi izni", formatted)

    def test_explicit_user_social_instruction_vs_prohibition(self) -> None:
        # Explicit single-target instruction in Root mode -> authorized
        self.assertTrue(user_explicitly_authorized_social_action(
            "Steam Turkey grubundaki 50+ seviye ilk üyeye arkadaşlık isteği gönder",
            "desktop.click",
            {"purpose": "Arkadaş olarak ekle"},
        ))
        self.assertTrue(user_explicitly_authorized_social_action(
            "Ahmet'e merhaba diye mesaj gönder",
            "desktop.click",
            {"purpose": "Mesaj gönder"},
        ))
        # Explicit prohibition ("yayınlama" / "gönderme") -> NEVER bypassed!
        self.assertFalse(user_explicitly_authorized_social_action(
            "THT taslağını önizlemeye getir, kesinlikle yayınlama",
            "desktop.click",
            {"purpose": "Konuyu yayımla"},
        ))
        self.assertFalse(user_explicitly_authorized_social_action(
            "Steam adaylarını listele ama arkadaşlık isteği gönderme",
            "desktop.click",
            {"purpose": "Arkadaş olarak ekle"},
        ))
        # Unsolicited / empty user query -> NEVER bypassed!
        self.assertFalse(user_explicitly_authorized_social_action(
            "",
            "desktop.click",
            {"purpose": "Arkadaş olarak ekle"},
        ))
        # Account deletion / password change -> NEVER bypassed even if user mentioned something else!
        self.assertFalse(user_explicitly_authorized_social_action(
            "Arkadaşlık isteği gönder",
            "desktop.click",
            {"purpose": "Hesabı sil"},
        ))

    def test_root_v2_removes_redundant_approvals_while_preserving_hard_limits(self) -> None:
        # desktop.run_batch and kde.apply_window_rule included
        self.assertIn("desktop.run_batch", ORDINARY_AUTHORIZED_DESKTOP_CAPABILITIES)
        self.assertIn("kde.apply_window_rule", ORDINARY_REVERSIBLE_KDE_CAPABILITIES)
        # admin.apply_dropin for sysctl/udev/modprobe with empty unit -> proceeds directly to Polkit
        self.assertTrue(is_routine_direct_root_operation("admin.apply_dropin", {"kind": "sysctl", "unit": ""}))
        self.assertTrue(is_routine_direct_root_operation("packages.update_user_release", {"repo": "a/b", "check_only": True}))
        self.assertFalse(is_routine_direct_root_operation("packages.update_user_release", {"repo": "a/b", "check_only": False}))
        self.assertTrue(is_routine_direct_root_operation("packages.run_user_release", {"repo": "a/b"}))
        self.assertTrue(is_routine_direct_root_operation(
            "system.service_lifecycle", {"scope": "user", "action": "restart", "unit": "my-app.service"}
        ))
        self.assertFalse(is_routine_direct_root_operation(
            "system.service_lifecycle", {"scope": "system", "action": "stop", "unit": "sshd.service"}
        ))
        # Isolated browser search for "dosya silme rehberi" is routine; password/submit stays gated
        self.assertTrue(is_routine_isolated_browser_interaction(
            "browser.fill_input", {"selector": "input[name=q]", "value": "linux dosya silme rehberi"}
        ))
        self.assertFalse(is_routine_isolated_browser_interaction(
            "browser.fill_input", {"selector": "input[name=q]", "value": "my password 123"}
        ))
        self.assertFalse(is_routine_isolated_browser_interaction(
            "browser.click_element", {"selector": "button[type=submit]", "label": "Yayınla"}
        ))
        # Portal direct in Root mode when user_query present, blocked when control_revoked
        self.assertTrue(is_root_portal_direct_operation("desktop.screen_share_start", {}, user_query="Brave'e bak"))
        revoked_desktop = NS(portal_session=NS(control_revoked=True, active=False))
        self.assertFalse(is_root_portal_direct_operation(
            "desktop.screen_share_start", {}, desktop_service=revoked_desktop, user_query="Brave'e bak"
        ))
        # Financial prose in forum guide allowed; payment credentials still hard-denied
        v_prose = assess_step_constitution("desktop.type_text", {"text": "Yeni ekran kartı satın al rehberi"}, mode=Mode.ROOT)
        self.assertEqual(v_prose.decision, "allow")
        v_card = assess_step_constitution("desktop.type_text", {"text": "kredi kartı 4111..."}, mode=Mode.ROOT)
        self.assertEqual(v_card.decision, "deny")

    def test_policy_boundary_recognizes_mcp_formatted_policy_error_and_tool_criterion(self) -> None:
        rec = NS(
            capability="files.read_text", ok=False, verified=False, denied=True,
            arguments_digest="x", targets=(), elapsed_ms=1,
            summary_tr="[Yetki kaynağı: Yaver politikası] Araç hatası (files.read_text): PolicyError: Gizli dizin kapalı.",
            data={"denial_source": "yaver_policy", "policy_limited": True},
        )
        self.assertTrue(_policy_limited(rec))
        led = CompletionLedger(user_prompt="dosyayı oku")
        d = led.evaluate(
            "Kısmi sonuç: gizli dosya okunamadı.",
            [rec],
            unresolved_items=[{"capability": "files.read_text", "summary": rec.summary_tr}],
            is_read_only=lambda c: True,
        )
        self.assertFalse(d.should_continue)
        self.assertEqual(d.reason, "policy_boundary")


class AccurateMetadataDiskSizeTests(unittest.TestCase):
    def test_root_metadata_sizing_includes_dev_hidden_dirs_and_protects_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "Projects"
            (proj / "app" / ".venv" / "lib").mkdir(parents=True)
            (proj / "app" / ".venv" / "lib" / "pkg.bin").write_bytes(b"a" * 65536)
            (proj / "app" / ".git" / "objects").mkdir(parents=True)
            (proj / "app" / ".git" / "objects" / "pack.idx").write_bytes(b"b" * 32768)
            (proj / "app" / ".ssh").mkdir(parents=True)
            (proj / "app" / ".ssh" / "id_rsa").write_text("SECRET_KEY_MATERIAL", encoding="utf-8")
            (proj / "app" / "main.py").write_text("print('ok')\n", encoding="utf-8")
            # Also create synonym folder Projeler to prove literal "Projects" is NOT redirected!
            (root / "Projeler").mkdir()
            (root / "Projeler" / "empty.txt").write_text("1", encoding="utf-8")

            svc = FileOperationService(base_root=root, allow_gio_trash=False)
            # Root metadata sizing
            r_root = svc.calculate_size("Projects", include_hidden=True)
            self.assertTrue(r_root["ok"])
            self.assertTrue(r_root["metadata_only"])
            self.assertTrue(r_root["include_hidden"])
            self.assertGreaterEqual(r_root["apparent_bytes"], 65536 + 32768)
            self.assertEqual(r_root["hidden_skipped"]["dirs"], 1)  # .ssh skipped!
            self.assertFalse(r_root["policy_limited"])  # only protected cred dir skipped, not general hidden
            self.assertTrue(r_root["top_subdirs"])
            self.assertEqual(r_root["top_subdirs"][0]["name"], "app")
            # Advice / default sizing still skips hidden & discloses
            r_adv = svc.calculate_size("Projects", include_hidden=False)
            self.assertTrue(r_adv["policy_limited"])
            self.assertLess(r_adv["bytes"], 1000)


class PortalPersistenceAndAppLifecycleTests(unittest.TestCase):
    def test_restore_token_peek_does_not_destroy_before_start(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = ScreenRestoreStore(Path(td) / "portal")
            rd = store.remote_desktop()
            self.assertTrue(rd.save("kde-token-abc-123"))
            self.assertTrue(rd.has_valid_token())
            opts = remote_device_options(2, store, consume=False)
            self.assertEqual(opts.get("restore_token"), "kde-token-abc-123")
            # Token still on disk until Start consumes/rotates it!
            self.assertTrue(rd.has_valid_token())

    def test_root_persistent_share_stays_open_across_tasks(self) -> None:
        recs = [NS(capability="desktop.screen_share_start", ok=True)]
        self.assertFalse(_agent_opened_share_to_close(recs, "Steam listesini kontrol et", "completed", persist_in_root=True))
        self.assertTrue(_agent_opened_share_to_close(recs, "İnternetim yavaş", "completed", persist_in_root=False))

    def test_temporary_diagnostic_windows_cleaned_without_touching_user_apps(self) -> None:
        fake_backend = mock.MagicMock()
        fake_backend.close_window.return_value = {"ok": True, "verified": True}
        svc = DesktopControlService(desktop_backend=fake_backend)
        my_pid = os.getpid()
        # Use a dummy live-ish PID != current pid (mock psutil.pid_exists)
        svc._record_jarvis_opened_window(
            app_id="org.kde.filelight", app_name="Filelight", pid=999991, window_id=101, title="Filelight"
        )
        svc._record_jarvis_opened_window(
            app_id="brave-browser", app_name="Brave", pid=999992, window_id=102, title="Techolay", temporary=False
        )
        with mock.patch("psutil.pid_exists", return_value=True):
            res = svc.cleanup_temporary_helper_windows("Ev dizinimde en büyük klasör hangisi?")
        self.assertEqual(len(res["closed"]), 1)
        self.assertEqual(res["closed"][0]["app_id"], "org.kde.filelight")
        fake_backend.close_window.assert_called_once_with(101)
        # Brave stayed untouched in tracked list
        self.assertEqual(len(svc._jarvis_opened_windows), 1)
        self.assertEqual(svc._jarvis_opened_windows[0]["app_id"], "brave-browser")


class SmartLearningV2Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.db_path = Path(self._td.name) / "learning.sqlite3"
        self.store = LearningStore(self.db_path)
        self.skills = SkillCompiler(self.store)
        self.bridge = SharedLearningRuntimeBridge(self.store, skills=self.skills)

    def tearDown(self) -> None:
        self.store.close()
        self._td.cleanup()

    def _fake_registry(self):
        noop = lambda *a, **kw: {}
        specs = {
            "clipboard.read": CapabilitySpec("clipboard.read", "Pano oku", "", "clipboard", RiskLevel.READ_ONLY, {}, noop, read_only=True),
            "web.read_pages": CapabilitySpec("web.read_pages", "Sayfaları oku", "", "web", RiskLevel.READ_ONLY, {}, noop, read_only=True),
            "web.read_page": CapabilitySpec("web.read_page", "Sayfa oku", "", "web", RiskLevel.READ_ONLY, {}, noop, read_only=True),
            "desktop.click": CapabilitySpec("desktop.click", "Tıkla", "", "desktop", RiskLevel.MEDIUM, {}, noop, read_only=False),
            "desktop.capture_screen": CapabilitySpec("desktop.capture_screen", "Ekran al", "", "desktop", RiskLevel.READ_ONLY, {}, noop, read_only=True),
            "desktop.get_app_state": CapabilitySpec("desktop.get_app_state", "Durum", "", "desktop", RiskLevel.READ_ONLY, {}, noop, read_only=True),
        }
        return NS(get=lambda name: specs.get(name))

    def test_tht_clipboard_turn_is_recorded_and_techolay_partial_batch_is_success(self) -> None:
        reg = self._fake_registry()
        # 1. THT turn used clipboard.read -> MUST be recorded (without storing clipboard text)
        tht_recs = [
            RuntimeToolRecord("c1", "desktop.click", "desktop_click", "core", True, "tıklandı", 40, verified=False),
            RuntimeToolRecord("c2", "clipboard.read", "clipboard_read", "core", True, "pano okundu", 10, verified=True),
            RuntimeToolRecord("c3", "desktop.capture_screen", "desktop_capture_screen", "core", True, "kare alındı", 50, verified=True),
        ]
        res_tht = self.bridge.record_runtime_turn(
            status="completed", provider="codex", model_id="gpt-6.3-astra", mode="root",
            scope="chat", query="THT forum taslağını hazırla", records=tht_recs, registry=reg,
            lesson_ids=[], skill_slugs=[], duration_ms=12000,
            usage_metrics={"input_tokens": 10000, "cached_input_tokens": 7000, "uncached_input_tokens": 3000, "output_tokens": 400, "model_calls_count": 3},
        )
        self.assertTrue(res_tht.get("ok"), res_tht)
        eps = self.store.list_episodes(limit=5)
        self.assertEqual(len(eps), 1)
        self.assertEqual(eps[0]["outcome_class"], "first_attempt_success")
        self.assertTrue(eps[0]["verified"])
        self.assertEqual(eps[0]["uncached_input_tokens"], 3000)

        # 2. Techolay turn had web.read_pages 4/5 ok (read_failed=1, read_ok=4) + desktop.click verified by capture_screen
        tech_recs = [
            RuntimeToolRecord("c1", "web.read_pages", "web_read_pages", "core", True, "4/5 okundu", 500, verified=True, data={"read_ok": 4, "read_failed": 1}),
            RuntimeToolRecord("c2", "desktop.click", "desktop_click", "core", True, "tıklandı", 30, verified=False),
            RuntimeToolRecord("c3", "desktop.capture_screen", "desktop_capture_screen", "core", True, "kare alındı", 60, verified=True),
        ]
        self.assertFalse(failed_observation(tech_recs[0]))
        res_tech = self.bridge.record_runtime_turn(
            status="completed", provider="codex", model_id="gpt-6.3-astra", mode="root",
            scope="chat", query="Techolay Btrfs taslağını hazırla", records=tech_recs, registry=reg,
            lesson_ids=[], skill_slugs=[], duration_ms=15000,
        )
        self.assertTrue(res_tech.get("ok"))
        eps2 = self.store.list_episodes(limit=5)
        self.assertEqual(eps2[0]["outcome_class"], "first_attempt_success")
        self.assertTrue(eps2[0]["verified"])

        # 3. Alternative-tool recovery: web.read_pages failed (read_ok=0) -> recovered via web.read_page -> recovered_success!
        recov_recs = [
            RuntimeToolRecord("c1", "web.read_pages", "web_read_pages", "core", False, "zaman aşımı", 500, verified=False, data={"read_ok": 0, "read_failed": 2}),
            RuntimeToolRecord("c2", "web.read_page", "web_read_page", "core", True, "okundu", 200, verified=True),
        ]
        out = assess_turn_outcome(recov_recs, is_read_only=lambda c: True)
        self.assertEqual(out.status, "completed")
        self.assertEqual(len(out.superseded), 1)
        res_rec = self.bridge.record_runtime_turn(
            status="completed", provider="antigravity_acp", model_id="gemini", mode="root",
            scope="chat", query="DaVinci kaynaklarını oku", records=recov_recs, registry=reg,
            lesson_ids=[], skill_slugs=[], duration_ms=4000,
        )
        self.assertTrue(res_rec.get("ok"))
        eps3 = self.store.list_episodes(limit=5)
        self.assertEqual(eps3[0]["outcome_class"], "recovered_success")

    def test_maintenance_merges_duplicates_protects_preferences_defers_when_busy_and_restores_backup(self) -> None:
        # Insert 2 near-duplicate working_method lessons + 1 user_confirmed preference + 1 disproven lesson
        r1 = self.store.upsert_lesson(
            kind="working_method", scope_key="forum:tht_a",
            title_tr="XenForo forum rehberinde BBCode önizleme yöntemi",
            lesson_tr="XenForo editöründe başlıkları renklendir, görselleri 640px genişlikte ekle ve önizlemeyi görsel doğrula.",
            status="active", alpha_delta=3.0,
        )
        r2 = self.store.upsert_lesson(
            kind="working_method", scope_key="forum:tht_b",
            title_tr="XenForo forum rehberinde BBCode önizleme yöntemi",
            lesson_tr="XenForo editöründe başlıkları renklendir, görselleri 640px genişlikte ekle ve önizlemeyi doğrula.",
            status="active", alpha_delta=2.0,
        )
        r_pref = self.store.upsert_lesson(
            kind="user_correction", scope_key="pref:ozet",
            title_tr="Kullanıcı özeti tercihi",
            lesson_tr="Yanıtların başına KARAR ekle ve üç madde yaz.",
            trust_tier="user_confirmed", status="active", pinned=False, alpha_delta=3.0,
        )
        r_bad = self.store.upsert_lesson(
            kind="tool_error", scope_key="broken:tool",
            title_tr="Yanlış strateji",
            lesson_tr="Eski bozuk araç yöntemi kesinlikle geçersiz.",
            status="active", alpha_delta=0.5,
        )
        # Mark r_bad with high beta (disproven)
        with self.store._conn:
            self.store._conn.execute("UPDATE learned_lessons SET alpha=1.0, beta=5.0 WHERE id=?", (r_bad["id"],))

        # 1. Busy/gaming deferral check
        eng_busy = LearningMaintenanceEngine(self.store, idle_check_fn=lambda: (False, "Oyun etkin (Cyberpunk); ertelendi."))
        def_res = eng_busy.run_maintenance(cadence="daily", force=False)
        self.assertEqual(def_res["status"], "deferred")
        self.assertIn("Oyun etkin", def_res["summary_tr"])

        # 2. Idle weekly maintenance -> creates backup, merges duplicates, disables disproven, protects preference
        eng_idle = LearningMaintenanceEngine(self.store, idle_check_fn=lambda: (True, ""))
        res = eng_idle.run_maintenance(cadence="weekly", force=False)
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "completed")
        self.assertGreaterEqual(res["stats"]["merged"], 1)
        self.assertGreaterEqual(res["stats"]["disabled"], 1)
        self.assertTrue(res["backup"])
        self.assertIn("birleştirildi", res["summary_tr"])

        # Verify user_confirmed preference survived untouched!
        active_ids = {l["id"] for l in self.store.list_lessons(status="active", limit=50)}
        self.assertIn(r_pref["id"], active_ids)
        self.assertNotIn(r_bad["id"], active_ids)

        # Verify capacity snapshot protects 67 bundled skills
        snap = eng_idle.capacity_snapshot()
        self.assertEqual(snap["bundled_skills_protected"], 67)
        self.assertEqual(snap["active_lessons_target"], 200)
        self.assertEqual(snap["active_skills_target"], 100)
        self.assertEqual(snap["pending_lessons_target"], 50)
        self.assertEqual(snap["raw_episodes_target"], 500)
        self.assertEqual(snap["archived_lessons_target"], 1000)
        self.assertEqual(snap["app_profiles_target"], 200)

        # Verify reversible backup restore restores the pre-maintenance state!
        backups = self.store.list_backups()
        self.assertTrue(any(b["name"] == res["backup"] for b in backups))
        restored = self.store.restore_backup(res["backup"])
        self.assertTrue(restored["ok"], restored)
        active_after_restore = {l["id"] for l in self.store.list_lessons(status="active", limit=50)}
        self.assertIn(r1["id"], active_after_restore)
        self.assertIn(r2["id"], active_after_restore)

    def test_explicit_user_release_authorization_and_headless_maintenance_wiring(self) -> None:
        # Explicit user-named user-space release install/remove -> authorized in Root without redundant card
        self.assertTrue(user_explicitly_authorized_user_release(
            "GitHub'daki jurplel/qView uygulamasını kur ve test ettikten sonra kaldır",
            "packages.install_user_release",
            {"repo": "jurplel/qView"},
        ))
        self.assertTrue(user_explicitly_authorized_user_release(
            "GitHub'daki jurplel/qView uygulamasını kur ve test ettikten sonra kaldır",
            "packages.remove_user_release",
            {"repo": "jurplel/qView"},
        ))
        # Unsolicited repo NOT named by user -> fails closed!
        self.assertFalse(user_explicitly_authorized_user_release(
            "GitHub'daki jurplel/qView uygulamasını kur",
            "packages.install_user_release",
            {"repo": "other/malicious"},
        ))
        # Explicit negation ("kaldırma" / "kurma") -> fails closed!
        self.assertFalse(user_explicitly_authorized_user_release(
            "jurplel/qView'ı incele ama kesinlikle kurma",
            "packages.install_user_release",
            {"repo": "jurplel/qView"},
        ))
        self.assertFalse(user_explicitly_authorized_user_release(
            "jurplel/qView'ı kur, kaldırma",
            "packages.remove_user_release",
            {"repo": "jurplel/qView"},
        ))
        # Headless scheduler entry (`run_due_research_headless`) triggers due SQLite maintenance with 0 LLM tokens
        from yaver_linux.learning.researcher import run_due_research_headless
        now = time.time()
        with self.store._lock:
            with self.store._conn:
                self.store._conn.execute(
                    "INSERT INTO learning_episodes("
                    "id, provider, model_id, mode, goal_signature, domain_tags_json, tool_chain_json, "
                    "superseded_failures_json, applied_lesson_ids_json, applied_skill_slugs_json, "
                    "outcome_class, verified, user_corrected, had_untrusted_input, duration_ms, "
                    "tool_calls_count, screenshots_count, os_fingerprint, created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("ep-aged-1", "codex", "m", "root", "aged", "[]", "[]", "[]", "[]", "[]",
                     "first_attempt_success", 1, 0, 0, 100, 1, 0, self.store.os_fingerprint, now - 100000.0),
                )
        rt_root = self.store.db_path.parent
        db_sub = rt_root / "learning" / "learning.sqlite3"
        db_sub.parent.mkdir(parents=True, exist_ok=True)
        src_db = self.store.db_path
        self.store.close()
        src_db.replace(db_sub)
        res = run_due_research_headless(rt_root, force_manual=False, allow_network=False)
        self.assertTrue((res.get("maintenance") or {}).get("ok"), res)
        self.assertEqual((res.get("maintenance") or {}).get("status"), "completed")


if __name__ == "__main__":
    unittest.main()

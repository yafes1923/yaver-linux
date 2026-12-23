"""Focused regression tests for Sections 6 (Muhafız Notifications & UI), 7 (Task Reliability),
and 8 (Learning & Maintenance) root-cause fixes (2026-12-21).
"""
from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import tempfile
import time
import types
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

from PySide6.QtCore import QCoreApplication, QObject, Property, Signal, Slot, QUrl

from tests.health_security_qml import PARTS, page_source
from yaver_linux import automation_bridge as ab
from yaver_linux import desktop_notifications as dn
from yaver_linux.agent.continuation import (
    CompletionLedger,
    build_continuation_context_from_checkpoint,
    is_continue_command,
)
from yaver_linux.agent.guardian import (
    GuardianService,
    guardian_notification_key,
    reconcile_guardian_notifications,
)
from yaver_linux.agent.guardian_alerts import enrich_issue_for_ui
from yaver_linux.agent.guardian_notifications import (
    GuardianNotificationTracker,
    issue_event_fingerprint,
)
from yaver_linux.agent.runtime import RuntimeToolRecord
from yaver_linux.agent.task_context import TaskContextStore, verify_resume_preconditions
from yaver_linux.learning.auto_curator import LearningAutoCurator
from yaver_linux.learning.distiller import EpisodeInput, LearningDistiller
from yaver_linux.learning.maintenance import LearningMaintenanceEngine
from yaver_linux.learning.shared_runtime import SharedLearningRuntimeBridge, _paired_alternative
from yaver_linux.learning.skills import SkillCompiler
from yaver_linux.learning.store import LearningStore

TZ_IST = ZoneInfo("Europe/Istanbul")


def _ensure_qapp():
    return QCoreApplication.instance() or QCoreApplication([])


class MuhafizNotificationsAndBridgeTests(unittest.TestCase):
    def test_follow_unfollow_updates_real_status_message_and_handle_alert_passes_replace_key(self) -> None:
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as td:
            g = GuardianService(Path(td) / "actions")
            try:
                fake_bridge = types.SimpleNamespace(
                    _guardian=g,
                    _status_message="",
                    _scan_summary_shown=None,
                    _speak_fn=None,
                    notificationEmitted=mock.Mock(),
                    _speakRequested=mock.Mock(),
                    refresh=mock.Mock(),
                )
                ab.AutomationBridge.followSecurityUpdate(fake_bridge, "python-quasarjson", "python:quasarjson")
                self.assertIn("python-quasarjson", fake_bridge._status_message)
                self.assertFalse(hasattr(fake_bridge, "_status"))
                fake_bridge.refresh.assert_called_once()
                self.assertEqual(len(g.notification_tracker.list_followed_packages()), 1)

                fake_bridge.refresh.reset_mock()
                ab.AutomationBridge.unfollowSecurityUpdate(fake_bridge, "python-quasarjson")
                self.assertIn("python-quasarjson", fake_bridge._status_message)
                self.assertFalse(hasattr(fake_bridge, "_status"))
                fake_bridge.refresh.assert_called_once()
                self.assertEqual(len(g.notification_tracker.list_followed_packages()), 0)

                # _handle_guardian_alert MUST pass replace_key to send_kde_notification
                finding = {
                    "rule_id": "realtime_password_access",
                    "title_tr": "Parola erişimi",
                    "severity": "high",
                    "alert_kind": "new",
                    "_issue_key": "realtime_password_access:kwallet",
                }
                with mock.patch.object(ab, "send_kde_notification") as send_mock:
                    ab.AutomationBridge._handle_guardian_alert(fake_bridge, finding, False)
                send_mock.assert_called_once()
                self.assertEqual(
                    send_mock.call_args.kwargs.get("replace_key"),
                    "guardian:realtime_password_access:kwallet",
                )
            finally:
                g.close()

    def test_reconcile_withdraws_all_four_guardian_prefixes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="yaver-notif-") as td:
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": td, "YAVER_DESKTOP_SIDE_EFFECTS": "1"}), \
                    mock.patch.object(dn, "_notification_session", return_value="test/:1.50"):
                dn.remember_notification_id("guardian:stale_issue", 101)
                dn.remember_notification_id("guardian-issue:stale_issue", 102)
                dn.remember_notification_id("guardian-vuln:oldpkg", 103)
                dn.remember_notification_id("guardian-fix:oldpkg", 104)
                dn.remember_notification_id("guardian:live_issue", 105)
                dn.remember_notification_id("guardian-issue:live_issue", 106)
                dn.remember_notification_id("guardian-vuln:livepkg", 107)
                dn.remember_notification_id("guardian-fix:livepkg", 108)
                dn.remember_notification_id("yaver.automation:keep", 109)

                closed: list[int] = []
                with mock.patch.object(dn, "_close_notification_id", side_effect=lambda nid, _s: closed.append(nid) or True):
                    withdrawn = reconcile_guardian_notifications(
                        [{"key": "live_issue"}],
                        active_vuln_packages={"livepkg"},
                        active_fix_packages={"livepkg"},
                    )
                self.assertEqual(
                    set(withdrawn),
                    {"guardian:stale_issue", "guardian-issue:stale_issue", "guardian-vuln:oldpkg", "guardian-fix:oldpkg"},
                )
                self.assertEqual(set(closed), {101, 102, 103, 104})
                self.assertEqual(dn.notification_id_for("guardian:live_issue"), 105)
                self.assertEqual(dn.notification_id_for("guardian-issue:live_issue"), 106)
                self.assertEqual(dn.notification_id_for("guardian-vuln:livepkg"), 107)
                self.assertEqual(dn.notification_id_for("guardian-fix:livepkg"), 108)
                self.assertEqual(dn.notification_id_for("yaver.automation:keep"), 109)

    def test_dispatch_alert_and_notification_tracker_do_not_duplicate_same_issue(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / "actions"
            rt.mkdir(parents=True)
            dispatched: list[dict] = []
            g = GuardianService(rt, on_alert=lambda f, c: dispatched.append(dict(f)))
            try:
                issue = enrich_issue_for_ui({
                    "key": "malware_hash_match:dup1",
                    "_issue_key": "malware_hash_match:dup1",
                    "rule_id": "malware_hash_match",
                    "domain": "security",
                    "status": "active",
                    "severity": "critical",
                    "finding_class": "confirmed",
                    "alert_kind": "new",
                    "title_tr": "Doğrulanmış zararlı dosya",
                    "evidence": {"path": "/tmp/sample.bin", "threat_name": "Trojan.Test.Dup"},
                })
                # Path 1: _dispatch_alert delivers first -> tracker must suppress duplicate
                ok1 = g._dispatch_alert(dict(issue), True)
                self.assertTrue(ok1)
                self.assertEqual(len(dispatched), 1)
                self.assertEqual(dispatched[0].get("replace_key"), guardian_notification_key(issue))

                tracker_sent: list[dict] = []
                res = g.notification_tracker.evaluate(
                    active_issues=[issue],
                    send_fn=lambda n: (tracker_sent.append(n) or True),
                    now=datetime(2026, 12, 21, 14, 0, tzinfo=TZ_IST),
                    workload_state={"gaming": False},
                )
                self.assertEqual(len(tracker_sent), 0)
                self.assertEqual(res["suppressed_duplicates"], 1)

                # Path 2: tracker delivers a second issue first -> _dispatch_alert must NOT send duplicate
                issue2 = enrich_issue_for_ui({
                    "key": "malware_hash_match:dup2",
                    "_issue_key": "malware_hash_match:dup2",
                    "rule_id": "malware_hash_match",
                    "domain": "security",
                    "status": "active",
                    "severity": "critical",
                    "finding_class": "confirmed",
                    "alert_kind": "new",
                    "title_tr": "İkinci zararlı dosya",
                    "evidence": {"path": "/tmp/sample2.bin", "threat_name": "Trojan.Test.Dup2"},
                })
                res2 = g.notification_tracker.evaluate(
                    active_issues=[issue2],
                    send_fn=lambda n: (tracker_sent.append(n) or True),
                    now=datetime(2026, 12, 21, 14, 5, tzinfo=TZ_IST),
                    workload_state={"gaming": False},
                )
                self.assertEqual(len(res2["delivered"]), 1)
                self.assertEqual(issue_event_fingerprint(issue2), res2["delivered"][0]["event_fingerprint"])

                ok2 = g._dispatch_alert(dict(issue2), True)
                self.assertFalse(ok2)
                self.assertEqual(len(dispatched), 1)
            finally:
                g.close()

    def test_pending_fix_delivery_failure_does_not_permanently_skip_future_notification(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td)
            daytime = datetime(2026, 12, 21, 15, 0, tzinfo=TZ_IST)
            tracker = GuardianNotificationTracker(
                rt,
                now_fn=lambda: daytime,
                workload_fn=lambda: {"gaming": False},
            )
            tracker.follow_package(
                "libdemo-retry",
                card_key="vuln:libdemo-retry",
                issues=["CVE-2026-99001"],
                managed_by="pacman",
                pacman_package="libdemo-retry",
            )
            pending_updates = {
                "confirmed_security_fixes": [{
                    "name": "libdemo-retry",
                    "old_version": "1.0.0-1",
                    "new_version": "1.0.2-1",
                    "classification": "confirmed_security_fix",
                    "issues": ["CVE-2026-99001"],
                }]
            }

            # First attempt fails delivery -> MUST NOT mark fix_available/pending_fix_version permanently!
            res_fail = tracker.evaluate(
                pending_updates=pending_updates,
                send_fn=lambda _n: False,
            )
            self.assertEqual(len(res_fail["delivered"]), 0)
            self.assertEqual(len(res_fail["deferred"]), 0)

            # Second attempt succeeds -> notification MUST be delivered!
            sent: list[dict] = []
            res_ok = tracker.evaluate(
                pending_updates=pending_updates,
                send_fn=lambda n: (sent.append(n) or True),
            )
            self.assertEqual(len(res_ok["delivered"]), 1)
            self.assertEqual(sent[0]["event_type"], "security_fix_published")
            self.assertEqual(sent[0]["package"], "libdemo-retry")
            self.assertIn("1.0.2-1", sent[0]["body"])

            # Third attempt after successful delivery -> suppressed as duplicate
            res_dup = tracker.evaluate(
                pending_updates=pending_updates,
                send_fn=lambda n: (sent.append(n) or True),
            )
            self.assertEqual(len(res_dup["delivered"]), 0)
            self.assertEqual(len(sent), 1)

    def test_health_security_qml_wires_follow_security_update_and_focus_highlight(self) -> None:
        qml_path = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui" / "HealthSecurityPage.qml"
        src = page_source()
        # Verify real followSecurityUpdate wiring and focusIssueKey highlighting in VulnerabilityPlainCard
        self.assertIn("backend.automation.followSecurityUpdate(vCard.rawPkgName, vCard.cardKey)", src)
        self.assertIn("vCard.isWaitFollowAction", src)
        self.assertIn("root.focusIssueKey", src)
        self.assertIn("border.color: vCard.focused", src)
        self.assertIn("? theme.accent", src)
        self.assertIn("vCard.focused ? 2 : 1", src)
        self.assertIn("guardianFollowedSecurityPackages", src)
        # Other actions still preserve Yaver investigation flow
        self.assertIn('backend.automation.investigateGuardianBlockWithYaver("pending_security_updates")', src)
        self.assertIn('backend.automation.investigateGuardianCardWithYaver("vulnerabilities")', src)
        # Verify HealthSecurityPage.qml compiles with zero QML errors under offscreen QQmlEngine
        from PySide6.QtQml import QQmlComponent, QQmlEngine
        _ensure_qapp()
        engine = QQmlEngine()
        for part in PARTS:
            comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path.with_name(part))))
            self.assertFalse(comp.isError(), f"{part} compile errors: {[e.toString() for e in comp.errors()]}")


class TaskReliabilityTests(unittest.TestCase):
    def test_continue_command_recognizes_yarim_kalan_gorevden_devam_et(self) -> None:
        for phrase in (
            "Yarım kalan görevden devam et.",
            "Yarım kalan görevden devam et",
            "yarım kalan göreve devam et",
            "Yarım kalan görevden sürdür",
            "Önceki görevden devam et",
            "Yarım kalan görevden devam et; tamamlanmış aşamaları ve gerçekleşmiş yazma/gönderme/kurulum işlemlerini tekrar etme.",
        ):
            self.assertTrue(is_continue_command(phrase), f"Should match continue command: {phrase!r}")

        for non_phrase in (
            "Yarım kalan indirmeleri listele",
            "Bana sistem raporunu oluştur",
            "devam eden işlemleri göster",
        ):
            self.assertFalse(is_continue_command(non_phrase), f"Should NOT match continue command: {non_phrase!r}")

    def test_root_checkpoint_blocked_on_sadece_oneri_and_block_reason_tr_populated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = TaskContextStore(Path(td) / "ctx.db")
            cp = store.save_checkpoint(
                "conv-root",
                goal="Sistem güncellemesini tamamla",
                status="interrupted",
                provider="codex",
                mode="Root",
                pending_steps=["Paket doğrulaması"],
                preconditions={"mode": "Root"},
            )
            for restricted_mode in ("Sadece Öneri", "sadece öneri", "SADECE ÖNERİ", "advice", "read_only"):
                rep = verify_resume_preconditions(cp, current_mode=restricted_mode)
                self.assertFalse(rep["can_resume"], f"Mode {restricted_mode!r} must block Root checkpoint!")
                self.assertTrue(rep["blocking_reasons"], restricted_mode)

                bundle = build_continuation_context_from_checkpoint(cp, precondition_report=rep)
                self.assertFalse(bundle["can_resume"])
                self.assertTrue(bundle["block_reason_tr"])
                self.assertIn("daha kısıtlı", bundle["block_reason_tr"])

            # Resuming in Root mode succeeds with empty block_reason_tr
            rep_ok = verify_resume_preconditions(cp, current_mode="Root")
            self.assertTrue(rep_ok["can_resume"])
            bundle_ok = build_continuation_context_from_checkpoint(cp, precondition_report=rep_ok)
            self.assertTrue(bundle_ok["can_resume"])
            self.assertEqual(bundle_ok["block_reason_tr"], "")

    def test_soft_plan_blocked_forces_strategy_switch_on_round_zero(self) -> None:
        led = CompletionLedger(user_prompt="Taslağı hazırla ve doğrula")
        rec = RuntimeToolRecord("c1", "files.write_text", "files_write_text", "core", True, "yazıldı", verified=True)
        plan = [
            {"title": "Taslak dosyasını oluştur", "status": "completed"},
            {"title": "Görsel yerleşimi doğrula", "status": "blocked"},
        ]
        dec = led.evaluate(
            "Görsel yerleşimi doğrulayamadım, adım engellendi olarak işaretlendi.",
            [rec],
            plan_items=plan,
            is_read_only=lambda _c: False,
        )
        self.assertTrue(dec.should_continue)
        self.assertTrue(dec.strategy_switch_required)
        self.assertIn("DENENMEMİŞ", dec.continuation_prompt)
        # Flag must be reset after consumption
        self.assertFalse(led._force_strategy_switch)


class LearningAndMaintenanceTests(unittest.TestCase):
    def test_auto_curator_blocks_single_use_candidate_and_efficiency_instant_promotion(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                shared = SharedLearningRuntimeBridge(store)
                curator = LearningAutoCurator(store, skills=shared.skills)

                # Seed 3 verified files episodes so any fuzzy episode bypass would falsely trigger if unguarded
                for i in range(3):
                    store.record_episode(
                        provider="codex",
                        model_id="m",
                        mode="root",
                        goal_signature=f"dosya {i}",
                        domain_tags=["files"],
                        tool_chain=[{"cap": "files.write_text", "ok": True, "verified": True}],
                        superseded_failures=[],
                        applied_lesson_ids=[],
                        applied_skill_slugs=[],
                        outcome_class="first_attempt_success",
                        verified=True,
                    )

                # 1. efficiency:* lesson with use_count=1 MUST NOT be promoted to active
                eff = store.upsert_lesson(
                    kind="working_method",
                    scope_key="efficiency:files:files.write_text",
                    title_tr="Daha verimli tamamlama notu",
                    lesson_tr="Daha kısa yol: dosyayı tek seferde tam yaz, gereksiz yama döngüsüne girme.",
                    source_origin="verified_episode",
                    trust_tier="verified_auto",
                    status="candidate",
                    alpha_delta=1.0,
                )
                # 2. Single-use verified_auto candidate MUST NOT promote at use_count == 1
                cand = store.upsert_lesson(
                    kind="working_method",
                    scope_key="files:single_use_method",
                    title_tr="Tek kullanımlık aday yöntem",
                    lesson_tr="Dosya işlemlerinde önce dizini doğrula, sonra tek geçişte içeriği yaz.",
                    source_origin="verified_episode",
                    trust_tier="verified_auto",
                    status="candidate",
                    alpha_delta=1.0,
                )
                cur1 = curator.curate_all()
                self.assertNotIn(eff["id"], cur1["lessons_auto_activated"])
                self.assertNotIn(cand["id"], cur1["lessons_auto_activated"])

                # 3. After a 2nd independent verification (use_count >= 2), verified_auto candidate promotes!
                store.upsert_lesson(
                    kind="working_method",
                    scope_key="files:single_use_method",
                    title_tr="Tek kullanımlık aday yöntem",
                    lesson_tr="Dosya işlemlerinde önce dizini doğrula, sonra tek geçişte içeriği yaz.",
                    source_origin="verified_episode",
                    trust_tier="verified_auto",
                    status="candidate",
                    alpha_delta=1.0,
                )
                cur2 = curator.curate_all()
                self.assertIn(cand["id"], cur2["lessons_auto_activated"])
                self.assertNotIn(eff["id"], cur2["lessons_auto_activated"])
            finally:
                store.close()

    def test_paired_alternative_and_distiller_reject_observation_and_unrelated_family_pairs(self) -> None:
        close_fail = types.SimpleNamespace(capability="desktop.close_app")
        app_state = types.SimpleNamespace(capability="desktop.get_app_state")
        list_win = types.SimpleNamespace(capability="desktop.list_windows")
        capture = types.SimpleNamespace(capability="desktop.capture_screen")
        press_key = types.SimpleNamespace(capability="desktop.press_key")

        # Read-only observation tools MUST NOT pair with failed desktop.close_app
        self.assertEqual(
            _paired_alternative([close_fail, app_state, list_win, capture], close_fail, [app_state, list_win, capture]),
            "",
        )
        # Genuine interaction alternative desktop.press_key DOES pair
        self.assertEqual(
            _paired_alternative([close_fail, app_state, press_key], close_fail, [app_state, press_key]),
            "desktop.press_key",
        )

        # browser.fill_input -> browser.screenshot rejected; browser.navigate -> files.write_text rejected
        fill_fail = types.SimpleNamespace(capability="browser.fill_input")
        shot = types.SimpleNamespace(capability="browser.screenshot")
        nav_fail = types.SimpleNamespace(capability="browser.navigate")
        write_ok = types.SimpleNamespace(capability="files.write_text")
        self.assertEqual(_paired_alternative([fill_fail, shot], fill_fail, [shot]), "")
        self.assertEqual(_paired_alternative([nav_fail, write_ok], nav_fail, [write_ok]), "")

        # Distiller must ALSO refuse creating alternative_strategy for these pairs
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                d = LearningDistiller(store)
                d.ingest_turn(EpisodeInput(
                    provider="codex",
                    model_id="m",
                    mode="root",
                    goal_signature="Uygulamayı kapat",
                    domain_tags=["desktop"],
                    tool_chain=[
                        {"cap": "desktop.close_app", "ok": False, "verified": False, "read_only": False},
                        {"cap": "desktop.get_app_state", "ok": True, "verified": True, "read_only": True},
                    ],
                    superseded_failures=[{"cap": "desktop.close_app", "category": "tool_error", "reason": "pencere kapanmadı"}],
                    outcome_class="recovered_success",
                    verified=True,
                ))
                d.ingest_turn(EpisodeInput(
                    provider="codex",
                    model_id="m",
                    mode="root",
                    goal_signature="Sayfayı aç ve taslak yaz",
                    domain_tags=["browser", "files"],
                    tool_chain=[
                        {"cap": "browser.navigate", "ok": False, "verified": False, "read_only": False},
                        {"cap": "files.write_text", "ok": True, "verified": True, "read_only": False},
                    ],
                    superseded_failures=[{"cap": "browser.navigate", "category": "tool_error", "reason": "zaman aşımı"}],
                    outcome_class="recovered_success",
                    verified=True,
                ))
                alts = [l for l in store.list_lessons(include_quarantined=False) if l["kind"] == "alternative_strategy"]
                self.assertEqual(alts, [])
            finally:
                store.close()

    def test_partial_turn_records_balanced_mild_negative_signal_for_lessons_and_skills(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                skills = SkillCompiler(store)
                bridge = SharedLearningRuntimeBridge(store, skills=skills)

                les = store.upsert_lesson(
                    kind="working_method",
                    scope_key="files:partial_signal",
                    title_tr="Test yöntemi",
                    lesson_tr="Dosya doğrulanırken önce varlığı denetlenir sonra özetlenir.",
                    status="active",
                    alpha_delta=2.0,
                )
                skills.create_candidate_skill(
                    slug="partial_signal_skill",
                    title_tr="Kısmi sinyal becerisi",
                    description_tr="Dosya iş akışı becerisi.",
                    steps_markdown="1. files.read_text çağır",
                    allowed_capabilities=["files.read_text"],
                    auto_activate=True,
                    verified_success_count=4,
                )

                before_les = [l for l in store.list_lessons(status="active") if l["id"] == les["id"]][0]
                before_sk = [s for s in skills.list_skills(only_active=True) if s["slug"] == "partial_signal_skill"][0]

                bridge.on_turn_completed(EpisodeInput(
                    provider="codex",
                    model_id="m",
                    mode="root",
                    goal_signature="Dosyayı özetle",
                    domain_tags=["files"],
                    tool_chain=[{"cap": "files.read_text", "ok": True, "verified": True, "read_only": True}],
                    applied_lesson_ids=[les["id"]],
                    applied_skill_slugs=["partial_signal_skill"],
                    outcome_class="partial",
                    verified=False,
                ))

                after_les = [l for l in store.list_lessons(status="active") if l["id"] == les["id"]][0]
                after_sk = [s for s in skills.list_skills(only_active=True) if s["slug"] == "partial_signal_skill"][0]

                # Balanced mild penalty: beta increased by 0.5 (not full 1.5), still active!
                self.assertAlmostEqual(after_les["beta"], before_les["beta"] + 0.5, places=3)
                self.assertLess(after_les["confidence"], before_les["confidence"])
                self.assertEqual(after_les["status"], "active")
                # Skill confidence nudged down slightly without aggressive deprecation
                self.assertLess(after_sk["confidence"], before_sk["confidence"])
                self.assertEqual(after_sk["status"], "active")
            finally:
                store.close()

    def test_due_cadences_ignores_30_plus_deferred_runs_and_merge_syncs_fts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                eng = LearningMaintenanceEngine(store, idle_check_fn=lambda: (True, ""))
                now = time.time()
                two_days_ago = now - 2 * 86400.0
                # Record completed monthly, weekly, daily runs 2 days ago
                with store._lock, store._conn:
                    for cad in ("monthly", "weekly", "daily"):
                        store._conn.execute(
                            "INSERT INTO learning_maintenance_runs(id, cadence, status, deferred_reason, backup_path, summary_tr, stats_json, created_at) "
                            "VALUES (?, ?, 'completed', '', '', 'ok', '{}', ?)",
                            (f"run-{cad}", cad, two_days_ago),
                        )
                    # Flood 40 newer deferred runs to overflow any naive LIMIT 30 query!
                    for i in range(40):
                        store._conn.execute(
                            "INSERT INTO learning_maintenance_runs(id, cadence, status, deferred_reason, backup_path, summary_tr, stats_json, created_at) "
                            "VALUES (?, 'daily', 'deferred', 'oyun', '', 'ertelendi', '{}', ?)",
                            (f"def-{i}", now - 3600.0 + i),
                        )

                due = eng.due_cadences(now_ts=now)
                self.assertEqual(due, ["daily"])
                self.assertNotIn("weekly", due)
                self.assertNotIn("monthly", due)

                # Merge similar lessons where duplicate has longer body with unique searchable keyword
                r_keep = store.upsert_lesson(
                    kind="working_method",
                    scope_key="test:merge_fts_a",
                    title_tr="Özel yapılandırma doğrulama yöntemi servis kontrol",
                    lesson_tr=(
                        "Yapılandırma dosyası değiştirildikten sonra canlı servisten yeniden okunarak "
                        "doğrulanır ve sistem günlüğü durumu denetlenir."
                    ),
                    status="active",
                    alpha_delta=3.0,
                    now_ts=now,
                )
                r_dup = store.upsert_lesson(
                    kind="working_method",
                    scope_key="test:merge_fts_b",
                    title_tr="Özel yapılandırma doğrulama yöntemi servis kontrol",
                    lesson_tr=(
                        "Yapılandırma dosyası değiştirildikten sonra canlı servisten yeniden okunarak "
                        "doğrulanır ve sistem günlüğü durumu denetlenir (yapilandirma_benzersiz_dogrulama_eki)."
                    ),
                    status="active",
                    alpha_delta=1.0,
                    now_ts=now - 10.0,
                )
                self.assertTrue(r_keep["ok"], r_keep)
                self.assertTrue(r_dup["ok"], r_dup)
                self.assertNotEqual(r_keep["id"], r_dup["id"])
                merged = eng.merge_similar_lessons(now_ts=now, threshold=0.55)
                self.assertGreaterEqual(merged, 1)
                hits = store.search_lessons("yapilandirma_benzersiz_dogrulama_eki", limit=5, require_relevance=True)
                self.assertTrue(any(h["id"] == r_keep["id"] for h in hits), f"FTS5 missed merged keyword: {hits}")
                self.assertFalse(any(h["id"] == r_dup["id"] for h in hits))
            finally:
                store.close()

    def test_update_settings_preserves_integer_capacity_targets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                updated = store.update_settings(
                    max_active_lessons=350,
                    max_active_skills=180,
                    max_pending_lessons=75,
                    max_raw_episodes=900,
                    max_archived_lessons=1500,
                    max_app_profiles=260,
                )
                self.assertIs(type(updated["max_active_lessons"]), int)
                self.assertEqual(updated["max_active_lessons"], 350)
                self.assertEqual(updated["max_active_skills"], 180)
                self.assertEqual(updated["max_pending_lessons"], 75)
                self.assertEqual(updated["max_raw_episodes"], 900)
                self.assertEqual(updated["max_archived_lessons"], 1500)
                self.assertEqual(updated["max_app_profiles"], 260)

                # Passing bool must NOT overwrite integer capacity targets with True/False
                after_bool = store.update_settings(max_active_lessons=True, max_raw_episodes=False)
                self.assertIs(type(after_bool["max_active_lessons"]), int)
                self.assertEqual(after_bool["max_active_lessons"], 350)
                self.assertEqual(after_bool["max_raw_episodes"], 900)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()

"""Tests for Priority 5: Proactive Personal Assistant Engine, Personal Morning Briefing & QML Panel."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from zoneinfo import ZoneInfo

from yaver_linux.agent.automation import AutomationStore
from yaver_linux.agent.startup_briefing import (
    DEFAULT_BRIEFING_PREFS,
    StartupBriefingService,
    collect_interrupted_tasks,
    collect_upcoming_tasks,
    is_briefing_due_now,
    read_pending_updates,
    run_scheduled_briefing_tick,
)
from yaver_linux.agent.task_context import TaskContextStore
from yaver_linux.learning.store import LearningStore
from yaver_linux.proactive_assistant import (
    DEFAULT_PROACTIVE_PREFS,
    PROACTIVE_CATEGORIES,
    ProactiveAssistantEngine,
    is_in_quiet_hours,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
IST = ZoneInfo("Europe/Istanbul")


def _write_sample_arch_advisories(runtime_dir: Path) -> None:
    actions_dir = runtime_dir / "actions"
    actions_dir.mkdir(parents=True, exist_ok=True)
    advisories = [
        {
            "name": "AVG-7701",
            "status": "fixed",
            "severity": "Critical",
            "packages": ["openssl"],
            "fixed": "3.4.0-1",
            "issues": ["CVE-2026-77001"],
        },
        {
            "name": "AVG-7702",
            "status": "fixed",
            "severity": "High",
            "packages": ["curl"],
            "fixed": "8.11.0-1",
            "issues": ["CVE-2026-77002"],
        },
    ]
    (actions_dir / "arch_advisories_cache.json").write_text(
        json.dumps(advisories, ensure_ascii=False),
        encoding="utf-8",
    )


class ProactiveAssistantTests(unittest.TestCase):
    def test_defaults_disabled_and_zero_side_effects_when_off(self):
        self.assertFalse(DEFAULT_PROACTIVE_PREFS["enabled"])
        self.assertEqual(DEFAULT_PROACTIVE_PREFS["quiet_hours_start"], "23:00")
        self.assertEqual(DEFAULT_PROACTIVE_PREFS["quiet_hours_end"], "08:00")
        self.assertTrue(DEFAULT_PROACTIVE_PREFS["respect_game_mode"])
        self.assertEqual(DEFAULT_PROACTIVE_PREFS["min_severity"], "attention")
        self.assertEqual(DEFAULT_PROACTIVE_PREFS["cooldown_minutes"], 90)
        for cat in PROACTIVE_CATEGORIES:
            self.assertIn(cat, DEFAULT_PROACTIVE_PREFS["categories"])

        with tempfile.TemporaryDirectory() as tmp:
            eng = ProactiveAssistantEngine(Path(tmp))
            res = eng.evaluate_and_dispatch(
                prefs=None,
                now_dt=datetime(2026, 12, 20, 12, 0, tzinfo=IST),
                overrides={"hardware_thermal": {"cpu_c": 98.0}},
            )
            self.assertFalse(res["enabled"])
            self.assertEqual(res["dispatched"], [])
            self.assertFalse(eng.state_path.exists())

    def test_quiet_hours_midnight_wrap_and_daytime(self):
        # Midnight wrap 23:00 -> 08:00
        self.assertTrue(is_in_quiet_hours(datetime(2026, 12, 20, 23, 0, tzinfo=IST), "23:00", "08:00"))
        self.assertTrue(is_in_quiet_hours(datetime(2026, 12, 20, 23, 45, tzinfo=IST), "23:00", "08:00"))
        self.assertTrue(is_in_quiet_hours(datetime(2026, 12, 21, 3, 15, tzinfo=IST), "23:00", "08:00"))
        self.assertTrue(is_in_quiet_hours(datetime(2026, 12, 21, 7, 59, tzinfo=IST), "23:00", "08:00"))
        self.assertFalse(is_in_quiet_hours(datetime(2026, 12, 21, 8, 0, tzinfo=IST), "23:00", "08:00"))
        self.assertFalse(is_in_quiet_hours(datetime(2026, 12, 21, 14, 30, tzinfo=IST), "23:00", "08:00"))
        self.assertFalse(is_in_quiet_hours(datetime(2026, 12, 21, 22, 59, tzinfo=IST), "23:00", "08:00"))
        # Daytime window 13:00 -> 15:00
        self.assertTrue(is_in_quiet_hours(datetime(2026, 12, 21, 13, 30, tzinfo=IST), "13:00", "15:00"))
        self.assertFalse(is_in_quiet_hours(datetime(2026, 12, 21, 15, 0, tzinfo=IST), "13:00", "15:00"))

    def test_all_eight_local_zero_llm_checks(self):
        before_provider_mods = {m for m in sys.modules if m.startswith("yaver_linux.providers")}
        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp)
            _write_sample_arch_advisories(rt)
            now_dt = datetime(2026, 12, 20, 14, 0, tzinfo=IST)
            now_ts = now_dt.timestamp()

            # Real TaskContextStore with an interrupted checkpoint
            tc_store = TaskContextStore(rt / "task-context.db")
            tc_store.save_checkpoint(
                conversation_id="conv-1",
                goal="Wayland ekran kaydı profilini düzenle",
                status="interrupted",
                interruption_reason="app_restart",
            )

            # Real AutomationStore with 1 failed run and 1 upcoming reminder within 45 min
            auto_db = rt / "actions" / "tasks.sqlite3"
            auto_store = AutomationStore(auto_db)
            failed_task = auto_store.create_task(
                title="Günlük yedek kontrolü",
                task_type="one_time",
                schedule={"kind": "once", "run_at": (now_dt + timedelta(hours=6)).isoformat()},
            )
            run_id = auto_store.create_run(
                failed_task["id"],
                failed_task.get("steps") or [],
                trigger_source="manual",
            )
            auto_store.finish_run(
                run_id,
                status="failed",
                duration_ms=120,
                error="Hedef disk bağlı değil",
            )
            auto_store.create_task(
                title="Diş randevusu hatırlatması",
                task_type="one_time",
                schedule={"kind": "once", "run_at": (now_dt + timedelta(minutes=45)).isoformat()},
                steps=[{"id": "notify", "capability": "reminder.notify", "arguments": {"title": "Diş randevusu"}}],
            )
            # Far-future task (6h away) must NOT trigger 2h upcoming reminder
            auto_store.create_task(
                title="Akşam uzak görev",
                task_type="one_time",
                schedule={"kind": "once", "run_at": (now_dt + timedelta(hours=6)).isoformat()},
            )

            # Real LearningStore with a high-confidence confirmed useful lesson
            learn_db = rt / "learning" / "learning.sqlite3"
            ls = LearningStore(learn_db)
            try:
                ls.upsert_lesson(
                    kind="working_method",
                    scope_key="app:libreoffice",
                    title_tr="ODS dışa aktarımında headless doğrulama",
                    lesson_tr="LibreOffice ile dönüştürme sonrası çıktı dosyası boyutunu doğrula.",
                    trust_tier="user_confirmed",
                    status="active",
                    alpha_delta=5.0,
                    now_ts=now_ts,
                )
            finally:
                ls.close()

            eng = ProactiveAssistantEngine(rt)
            prefs = {
                "enabled": True,
                "quiet_hours_enabled": False,
                "respect_game_mode": True,
                "min_severity": "info",  # include info-level useful_lessons too
                "cooldown_minutes": 90,
            }
            smart_crit = {
                "measured_at_epoch": time.time() - 60,
                "devices": [{
                    "model": "NVMe Test",
                    "percentage_used": 86,
                    "media_errors": 0,
                    "available_spare": 80,
                    "available_spare_threshold": 10,
                    "smart_available": True,
                    "smart_updated_epoch": time.time() - 60,
                }],
            }
            overrides = {
                "workload": {"gaming": False, "cooldown_active": False},
                "hardware_thermal": {"cpu_c": 89.0, "mem_available_mib": 1800.0},
                "security_updates": {
                    "pending_rows": [
                        "openssl 3.3.1-1 -> 3.4.0-1",  # confirmed security fix
                        "neofetch 7.1.0-1 -> 7.1.0-2",  # regular update (ignored)
                    ],
                },
                "storage_health": {
                    "mounts": [{"mount": "/", "used_pct": 88.5, "free_gib": 28.0}],
                    "smart": smart_crit,
                },
                "game_deferred_jobs": [
                    {"id": "job1", "title_tr": "Öğrenme bakımı", "category": "learning_maintenance"},
                ],
                "memory_pressure": {},
                "recurring_solved_error": {},
                "automation_opportunity": {},
            }

            res = eng.evaluate_and_dispatch(prefs=prefs, now_dt=now_dt, overrides=overrides)
            self.assertTrue(res["enabled"])
            dispatched = res["dispatched"]
            cats = {item["category"] for item in dispatched}
            self.assertEqual(cats, set(PROACTIVE_CATEGORIES))

            # Validate full schema on every item
            required_keys = {
                "id", "category", "severity", "title_tr", "summary_tr",
                "suggested_action_tr", "action_id", "created_at", "dedup_key",
            }
            for item in dispatched:
                self.assertTrue(required_keys.issubset(item.keys()), f"Eksik alan: {item}")

            # Ensure ordinary packages alone NEVER trigger security_updates spam
            sec_regular_only = eng.check_security_updates(
                now_iso=now_dt.isoformat(),
                override={"pending_rows": ["htop 3.2.0-1 -> 3.3.0-1", "tree 2.1.0-1 -> 2.1.1-1"]},
            )
            self.assertEqual(sec_regular_only, [])

            # Ensure SSD terminology never says "Kalan ömür"
            storage_item = next(i for i in dispatched if i["category"] == "storage_health")
            self.assertNotIn("Kalan ömür", storage_item["summary_tr"])
            self.assertIn("Tahmini aşınma", storage_item["summary_tr"])

            # Verify zero LLM / provider modules were imported by proactive_assistant
            after_provider_mods = {m for m in sys.modules if m.startswith("yaver_linux.providers")}
            self.assertEqual(
                after_provider_mods - before_provider_mods,
                set(),
                "Proaktif asistan yerel kontrolleri hiçbir LLM sağlayıcı modülünü yüklememelidir.",
            )

            # Verify state file permissions are 0o600
            mode = stat.S_IMODE(os.stat(eng.state_path).st_mode)
            self.assertEqual(mode, 0o600)

    def test_dedup_merge_cooldown_quiet_hours_game_mode_dismiss_snooze(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = ProactiveAssistantEngine(Path(tmp))
            prefs = {
                "enabled": True,
                "quiet_hours_enabled": True,
                "quiet_hours_start": "23:00",
                "quiet_hours_end": "08:00",
                "respect_game_mode": True,
                "min_severity": "attention",
                "cooldown_minutes": 90,
            }
            daytime = datetime(2026, 12, 20, 14, 0, tzinfo=IST)

            # 1. Category merging & exact dedup collapse
            ov_multi = {
                "workload": {"gaming": False, "cooldown_active": False},
                "hardware_thermal": {},
                "security_updates": {},
                "storage_health": {"mounts": [], "smart": None},
                "interrupted_tasks": [
                    {"checkpoint_id": "cp1", "goal": "Rapor 1", "status": "interrupted", "updated_at": daytime.timestamp()},
                    {"checkpoint_id": "cp2", "goal": "Rapor 2", "status": "paused", "updated_at": daytime.timestamp()},
                    {"checkpoint_id": "cp1", "goal": "Rapor 1", "status": "interrupted", "updated_at": daytime.timestamp()},
                ],
                "failed_automations": [],
                "useful_lessons": [],
                "upcoming_reminders": [],
                "game_deferred_jobs": [],
                "memory_pressure": {},
                "recurring_solved_error": {},
                "automation_opportunity": {},
            }
            r1 = eng.evaluate_and_dispatch(prefs, now_dt=daytime, overrides=ov_multi)
            self.assertEqual(len(r1["dispatched"]), 1)
            self.assertGreaterEqual(r1["dispatched"][0]["merged_count"], 2)

            # 2. Cooldown suppresses repeat 20 minutes later
            r2 = eng.evaluate_and_dispatch(prefs, now_dt=daytime + timedelta(minutes=20), overrides=ov_multi)
            self.assertEqual(r2["dispatched"], [])
            self.assertTrue(any(s["suppressed_reason"] == "cooldown" for s in r2["suppressed"]))

            # 3. After cooldown (95 minutes later) it can dispatch again
            r3 = eng.evaluate_and_dispatch(prefs, now_dt=daytime + timedelta(minutes=95), overrides=ov_multi)
            self.assertEqual(len(r3["dispatched"]), 1)

            # 4. Quiet hours (23:30) defers non-critical, lets critical through!
            night = datetime(2026, 12, 20, 23, 30, tzinfo=IST)
            ov_night = {
                "workload": {"gaming": False, "cooldown_active": False},
                "hardware_thermal": {"cpu_c": 96.0},  # critical!
                "security_updates": {},
                "storage_health": {"mounts": [{"mount": "/", "used_pct": 87.0, "free_gib": 25.0}], "smart": None},  # high (deferred!)
                "interrupted_tasks": [],
                "failed_automations": [],
                "useful_lessons": [],
                "upcoming_reminders": [],
                "game_deferred_jobs": [],
                "memory_pressure": {},
                "recurring_solved_error": {},
                "automation_opportunity": {},
            }
            r_night = eng.evaluate_and_dispatch(prefs, now_dt=night, overrides=ov_night)
            self.assertTrue(r_night["quiet_hours_active"])
            self.assertEqual([x["category"] for x in r_night["dispatched"]], ["hardware_thermal"])
            self.assertEqual(r_night["dispatched"][0]["severity"], "critical")
            self.assertEqual([x["category"] for x in r_night["deferred"]], ["storage_health"])

            # 5. Morning after quiet hours rechecks the deferred storage finding
            morning = datetime(2026, 12, 21, 8, 15, tzinfo=IST)
            ov_empty = {
                "workload": {"gaming": False, "cooldown_active": False},
                "hardware_thermal": {},
                "security_updates": {},
                "storage_health": {"mounts": [], "smart": None},
                "interrupted_tasks": [],
                "failed_automations": [],
                "useful_lessons": [],
                "upcoming_reminders": [],
                "game_deferred_jobs": [],
                "memory_pressure": {},
                "recurring_solved_error": {},
                "automation_opportunity": {},
            }
            r_morning = eng.evaluate_and_dispatch(prefs, now_dt=morning, overrides=ov_empty)
            self.assertFalse(r_morning["quiet_hours_active"])
            self.assertEqual(r_morning["dispatched"], [])
            r_still_low = eng.evaluate_and_dispatch(
                prefs, now_dt=morning, overrides={**ov_empty, "storage_health": ov_night["storage_health"]},
            )
            self.assertEqual([x["category"] for x in r_still_low["dispatched"]], ["storage_health"])

            # 6. Game mode defers non-critical (and suppresses game_deferred_jobs while gaming), allows critical
            ov_game = {
                "workload": {"gaming": True, "cooldown_active": False},
                "hardware_thermal": {"cpu_c": 88.0},  # high -> deferred during game
                "security_updates": {"affected_critical": [{"package": "openssl", "issues": ["CVE-2026-99999"]}]},  # critical!
                "storage_health": {"mounts": [], "smart": None},
                "interrupted_tasks": [],
                "failed_automations": [],
                "useful_lessons": [],
                "upcoming_reminders": [],
                "game_deferred_jobs": [{"id": "g1", "title_tr": "Ağır tarama"}],
                "memory_pressure": {},
                "recurring_solved_error": {},
                "automation_opportunity": {},
            }
            r_game = eng.evaluate_and_dispatch(prefs, now_dt=morning + timedelta(hours=2), overrides=ov_game)
            self.assertTrue(r_game["game_mode_active"])
            self.assertEqual([x["category"] for x in r_game["dispatched"]], ["security_updates"])
            self.assertEqual([x["category"] for x in r_game["deferred"]], ["hardware_thermal"])
            self.assertFalse(any(x["category"] == "game_deferred_jobs" for x in r_game["dispatched"]))

            # 7. Dismiss & snooze prevent re-dispatch
            sec_item = r_game["dispatched"][0]
            eng.dismiss(sec_item["dedup_key"], now_dt=morning + timedelta(hours=2))
            r_after_dismiss = eng.evaluate_and_dispatch(
                prefs, now_dt=morning + timedelta(hours=5), overrides=ov_game
            )
            self.assertTrue(
                any(s["dedup_key"] == sec_item["dedup_key"] and s["suppressed_reason"] == "dismissed"
                    for s in r_after_dismiss["suppressed"])
            )

            # Snooze test on a fresh item
            eng.snooze("hw:cpu_high", minutes=120, now_dt=morning + timedelta(hours=5))
            r_snoozed = eng.evaluate_and_dispatch(
                prefs,
                now_dt=morning + timedelta(hours=5, minutes=30),
                overrides=dict(ov_empty, hardware_thermal={"cpu_c": 88.0}),
            )
            self.assertTrue(any(s["suppressed_reason"] == "snoozed" for s in r_snoozed["suppressed"]))


class MorningBriefingTests(unittest.TestCase):
    def test_defaults_and_read_pending_updates_security_classification(self):
        self.assertFalse(DEFAULT_BRIEFING_PREFS["enabled"])
        self.assertEqual(DEFAULT_BRIEFING_PREFS["scheduled_time"], "08:30")
        self.assertTrue(DEFAULT_BRIEFING_PREFS["notify_desktop"])
        self.assertTrue(DEFAULT_BRIEFING_PREFS["reminders"])
        self.assertTrue(DEFAULT_BRIEFING_PREFS["interrupted_tasks"])

        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp)
            _write_sample_arch_advisories(rt)
            upd = read_pending_updates(
                runtime_dir=rt,
                raw_lines_override=[
                    "openssl 3.3.1-1 -> 3.4.0-1",
                    "htop 3.2.0-1 -> 3.3.0-1",
                ],
            )
            self.assertTrue(upd["available"])
            self.assertTrue(upd["security_classified"])
            self.assertEqual(upd["total_count"], 2)
            self.assertEqual(len(upd["confirmed_security_fixes"]), 1)
            self.assertEqual(upd["confirmed_security_fixes"][0]["name"], "openssl")
            self.assertEqual(upd["security_packages"], ["openssl"])
            self.assertEqual(upd["regular_count"], 1)

    def test_briefing_includes_location_reminders_interrupted_and_verified_security(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp)
            _write_sample_arch_advisories(rt)
            morning = datetime(2026, 12, 20, 8, 40, tzinfo=IST)

            # Populate real interrupted task checkpoint
            tc = TaskContextStore(rt / "task-context.db")
            tc.save_checkpoint(
                conversation_id="conv-brief",
                goal="Kişisel belge indeksini genişlet",
                status="interrupted",
                interruption_reason="timeout",
            )
            self.assertEqual(len(collect_interrupted_tasks(rt)), 1)

            # Populate real upcoming reminder in AutomationStore
            auto_store = AutomationStore(rt / "tasks.sqlite3")
            auto_store.create_task(
                title="Toplantı notlarını gözden geçir",
                task_type="one_time",
                schedule={"kind": "once", "run_at": (morning + timedelta(hours=2)).isoformat()},
                steps=[{"id": "r1", "capability": "reminder.notify", "arguments": {"title": "Toplantı notları"}}],
            )
            upcoming = collect_upcoming_tasks(rt, now_dt=morning)
            self.assertEqual(len(upcoming), 1)
            self.assertTrue(upcoming[0]["is_reminder"])

            svc = StartupBriefingService(rt)
            prefs = dict(DEFAULT_BRIEFING_PREFS, enabled=True, user_name="Enes", spoken=False)
            upd = read_pending_updates(
                runtime_dir=rt,
                raw_lines_override=["openssl 3.3.1-1 -> 3.4.0-1", "htop 3.2.0-1 -> 3.3.0-1"],
            )
            res = svc.run_briefing(
                prefs,
                now_dt=morning,
                allow_network=False,
                overrides={
                    "weather": {
                        "available": True, "stale": False, "unconfigured": False,
                        "location": "Palandöken, Erzurum", "temp_c": -4.0, "min_c": -8.0, "max_c": 1.0,
                        "condition_tr": "açık", "warning_tr": "don ve buzlanma riski",
                    },
                    "news": {
                        "available": True, "stale": False, "age_hours": 0.3, "quiet_day": False,
                        "items": [{"headline": "Merkez Bankası faiz kararını açıkladı", "source": "TRT", "breaking": True}],
                    },
                    "guardian_scan": {"findings": [], "coverage_pct": 100, "unavailable_checks": []},
                    "vulnerabilities": {
                        "available": True, "advisory_fresh": True, "advisory_age_hours": 0.2,
                        "installed_count": 500, "arch_tracked_count": 500, "cachyos_specific_count": 0,
                        "matched": [], "unaffected_critical": [],
                    },
                    "boot": {"available": True, "boot_id": "b-ok", "total_s": 14.0, "slow_services": []},
                    "boot_history": [{"boot_id": "b1", "total_s": 13.5}],
                    "system_vitals": {"cpu_c": 46.0, "ram_used_pct": 38.0, "disk_root_pct": 52.0},
                    "updates": upd,
                },
            )
            self.assertTrue(res["delivered"])
            text = res["text_tr"]
            self.assertIn("Palandöken, Erzurum", text)
            self.assertNotIn("İstanbul", text)
            self.assertIn("Öne Çıkan Gündem:", text)
            self.assertIn("Yaklaşan Hatırlatmalar:", text)
            self.assertIn("Toplantı notlarını gözden geçir", text)
            self.assertIn("Yarım Kalan Çalışmalar:", text)
            self.assertIn("Kişisel belge indeksini genişlet", text)
            self.assertIn("doğrulanmış güvenlik güncellemesi: openssl", text)
            self.assertIn("Sistem Özeti: CPU 46°C · RAM %38 · Disk %52.", text)

    def test_scheduled_briefing_tick_respects_disabled_time_and_once_per_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp)
            notifs: list[tuple[str, str, str]] = []
            base_ov = {
                "weather": {"available": True, "stale": False, "unconfigured": True, "location": ""},
                "news": {"available": True, "stale": False, "age_hours": 0.2, "quiet_day": True, "items": []},
                "guardian_scan": {"findings": [], "coverage_pct": 100, "unavailable_checks": []},
                "vulnerabilities": {
                    "available": True, "advisory_fresh": True, "advisory_age_hours": 0.2,
                    "installed_count": 400, "arch_tracked_count": 400, "cachyos_specific_count": 0,
                    "matched": [], "unaffected_critical": [],
                },
                "boot": {"available": True, "boot_id": "b-1", "total_s": 13.0, "slow_services": []},
                "boot_history": [{"boot_id": "b-0", "total_s": 13.0}],
                "updates": {"available": True, "total_count": 0, "security_packages": [], "sample_packages": []},
                "tasks": [],
                "interrupted_tasks": [],
            }

            # 1. Default disabled -> NEVER triggers!
            t0 = datetime(2026, 12, 20, 9, 0, tzinfo=IST)
            r_off = run_scheduled_briefing_tick(
                rt,
                prefs=None,
                now_dt=t0,
                allow_network=False,
                notifier=lambda t, b, u: notifs.append((t, b, u)),
                overrides=base_ov,
            )
            self.assertFalse(r_off["triggered"])
            self.assertEqual(r_off["reason"], "disabled")
            self.assertEqual(len(notifs), 0)

            prefs_on = dict(DEFAULT_BRIEFING_PREFS, enabled=True, scheduled_time="08:30", notify_desktop=True)

            # 2. Before scheduled_time (08:15) -> not due
            due_early, reason_early = is_briefing_due_now(prefs_on, {}, now_dt=datetime(2026, 12, 20, 8, 15, tzinfo=IST))
            self.assertFalse(due_early)
            self.assertEqual(reason_early, "before_scheduled_time")

            # 3. At 08:35 -> triggers ONCE and sends desktop notification
            r_fire = run_scheduled_briefing_tick(
                rt,
                prefs=prefs_on,
                now_dt=datetime(2026, 12, 20, 8, 35, tzinfo=IST),
                allow_network=False,
                notifier=lambda t, b, u: notifs.append((t, b, u)),
                overrides=base_ov,
            )
            self.assertTrue(r_fire["triggered"])
            self.assertTrue(r_fire["delivered"])
            self.assertTrue(r_fire["notified"])
            self.assertEqual(len(notifs), 1)
            saved_json = rt / "last_scheduled_briefing.json"
            self.assertTrue(saved_json.is_file())
            self.assertEqual(stat.S_IMODE(os.stat(saved_json).st_mode), 0o600)

            # 4. Same day 09:05 -> suppressed (once per day!)
            r_repeat = run_scheduled_briefing_tick(
                rt,
                prefs=prefs_on,
                now_dt=datetime(2026, 12, 20, 9, 5, tzinfo=IST),
                allow_network=False,
                notifier=lambda t, b, u: notifs.append((t, b, u)),
                overrides=base_ov,
            )
            self.assertFalse(r_repeat["triggered"])
            self.assertEqual(r_repeat["reason"], "already_delivered_today")
            self.assertEqual(len(notifs), 1)

            # 5. Next day 08:35 -> fires once again!
            r_next = run_scheduled_briefing_tick(
                rt,
                prefs=prefs_on,
                now_dt=datetime(2026, 12, 21, 8, 35, tzinfo=IST),
                allow_network=False,
                notifier=lambda t, b, u: notifs.append((t, b, u)),
                overrides=base_ov,
            )
            self.assertTrue(r_next["triggered"])
            self.assertEqual(len(notifs), 2)


class ProactiveBriefingQmlTests(unittest.TestCase):
    def test_qml_component_loads_obsidian_and_sandstone_zero_warnings(self):
        qml_path = REPO_ROOT / "src" / "yaver_linux" / "ui" / "ProactiveBriefingPanel.qml"
        self.assertTrue(qml_path.is_file())

        code = f"""
import sys
from PySide6.QtCore import QObject, Property, QUrl, Slot, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent

warnings = []
def _handler(msg_type, ctx, msg):
    low = str(msg or "")
    # Ignore benign offscreen font/platform info messages; fail on ANY QML warning/error
    if any(k in low for k in (".qml", "ReferenceError", "TypeError", "Cannot assign", "Unable to assign", "Binding loop", "QML ")):
        warnings.append(low)

class DummyBackend(QObject):
    def __init__(self, theme_name):
        super().__init__()
        self._theme = theme_name
    @Property(str, constant=True)
    def themeName(self): return self._theme
    @Property(bool, constant=True)
    def reducedMotion(self): return True
    @Property(bool, constant=True)
    def startupBriefingBusy(self): return False
    @Property(str, constant=True)
    def startupBriefingLastText(self):
        return "Günaydın Enes.\\nHava Durumu: Palandöken, Erzurum -2°C açık."
    @Property("QVariantMap", constant=True)
    def briefingPrefs(self):
        return {{
            "enabled": False,
            "scheduled_time": "08:30",
            "weather": True,
            "news": True,
            "reminders": True,
            "system_health": True,
            "interrupted_tasks": True,
            "security": True,
            "spoken": False,
            "notify_desktop": True,
        }}
    @Property("QVariantMap", constant=True)
    def proactivePrefs(self):
        return {{
            "enabled": False,
            "quiet_hours_enabled": True,
            "quiet_hours_start": "23:00",
            "quiet_hours_end": "08:00",
            "respect_game_mode": True,
            "min_severity": "attention",
            "cooldown_minutes": 90,
            "categories": {{
                "hardware_thermal": True,
                "security_updates": True,
                "storage_health": True,
                "interrupted_tasks": True,
                "failed_automations": True,
                "useful_lessons": True,
                "upcoming_reminders": True,
                "game_deferred_jobs": True,
            }},
        }}
    @Property("QVariantList", constant=True)
    def proactiveItems(self):
        return [
            {{
                "id": "proact-1",
                "category": "security_updates",
                "severity": "critical",
                "title_tr": "Kritik güvenlik güncellemesi bekliyor",
                "summary_tr": "Doğrulanmış güvenlik düzeltmesi bulunan paketler: openssl (CVE-2026-77001).",
                "suggested_action_tr": "Onaylı tam sistem güncellemesini incele.",
                "action_id": "open_software_updates",
                "created_at": "2026-12-20T08:30:00+00:00",
                "dedup_key": "sec:openssl",
            }},
            {{
                "id": "proact-2",
                "category": "interrupted_tasks",
                "severity": "attention",
                "title_tr": "Yarım kalan görev: Belge indeksleme",
                "summary_tr": "Kaldığı yerden devam ettirilebilir.",
                "suggested_action_tr": "Sohbetten devam edebilirsin.",
                "action_id": "resume_checkpoint:cp1",
                "created_at": "2026-12-20T08:30:00+00:00",
                "dedup_key": "cp:cp1",
            }},
        ]
    @Slot(bool)
    def setStartupBriefingEnabled(self, v): pass
    @Slot(str, "QVariant")
    def setStartupBriefingOption(self, k, v): pass
    @Slot()
    def previewStartupBriefing(self): pass
    @Slot(bool)
    def setProactiveEnabled(self, v): pass
    @Slot(str, "QVariant")
    def setProactiveOption(self, k, v): pass
    @Slot(str, bool)
    def setProactiveCategory(self, c, v): pass
    @Slot()
    def refreshProactiveSuggestions(self): pass
    @Slot(str)
    def dismissProactiveItem(self, k): pass
    @Slot(str, int)
    def snoozeProactiveItem(self, k, m): pass

qInstallMessageHandler(_handler)
app = QGuiApplication(["qml-check"])
for theme_name in ("obsidian", "sandstone"):
    engine = QQmlApplicationEngine()
    backend = DummyBackend(theme_name)
    engine.rootContext().setContextProperty("backend", backend)
    comp = QQmlComponent(engine, QUrl.fromLocalFile({str(qml_path)!r}))
    if comp.status() != QQmlComponent.Ready:
        print("ERRORS:", theme_name, [e.toString() for e in comp.errors()])
        sys.exit(2)
    obj = comp.create()
    if obj is None:
        print("CREATE_FAILED:", theme_name, [e.toString() for e in comp.errors()])
        sys.exit(3)
    obj.setProperty("width", 760)
    obj.setProperty("embedded", theme_name == "sandstone")
    app.processEvents()
if warnings:
    print("WARNINGS:", warnings)
    sys.exit(4)
print("QML_OK")
"""
        env = dict(os.environ)
        env["QT_QPA_PLATFORM"] = "offscreen"
        proc = subprocess.run(
            [sys.executable, "-c", code],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=25,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"ProactiveBriefingPanel.qml doğrulama başarısız:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}",
        )
        self.assertIn("QML_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()

"""Comprehensive tests for Checkpoint 4: Proactive Assistant (Sec 9) & Morning/Startup Briefing (Sec 10)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from yaver_linux.agent.automation import AutomationService, AutomationStore, run_due_jobs_cli
from yaver_linux.agent.guardian import check_arch_package_vulnerabilities
from yaver_linux.agent.startup_briefing import (
    DEFAULT_BRIEFING_PREFS,
    StartupBriefingService,
    collect_interrupted_tasks,
    read_pending_updates,
)
from yaver_linux.agent.task_context import TaskContextStore, is_meaningful_interrupted_task
from yaver_linux.learning.store import LearningStore
from yaver_linux.proactive_assistant import (
    ALL_PROACTIVE_CATEGORIES,
    DEFAULT_PROACTIVE_PREFS,
    ProactiveAssistantEngine,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
IST = ZoneInfo("Europe/Istanbul")


class MeaningfulInterruptedTaskTests(unittest.TestCase):
    def test_rejects_trivial_closing_ack_greeting_terminal_and_unverified_chat(self):
        trivial_phrases = [
            "Tamam kapat burayı",
            "Kapat",
            "Tamam",
            "Teşekkürler",
            "Dur",
            "İptal et bunu",
            "Vazgeçtim",
            "Peki sağ ol",
            "Merhaba",
            "Görüşürüz",
            "Nasılsın?",
            "ok",
            "close this",
        ]
        for phrase in trivial_phrases:
            self.assertFalse(
                is_meaningful_interrupted_task(phrase, status="interrupted"),
                f"Önemsiz komut reddedilmeliydi: {phrase!r}",
            )
            # Even with a tool record (e.g. closing a window), closing commands are not interrupted work
            self.assertFalse(
                is_meaningful_interrupted_task(
                    phrase,
                    status="interrupted",
                    tool_records=[{"capability": "desktop.close_window"}],
                ),
                f"Kapatma komutu araç kaydı olsa da reddedilmeliydi: {phrase!r}",
            )

        # Completed and cancelled statuses must always be rejected
        self.assertFalse(
            is_meaningful_interrupted_task(
                "PDF raporunu hazırla ve kaydet",
                status="completed",
                completed_steps=["Rapor yazıldı"],
            )
        )
        self.assertFalse(
            is_meaningful_interrupted_task(
                "PDF raporunu hazırla ve kaydet",
                status="cancelled",
                pending_steps=["Dışa aktar"],
            )
        )

        # Single-turn plain chat with explicit empty tool/step/artifact lists must be rejected
        self.assertFalse(
            is_meaningful_interrupted_task(
                "Linux dosya sisteminden biraz bahseder misin?",
                status="partial",
                completed_steps=[],
                pending_steps=[],
                verified_artifacts=[],
                tool_records=[],
            )
        )

        # Genuine interrupted work with concrete evidence must pass
        self.assertTrue(
            is_meaningful_interrupted_task(
                "Bütçe tablosunu oluştur ve PDF'e dönüştür",
                status="interrupted",
                completed_steps=["Veriler toplandı"],
                pending_steps=["PDF dışa aktar"],
                tool_records=[{"capability": "office.create_spreadsheet"}],
            )
        )

    def test_save_checkpoint_from_turn_skips_trivial_and_saves_meaningful(self):
        with tempfile.TemporaryDirectory(prefix="yaver-cp-filter-") as td:
            root = Path(td)
            store = TaskContextStore(root / "task-context.db")

            # Trivial closing command must return None and leave DB empty
            res_trivial = store.save_checkpoint_from_turn(
                "conv-1",
                goal="Tamam kapat burayı",
                status="interrupted",
                provider="codex",
                rt_records=[],
            )
            self.assertIsNone(res_trivial)

            # Plain single-turn chat with zero tool/step/artifact evidence must return None
            res_chat = store.save_checkpoint_from_turn(
                "conv-1",
                goal="Bugün hava nasıl görünüyor acaba",
                status="partial",
                provider="codex",
                rt_records=[],
                plan_steps=[],
            )
            self.assertIsNone(res_chat)
            self.assertEqual(store.list_resumable_checkpoints(limit=10), [])

            # Meaningful interrupted turn with real tool/step progress is persisted
            art = root / "rapor.md"
            art.write_text("# Rapor\n", encoding="utf-8")

            class _Rec:
                capability = "files.write_text"
                ok = True
                denied = False
                verified = True
                targets = (str(art),)
                produced_targets = (str(art),)
                summary_tr = "rapor.md yazıldı"

            res_real = store.save_checkpoint_from_turn(
                "conv-1",
                goal="Haftalık sistem sağlık raporunu hazırla",
                status="interrupted",
                provider="codex",
                rt_records=[_Rec()],
                plan_steps=[
                    {"step": "Taslak yaz", "status": "completed"},
                    {"step": "PDF'e çevir", "status": "pending"},
                ],
                workspace_root=str(root),
            )
            self.assertIsNotNone(res_real)
            self.assertEqual(len(store.list_resumable_checkpoints(limit=10)), 1)


class ProactiveAssistantRulesAndLimitsTests(unittest.TestCase):
    def test_items_key_three_actions_and_all_seven_core_rules(self):
        with tempfile.TemporaryDirectory(prefix="yaver-proact-7-") as td:
            rt = Path(td)
            now_dt = datetime(2026, 12, 21, 14, 0, tzinfo=IST)
            now_ts = now_dt.timestamp()

            # Real LearningStore: 1 solved error lesson + 1 recent failed episode + 3 repeated successful episodes
            ls = LearningStore(rt / "learning" / "learning.sqlite3")
            try:
                ls.upsert_lesson(
                    kind="tool_error",
                    scope_key="app:pipewire_sink",
                    title_tr="PipeWire ses çıkışı kilitlenme çözümü",
                    lesson_tr="wpctl ile varsayılan çıkışı yeniden seç ve wireplumber oturumunu yenile.",
                    alternative_tr="wpctl set-default ile profili sıfırla.",
                    trust_tier="user_confirmed",
                    status="active",
                    alpha_delta=4.0,
                    now_ts=now_ts - 3600,
                )
                episode_fields = {
                    "provider": "codex",
                    "model_id": "test",
                    "mode": "Sadece Öneri",
                    "domain_tags": [],
                    "tool_chain": [],
                    "applied_lesson_ids": [],
                }
                with patch("yaver_linux.learning.store.time.time", return_value=now_ts - 1800):
                    failure = ls.record_episode(
                        **episode_fields,
                        goal_signature="app:pipewire_sink ses çıkışı kilitlendi",
                        outcome_class="failed",
                        verified=False,
                        superseded_failures=[{"error": "pipewire_sink device busy"}],
                    )
                self.assertTrue(failure["ok"])
                for day_off in (1, 3, 5):
                    with patch("yaver_linux.learning.store.time.time", return_value=now_ts - day_off * 86400):
                        success = ls.record_episode(
                            **episode_fields,
                            goal_signature="Haftalık proje yedeklerini doğrula ve özetle",
                            outcome_class="first_attempt_success",
                            verified=True,
                            superseded_failures=[],
                        )
                    self.assertTrue(success["ok"])
            finally:
                ls.close()

            # Real TaskContextStore: one trivial and one meaningful interrupted task.
            tc = TaskContextStore(rt / "task-context.db")
            tc.save_checkpoint(
                conversation_id="c1",
                goal="Tamam kapat burayı",
                status="interrupted",
            )
            tc.save_checkpoint(
                conversation_id="c2",
                goal="Btrfs anlık görüntü politikasını belgele",
                status="interrupted",
                completed_steps=["Mevcut konfigürasyon okundu"],
                pending_steps=["Özet dosyası yazılacak"],
            )

            # Real AutomationStore: 1 failed run
            auto_store = AutomationStore(rt / "actions" / "tasks.sqlite3")
            t_fail = auto_store.create_task(
                title="Gece yedek kontrolü",
                task_type="one_time",
                schedule={"kind": "once", "run_at": (now_dt + timedelta(hours=5)).isoformat()},
            )
            rid = auto_store.create_run(t_fail["id"], t_fail.get("steps") or [], trigger_source="manual")
            auto_store.finish_run(rid, status="failed", duration_ms=80, error="Hedef disk bağlı değil")

            eng = ProactiveAssistantEngine(rt)
            prefs = {
                "enabled": True,
                "quiet_hours_enabled": False,
                "respect_game_mode": True,
                "min_severity": "attention",
                "cooldown_minutes": 90,
            }
            overrides = {
                "workload": {"gaming": False, "cooldown_active": False},
                "hardware_thermal": {},
                "storage_health": {"mounts": [{"mount": "/", "used_pct": 89.0, "free_gib": 20.0}], "smart": None},
                "memory_pressure": {
                    "mem_total_mib": 16384.0,
                    "mem_free_mib": 400.0,
                    "cached_mib": 600.0,
                    "mem_available_mib": 900.0,
                    "psi_mem_some_avg10": 18.0,
                },
                "security_updates": {
                    "confirmed_security_fixes": [
                        {"name": "openssl", "severity": "critical", "issues": ["CVE-2026-55001"], "is_standby_kernel": False}
                    ],
                },
                "useful_lessons": [],
                "upcoming_reminders": [],
                "game_deferred_jobs": [],
            }

            res = eng.evaluate_and_dispatch(prefs, now_dt=now_dt, overrides=overrides)
            self.assertTrue(res["enabled"])
            self.assertIn("items", res)
            self.assertEqual(res["items"], res["dispatched"])

            expected_seven = {
                "storage_health",
                "memory_pressure",
                "recurring_solved_error",
                "security_updates",
                "failed_automations",
                "interrupted_tasks",
                "automation_opportunity",
            }
            got_cats = {it["category"] for it in res["items"]}
            self.assertEqual(got_cats, expected_seven)

            # Verify trivial checkpoint was filtered out and meaningful checkpoint kept
            cp_item = next(it for it in res["items"] if it["category"] == "interrupted_tasks")
            self.assertIn("Btrfs", cp_item["title_tr"] + cp_item["summary_tr"])
            self.assertNotIn("Tamam kapat", cp_item["title_tr"] + cp_item["summary_tr"])

            # Verify every item exposes the 3 standard action metadata entries
            for it in res["items"]:
                labels = [a.get("label_tr") for a in (it.get("actions") or [])]
                self.assertEqual(labels, ["İncele", "Daha sonra", "Bir daha önerme"])

            # Verify Linux file cache (low MemFree, high Cached, healthy MemAvailable) is NEVER flagged
            cache_only = eng.check_memory_pressure(
                now_iso=now_dt.isoformat(),
                override={
                    "mem_total_mib": 32768.0,
                    "mem_free_mib": 600.0,
                    "cached_mib": 18500.0,
                    "buffers_mib": 1200.0,
                    "mem_available_mib": 19800.0,
                    "psi_mem_some_avg10": 0.2,
                },
            )
            self.assertEqual(cache_only, [])

            # Verify snooze_item() and dismiss_item() suppress repeats cleanly
            mem_item = next(it for it in res["items"] if it["category"] == "memory_pressure")
            auto_item = next(it for it in res["items"] if it["category"] == "automation_opportunity")
            self.assertTrue(eng.snooze_item(mem_item["id"], minutes=120, now_dt=now_dt))
            self.assertTrue(eng.dismiss_item(auto_item["id"], now_dt=now_dt))

            r_later = eng.evaluate_and_dispatch(
                prefs,
                now_dt=now_dt + timedelta(minutes=30),
                overrides=overrides,
            )
            sup_map = {s["category"]: s["suppressed_reason"] for s in r_later["suppressed"]}
            self.assertEqual(sup_map.get("memory_pressure"), "snoozed")
            self.assertEqual(sup_map.get("automation_opportunity"), "dismissed")
            # Remaining active items stay visible in `items` even while on cooldown
            self.assertNotIn("memory_pressure", {i["category"] for i in r_later["items"]})
            self.assertNotIn("automation_opportunity", {i["category"] for i in r_later["items"]})
            self.assertTrue(len(r_later["items"]) >= 1)

    def test_daily_non_critical_limit_game_policy_and_disabled_guard(self):
        self.assertEqual(DEFAULT_PROACTIVE_PREFS["daily_non_critical_limit"], 4)
        for cat in ("memory_pressure", "recurring_solved_error", "automation_opportunity"):
            self.assertIn(cat, ALL_PROACTIVE_CATEGORIES)

        with tempfile.TemporaryDirectory(prefix="yaver-proact-lim-") as td:
            eng = ProactiveAssistantEngine(Path(td))
            t0 = datetime(2026, 12, 21, 10, 0, tzinfo=IST)

            # Disabled -> zero items, zero notifications, zero state file
            notifs: list[tuple[str, str, str]] = []
            r_off = eng.evaluate_and_dispatch(
                {"enabled": False},
                now_dt=t0,
                dispatch_notify=True,
                notifier=lambda title, body, urg: notifs.append((title, body, urg)),
                overrides={"hardware_thermal": {"cpu_c": 97.0}},
            )
            self.assertFalse(r_off["enabled"])
            self.assertEqual(r_off["items"], [])
            self.assertFalse(r_off["notified"])
            self.assertEqual(notifs, [])
            self.assertFalse(eng.state_path.exists())

            prefs = {
                "enabled": True,
                "quiet_hours_enabled": False,
                "respect_game_mode": True,
                "allow_critical_security_in_game_mode": False,
                "min_severity": "attention",
                "cooldown_minutes": 10,
                "daily_non_critical_limit": 4,
            }
            empty_ov = {
                "workload": {"gaming": False, "cooldown_active": False},
                "hardware_thermal": {},
                "memory_pressure": {},
                "recurring_solved_error": [],
                "security_updates": {},
                "storage_health": {"mounts": [], "smart": None},
                "interrupted_tasks": [],
                "failed_automations": [],
                "automation_opportunity": [],
                "useful_lessons": [],
                "upcoming_reminders": [],
                "game_deferred_jobs": [],
            }

            # 4 non-critical waves pass; 5th non-critical wave is capped by daily_non_critical_limit=4
            for i in range(4):
                ov_i = dict(
                    empty_ov,
                    extra_items=[{
                        "category": "useful_lessons",
                        "severity": "attention",
                        "title_tr": f"Öneri {i + 1}",
                        "summary_tr": f"Ayrıntı {i + 1}",
                        "dedup_key": f"extra-{i + 1}",
                    }],
                )
                ri = eng.evaluate_and_dispatch(prefs, now_dt=t0 + timedelta(minutes=i * 20), overrides=ov_i)
                self.assertEqual(len(ri["dispatched"]), 1)
                self.assertEqual(ri["daily_non_critical_count"], i + 1)

            ov_5 = dict(
                empty_ov,
                extra_items=[{
                    "category": "useful_lessons",
                    "severity": "attention",
                    "title_tr": "Öneri 5",
                    "summary_tr": "Günlük sınır aşımı",
                    "dedup_key": "extra-5",
                }],
            )
            r5 = eng.evaluate_and_dispatch(prefs, now_dt=t0 + timedelta(hours=2), overrides=ov_5)
            self.assertEqual(r5["dispatched"], [])
            self.assertTrue(r5["daily_limit_reached"])
            self.assertTrue(any(s["suppressed_reason"] == "daily_limit" for s in r5["suppressed"]))

            # Critical alert bypasses daily non-critical cap
            ov_crit = dict(empty_ov, hardware_thermal={"cpu_c": 97.0})
            r_crit = eng.evaluate_and_dispatch(prefs, now_dt=t0 + timedelta(hours=2, minutes=5), overrides=ov_crit)
            self.assertEqual(len(r_crit["dispatched"]), 1)
            self.assertEqual(r_crit["dispatched"][0]["severity"], "critical")

            # Game mode + user policy allow_critical_security_in_game_mode=False defers critical security
            ov_game_sec = dict(
                empty_ov,
                workload={"gaming": True, "cooldown_active": False},
                security_updates={"affected_critical": [{"package": "openssl", "issues": ["CVE-2026-99000"]}]},
            )
            r_game_pol = eng.evaluate_and_dispatch(prefs, now_dt=t0 + timedelta(hours=3), overrides=ov_game_sec)
            self.assertEqual(r_game_pol["dispatched"], [])
            self.assertTrue(any(s["suppressed_reason"] == "game_mode_policy" for s in r_game_pol["suppressed"]))

            # Next day resets daily non-critical counter
            next_day = t0 + timedelta(days=1)
            r_next = eng.evaluate_and_dispatch(prefs, now_dt=next_day, overrides=ov_5)
            self.assertTrue(any(i["dedup_key"] == "extra-5" for i in r_next["dispatched"]))
            self.assertEqual(r_next["daily_non_critical_count"], 1)


class StartupBriefingFixesTests(unittest.TestCase):
    def _clean_overrides(self) -> dict:
        return {
            "weather": {
                "available": True, "stale": False, "unconfigured": False, "location_verified": True,
                "location": "Palandöken, Erzurum", "temp_c": 1.0, "min_c": -3.0, "max_c": 5.0,
                "condition_tr": "az bulutlu", "warning_tr": "", "age_hours": 0.4,
            },
            "news": {"available": True, "stale": False, "age_hours": 0.3, "quiet_day": True, "items": []},
            "guardian_scan": {"findings": [], "coverage_pct": 100, "unavailable_checks": []},
            "vulnerabilities": {
                "available": True, "advisory_fresh": True, "advisory_age_hours": 0.2,
                "installed_count": 500, "arch_tracked_count": 500, "cachyos_specific_count": 0,
                "matched": [], "unaffected_critical": [],
            },
            "boot": {"available": True, "boot_id": "b1", "total_s": 12.5, "slow_services": []},
            "boot_history": [{"boot_id": "b0", "total_s": 12.5}],
            "system_vitals": {"cpu_c": 44.0, "ram_used_pct": 36.0, "disk_root_pct": 48.0},
            "updates": {"available": True, "total_count": 0, "security_packages": [], "sample_packages": []},
            "tasks": [],
            "interrupted_tasks": [],
            "state": {},
        }

    def test_greetings_stale_weather_missing_vitals_trivial_filter_and_technical_details(self):
        with tempfile.TemporaryDirectory(prefix="yaver-brief-dec21-") as td:
            rt = Path(td)
            svc = StartupBriefingService(rt)
            prefs = dict(DEFAULT_BRIEFING_PREFS, enabled=True, user_name="Enes", frequency="every_start")

            # 1. Local-hour greetings: Günaydın / İyi günler / İyi akşamlar / İyi geceler
            for hour, expected in (
                (8, "Günaydın Enes"),
                (14, "İyi günler Enes"),
                (19, "İyi akşamlar Enes"),
                (1, "İyi geceler Enes"),
            ):
                r = svc.run_briefing(
                    prefs,
                    now_dt=datetime(2026, 12, 21, hour, 15, tzinfo=IST),
                    overrides=self._clean_overrides(),
                )
                self.assertIn(expected, r["text_tr"])
                self.assertIn(expected, r["spoken_tr"])

            # 2. Stale weather (>6h) must NOT be presented as current
            now_dt = datetime(2026, 12, 21, 9, 0, tzinfo=IST)
            ov_stale_w = self._clean_overrides()
            ov_stale_w["weather"] = {
                "available": True, "stale": False, "unconfigured": False, "location_verified": True,
                "location": "Palandöken, Erzurum", "temp_c": 12.0, "condition_tr": "açık",
                "fetched_at": (now_dt - timedelta(hours=8)).astimezone(timezone.utc).isoformat(),
            }
            r_stale = svc.run_briefing(prefs, now_dt=now_dt, overrides=ov_stale_w)
            self.assertIn("bayat", r_stale["text_tr"].lower())
            self.assertNotIn("12°C", r_stale["text_tr"])
            self.assertFalse(r_stale["coverage_complete"])

            # 3. Missing vitals (all None) must NEVER say "Sistem sağlığı normal"
            ov_no_vitals = self._clean_overrides()
            ov_no_vitals["system_vitals"] = {"cpu_c": None, "ram_used_pct": None, "disk_root_pct": None}
            r_nv = svc.run_briefing(prefs, now_dt=now_dt, overrides=ov_no_vitals)
            self.assertIn("Sistem ölçümü henüz yapılmadı", r_nv["text_tr"])
            self.assertIn("Sistem ölçümü henüz yapılmadı", r_nv["spoken_tr"])
            self.assertNotIn("Sistem sağlığı normal", r_nv["text_tr"])
            self.assertNotIn("İzlenen sistem kontrolleri normal", r_nv["spoken_tr"])
            self.assertFalse(r_nv["coverage_complete"])

            # 4. Trivial & old interrupted tasks excluded from collect_interrupted_tasks & briefing
            tc = TaskContextStore(rt / "task-context.db")
            tc.save_checkpoint(conversation_id="c1", goal="Tamam kapat burayı", status="interrupted")
            tc.save_checkpoint(conversation_id="c2", goal="Kapat", status="paused")
            tc.save_checkpoint(
                conversation_id="c3",
                goal="Bitti bu görev",
                status="completed",
                completed_steps=["Tamamlandı"],
            )
            tc.save_checkpoint(
                conversation_id="c4",
                goal="Kernel parametre analiz raporunu tamamla",
                status="interrupted",
                completed_steps=["sysctl verisi okundu"],
            )
            collected = collect_interrupted_tasks(rt, now_dt=now_dt)
            self.assertEqual(len(collected), 1)
            self.assertIn("Kernel parametre analiz", collected[0]["goal"])

            ov_cp = self._clean_overrides()
            del ov_cp["interrupted_tasks"]
            r_cp = svc.run_briefing(prefs, now_dt=now_dt, overrides=ov_cp)
            self.assertIn("Kernel parametre analiz", r_cp["text_tr"])
            self.assertNotIn("Tamam kapat burayı", r_cp["text_tr"])

            # 5. Long CVE/version/package lists moved to `technical_details`; main text stays clean
            ov_sec = self._clean_overrides()
            ov_sec["vulnerabilities"] = check_arch_package_vulnerabilities(
                rt / "adv.json",
                allow_network=False,
                installed_override={"openssl": "3.3.1-1", "curl": "8.9.0-1", "glibc": "2.39-1"},
                advisories_override=[
                    {
                        "name": "AVG-901", "status": "fixed", "severity": "Critical",
                        "packages": ["openssl"], "fixed": "3.4.0-1",
                        "issues": ["CVE-2026-90001", "CVE-2026-90002"],
                    },
                    {
                        "name": "AVG-902", "status": "fixed", "severity": "Critical",
                        "packages": ["curl"], "fixed": "8.11.0-1",
                        "issues": ["CVE-2026-90003"],
                    },
                    {
                        "name": "AVG-903", "status": "fixed", "severity": "Critical",
                        "packages": ["glibc"], "fixed": "2.40-2",
                        "issues": ["CVE-2026-90004"],
                    },
                ],
            )
            ov_sec["updates"] = {
                "available": True,
                "total_count": 5,
                "security_classified": True,
                "security_packages": ["openssl", "curl", "glibc"],
                "confirmed_security_fixes": [
                    {"name": "openssl", "severity": "critical", "issues": ["CVE-2026-90001", "CVE-2026-90002"]},
                    {"name": "curl", "severity": "high", "issues": ["CVE-2026-90003"]},
                    {"name": "glibc", "severity": "high", "issues": ["CVE-2026-90004"]},
                ],
            }
            r_sec = svc.run_briefing(prefs, now_dt=now_dt, overrides=ov_sec)
            self.assertNotIn("CVE-2026-90001", r_sec["text_tr"])
            self.assertNotIn("3.3.1-1", r_sec["text_tr"])
            self.assertIn("1 paket daha", r_sec["text_tr"])
            tech = r_sec["technical_details"]
            self.assertEqual(len(tech["security"]), 3)
            self.assertIn("CVE-2026-90001", {issue for row in tech["security"] for issue in row["issues"]})
            self.assertEqual(len(tech["updates"]), 3)


class AutomationBackgroundWiringTests(unittest.TestCase):
    def test_ensure_background_scheduler_supports_proactive_and_briefing_opt_in(self):
        with tempfile.TemporaryDirectory(prefix="yaver-sched-optin-") as td:
            rt = Path(td)
            (rt / "preferences.json").write_text(
                json.dumps({"proactiveEnabled": True, "startupBriefingEnabled": False}),
                encoding="utf-8",
            )
            svc = AutomationService(rt / "actions", agent_service=None)
            called: list[bool] = []
            with (
                patch.dict(os.environ, {"YAVER_ISOLATED_PROFILE": ""}, clear=False),
                patch("yaver_linux.desktop_notifications.desktop_side_effects_allowed", return_value=True),
                patch.object(svc, "_systemd_user_dir", return_value=rt / "systemd-user"),
                patch.object(
                    svc,
                    "set_systemd_timer_enabled",
                    side_effect=lambda on: (called.append(bool(on)), {"enabled": bool(on)})[1],
                ),
            ):
                res = svc.ensure_background_scheduler()
            self.assertTrue(res["changed"])
            self.assertEqual(called, [True])
            self.assertTrue(res["triggers"]["proactive_enabled"])

    def test_headless_proactive_tick_respects_policy_and_persists_deduplication(self):
        with tempfile.TemporaryDirectory(prefix="yaver-cli-proactive-") as td:
            root = Path(td)
            preferences = root / "preferences.json"
            values = {
                "proactiveEnabled": True,
                "startupBriefingEnabled": False,
                "proactiveQuietHoursEnabled": True,
                "proactiveQuietHoursStart": "23:00",
                "proactiveQuietHoursEnd": "08:00",
                "proactiveRespectGameMode": True,
                "proactiveCategories": {name: name == "storage_health" for name in ALL_PROACTIVE_CATEGORIES},
            }
            preferences.write_text(json.dumps(values), encoding="utf-8")
            notifications = []

            def tick(hour, *, minute=0, gaming=False):
                local = datetime(2026, 12, 21, hour, minute, tzinfo=IST)
                buf = io.StringIO()
                with (
                    patch("yaver_linux.agent.guardian_daemon.is_daemon_holding_lock", return_value=True),
                    patch("yaver_linux.agent.guardian_scan_cache.assess_system_load_and_thermals", return_value={"defer_heavy": True}),
                    patch("yaver_linux.proactive_assistant.datetime") as clock,
                    patch("yaver_linux.proactive_assistant._read_workload_snapshot", return_value={"gaming": gaming}),
                    patch("yaver_linux.proactive_assistant._read_disk_usage_mounts", return_value=[
                        {"mount": "/", "used_pct": 89.0, "free_gib": 20.0},
                    ]),
                    patch("yaver_linux.desktop_notifications.desktop_side_effects_allowed", return_value=False),
                    patch("yaver_linux.desktop_notifications.send_desktop_notification", side_effect=lambda *a, **k: notifications.append(a)),
                    patch("sys.stdout", buf),
                ):
                    clock.now.return_value = local
                    clock.fromisoformat.side_effect = datetime.fromisoformat
                    self.assertEqual(run_due_jobs_cli(root), 0)
                return json.loads(buf.getvalue())["proactive"]

            quiet = tick(7)
            self.assertTrue(quiet["quiet_hours_active"])
            self.assertEqual(quiet["dispatched"], [])
            self.assertTrue(quiet["deferred"])
            gaming = tick(8, gaming=True)
            self.assertTrue(gaming["game_mode_active"])
            self.assertEqual(gaming["dispatched"], [])
            dispatched = tick(8, minute=5)
            self.assertEqual(len(dispatched["dispatched"]), 1)
            self.assertEqual(tick(8, minute=6)["dispatched"], [])
            self.assertTrue(tick(8, minute=6)["items"])

            state_path = ProactiveAssistantEngine(root).state_path
            before = state_path.read_bytes()
            values["proactiveEnabled"] = False
            preferences.write_text(json.dumps(values), encoding="utf-8")
            self.assertEqual(tick(8, minute=7), {"skipped": True, "reason": "disabled"})
            self.assertEqual(state_path.read_bytes(), before)
            self.assertEqual(notifications, [])

    def test_run_due_jobs_cli_runs_due_learning_maintenance_safely(self):
        with tempfile.TemporaryDirectory(prefix="yaver-cli-maint-") as td:
            rt = Path(td)
            (rt / "preferences.json").write_text(
                json.dumps({"proactiveEnabled": False, "startupBriefingEnabled": False}),
                encoding="utf-8",
            )
            ls = LearningStore(rt / "learning" / "learning.sqlite3")
            try:
                ls.update_settings(enabled=True, auto_maintenance_enabled=True)
            finally:
                ls.close()

            buf = io.StringIO()
            with (
                patch("yaver_linux.agent.guardian_scan_cache.assess_system_load_and_thermals", return_value={"defer_heavy": False}),
                patch("yaver_linux.agent.guardian_daemon.is_daemon_holding_lock", return_value=True),
                patch("yaver_linux.learning.maintenance.check_system_idle", return_value=(True, "")),
                patch("sys.stdout", buf),
            ):
                rc = run_due_jobs_cli(rt)
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            lm = payload["learning_maintenance"]
            self.assertTrue(lm.get("ok"), payload)
            self.assertEqual(lm.get("status"), "completed")


class ProactiveBriefingPanelQmlDec21Tests(unittest.TestCase):
    def test_coordinated_briefing_section_and_three_action_buttons_zero_warnings(self):
        qml_path = REPO_ROOT / "src" / "yaver_linux" / "ui" / "ProactiveBriefingPanel.qml"
        code = f"""
import sys
from PySide6.QtCore import QObject, Property, QUrl, Slot, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
from PySide6.QtQuick import QQuickItem

def find_visual(item, name):
    assert isinstance(item, QQuickItem), type(item)
    if item.objectName() == name:
        return item
    for child in item.childItems():
        found = find_visual(child, name)
        if found is not None:
            return found
    return None

warnings = []
def _handler(msg_type, ctx, msg):
    low = str(msg or "")
    if any(k in low for k in (".qml", "ReferenceError", "TypeError", "Cannot assign", "Unable to assign", "Binding loop", "QML ")):
        warnings.append(low)

events = []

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
    def startupBriefingLastText(self): return "Günaydın Enes."
    @Property("QVariantMap", constant=True)
    def briefingPrefs(self):
        return {{
            "enabled": True, "frequency": "once_daily", "scheduled_time": "08:30",
            "weather": True, "news": True, "reminders": True, "tasks": True,
            "system_health": True, "interrupted_tasks": True, "security": True,
            "updates": True, "spoken": False, "notify_desktop": True,
        }}
    @Property("QVariantMap", constant=True)
    def proactivePrefs(self):
        return {{
            "enabled": True, "quiet_hours_enabled": True,
            "quiet_hours_start": "23:00", "quiet_hours_end": "08:00",
            "respect_game_mode": True, "min_severity": "attention",
            "cooldown_minutes": 90, "daily_non_critical_limit": 4,
            "categories": {{"memory_pressure": True, "recurring_solved_error": True, "automation_opportunity": True}},
        }}
    @Property("QVariantList", constant=True)
    def proactiveItems(self):
        return [{{
            "id": "proact-mem-1", "category": "memory_pressure", "severity": "high",
            "title_tr": "Gerçek bellek baskısı yüksek",
            "summary_tr": "Kullanılabilir bellek 900 MiB düzeyinde.",
            "suggested_action_tr": "Süreçleri incele.",
            "action_id": "open_hardware_page",
            "dedup_key": "mem:mem_high",
        }}]
    @Slot(bool)
    def setStartupBriefingEnabled(self, v): events.append(("brief_en", v))
    @Slot(str)
    def setStartupBriefingFrequency(self, f): events.append(("brief_freq", f))
    @Slot(str, "QVariant")
    def setStartupBriefingOption(self, k, v): events.append(("brief_opt", k, v))
    @Slot()
    def previewStartupBriefing(self): events.append(("preview",))
    @Slot(bool)
    def setProactiveEnabled(self, v): pass
    @Slot(str, "QVariant")
    def setProactiveOption(self, k, v): pass
    @Slot(str, bool)
    def setProactiveCategory(self, c, v): pass
    @Slot()
    def refreshProactiveSuggestions(self): pass
    @Slot(str)
    def openProactiveItem(self, aid): events.append(("inspect", aid))
    @Slot(str)
    def dismissProactiveItem(self, k): events.append(("dismiss", k))
    @Slot(str, int)
    def snoozeProactiveItem(self, k, m): events.append(("snooze", k, m))

qInstallMessageHandler(_handler)
app = QGuiApplication(["qml-dec21"])
for theme_name in ("obsidian", "sandstone"):
    engine = QQmlApplicationEngine()
    backend = DummyBackend(theme_name)
    engine.rootContext().setContextProperty("backend", backend)
    comp = QQmlComponent(engine, QUrl.fromLocalFile({str(qml_path)!r}))
    assert comp.status() == QQmlComponent.Ready, [e.toString() for e in comp.errors()]
    obj = comp.create()
    assert obj is not None
    obj.setProperty("width", 760)
    app.processEvents()
    freq_combo = obj.findChild(QObject, "briefingFrequencyCombo")
    inspect_btn = find_visual(obj, "inspectProactiveBtn")
    snooze_btn = find_visual(obj, "snoozeProactiveBtn")
    dismiss_btn = find_visual(obj, "dismissProactiveBtn")
    assert freq_combo is not None, "briefingFrequencyCombo eksik"
    assert inspect_btn is not None and inspect_btn.property("text") == "İncele"
    assert snooze_btn is not None and snooze_btn.property("text") == "Daha sonra"
    assert dismiss_btn is not None and dismiss_btn.property("text") == "Bir daha önerme"
    if theme_name == "obsidian":
        inspect_btn.clicked.emit()
        snooze_btn.clicked.emit()
        dismiss_btn.clicked.emit()
        app.processEvents()
assert ("inspect", "open_hardware_page") in events, events
assert ("snooze", "mem:mem_high", 120) in events, events
assert ("dismiss", "mem:mem_high") in events, events
assert not warnings, warnings
print("QML_DEC21_OK")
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
        self.assertEqual(proc.returncode, 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        self.assertIn("QML_DEC21_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()

"""Phase 5 focused unit & integration tests: Automation, Background Runner, and Yaver Guardian."""
from __future__ import annotations

from datetime import timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from yaver_linux.agent.automation import (
    AutomationService,
    AutomationStore,
    compute_next_run,
    now_utc,
    to_iso_utc,
)
from yaver_linux.agent.codex_runtime import (
    CORE_TOP_LEVEL_CAPABILITIES,
    RuntimeTurnRequest,
    build_base_instructions,
    build_developer_instructions,
)
from yaver_linux.agent.guardian import (
    GuardianService,
    check_arch_package_vulnerabilities,
)
from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from yaver_linux.agent.service import AgentService
from yaver_linux.security import Mode


class Phase5AutomationAndGuardianTests(unittest.TestCase):
    def test_1_schedule_istanbul_atomic_claim_and_misfire_policies(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-p5-sched-") as td:
            rt = Path(td)
            store = AutomationStore(rt / "tasks.sqlite3")
            # Europe/Istanbul cron & daily next run
            nxt_daily = compute_next_run({"kind": "daily", "time_hhmm": "09:30"})
            nxt_cron = compute_next_run({"kind": "cron", "cron": "15 10 * * 1-5"})
            self.assertIsNotNone(nxt_daily)
            self.assertIsNotNone(nxt_cron)

            # Create a due task and verify atomic claim prevents duplicates
            t = store.create_task(
                title="Atomik test görevi",
                task_type="one_time",
                schedule={"kind": "once", "delay_seconds": 1},
            )
            past_iso = to_iso_utc(now_utc() - timedelta(seconds=10))
            store.update_task(t["id"], {"next_run_at": past_iso})

            c1 = store.claim_due_tasks(claim_token="worker-1")
            c2 = store.claim_due_tasks(claim_token="worker-2")
            self.assertEqual(len(c1), 1)
            self.assertEqual(len(c2), 0)

            # Misfire policy 'skip' skips >120s overdue task
            t_skip = store.create_task(
                title="Atlanacak görev",
                task_type="recurring",
                schedule={"kind": "interval", "interval_seconds": 60},
                misfire_policy="skip",
            )
            store.update_task(t_skip["id"], {"next_run_at": to_iso_utc(now_utc() - timedelta(minutes=10))})
            svc = AutomationService(rt, on_notify=lambda *_: None)
            res = svc.tick_due_tasks()
            self.assertTrue(any(r.get("status") == "skipped_misfire" for r in res))

    def test_2_workflow_checkpoints_approval_gate_offline_quota_and_restart_recovery(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-p5-wf-") as td:
            rt = Path(td)
            ws = rt / "ws"
            ws.mkdir()
            agent = AgentService(rt / "agent", workspace_root=ws)
            notifications: list[tuple] = []
            quota_exhausted = {"flag": False}

            svc = AutomationService(
                rt,
                agent_service=agent,
                mode_getter=lambda: "Root",
                quota_checker=lambda: (quota_exhausted["flag"], "Kota tükendi", 0.0),
                on_notify=lambda t, b, u, s: notifications.append((t, b, u, s)),
            )

            # Multi-step workflow: step 1 safe notify -> step 2 approval-gated publish
            wf = svc.store.create_task(
                title="YouTube Taslak ve Yayın Akışı",
                task_type="workflow",
                steps=[
                    {"id": "step_notify", "capability": "reminder.notify", "arguments": {"title": "Taslak", "message": "Hazır"}},
                    {"id": "step_publish", "capability": "publish.youtube", "arguments": {"video": "final.mp4"}},
                ],
                workspace_root=str(ws),
            )
            r1 = svc.execute_task(wf["id"], trigger_source="manual")
            self.assertEqual(r1["status"], "awaiting_approval")
            self.assertIn("açık kullanıcı onayı", r1["approval_reason"])

            # Simulate crash recovery on interrupted run
            run_id = svc.store.create_run(wf["id"], [{"id": "s1", "capability": "reminder.notify", "idempotent": False}])
            svc.store.update_step(run_id, 0, status="running")
            recovered = svc.store.reconcile_interrupted_runs()
            self.assertEqual(len(recovered), 1)
            self.assertEqual(recovered[0]["status"], "awaiting_approval")

            # Offline deferral for network task
            t_net = svc.store.create_task(
                title="Çevrimiçi Fiyat Takibi",
                task_type="recurring",
                schedule={"kind": "interval", "interval_seconds": 300},
                steps=[{"id": "search", "capability": "web.search", "arguments": {"query": "test"}}],
            )
            os.environ["YAVER_SIMULATE_OFFLINE"] = "1"
            try:
                r_off = svc.execute_task(t_net["id"], trigger_source="schedule")
                self.assertEqual(r_off["status"], "deferred_offline")
            finally:
                os.environ.pop("YAVER_SIMULATE_OFFLINE", None)

            # Quota deferral for AI task
            t_ai = svc.store.create_task(
                title="AI Araştırma Özeti",
                task_type="one_time",
                steps=[{"id": "ai", "capability": "agent.research_summary", "arguments": {}}],
            )
            quota_exhausted["flag"] = True
            r_q = svc.execute_task(t_ai["id"], trigger_source="schedule")
            self.assertEqual(r_q["status"], "deferred_quota")

    def test_3_background_cli_run_due_jobs_when_gui_closed(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-p5-bg-") as td:
            rt = Path(td)
            store = AutomationStore(rt / "tasks.sqlite3")
            t = store.create_task(
                title="Arka Plan Hatırlatıcısı",
                description="GUI kapalıyken çalıştı",
                task_type="one_time",
                schedule={"kind": "once", "delay_seconds": 1},
                notify_desktop=False,
            )
            store.update_task(t["id"], {"next_run_at": to_iso_utc(now_utc() - timedelta(seconds=5))})
            # This test covers automation jobs only. In a fresh profile the weekly full file scan counts as due
            # after its 21:00 slot and would scan the real home folder inside the 25 s budget (time-of-day flake
            # seen 2026-12-13 21:40); mark both scheduled scans as just done so only the task runs.
            guardian = GuardianService(rt)
            for kind in ("full", "quick"):
                guardian.set_state(f"last_{kind}_scan_at", to_iso_utc(now_utc()))

            env = dict(os.environ)
            env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
            env["YAVER_DESKTOP_SIDE_EFFECTS"] = "0"
            proc = subprocess.run(
                [sys.executable, "-m", "yaver_linux", "--run-due-jobs", "--profile", str(rt)],
                capture_output=True, text=True, timeout=25.0, env=env, check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["executed"], 1)
            runs = store.list_runs(task_id=t["id"])
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0]["status"], "completed")

    def test_4_guardian_real_host_vercmp_simulated_events_and_gaming_dnd_policy(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-p5-grd-") as td:
            rt = Path(td)
            alerts: list[tuple[dict, bool]] = []
            grd = GuardianService(
                rt,
                on_alert=lambda f, crit: alerts.append((f, crit)),
                dnd_getter=lambda: True,  # Simulate DND active
            )

            # 1. Real read-only host assessment + separated health vs coverage (never unqualified perfect health if SMART unavailable)
            real_res = grd.run_scan(manual=True, include_vulnerabilities=False)
            self.assertTrue(real_res["ok"])
            # 2026-12-05: no single 0-100 score; health and security are reported separately.
            self.assertNotIn("health_score", real_res)
            self.assertIn(real_res["health"]["state"], ("ok", "partial", "attention", "critical"))
            self.assertIn(real_res["security"]["state"], ("ok", "partial", "attention", "critical"))
            self.assertIn("coverage_pct", real_res)
            self.assertIn("unavailable_checks", real_res)
            if real_res["unavailable_checks"]:
                self.assertIn("Kısmi", real_res["status_label"])
            self.assertTrue(any("SMART" in c["area"] for c in real_res["coverage"]))

            # 2. Exact Arch vercmp vulnerability matching (no false positives!)
            advisories = [
                {"name": "AVG-9999", "packages": ["openssl"], "status": "Fixed", "fixed": "3.4.1-1", "severity": "Critical", "issues": ["CVE-2026-0001"], "type": "arbitrary code execution"},
                {"name": "AVG-9998", "packages": ["curl"], "status": "Fixed", "fixed": "8.10.0-1", "severity": "High", "issues": ["CVE-2026-0002"], "type": "buffer overflow"},
            ]
            v_match = check_arch_package_vulnerabilities(
                rt / "cache.json",
                allow_network=False,
                installed_override={"openssl": "3.4.0-1", "curl": "8.11.0-1"},
                advisories_override=advisories,
            )
            self.assertEqual(len(v_match["matched"]), 1)
            self.assertEqual(v_match["matched"][0]["package"], "openssl")

            # 3. Normal gaming workload -> 0 false CPU/pressure alarms!
            alerts.clear()
            gaming_snap = {
                "collected_at": to_iso_utc(now_utc()),
                "cpu_percent": 89.0,
                "ram_avail_pct": 35.0,
                "ram_available_gib": 10.0,
                "swap_percent": 5.0,
                "disk_root_pct": 50.0,
                "disk_root_free_gib": 200.0,
                "psi": {"cpu": {"some_avg60": 42.0}, "memory": {"full_avg60": 0.5}, "io": {"full_avg60": 2.0}},
                "temps": {"cpu_c": 74.0, "gpu_edge_c": 72.0, "gpu_junction_c": 86.0, "nvme_c": 44.0, "available": True},
                "workload": {"gaming": True, "compiling": False, "rendering": False, "heavy_legitimate": True, "processes": ["cs2"]},
                "failed_services": {"system": [], "user": []},
                "listeners": [],
                "journal": {"available": True, "oom_events": [], "amdgpu_errors": [], "kwin_errors": [], "auth_failures": [], "crashes": []},
                "persistence": {"autostart_files": [], "user_systemd_units": [], "sensitive_metadata": {}},
                "jarvis_pss_mib": 210.0,
                "jarvis_procs": 3,
                "vulnerabilities": {"available": True, "matched": []},
            }
            res_game = grd.run_scan(manual=False, snapshot_override=gaming_snap)
            self.assertEqual(len(res_game["findings"]), 0)

            # 4. Safe simulated critical temp + PSI + auth burst during Gaming + DND -> CRITICAL NOT SUPPRESSED!
            alerts.clear()
            crit_snap = dict(gaming_snap)
            crit_snap["temps"] = {"cpu_c": 96.5, "gpu_edge_c": 72.0, "gpu_junction_c": 86.0, "nvme_c": 44.0, "available": True}
            crit_snap["psi"] = {"cpu": {"some_avg60": 15.0}, "memory": {"full_avg60": 28.0}, "io": {"full_avg60": 2.0}}
            crit_snap["journal"] = {
                "available": True,
                "oom_events": ["kernel: Out of memory: Killed process 1234"],
                "amdgpu_errors": [],
                "kwin_errors": [],
                "auth_failures": ["sshd: Failed password", "sshd: Failed password", "sshd: Failed password"],
                "crashes": [],
            }
            crit_snap["disk_root_pct"] = 88.0  # Non-critical medium alert -> should be deferred in Gaming/DND!
            with patch("yaver_linux.agent.guardian.time.monotonic", return_value=3.0):
                res_crit = grd.run_scan(manual=False, snapshot_override=crit_snap)
            rules_found = {f["rule_id"]: f for f in res_crit["findings"]}
            self.assertIn("cpu_temp_crit", rules_found)
            self.assertIn("psi_memory_pressure", rules_found)
            self.assertIn("journal_oom", rules_found)
            self.assertIn("auth_failure_burst", rules_found)
            self.assertIn("disk_capacity", rules_found)
            # Critical alerts MUST be notified even during gaming+DND; non-critical disk warning deferred!
            self.assertTrue(rules_found["cpu_temp_crit"]["notified"])
            self.assertTrue(rules_found["journal_oom"]["notified"])
            self.assertFalse(rules_found["disk_capacity"]["notified"])
            self.assertIn("ertelendi", rules_found["disk_capacity"]["deferred_reason"])

    def test_5_deferred_discovery_and_zero_top_level_prompt_bloat(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-p5-disc-") as td:
            ws = Path(td)
            svc = AgentService(ws / "rt", workspace_root=ws)
            mcp = YaverCoreMcpServer(svc)
            mcp._mode = Mode.ROOT
            for cap in ("automation.create_task", "automation.list_tasks", "automation.control_task", "guardian.scan", "guardian.status"):
                self.assertNotIn(cap, CORE_TOP_LEVEL_CAPABILITIES)
                self.assertIsNotNone(svc.registry.get(cap))
            tools_root, _ = mcp._build_mcp_tools()
            req = RuntimeTurnRequest(conversation_id="c1", turn_id="t1", user_text="test", mode=Mode.ROOT, workspace_root=str(ws))
            total_chars = len(json.dumps(tools_root, ensure_ascii=False)) + len(build_base_instructions()) + len(build_developer_instructions(req))
            self.assertLess(total_chars, 36000)
            disc = mcp._discover_deferred({"category": "automation"}).get("structuredContent", {})
            caps = {t["capability"] for t in disc.get("tools", [])}
            self.assertTrue({"automation.create_task", "automation.list_tasks", "guardian.scan", "guardian.status"}.issubset(caps))


if __name__ == "__main__":
    unittest.main()

from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from yaver_linux.agent.automation import AutomationService
from yaver_linux.agent.task_context import TaskContextStore, active_task_constraints
from yaver_linux.answer_policy import local_time_kind
from yaver_linux.audio.providers import _is_repetitive_hallucination
from yaver_linux.local_router import classify_local_capability


class OwnerAcceptanceRegressions(unittest.TestCase):
    def test_login_trigger_reuses_database_and_distinguishes_the_two_policies(self):
        created = datetime(2026, 12, 3, 6, tzinfo=timezone.utc)
        first_login = ("boot:1", created + timedelta(minutes=30))
        second_login = ("boot:2", created + timedelta(minutes=60))
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory)
            service = AutomationService(profile)
            with patch("yaver_linux.agent.automation.now_utc", return_value=created):
                for kind, policy in (("every_login", "run_once"), ("first_login_of_day", "skip")):
                    service.store.create_task(title=kind, schedule={"kind": kind},
                                              misfire_policy=policy, notify_desktop=False)
            with (patch("yaver_linux.agent.automation.now_utc", return_value=first_login[1] + timedelta(minutes=4)),
                  patch("yaver_linux.agent.automation.graphical_logins", return_value=[first_login])):
                results = service.tick_due_tasks()
                self.assertCountEqual([r["status"] for r in results], ["completed", "skipped_misfire"])
            restarted = AutomationService(profile)
            with (patch("yaver_linux.agent.automation.now_utc", return_value=second_login[1]),
                  patch("yaver_linux.agent.automation.graphical_logins", return_value=[second_login])):
                self.assertEqual([r["status"] for r in restarted.tick_due_tasks()], ["completed"])
                self.assertEqual(restarted.tick_due_tasks(), [])
            self.assertEqual([r["trigger_source"] for r in restarted.store.list_runs()], ["every_login", "every_login"])
            next_day = second_login[1] + timedelta(days=1)
            with (patch("yaver_linux.agent.automation.now_utc", return_value=next_day),
                  patch("yaver_linux.agent.automation.graphical_logins", return_value=[("boot:3", next_day)])):
                self.assertEqual([r["status"] for r in restarted.tick_due_tasks()], ["completed", "completed"])
                self.assertEqual(restarted.tick_due_tasks(), [])
            self.assertEqual(
                [r["trigger_source"] for r in restarted.store.list_runs()].count("first_login_of_day"), 1,
            )

    def test_another_scheduler_cannot_reconcile_a_live_claim(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory)
            service = AutomationService(profile)
            task = service.store.create_task(title="Live", schedule={"kind": "immediate"})
            self.assertEqual(len(service.store.claim_due_tasks(claim_token=f"claim-{os.getpid()}-aabb")), 1)
            service.store.create_run(task["id"], task["steps"], trigger_source="schedule")
            self.assertEqual(AutomationService(profile).store.reconcile_interrupted_runs(), [])
            self.assertEqual(service.store.get_task(task["id"])["claim_token"], f"claim-{os.getpid()}-aabb")

    def test_login_offline_recovery_keeps_one_pending_occurrence(self):
        created = datetime(2026, 12, 3, 6, tzinfo=timezone.utc)
        stamp = created + timedelta(minutes=1)
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory)
            service = AutomationService(profile)
            with patch("yaver_linux.agent.automation.now_utc", return_value=created):
                task = service.store.create_task(title="Ağ raporu", schedule={"kind": "every_login"},
                                                 steps=[{"capability": "agent.research_summary"}], notify_desktop=False)
            with (patch("yaver_linux.agent.automation.now_utc", return_value=stamp),
                  patch("yaver_linux.agent.automation.graphical_logins", return_value=[("boot:1", stamp)]),
                  patch("yaver_linux.agent.automation.check_network_online", return_value=False)):
                self.assertEqual(service.tick_due_tasks()[0]["status"], "deferred_offline")
            restarted = AutomationService(profile)
            with (patch("yaver_linux.agent.automation.now_utc", return_value=stamp + timedelta(minutes=1)),
                  patch("yaver_linux.agent.automation.graphical_logins", return_value=[("boot:2", stamp + timedelta(minutes=1))]),
                  patch("yaver_linux.agent.automation.check_network_online", return_value=True),
                  patch.object(restarted, "_execute_step", return_value={"ok": True, "verified": True})):
                self.assertEqual(restarted.tick_due_tasks()[0]["status"], "completed")
                self.assertEqual(restarted.tick_due_tasks(), [])
            self.assertEqual(len(restarted.store.list_runs(task_id=task["id"])), 1)

    def test_continuation_uses_active_objective_network_restrictions(self):
        history = ["İnternete çıkmadan dağıtım adını söyle", "Forum rehberlerini açıp bir taslak hazırla"]
        self.assertNotIn("network:local_only", active_task_constraints(history, "Devam et"))
        active = ["İnternete çıkmadan bu günlükleri incele", "Devam et"]
        self.assertIn("network:local_only", active_task_constraints(active, "Devam et"))
        self.assertIn("network:local_only", active_task_constraints(active, "Devam et, kaynakları da ekle"))
        self.assertNotIn("network:local_only", active_task_constraints(active, "Devam et, çözümü internetten araştır"))
        self.assertNotIn("network:local_only", active_task_constraints([], "Bu taslağı yerel olarak kaydet"))
        self.assertIsNone(classify_local_capability("Gereksiz dosyaları incele", provider_connected=True))

    def test_legacy_relative_artifact_is_migrated_and_survives_new_conversation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            media = root / "tanitim.mp4"
            media.write_bytes(b"metadata-fixture")
            db = root / "context.db"
            store = TaskContextStore(db, user_scope="owner-test")
            store.begin_run("previous", run_id="run", request="Video hazırla", mode="Root", workspace_root=str(root))
            store.record_artifact("previous", path=str(media), capability="video.render_timeline")
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("DELETE FROM artifact_registry")
                conn.execute("UPDATE task_contexts SET payload_json=json_set(payload_json,'$.created_artifacts[0].path',?)", (media.name,))
            restarted = TaskContextStore(db, user_scope="owner-test")
            artifacts = restarted.list_recent_artifacts(videos_only=True)
            self.assertEqual([a["path"] for a in artifacts], [str(media)])
            self.assertIn(str(media), restarted.build_prompt_context("new", current_request="Videoyu revize et")[0])

    def test_recognized_day_and_local_time_questions_stay_offline(self):
        self.assertEqual(local_time_kind("Bugün günlerden ne?"), "date")
        self.assertEqual(local_time_kind("Şu anda Türkiye’de saat kaç oldu?"), "time")

    def test_stt_rejects_degenerate_repetition_and_keeps_short_command(self):
        self.assertTrue(_is_repetitive_hallucination("İdifra, İdifra, İdifra, İdifra, Por Notch."))
        self.assertFalse(_is_repetitive_hallucination("Dosyayı aç"))

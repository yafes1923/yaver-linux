"""Otomasyon bildirimlerinin kök neden testleri (2026-12-19, modelsiz).

Kullanıcı, koşulu gerçekleşen bir otomasyonu öğrenmek için uygulamaya girmek zorunda kalıyordu:
- koşullu görev bildirimi yalnız başlığı içeriyor, ölçülen değeri söylemiyordu;
- koşul sürdükçe her dakika yeniden bildiriyordu (gürültü, kullanıcı bildirimi kapatıyordu);
- onay bekleyen zamanlanmış görev hiç bildirim üretmiyor, geçmişte de görünmüyordu;
- kaçırılan (Yaver/bilgisayar kapalıyken) görev gecikmeli çalıştığını söylemiyordu;
- arka plan zamanlayıcısı yalnız Ayarlar anahtarıyla kuruluyordu; Yaver kapalıyken görev çalışmıyordu;
- arka plan tikinde basit bir hatırlatma bile tam ajan hizmetini (≈1,2 GB) yüklüyordu.
"""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import timedelta
from pathlib import Path
from unittest import mock

import yaver_linux.agent.automation as A


class _Rec:
    def __init__(self):
        self.calls = []

    def __call__(self, title, body, urgency, spoken, desktop=True):
        self.calls.append({"title": title, "body": body, "urgency": urgency, "spoken": spoken, "desktop": desktop})
        return True


def _past(minutes=30):
    return A.to_iso_utc(A.now_utc() - timedelta(minutes=minutes))


class _Base(unittest.TestCase):
    mode = "Root"

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)
        self.rec = _Rec()
        self.svc = A.AutomationService(self.dir, agent_service=None, mode_getter=lambda: self.mode, on_notify=self.rec)
        self.net = mock.patch.object(A, "check_network_online", lambda *a, **k: True)
        self.net.start()

    def tearDown(self):
        self.net.stop()
        self.td.cleanup()

    def due_all(self):
        with self.svc.store._lock, self.svc.store._connect() as c:
            c.execute("UPDATE automation_tasks SET next_run_at=? WHERE enabled=1", (_past(1),))


class ConditionalNotificationTests(_Base):
    def test_condition_notifies_once_per_occurrence_with_observed_detail(self):
        flag = self.dir / "rapor.pdf"
        flag.write_text("x")
        t = self.svc.store.create_task(title="Rapor geldi mi", task_type="conditional",
                                       condition={"metric": "file_exists", "path": str(flag)},
                                       schedule={"kind": "interval", "interval_seconds": 60})
        self.due_all()
        self.svc.tick_due_tasks()
        self.assertEqual(len(self.rec.calls), 1)
        self.assertIn("rapor.pdf", self.rec.calls[0]["body"])
        self.due_all()
        self.svc.tick_due_tasks()  # condition still true -> no repeat
        self.assertEqual(len(self.rec.calls), 1)
        flag.unlink()
        self.due_all()
        self.svc.tick_due_tasks()  # re-armed
        self.assertEqual(len(self.rec.calls), 1)
        flag.write_text("y")
        self.svc._recent_notifications.clear()  # real ticks are >=30 s apart; the 3 s de-dup window is not under test
        self.due_all()
        self.svc.tick_due_tasks()  # new occurrence
        self.assertEqual(len(self.rec.calls), 2)
        self.assertEqual(self.svc.store.get_task(t["id"])["status"], "active")

    def test_metric_condition_body_states_value_in_turkish(self):
        self.svc.store.create_task(title="Bellek uyarısı", task_type="conditional",
                                   condition={"metric": "ram_percent", "op": ">=", "threshold": 1},
                                   schedule={"kind": "interval", "interval_seconds": 60})
        self.due_all()
        self.svc.tick_due_tasks()
        self.assertEqual(len(self.rec.calls), 1)
        body = self.rec.calls[0]["body"]
        self.assertIn("Bellek kullanımı %", body)
        self.assertIn("eşik", body)


class MissedRunTests(_Base):
    def test_missed_reminder_runs_after_restart_and_says_it_was_late(self):
        self.svc.store.create_task(title="Su iç", schedule={"kind": "once", "run_at": _past(30)})
        self.due_all()
        with self.svc.store._lock, self.svc.store._connect() as c:
            c.execute("UPDATE automation_tasks SET next_run_at=?", (_past(30),))
        restarted = A.AutomationService(self.dir, agent_service=None, mode_getter=lambda: "Root", on_notify=self.rec)
        restarted.tick_due_tasks()
        self.assertEqual(len(self.rec.calls), 1)
        self.assertIn("kaçırıldı", self.rec.calls[0]["body"])
        restarted.tick_due_tasks()
        self.assertEqual(len(self.rec.calls), 1)  # one-time: never twice
        runs = restarted.store.list_runs()
        self.assertEqual([(r["status"], bool(r["notified"])) for r in runs], [("completed", True)])


class AwaitingApprovalTests(_Base):
    mode = "Sadece Öneri"

    def test_blocked_scheduled_task_notifies_once_and_appears_in_history(self):
        t = self.svc.store.create_task(title="Notu dosyaya yaz",
                                       steps=[{"id": "w", "capability": "files.write_text", "arguments": {"path": "a.txt"}}],
                                       schedule={"kind": "once", "run_at": _past(1)})
        self.due_all()
        self.svc.tick_due_tasks()
        self.assertEqual(len(self.rec.calls), 1)
        self.assertIn("onay", self.rec.calls[0]["body"].casefold())
        self.due_all()
        self.svc.tick_due_tasks()
        self.assertEqual(len(self.rec.calls), 1)
        runs = self.svc.store.list_runs(task_id=t["id"])
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["status"], "awaiting_approval")
        self.assertTrue(runs[0]["notified"])

    def test_manual_run_shows_result_in_place_without_popup(self):
        t = self.svc.store.create_task(title="Notu dosyaya yaz",
                                       steps=[{"id": "w", "capability": "files.write_text", "arguments": {"path": "a.txt"}}])
        self.svc.execute_task(t["id"], trigger_source="manual")
        self.assertEqual(self.rec.calls, [])


class HeadlessSpeechTests(unittest.TestCase):
    def test_spoken_text_does_not_repeat_title(self):
        with tempfile.TemporaryDirectory() as td:
            svc = A.AutomationService(Path(td), agent_service=None)
            spoken = []
            with mock.patch.object(A, "send_kde_notification", lambda *a, **k: True), \
                 mock.patch("yaver_linux.audio.configured_tts.speak_notification_headless",
                            lambda text, prefs: spoken.append(text) or {"played": True}):
                svc._notify("RAM yüksek uyarısı", "RAM yüksek uyarısı", spoken=True)
                svc._notify("Rapor", "Dosya mevcut: rapor.pdf", spoken=True)
            self.assertEqual(spoken, ["RAM yüksek uyarısı", "Rapor. Dosya mevcut: rapor.pdf"])


class BackgroundTickCostTests(unittest.TestCase):
    def test_local_reminder_tick_does_not_build_agent_service(self):
        with tempfile.TemporaryDirectory() as td:
            prof = Path(td) / "prof"
            act = prof / "actions"
            act.mkdir(parents=True)
            (prof / "preferences.json").write_text("{}")
            st = A.AutomationStore(act / "tasks.sqlite3")
            st.create_task(title="Su iç", schedule={"kind": "once", "run_at": _past(1)})
            with st._lock, st._connect() as c:
                c.execute("UPDATE automation_tasks SET next_run_at=?", (_past(1),))
            sent = []

            def boom(*a, **k):
                raise AssertionError("AgentService must not be built for a local reminder")

            with mock.patch("yaver_linux.agent.service.AgentService", boom), \
                 mock.patch.object(A, "send_kde_notification", lambda t, b, **k: sent.append(t) or True), \
                 redirect_stdout(io.StringIO()) as out:
                A.run_due_jobs_cli(act)
            res = json.loads(out.getvalue().strip().splitlines()[-1])
            self.assertEqual(res["executed"], 1)
            self.assertEqual(res["results"][0]["status"], "completed")
            self.assertEqual(sent, ["Su iç"])


class BackgroundSchedulerEnsureTests(unittest.TestCase):
    def _svc(self, td):
        return A.AutomationService(Path(td) / "actions", agent_service=None)

    def test_enabled_task_installs_user_timer_once_and_respects_opt_out(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.dict(os.environ, {
                 "XDG_CONFIG_HOME": str(Path(td) / "cfg"),
                 "YAVER_DESKTOP_SIDE_EFFECTS": "1",
                 "YAVER_NO_DESKTOP_SIDE_EFFECTS": "0",
             }), \
             mock.patch.object(A.shutil, "which", lambda name: None):
            os.environ.pop("YAVER_ISOLATED_PROFILE", None)
            svc = self._svc(td)
            self.assertFalse(svc.ensure_background_scheduler()["changed"])  # no task yet
            svc.store.create_task(title="Su iç", schedule={"kind": "once", "run_at": A.to_iso_utc(A.now_utc() + timedelta(hours=1))})
            self.assertTrue(svc.ensure_background_scheduler()["changed"])
            unit = Path(td) / "cfg" / "systemd" / "user" / "yaver-zamanlayici.service"
            self.assertIn("--run-due-jobs", unit.read_text())
            self.assertFalse(svc.ensure_background_scheduler()["changed"])  # idempotent
            svc.set_systemd_timer_enabled(False)
            svc.set_background_opt_out(True)
            self.assertFalse(svc.ensure_background_scheduler()["changed"])
            self.assertFalse(unit.exists())

    def test_isolated_test_profile_never_installs_units(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(Path(td) / "cfg"), "YAVER_ISOLATED_PROFILE": td, "YAVER_DESKTOP_SIDE_EFFECTS": "1"}), \
             mock.patch.object(A.shutil, "which", lambda name: None):
            svc = self._svc(td)
            svc.store.create_task(title="Su iç", schedule={"kind": "once", "run_at": A.to_iso_utc(A.now_utc() + timedelta(hours=1))})
            self.assertFalse(svc.ensure_background_scheduler()["changed"])
            self.assertFalse((Path(td) / "cfg" / "systemd").exists())


class ToastBodyTests(unittest.TestCase):
    def test_automation_result_survives_toast_formatting(self):
        from yaver_linux.desktop_notifications import format_concise_notification as f
        _, body = f("Rapor geldi mi", "Dosya mevcut: rapor.pdf")
        self.assertEqual(body, "Dosya mevcut: rapor.pdf")
        _, body = f("Sürüm takibi", "Yeni sürüm GitHub.com'da yayınlandı: v2.4\nAyrıntı /home/kisi/Belgeler/not.txt içinde")
        self.assertIn("GitHub.com'da yayınlandı", body)
        self.assertIn("not.txt", body)
        self.assertNotIn("/home/", body)
        _, body = f("Yedek", "Arşiv hazır, özet 3f9a1c2b7d4e5f60a1b2")
        self.assertNotIn("3f9a1c2b7d4e5f60a1b2", body)

    def test_guardian_toast_keeps_hiding_technical_lines(self):
        from yaver_linux.desktop_notifications import format_concise_notification as f
        _, body = f("Şüpheli erişim", "Süreç: python3 PID 4242\nHedef: /home/kisi/.ssh/id_ed25519", category="jarvis.security")
        self.assertNotIn("4242", body)
        self.assertNotIn(".ssh", body)


class DoNotDisturbVisibilityTests(_Base):
    def test_run_history_records_that_kde_do_not_disturb_hid_the_popup(self):
        self.svc.store.create_task(title="Su iç", schedule={"kind": "once", "run_at": _past(1)})
        self.due_all()
        with mock.patch("yaver_linux.desktop_notifications.notifications_inhibited", lambda: True):
            self.svc.tick_due_tasks()
        run = self.svc.store.list_runs()[0]
        self.assertTrue(run["notified"])
        self.assertTrue(run["result"].get("notification_inhibited"))

    def test_inhibition_probe_is_false_without_session_bus(self):
        from yaver_linux import desktop_notifications as dn
        with mock.patch.object(dn.shutil, "which", lambda name: None):
            self.assertFalse(dn.notifications_inhibited())


if __name__ == "__main__":
    unittest.main()

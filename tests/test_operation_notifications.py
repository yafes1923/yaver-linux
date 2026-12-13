"""Focused tests for reusable asynchronous operation lifecycle notifications."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
from PySide6.QtGui import QGuiApplication

from yaver_linux.actions.native_alpm import digest as pkg_digest
from yaver_linux.actions.package_policy import make_review
from yaver_linux.controller import Controller
from yaver_linux.operation_notifications import (
    OperationEvent,
    OperationNotificationManager,
    build_operation_notification,
)
from yaver_linux.rich_content import parse_rich_blocks
from yaver_linux.security import Mode

from test_voice_bargein_autonomy_scroll import FullDuplexFakeAudio


def _pump(ms: int = 30) -> None:
    app = QGuiApplication.instance() or QGuiApplication([])
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


class OperationNotificationFormattingTests(unittest.TestCase):
    def test_verified_system_update_card_reports_counts_snapshots_reboot_and_semantic_tones(self):
        changes = [
            {"name": "linux-cachyos", "old": "7.3.6-2", "new": "7.3.6-3", "observed": "7.3.6-3", "source": "cachyos"},
            {"name": "pipewire", "old": "1:1.6.11-2", "new": "1:1.6.12-1", "observed": "1:1.6.12-1", "source": "cachyos"},
        ]
        ev = OperationEvent(
            op_id="op-upd-1",
            kind="system_update",
            title="Sistem güncellemesi",
            phase="completed",
            state_label="Tamamlandı",
            summary="Paket işlemi başarıyla tamamlandı.",
            details={
                "success": True,
                "partial": False,
                "updated": 2,
                "duration": 66.2,
                "snapshot_id": 740,
                "post_snapshot_id": 741,
                "limine_verified": True,
                "reboot_recommended": True,
                "warnings": [],
                "changes": changes,
            },
        )
        payload = build_operation_notification(ev)
        self.assertEqual(payload["tone"], "success")
        self.assertEqual(payload["badge"], "Tamamlandı")

        blocks = parse_rich_blocks(payload["markdown"], streaming=False)
        cards = [b for b in blocks if b.get("type") == "card"]
        self.assertEqual(len(cards), 1)
        card = cards[0]
        self.assertEqual(card["tone"], "success")
        labels = {item["label"]: item for item in card["items"]}
        self.assertIn("2/2 doğrulandı", labels["Paketler"]["value"])
        self.assertEqual(labels["Paketler"]["tone"], "success")
        self.assertIn("#740", labels["Snapshot / Kurtarma"]["value"])
        self.assertIn("#741", labels["Snapshot / Kurtarma"]["value"])
        self.assertIn("Limine", labels["Snapshot / Kurtarma"]["value"])
        self.assertEqual(labels["Snapshot / Kurtarma"]["tone"], "success")
        self.assertIn("linux-cachyos", labels["Yeniden başlatma"]["value"])
        self.assertEqual(labels["Yeniden başlatma"]["tone"], "warning")

        self.assertIn("Sistem güncellemesi başarıyla tamamlandı", payload["spoken_text"])
        self.assertIn("2 paket doğrulandı", payload["spoken_text"])
        self.assertIn("740", payload["spoken_text"])
        self.assertIn("yeniden başlatma önerilir", payload["spoken_text"])

    def test_failure_and_cancellation_never_claim_success_and_report_verified_error(self):
        fail_ev = OperationEvent(
            op_id="op-fail-1",
            kind="system_update",
            title="Sistem güncellemesi",
            phase="failed",
            state_label="Başarısız",
            summary="Paket işlemi başarısız oldu.\nNeden: Paket imzası doğrulanamadı.",
            details={
                "success": False,
                "partial": False,
                "warnings": ["Paket imzası doğrulanamadı."],
                "changes": [{"name": "zstd", "old": "1.5.7-5", "new": "1.6.0-1", "observed": "1.5.7-5"}],
            },
        )
        fail_p = build_operation_notification(fail_ev)
        self.assertEqual(fail_p["tone"], "danger")
        self.assertNotIn("başarıyla tamamlandı", fail_p["markdown"].lower())
        self.assertIn("Paket imzası doğrulanamadı", fail_p["markdown"])
        self.assertIn("başarısız oldu", fail_p["spoken_text"].lower())

        cancel_ev = OperationEvent(
            op_id="op-cancel-1",
            kind="package_install",
            title="Paket kurulumu · htop",
            phase="cancelled",
            state_label="İptal edildi",
            summary="Sistem yetkilendirmesi iptal edildi; paket işlemi başlatılmadı.",
        )
        cancel_p = build_operation_notification(cancel_ev)
        self.assertEqual(cancel_p["tone"], "warning")
        self.assertIn("iptal edildi", cancel_p["spoken_text"].lower())

    def test_deduplication_blocks_duplicate_phases_and_late_starts(self):
        mgr = OperationNotificationManager()
        started = OperationEvent(op_id="tx-1", kind="system_update", title="Sistem güncellemesi", phase="started")
        done = OperationEvent(op_id="tx-1", kind="system_update", title="Sistem güncellemesi", phase="completed")
        self.assertIsNotNone(mgr.accept(started))
        self.assertIsNone(mgr.accept(started))  # duplicate start suppressed
        self.assertIsNotNone(mgr.accept(done))
        self.assertIsNone(mgr.accept(done))  # duplicate terminal suppressed
        self.assertIsNone(mgr.accept(OperationEvent(op_id="tx-1", kind="system_update", title="Sistem güncellemesi", phase="failed")))
        self.assertIsNone(mgr.accept(OperationEvent(op_id="tx-1", kind="system_update", title="Sistem güncellemesi", phase="started")))


class ControllerAndVoiceNotificationLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def _make_controller(self, root: Path) -> Controller:
        with patch("yaver_linux.audio.conversation.discover_models", return_value={}):
            ctrl = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
        return ctrl

    def test_package_update_reports_start_and_verified_completion_even_without_origin_and_while_busy(self):
        """Reproduces the 00:46 owner flow: Codex-prepared update (no _package_origin),
        unrelated busy turn during update, then verified 54/54 completion -> queued & delivered cleanly!"""
        with tempfile.TemporaryDirectory() as td:
            ctrl = self._make_controller(Path(td))
            try:
                ctrl.setMode("Root")
                ctrl._package_origin = None  # Exact condition when prepared via Codex dynamic tool!

                # Prepare & start a simulated package transaction without invoking real pkexec
                op_id = "op-real-0046-sim"
                review = make_review("update", "", "Root", [
                    {"name": "linux-cachyos", "old": "7.3.6-2", "new": "7.3.6-3", "source": "cachyos", "operation": "upgrade", "download": 100, "installed_size": 100, "identity": ""},
                    {"name": "zstd", "old": "1.5.7-5", "new": "1.6.0-1", "source": "core", "operation": "upgrade", "download": 100, "installed_size": 100, "identity": ""},
                ])
                ctrl._packages._operation_id = op_id
                ctrl._packages._operation_name = "Sistem güncellemesi"
                ctrl._packages._review = dict(review)
                ctrl._packages._last_review = dict(review)
                ctrl._packages._digest = pkg_digest(review)
                ctrl._packages._issued = time.time()
                ctrl._packages._busy = True

                # 1. Polkit authorized -> snapshot verified -> 'Çalışıyor' emits 'started' notification card
                ctrl._packages._record("Hazırlanıyor", "Sistem yetkilendirmesi bekleniyor")
                ctrl._packages._record("Çalışıyor", "Güncelleme öncesi snapshot doğrulandı")
                _pump(20)
                start_msgs = [m for m in ctrl.messages if m.get("operation_notification") and m.get("operation_phase") == "started"]
                self.assertEqual(len(start_msgs), 1)
                self.assertIn("yaver-card", start_msgs[0]["text"])
                self.assertIn('"tone": "info"', start_msgs[0]["text"])

                # Second 'Çalışıyor' stage ('Onaylanan paketler uygulanıyor') MUST NOT duplicate 'started'!
                ctrl._packages._record("Çalışıyor", "Onaylanan paketler uygulanıyor")
                _pump(20)
                start_msgs = [m for m in ctrl.messages if m.get("operation_notification") and m.get("operation_phase") == "started"]
                self.assertEqual(len(start_msgs), 1)

                # 2. Simulate an active unrelated conversation turn in progress (_busy=True)
                ctrl._messages.append({"role": "user", "text": "Hava nasıl?", "time": "00:47", "status": "", "source": "typed"})
                ctrl._messages.append({"role": "assistant", "text": "Kısmi yanıt…", "time": "00:47", "status": "Yanıtlanıyor", "source": "typed", "images": [], "sources": [], "showSources": False})
                ctrl._assistant_index = len(ctrl._messages) - 1
                ctrl._busy = True

                # 3. Background update completes with verified receipt WHILE unrelated turn is still busy!
                ctrl._packages.details = {
                    "event": "result",
                    "success": True,
                    "partial": False,
                    "updated": 2,
                    "duration": 66.2,
                    "snapshot_id": 740,
                    "post_snapshot_id": 741,
                    "limine_verified": True,
                    "reboot_recommended": True,
                    "warnings": [],
                    "changes": [
                        {"name": "linux-cachyos", "old": "7.3.6-2", "new": "7.3.6-3", "observed": "7.3.6-3", "source": "cachyos"},
                        {"name": "zstd", "old": "1.5.7-5", "new": "1.6.0-1", "observed": "1.6.0-1", "source": "core"},
                    ],
                }
                ctrl._packages._finish("Tamamlandı", "Paket işlemi başarıyla tamamlandı.\nGüncellenen paket: 2. Doğrulanan değişiklik: 2/2. Süre: 66.2 sn.")

                # MUST NOT cancel or overwrite the unrelated active turn!
                self.assertTrue(ctrl._busy)
                self.assertEqual(ctrl._messages[ctrl._assistant_index]["text"], "Kısmi yanıt…")
                self.assertEqual(ctrl._op_notifier.pending_chat_count, 1)

                # 4. Now unrelated turn completes -> queued notification flushes automatically right after it!
                ctrl._messages[ctrl._assistant_index]["text"] = "Hava güneşli."
                ctrl._completed("completed")
                _pump(40)
                self.assertEqual(ctrl._op_notifier.pending_chat_count, 0)
                done_msgs = [m for m in ctrl.messages if m.get("operation_notification") and m.get("operation_phase") == "completed"]
                self.assertEqual(len(done_msgs), 1)
                self.assertIn('"tone": "success"', done_msgs[0]["text"])
                self.assertIn("#740", done_msgs[0]["text"])
                self.assertIn("#741", done_msgs[0]["text"])
                self.assertIn("linux-cachyos", done_msgs[0]["text"])
                self.assertEqual(ctrl._messages[-2]["text"], "Hava güneşli.")
            finally:
                ctrl.close()

    def test_voice_announcement_waits_for_quiet_listening_and_never_interrupts_user(self):
        with tempfile.TemporaryDirectory() as td:
            ctrl = self._make_controller(Path(td))
            try:
                fake_audio = FullDuplexFakeAudio()
                ctrl._voice.audio = fake_audio
                ctrl._voice._wire_audio()
                ctrl._voice._stt_issue = ""
                ctrl._voice._tts_issue = ""
                ctrl._voice._preflight = lambda recording=True: None
                spoken_calls: list[str] = []
                ctrl._voice._speak = lambda text, detailed=False: (
                    spoken_calls.append(text),
                    ctrl._voice._set("speaking", "Konuşuyor"),
                )

                from PySide6.QtCore import Qt
                with patch.object(QCoreApplication.instance(), "checkPermission", return_value=Qt.PermissionStatus.Granted):
                    ctrl._voice.start(True)
                self.assertTrue(ctrl._voice.active)
                self.assertEqual(ctrl._voice.state, "listening")

                # 1. While user is actively speaking (high mic input level), queued announcement MUST wait!
                ctrl._voice._input_meter(0.08)
                self.assertTrue(ctrl._voice.queue_announcement("Sistem güncellemesi tamamlandı.", dedup_key="op1:completed"))
                self.assertFalse(ctrl._voice._can_speak_announcement_now())
                ctrl._voice._try_drain_announcements()
                self.assertEqual(spoken_calls, [])
                self.assertEqual(ctrl._voice.pendingAnnouncementCount, 1)

                # 2. While Yaver is thinking/speaking an unrelated turn, announcement MUST ALSO wait!
                ctrl._voice._input_meter(0.001)
                ctrl._voice._last_user_voice_mono = time.monotonic() - 5.0
                ctrl._voice._set("thinking", "Yanıt bekleniyor")
                self.assertFalse(ctrl._voice._can_speak_announcement_now())
                ctrl._voice._try_drain_announcements()
                self.assertEqual(spoken_calls, [])

                # Duplicate dedup_key must NOT enqueue twice
                self.assertFalse(ctrl._voice.queue_announcement("Sistem güncellemesi tamamlandı.", dedup_key="op1:completed"))
                self.assertEqual(ctrl._voice.pendingAnnouncementCount, 1)

                # 3. When voice returns to quiet 'listening' and controller is idle, announcement speaks cleanly!
                ctrl._voice._set("listening", "Dinliyor")
                ctrl._voice._last_user_voice_mono = time.monotonic() - 2.0
                self.assertTrue(ctrl._voice._can_speak_announcement_now())
                ctrl._voice._try_drain_announcements()
                self.assertEqual(spoken_calls, ["Sistem güncellemesi tamamlandı."])
                self.assertEqual(ctrl._voice.pendingAnnouncementCount, 0)
            finally:
                ctrl.close()

    def test_reusable_notifications_work_for_file_generation_backup_and_reminders(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ctrl = self._make_controller(root)
            try:
                out_file = root / "rapor.txt"
                out_file.write_text("Doğrulanmış rapor içeriği", encoding="utf-8")

                # 1. File generation completion with verified FilePreviewCard
                self.assertTrue(ctrl.notify_operation_event(OperationEvent(
                    op_id="gen-1",
                    kind="file_generation",
                    title="Rapor oluşturma",
                    phase="completed",
                    state_label="Tamamlandı",
                    summary="rapor.txt başarıyla üretildi.",
                    files=(str(out_file),),
                    duration_s=1.4,
                )))
                self.assertEqual(ctrl.messages[-1]["operation_id"], "gen-1")
                self.assertEqual(len(ctrl.messages[-1]["files"]), 1)
                self.assertIn('"tone": "success"', ctrl.messages[-1]["text"])

                # 2. Scheduled reminder firing via ActionService.reminderTriggered signal
                ctrl._actions.reminderTriggered.emit("rem-42", "Toplantı başlıyor")
                self.assertEqual(ctrl.messages[-1]["operation_id"], "reminder:rem-42")
                self.assertIn("Toplantı başlıyor", ctrl.messages[-1]["text"])

                # 3. Background ActionService backup/snapshot completion when not holding foreground turn
                from yaver_linux.actions.catalog import make_plan
                plan = make_plan("snapshot.create", {"config": "root"}, Mode.ROOT)
                ctrl._actions.plan = plan
                ctrl._actions._request_id = plan.id
                ctrl._actions._state = "Tamamlandı"
                ctrl._action_chat_id = None
                ctrl._actions.finished.emit("Snapshot #742 oluşturuldu ve doğrulandı.")
                self.assertEqual(ctrl.messages[-1]["operation_id"], plan.id)
                self.assertIn("Snapshot #742", ctrl.messages[-1]["text"])
            finally:
                ctrl.close()


if __name__ == "__main__":
    unittest.main()

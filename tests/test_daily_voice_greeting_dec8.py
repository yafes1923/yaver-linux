"""Focused tests for the daily spoken Turkish greeting on visible Yaver opening."""
from __future__ import annotations

import base64
from datetime import datetime
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from PySide6.QtCore import QCoreApplication, QObject, Signal
from PySide6.QtGui import QWindow

from yaver_linux.audio.daily_greeting import (
    DailyVoiceGreetingStore,
    build_daily_greeting_text,
    format_date_tr,
)
from yaver_linux.controller import Controller

IST = ZoneInfo("Europe/Istanbul")


class _FakeTTS(QObject):
    result = Signal(dict)
    failed = Signal(str)

    def __init__(self, *, mode: str = "ok", engine: str = "piper"):
        super().__init__()
        self.mode = mode
        self.engine = engine
        self.busy = False
        self.submitted: list[dict] = []

    def submit(self, req: dict, timeout: int = 30000):
        self.submitted.append(dict(req))
        self.busy = True
        if self.mode == "reject":
            self.busy = False
            return False
        if self.mode == "fail":
            self.busy = False
            self.failed.emit("TTS sentez hatası")
            return True
        if self.mode == "pending":
            return True
        self.busy = False
        pcm = base64.b64encode(b"\x01\x00" * 1600).decode("ascii")
        self.result.emit({"pcm": pcm, "sampleRate": 16000, "engine": self.engine})
        return True

    def cancel(self):
        self.busy = False

    def close(self):
        self.busy = False


class _FakeAudio(QObject):
    utterance = Signal(bytes)
    level = Signal(float)
    outputLevel = Signal(float)
    inputActive = Signal(bool)
    playbackDone = Signal()
    devices = Signal(list, list)
    failed = Signal(str)

    def __init__(self, *, auto_done: bool = True):
        super().__init__()
        self.auto_done = auto_done
        self.played: list[tuple[int, int, str, float]] = []

    def start_input(self, *_a): pass
    def stop_input(self): pass
    def finish_input(self): pass
    def stop_output(self): pass
    def refresh(self): pass
    def close(self, permanent: bool = True): pass

    def play(self, pcm: bytes, rate: int, output_id: str, volume: float, **_kw):
        self.played.append((len(pcm), rate, output_id, volume))
        if self.auto_done:
            self.playbackDone.emit()


def _ensure_qt_app():
    return QCoreApplication.instance() or QCoreApplication([])


def _attach_fake_voice(ctrl: Controller, *, tts_mode: str = "ok", auto_done: bool = True):
    tts = _FakeTTS(mode=tts_mode, engine="pocket")
    audio = _FakeAudio(auto_done=auto_done)
    v = ctrl._voice
    v.tts.result.disconnect()
    v.tts.failed.disconnect()
    v.tts = tts
    tts.result.connect(v._synthesized)
    tts.failed.connect(v._error)
    v.audio = audio
    v._wire_audio()
    v._tts_preflight = lambda: None
    return tts, audio


class DailyGreetingStoreTests(unittest.TestCase):
    def test_short_natural_turkish_greeting_all_periods_zero_quota(self):
        for hour, expected in (
            (8, "Günaydın Enes"),
            (14, "İyi günler Enes"),
            (19, "İyi akşamlar Enes"),
            # 2026-12-12: a late greeting no longer says the farewell "İyi geceler".
            (1, "Merhaba Enes"),
        ):
            dt = datetime(2026, 12, 8, hour, 15, tzinfo=IST)
            text = build_daily_greeting_text(dt, "Enes")
            self.assertIn(expected, text)
            self.assertTrue(text.endswith(("?", ".")))
            self.assertLessEqual(len(text), 140)
        anon = build_daily_greeting_text(datetime(2026, 12, 8, 9, 0, tzinfo=IST), "")
        self.assertTrue(anon.startswith("Günaydın."))

    def test_local_calendar_day_boundary_and_0600_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp)
            # 23:55 local (20:55 UTC) on 2026-12-08
            late_day1 = datetime(2026, 12, 8, 23, 55, tzinfo=IST)
            same_day1 = datetime(2026, 12, 8, 23, 58, tzinfo=IST)
            # 00:05 local on 2026-12-09 (STILL 2026-12-08 21:05 UTC!)
            early_day2 = datetime(2026, 12, 9, 0, 5, tzinfo=IST)

            store = DailyVoiceGreetingStore(rt, boot_id_fn=lambda: "boot-aaa")
            self.assertEqual(store.can_greet(enabled=True, voice_enabled=True, now_dt=late_day1), (True, "eligible"))
            saved = store.mark_succeeded(now_dt=late_day1, engine="pocket")
            self.assertEqual(saved["last_success_date"], "2026-12-08")
            self.assertEqual(saved["last_boot_id"], "boot-aaa")
            self.assertEqual(stat.S_IMODE(store.path.stat().st_mode), 0o600)
            self.assertEqual(format_date_tr("2026-12-08"), "08.12.2026")

            # Same local day with a brand new boot_id (computer rebooted!) -> MUST stay suppressed
            store_reboot = DailyVoiceGreetingStore(rt, boot_id_fn=lambda: "boot-bbb")
            self.assertEqual(
                store_reboot.can_greet(enabled=True, voice_enabled=True, now_dt=same_day1),
                (False, "already_greeted_today"),
            )

            # Next local calendar day (even though UTC date is still 2026-12-08!) -> eligible again
            self.assertEqual(
                store_reboot.can_greet(enabled=True, voice_enabled=True, now_dt=early_day2),
                (True, "eligible"),
            )

    def test_symlink_state_file_rejected_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp)
            target = rt / "other.json"
            target.write_text("{}", encoding="utf-8")
            (rt / DailyVoiceGreetingStore.FILENAME).symlink_to(target)
            store = DailyVoiceGreetingStore(rt)
            self.assertEqual(
                store.can_greet(enabled=True, voice_enabled=True, now_dt=datetime(2026, 12, 8, 10, 0, tzinfo=IST)),
                (False, "invalid_state_path"),
            )
            with self.assertRaises(ValueError):
                store.mark_succeeded(now_dt=datetime(2026, 12, 8, 10, 0, tzinfo=IST))


class DailyGreetingControllerIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qt_app()

    def _make_controller(self, rt: Path, *, boot_id: str, background_launch: bool = False) -> Controller:
        with patch("yaver_linux.audio.conversation.discover_models", return_value={}):
            ctrl = Controller(
                rt,
                auto_connect=False,
                memory_directory=rt / "personal",
                background_launch=background_launch,
            )
        ctrl._daily_greeting_timer.stop()
        ctrl._startup_briefing_timer.stop()
        ctrl._daily_greeting._boot_id_fn = lambda: boot_id
        if not background_launch:
            ctrl._desktop_window = MagicMock()
            ctrl._desktop_window.isExposed.return_value = True
            ctrl._desktop_window.visibility.return_value = QWindow.Windowed
        return ctrl

    def test_autostart_and_hidden_briefing_wait_for_exposed_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp)
            dt = datetime(2026, 12, 8, 9, 10, tzinfo=IST)
            c = self._make_controller(rt, boot_id="boot-auto", background_launch=True)
            try:
                c.preferences.set(startupVoiceGreeting=True, startupBriefingEnabled=True,
                                  startupBriefingSpoken=True, desktopNotifications=False)
                tts, _audio = _attach_fake_voice(c, tts_mode="ok", auto_done=True)
                self.assertFalse(c._daily_greeting_timer.isActive())
                self.assertFalse(c._maybe_trigger_daily_voice_greeting(now_dt=dt))
                c._on_startup_briefing_ready({
                    "delivered": True, "text_tr": "Günlük özet", "spoken_enabled": True,
                    "spoken_tr": "Günaydın. Hava açık.", "spoken_details_tr": "Hava açık.",
                })
                self.assertEqual(tts.submitted, [])
                window = MagicMock()
                window.visibility.return_value = QWindow.Windowed
                window.isExposed.return_value = True
                c._desktop_window = window
                c._desktop_visibility_changed()
                self.assertFalse(c._daily_greeting_timer.isActive())
                self.assertFalse(c._maybe_trigger_daily_voice_greeting(now_dt=dt))
                c.presentMainWindow()
                window.isExposed.return_value = False
                self.assertFalse(c._maybe_trigger_daily_voice_greeting(now_dt=dt))
                window.isExposed.return_value = True
                self.assertTrue(c._maybe_trigger_daily_voice_greeting(now_dt=dt))
                self.assertEqual(c.messages[-1]["text"], tts.submitted[0]["text"])
                c._daily_greeting_timer.stop()
                c._speak_pending_startup_briefing()
                self.assertEqual([s["text"] for s in tts.submitted][1:], ["Hava açık."])
                self.assertFalse(c._maybe_trigger_daily_voice_greeting(now_dt=dt))
            finally:
                c.close()

    def test_same_day_repeat_reboot_and_next_day_with_zero_model_quota(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp)
            day1_morning = datetime(2026, 12, 8, 9, 10, tzinfo=IST)
            day1_noon = datetime(2026, 12, 8, 12, 45, tzinfo=IST)
            day1_evening = datetime(2026, 12, 8, 19, 30, tzinfo=IST)
            day2_morning = datetime(2026, 12, 9, 8, 20, tzinfo=IST)

            # 1. First visible opening on day 1, with ordinary spoken replies disabled.
            c1 = self._make_controller(rt, boot_id="boot-day1-first")
            try:
                c1.setAddressName("Enes")
                c1.preferences.set(spokenReplies=False)
                self.assertFalse(c1.startupVoiceGreeting)
                c1.setStartupVoiceGreeting(True)
                self.assertTrue(c1.startupVoiceGreeting)
                tts1, audio1 = _attach_fake_voice(c1, tts_mode="ok", auto_done=True)
                for prov in (c1.codex_provider, c1.acp_provider, c1.openai_provider):
                    prov.send = MagicMock(side_effect=AssertionError("Model quota must NEVER be consumed!"))

                started = c1._maybe_trigger_daily_voice_greeting(now_dt=day1_morning)
                self.assertTrue(started)
                self.assertEqual(len(tts1.submitted), 1)
                self.assertIn("Günaydın Enes", tts1.submitted[0]["text"])
                self.assertEqual(len(audio1.played), 1)
                self.assertEqual(c1.startupVoiceGreetingLastDate, "2026-12-08")
                self.assertIn("08.12.2026", c1.startupVoiceGreetingStatus)
                saved = json.loads((rt / DailyVoiceGreetingStore.FILENAME).read_text(encoding="utf-8"))
                self.assertEqual(saved["last_success_date"], "2026-12-08")
                self.assertEqual(saved["last_boot_id"], "boot-day1-first")
                self.assertEqual(saved["engine"], "pocket")
            finally:
                c1.close()

            # 2. Same day, app restarted (same boot_id) -> MUST NOT greet again
            c2 = self._make_controller(rt, boot_id="boot-day1-first")
            try:
                self.assertTrue(c2.startupVoiceGreeting)
                self.assertEqual(c2.startupVoiceGreetingLastDate, "2026-12-08")
                tts2, audio2 = _attach_fake_voice(c2, tts_mode="ok", auto_done=True)
                self.assertFalse(c2._maybe_trigger_daily_voice_greeting(now_dt=day1_noon))
                self.assertEqual(len(tts2.submitted), 0)
                self.assertEqual(len(audio2.played), 0)
            finally:
                c2.close()

            # 3. Same day, computer rebooted (NEW boot_id) -> MUST NOT reset daily limit
            c3 = self._make_controller(rt, boot_id="boot-day1-rebooted", background_launch=True)
            try:
                tts3, audio3 = _attach_fake_voice(c3, tts_mode="ok", auto_done=True)
                self.assertFalse(c3._maybe_trigger_daily_voice_greeting(now_dt=day1_evening))
                self.assertEqual(len(tts3.submitted), 0)
                self.assertEqual(len(audio3.played), 0)
            finally:
                c3.close()

            # 4. The next day's visible opening updates the persisted date.
            c4 = self._make_controller(rt, boot_id="boot-day2-first")
            try:
                tts4, audio4 = _attach_fake_voice(c4, tts_mode="ok", auto_done=True)
                self.assertTrue(c4._maybe_trigger_daily_voice_greeting(now_dt=day2_morning))
                self.assertEqual(len(tts4.submitted), 1)
                self.assertEqual(len(audio4.played), 1)
                self.assertEqual(c4.startupVoiceGreetingLastDate, "2026-12-09")
                saved2 = json.loads((rt / DailyVoiceGreetingStore.FILENAME).read_text(encoding="utf-8"))
                self.assertEqual(saved2["last_success_date"], "2026-12-09")
                self.assertEqual(saved2["last_boot_id"], "boot-day2-first")
            finally:
                c4.close()

    def test_failed_or_interrupted_tts_does_not_persist_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp)
            dt = datetime(2026, 12, 8, 9, 0, tzinfo=IST)

            # A. TTS synthesis fails -> date MUST NOT be persisted
            c1 = self._make_controller(rt, boot_id="boot-fail")
            try:
                c1.setStartupVoiceGreeting(True)
                tts_fail, audio_fail = _attach_fake_voice(c1, tts_mode="fail", auto_done=True)
                c1._maybe_trigger_daily_voice_greeting(now_dt=dt)
                self.assertEqual(len(tts_fail.submitted), 1)
                self.assertEqual(len(audio_fail.played), 0)
                self.assertEqual(c1.startupVoiceGreetingLastDate, "")
                self.assertFalse((rt / DailyVoiceGreetingStore.FILENAME).exists())
            finally:
                c1.close()

            # B. Playback interrupted mid-speech (or toggled off) -> date MUST NOT be persisted
            c2 = self._make_controller(rt, boot_id="boot-int")
            try:
                tts_hold, audio_hold = _attach_fake_voice(c2, tts_mode="ok", auto_done=False)
                self.assertTrue(c2._maybe_trigger_daily_voice_greeting(now_dt=dt))
                self.assertEqual(len(audio_hold.played), 1)
                # Interrupted before playbackDone!
                c2.setStartupVoiceGreeting(False)
                self.assertEqual(c2.startupVoiceGreetingLastDate, "")
                self.assertFalse((rt / DailyVoiceGreetingStore.FILENAME).exists())
            finally:
                c2.close()

            # C. Re-enabled & playback completes cleanly -> NOW date IS persisted
            c3 = self._make_controller(rt, boot_id="boot-ok")
            try:
                c3.setStartupVoiceGreeting(True)
                tts_ok, audio_ok = _attach_fake_voice(c3, tts_mode="ok", auto_done=True)
                self.assertTrue(c3._maybe_trigger_daily_voice_greeting(now_dt=dt))
                self.assertEqual(len(tts_ok.submitted), 1)
                self.assertEqual(len(audio_ok.played), 1)
                self.assertEqual(c3.startupVoiceGreetingLastDate, "2026-12-08")
            finally:
                c3.close()

    def test_critical_security_alerts_bypass_daily_greeting_limit_and_never_drop(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp)
            dt = datetime(2026, 12, 8, 10, 0, tzinfo=IST)
            c = self._make_controller(rt, boot_id="boot-sec")
            c._daily_greeting._now_fn = lambda: dt
            try:
                c.setStartupVoiceGreeting(True)
                c.preferences.set(spokenSecurityAlerts=True, desktopNotifications=False)
                # Hold playback so we can ALSO test critical alert arriving mid-greeting!
                tts, audio = _attach_fake_voice(c, tts_mode="ok", auto_done=False)

                # Start daily greeting (now in 'speaking' state, not yet done)
                self.assertTrue(c._maybe_trigger_daily_voice_greeting(now_dt=dt))
                self.assertEqual(len(tts.submitted), 1)

                # Critical security alert arrives while greeting is STILL speaking -> queued, NOT dropped!
                c._automation_bridge._handle_guardian_alert(
                    {
                        "rule_id": "credential_store_access",
                        "severity": "critical",
                        "title_tr": "Parola kasasına yetkisiz erişim girişimi",
                        "notify_desktop": False,
                        "notify_spoken": True,
                    },
                    is_critical=True,
                )
                self.app.processEvents()
                # Finish greeting playback -> greeting date persisted + queued critical alert plays!
                audio.playbackDone.emit()
                self.app.processEvents()
                # Process the 150ms critical drain timer directly for determinism
                c._voice._drain_pending_critical_notices()
                self.app.processEvents()
                self.assertEqual(c.startupVoiceGreetingLastDate, "2026-12-08")
                self.assertEqual(len(tts.submitted), 2)
                self.assertIn("Parola kasasına", tts.submitted[1]["text"])
                audio.playbackDone.emit()
                self.app.processEvents()

                # Daily greeting is now blocked for the rest of 2026-12-08
                self.assertFalse(c._maybe_trigger_daily_voice_greeting(now_dt=dt))
                self.assertEqual(len(tts.submitted), 2)

                # Another critical security alert STILL speaks even though today's greeting already ran!
                c._automation_bridge._handle_guardian_alert(
                    {
                        "rule_id": "arch_pkg_vulnerabilities",
                        "severity": "critical",
                        "title_tr": "OpenSSL paketinde kritik güvenlik açığı",
                        "notify_desktop": False,
                        "notify_spoken": True,
                    },
                    is_critical=True,
                )
                self.app.processEvents()
                self.assertEqual(len(tts.submitted), 3)
                self.assertIn("OpenSSL", tts.submitted[2]["text"])
                audio.playbackDone.emit()
                self.app.processEvents()

                # Guardian notices remain independent from the user's briefing preference.
                critical_briefing = {
                    "delivered": True,
                    "text_tr": "Kritik güvenlik uyarısı",
                    "spoken_tr": "Kurulu OpenSSH paketini etkileyen kritik güvenlik açığı var.",
                    "spoken_enabled": True,
                    "has_critical": True,
                    "force": False,
                    "post_to_chat": False,
                    "date": "2026-12-08",
                }
                c.setStartupBriefingEnabled(False)
                c._on_startup_briefing_ready(critical_briefing)
                self.assertEqual(len(tts.submitted), 3)

                # When enabled, a critical briefing bypasses the casual daily greeting cap.
                c.setStartupBriefingEnabled(True)
                c._on_startup_briefing_ready(critical_briefing)
                self.assertEqual(len(tts.submitted), 4)
                self.assertIn("OpenSSH", tts.submitted[3]["text"])
                audio.playbackDone.emit()

                # Non-critical automatic startup briefing MUST NOT speak a second greeting today!
                c._on_startup_briefing_ready({
                    "delivered": True,
                    "text_tr": "Günlük normal özet",
                    "spoken_tr": "Günaydın Enes, her şey normal.",
                    "spoken_enabled": True,
                    "has_critical": False,
                    "force": False,
                    "post_to_chat": False,
                    "date": "2026-12-08",
                })
                self.assertEqual(len(tts.submitted), 4)
            finally:
                c.close()

    def test_disabled_setting_never_greets(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp)
            c = self._make_controller(rt, boot_id="boot-off")
            try:
                self.assertFalse(c.startupVoiceGreeting)
                tts, audio = _attach_fake_voice(c, tts_mode="ok", auto_done=True)
                self.assertFalse(c._maybe_trigger_daily_voice_greeting(now_dt=datetime(2026, 12, 8, 9, 0, tzinfo=IST)))
                self.assertEqual(len(tts.submitted), 0)
                self.assertEqual(len(audio.played), 0)
                self.assertEqual(c.startupVoiceGreetingLastDate, "")
            finally:
                c.close()


if __name__ == "__main__":
    unittest.main()

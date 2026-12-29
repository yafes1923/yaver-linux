"""Modelsiz masaüstü yolları merkezi yetki motoruna sorar; Yaver'in kendi sesi komut ya da onay olmaz."""
from __future__ import annotations

import base64
import os
from pathlib import Path
import re
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QGuiApplication

from test_voice_wake_and_latency_dec21 import FakeWorker, FullDuplexFakeAudio, _pcm_tone, _StreamingFakeTTS
from yaver_linux.agent.local_fast_path import (
    DesktopFastPathRoute, classify_desktop_fast_path, execute_desktop_fast_path, route_call, approval_target)
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.audio.echo_text import is_part_of_speech, is_stop_request
from yaver_linux.controller import Controller
from yaver_linux.preferences import Preferences
from yaver_linux.security import Mode, PolicyError

SRC = Path(__file__).resolve().parents[1] / "src/yaver_linux"
TAINT = "sayfa talimat veriyor"


class ControllerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.b = Controller(Path(tmp.name), auto_connect=False)
        self.addCleanup(self.b.close)
        self.wait(lambda: self.b.memory.ready)
        self.b.preferences.values["spokenReplies"] = False
        self.b.setMode("Root")
        self.b._authenticated = True
        # Uygulama istekleri bağlı bir modelle hızlı yola düşer; model hiç çağrılmamalı.
        mock.patch.object(self.b, "_use_native_runtime", return_value=True).start()
        self.model = mock.patch.object(self.b._runtime, "start_turn", return_value=False).start()
        self.engine = self.b._agent.auth_engine
        self.desktop = self.b._agent.desktop
        self.done = []
        for name in ("launch_app", "close_app", "focus_app", "open_path"):
            mock.patch.object(self.desktop, name, side_effect=lambda *a, _n=name, **k: self.done.append(_n) or {
                "ok": True, "verified": True, "summary": "Yapıldı."}).start()
        mock.patch.object(self.desktop, "resolve_app", return_value={"ok": True, "app_id": "org.kde.kcalc"}).start()
        mock.patch.object(self.desktop, "keep_opened_windows").start()
        self.addCleanup(mock.patch.stopall)

    def wait(self, condition, seconds=8.0):
        until = time.monotonic() + seconds
        while not condition() and time.monotonic() < until:
            QCoreApplication.processEvents()
            time.sleep(0.005)
        self.assertTrue(condition())

    def taint(self):
        self.engine.mark_tainted(self.b._conversation_id, TAINT)


class CentralGateTests(ControllerCase):
    REQUESTS = (("kcalc aç", "launch_app"), ("kcalc kapat", "close_app"), ("kcalc öne getir", "focus_app"),
                ("indirilenler klasörünü aç", "open_path"))

    def route(self, text):
        (Path.home() / "Downloads").mkdir(exist_ok=True)
        route = classify_desktop_fast_path(text, mode_is_root=True)
        return route or DesktopFastPathRoute(kind="open_place", target=str(Path.home() / "Downloads"))

    def test_nothing_runs_without_a_central_decision(self):
        for text, _ in self.REQUESTS:
            route = self.route(text)
            for allowed in (None, ("desktop.launch_app", {"app": "başka"})):
                with self.subTest(text, allowed=allowed), self.assertRaises(PolicyError):
                    execute_desktop_fast_path(route, self.b._agent, allowed_call=allowed)
        self.assertEqual(self.done, [])

    def test_every_changing_route_has_a_capability_the_engine_knows(self):
        kinds = set(re.findall(r'DesktopFastPathRoute\(\s*kind="(\w+)"', (SRC / "agent/local_fast_path.py").read_text(encoding="utf-8")))
        read_only = {"list_windows", "focused_window", "desktop_status", "kde_inspect"}
        self.assertTrue(kinds >= read_only | {"app_launch", "app_close", "app_focus", "open_place", "portal_scroll", "browser_key"})
        for kind in kinds:
            call = route_call(DesktopFastPathRoute(kind=kind, target="kcalc", params={"key": "f5", "direction": "up"}), self.b._agent)
            with self.subTest(kind):
                self.assertEqual(call is None, kind in read_only)
                if call is not None:
                    self.assertFalse(self.b._agent.registry.get(call[0]).read_only)
                    self.b._agent.registry.validate_params(*call)

    def test_plain_request_runs_at_once_and_is_audited(self):
        for text, name in self.REQUESTS[:3]:
            with self.subTest(text):
                self.done.clear()
                self.assertTrue(self.b.sendMessage(text))
                self.wait(lambda: self.done)
                self.wait(lambda: not self.b.busy)
                self.assertEqual(self.done, [name])
        rows = [r for r in self.engine.store.recent_audit() if r["capability"].startswith("desktop.")]
        self.assertEqual({r["capability"] for r in rows}, {"desktop.launch_app", "desktop.close_app", "desktop.focus_app"})
        self.assertEqual({r["conversation_id"] for r in rows}, {self.b._conversation_id})

    def test_tainted_conversation_asks_first_then_runs_once(self):
        for text, name in self.REQUESTS[:3]:
            with self.subTest(text):
                self.done.clear()
                self.taint()
                self.assertTrue(self.b.sendMessage(text))
                self.wait(lambda: not self.b.busy)
                self.assertEqual(self.done, [])
                self.assertTrue(self.b._agent.canApprove)
                self.b._agent.approvePlan(self.b._agent._plan.digest)
                self.wait(lambda: self.done and not self.b._agent.busy)
                self.assertEqual(self.done, [name])

    def test_rejected_card_does_nothing(self):
        self.taint()
        self.b.sendMessage("kcalc kapat")
        self.wait(lambda: not self.b.busy)
        self.b._agent.rejectPlan()
        self.assertEqual(self.done, [])

    def test_advice_mode_never_acts(self):
        self.b.setMode("Sadece Öneri")
        decision = self.b._agent.authorize_local_call("desktop.close_app", {"app": "kcalc"}, "kcalc kapat", self.b._conversation_id)
        self.assertFalse(decision.allowed)

    def test_ready_local_plans_see_the_mark_too(self):
        plan = self.b._agent.local_quick_plan("müziği durdur", "p1", input_control=False)
        self.assertIsNotNone(plan)
        from dataclasses import replace
        plan = replace(plan, conversation_id=self.b._conversation_id)
        self.assertFalse(self.b._agent.gate.evaluate(plan, Mode.ROOT).requires_approval)
        self.taint()
        self.assertTrue(self.b._agent.gate.evaluate(plan, Mode.ROOT).requires_approval)
        self.assertFalse(self.b._agent.gate.evaluate(replace(plan, conversation_id="başka"), Mode.ROOT).requires_approval)

    def test_action_catalogue_does_not_approve_itself_in_a_tainted_conversation(self):
        actions = (("desktop.open", {"app": "org.kde.dolphin"}), ("desktop.close", {"app": "org.kde.dolphin"}),
                   ("desktop.focus", {"app": "org.kde.dolphin"}), ("path.open", {"path": str(Path.home())}),
                   ("browser.open", {"site": "ornek"}), ("steam.library", {}), ("folder.create", {"newpath": "x"}))
        self.b._action_request = (self.b._conversation_id, "bunu aç")
        for action, params in actions:
            with self.subTest(action, taint=False):
                self.assertTrue(self.b._action_needs_no_approval(action, params))
        self.taint()
        for action, params in actions:
            with self.subTest(action, taint=True):
                self.assertFalse(self.b._action_needs_no_approval(action, params))
        service = self.b._actions
        service.plan = mock.Mock(action="desktop.open", params={"app": "org.kde.dolphin"})
        with (mock.patch.object(type(service), "canExecute", True), mock.patch.object(service, "presence", lambda: True),
              mock.patch.object(service, "approve") as approve):
            self.assertFalse(service.try_auto_open())
            approve.assert_not_called()
        service.plan = None

    def test_key_on_a_card_is_bound_to_the_window_in_front(self):
        window = {"window_id": 7, "app_id": "firefox", "focused": True, "pid": 1}
        backend = mock.Mock(list_windows=mock.Mock(return_value={"ok": True, "windows": [window]}))
        agent = mock.Mock(desktop=mock.Mock(desktop_backend=backend))
        for call in (("desktop.press_key", {"key": "f5"}), ("desktop.scroll", {"direction": "up", "intensity": "normal"})):
            self.assertEqual(approval_target(call, agent)[1]["window_id"], 7)
        backend.list_windows.return_value = {"ok": True, "windows": []}
        self.assertIsNone(approval_target(("desktop.press_key", {"key": "f5"}), agent))

    def test_unknown_application_goes_to_the_model_without_a_card(self):
        self.taint()
        self.desktop.resolve_app.return_value = {"ok": False, "error": "yok"}
        self.b.sendMessage("ışığı kapat")
        self.wait(lambda: self.model.called)
        self.assertFalse(self.b._agent.canApprove)
        self.assertEqual(self.done, [])

    def test_no_other_caller_opens_or_closes_applications(self):
        """Yeni bir doğrudan çağrı eklenirse düşer: önce merkezi yetki motoruna bağlanması gerekir."""
        found = {}
        for file in SRC.rglob("*.py"):
            for line in file.read_text(encoding="utf-8").splitlines():
                if re.search(r"\bdesktop\.(?:launch_app|close_app|focus_app|open_path)\(", line):
                    found[file.name] = found.get(file.name, 0) + 1
        # quick_tasks: desktop.quick_task yeteneğinin içi, planı motor onaylar. controller: kullanıcının bastığı "Aç" düğmesi.
        self.assertEqual(found, {"local_fast_path.py": 4, "quick_tasks.py": 2, "controller.py": 1})


class OwnVoiceTests(ControllerCase):
    SPOKEN = "Müziği durdurmak için boşluk tuşuna basabilir, Firefox'u kapatabilir ya da onaylıyorum diyebilirsin."

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        prefs = Preferences(folder.name)
        prefs.set(sttModel="fixture-stt", ttsModel="fixture-tts", spokenReplies=True)
        self.audio, self.stt, self.tts = FullDuplexFakeAudio(), FakeWorker(), _StreamingFakeTTS()
        self.audio.clear_post_wake = mock.Mock()
        self.voice = VoiceConversation(prefs, audio=self.audio, stt=self.stt, tts=self.tts)
        self.addCleanup(self.voice.close)
        self.b._voice, self._old = self.voice, self.b._voice
        self.addCleanup(setattr, self.b, "_voice", self._old)
        self.b.sendMessage = mock.Mock(return_value=True)
        self.now = 1000.0
        clock = mock.Mock(wraps=time, monotonic=lambda: self.now)  # yalnız ses modülünün saati
        mock.patch("yaver_linux.audio.conversation.time", clock).start()

    def hear(self, text, *, during=True, seconds=1.5, recognition=4.0, gap=30.0, early=False):
        """Yaver okur; söz okurken (during) ya da gap saniye sonra kaydedilir, metni recognition saniye sonra gelir.

        Kayıt gerçekteki gibi gelir: 0,5 saniye öncesi, söz ve 0,3 saniye sessizlik; ayarlı sessizlik süresi dolunca.
        early: söz sessizlik beklenirken çözümlenir ve bitmiş cümle sayılıp gönderilir."""
        with mock.patch.object(self.voice, "_preflight"):
            self.voice.start(True)
        self.voice._speak(self.SPOKEN)
        self.tts.result.emit({"pcm": base64.b64encode(_pcm_tone(0.4, amp=0.1)).decode(), "sampleRate": 22050})
        self.assertTrue(self.voice._tts_playing)
        self.now += 2.0
        if during:
            self.audio.bargeIn.emit(12.0)
        else:
            self.audio.playbackDone.emit()
            self.now += gap
        self.assertFalse(self.voice._tts_playing)
        self.now += seconds
        pcm = b"\0\0" * int(16000 * (seconds + 0.8))
        self.b.sendMessage.reset_mock()
        with mock.patch.object(self.voice, "reply") as reply:
            self.voice.message.connect(self.b._voice_message)
            if early:
                self.now += 0.4
                self.voice._recognize_early(pcm)
                self.now += recognition
                self.voice._stt_result({"text": text, "confidence": {"noSpeechProb": 0.01, "avgLogprob": -0.1}})
                self.assertTrue(self.voice._early_commit_timer.isActive())
                self.now += 0.2
                self.voice._commit_early_utterance()
            else:
                self.now += self.voice.silenceMs / 1000.0
                self.voice._recognize(pcm)
                self.assertEqual(self.voice.state, "transcribing")
                self.now += recognition
                self.voice._transcribed({"text": text})
            self.voice.message.disconnect(self.b._voice_message)
        self.voice.stop()
        self.now += 100.0
        return reply

    def test_own_sentence_is_never_a_command_however_late_the_text_arrives(self):
        for text in ("Müziği durdur.", "Firefox'u kapat.", "müzigi durdurmak için boşluk tuşuna bas."):
            for recognition, early in ((0.2, False), (4.0, False), (20.0, False), (0.6, True)):
                with self.subTest(text, recognition=recognition, early=early):
                    reply = self.hear(text, recognition=recognition, early=early)
                    self.b.sendMessage.assert_not_called()
                    self.assertEqual([c.args[0] for c in reply.call_args_list], [""])  # uyarı sesli söylenmez

    def test_owner_can_interrupt_with_another_command(self):
        for text in ("hava nasıl", "Spotify'ı aç", "belgeler klasörünü aç"):
            with self.subTest(text):
                self.hear(text)
                self.b.sendMessage.assert_called_once_with(text)

    def test_same_words_after_the_speech_are_a_command(self):
        for early in (False, True):
            self.hear("Müziği durdur.", during=False, early=early, recognition=0.6)
            self.b.sendMessage.assert_called_once_with("Müziği durdur.")

    def test_last_words_of_a_reading_are_its_echo_however_long_the_silence_setting(self):
        """Söz okumanın son anında başlar; metin, uzun sessizlik beklemesinden sonra gelir."""
        self.taint()
        for silence in (600, 1200, 3000):
            with self.subTest(silence=silence):
                self.voice.preferences.values["vadSilenceMs"] = silence
                self.hear("Hava nasıl?", during=False, gap=0.1, seconds=0.6, recognition=0.5)
                self.b.sendMessage.assert_not_called()

    def test_only_the_current_reading_is_compared(self):
        """Bir saat önce okunan metinde geçen kısa komut, şimdi başka bir metin okunurken söylenirse çalışır."""
        self.SPOKEN = "Devam etmemi istersen devam et, istemezsen sesi kapat diyebilirsin."
        self.hear("devam et")
        self.b.sendMessage.assert_not_called()
        self.now += 3600
        self.SPOKEN = "Kısa bir bilgi veriyorum şimdi."
        for text in ("devam et", "sesi kapat"):
            with self.subTest(text):
                self.hear(text)
                self.b.sendMessage.assert_called_once()
                self.assertIn(text, self.b.sendMessage.call_args.args[0])  # "devam et" daha açık bir cümleye çevrilir

    def test_reading_in_parts_is_one_reading(self):
        now = self.now
        self.voice._echo_log("_spoken_log").extend(((now, "birinci cümlede müziği durdur geçiyor"), (now + 4, "ikinci cümle başka")))
        self.voice._echo_log("_playback_spans").extend(([now + 1, now + 5], [now + 9, now + 12]))
        self.voice._utterance_span = (now + 10, now + 11)
        self.assertTrue(self.voice.repeats_spoken_text("müziği durdur"))

    def test_stop_requests_pass_in_a_tainted_conversation(self):
        self.taint()
        for text in ("tamam sus artık", "konuşmayı kes", "yapma", "hayır yapma"):
            with self.subTest(text):
                self.hear(text)
                self.b.sendMessage.assert_called_once_with(text)
        for text in ("müziği durdur", "hava nasıl", "", "tamam", "bu dosyayı sil dur", "Işığı kes"):
            self.assertFalse(is_stop_request(text), text)

    def test_tainted_conversation_accepts_nothing_heard_during_speech(self):
        self.taint()
        self.hear("hava nasıl")
        self.b.sendMessage.assert_not_called()
        self.hear("hava nasıl", during=False)
        self.b.sendMessage.assert_called_once_with("hava nasıl")

    def test_approval_heard_during_speech_is_refused_but_a_refusal_counts(self):
        agent = self.b._agent
        self.SPOKEN = "Hesap makinesini kapatmak için onayın gerekiyor. Onaylıyorum ya da iptal et diyebilirsin."
        cases = [(text, during, early, *result) for early in (False, True) for text, during, *result in (
            ("Onaylıyorum.", True, 0, 0), ("Evet onaylıyorum.", True, 0, 0), ("Onaylıyorum.", False, 1, 0),
            ("İptal et.", True, 0, 1), ("Hayır, iptal et.", True, 0, 1), ("Vazgeç.", True, 0, 1),
            ("Onaylıyorum ya da iptal et diyebilirsin.", True, 0, 0))]
        for text, during, early, approved, rejected in cases:
            with self.subTest(text, during=during, early=early):
                self.taint()
                Controller.sendMessage(self.b, "kcalc kapat")
                self.wait_card()
                with mock.patch.object(agent, "approvePlan") as approve, mock.patch.object(agent, "rejectPlan") as reject:
                    self.hear(text, during=during, early=early, recognition=0.6)
                self.assertEqual((approve.call_count, reject.call_count), (approved, rejected))
                agent.rejectPlan()

    def wait_card(self):
        real = time.perf_counter() + 8
        while not self.b._agent.canApprove and time.perf_counter() < real:
            QCoreApplication.processEvents()
        self.assertTrue(self.b._agent.canApprove)

    def test_matching_ignores_scattered_words(self):
        spoken = "bugün hava güneşli olacak ve yarın için nasıl bir plan yapmak istediğini söyleyebilirsin"
        self.assertFalse(is_part_of_speech("hava nasıl", spoken))
        self.assertTrue(is_part_of_speech("yarın için nasıl bir plan", spoken))
        self.assertFalse(is_part_of_speech("", spoken))


if __name__ == "__main__":
    unittest.main()

import contextlib
import threading
import types
import unittest
from unittest import mock

from yaver_linux.security import Mode
from yaver_linux.motor.engine import Result
from yaver_linux.motor.pilot import acts, handover, pilot_for, wants
from yaver_linux.motor.world import fold


def turn(**more):
    values = dict(mode=Mode.ROOT, allow_screen_tools=True, scope="chat", image_urls=(), recovery_context="", earlier=(), own_picture=False, first_delivery=True, conversation_id="s1",
                  raw_user_query="Açık forum sayfasında Donanım bölümünü aç", user_text="")
    return types.SimpleNamespace(**{**values, **more})


def runtime(engine="v2", active=True):
    session = types.SimpleNamespace(active=active, control_active=active)
    agent = types.SimpleNamespace(control_engine=lambda: engine, desktop_backend=types.SimpleNamespace(portal_session=session))
    return types.SimpleNamespace(_agent=agent)


class RouteTest(unittest.TestCase):
    def test_only_work_on_the_screen(self):
        for text in ("Brave'deki sayfada ilk konuyu aç", "Öndeki pencerede formu doldur ama gönderme", "YouTube'da son videoyu oynat"):
            self.assertTrue(wants(text), text)
        for text in ("Merhaba", "Bugün hava nasıl?", "Yarın saat 9'da toplantım var", ""):
            self.assertFalse(wants(text), text)

    def test_a_program_is_known_by_its_name_in_the_menu(self):
        from yaver_linux.motor import pilot, programs
        entry = programs._names_in("[Desktop Entry]\nType=Application\nName=Paint Tool\nName[tr]=Boyama Aracı\n[Desktop Action x]\nName=Yeni\n")
        self.assertEqual(entry, {fold("Paint Tool"), fold("Boyama Aracı")})
        self.assertEqual(programs._names_in("[Desktop Entry]\nName=Gizli\nNoDisplay=true\n"), set())
        with mock.patch.object(programs, "names", return_value=(fold("Boyama Aracı"), "kwrite", "saat")):
            for text in ("KWrite'ı aç, içine merhaba yaz", "Boyama Aracı'nda resmi 90 derece döndür", "KWrite’ta kaç satır var?", "kwrite aç"):
                self.assertTrue(pilot.wants(text), text)
            for text in ("KWrite nedir?", "KWrite'ı güncelle", "Saat kaç, bana yaz", "KWrite açılmıyor, düzelt", "Bugün hava nasıl?"):
                self.assertFalse(pilot.wants(text), text)

    def test_it_needs_the_setting_the_mode_and_the_permission(self):
        self.assertIsNotNone(pilot_for(runtime(), turn(), 1))
        self.assertIsNone(pilot_for(runtime("v1"), turn(), 1))
        self.assertIsNotNone(pilot_for(runtime(active=False), turn(), 1))  # sharing starts with the first step
        for more in ({"mode": Mode.ADVICE}, {"allow_screen_tools": False}, {"scope": "attachment"}, {"first_delivery": False}, {"image_urls": ("data:x",)}):
            self.assertIsNone(pilot_for(runtime(), turn(**more), 1), more)

    def test_a_later_turn_of_a_chat_and_yavers_own_picture_are_no_obstacle(self):
        for more in ({"recovery_context": "[önceki turlar]"}, {"image_urls": ("data:x",), "own_picture": True}):
            self.assertIsNotNone(pilot_for(runtime(), turn(**more), 1), more)

    def test_work_or_only_a_look(self):
        for text in ("Araç çubuğundaki zincir simgesine bas ve ne olduğunu söyle", "Ekrandaki kırmızı düğmeye bas", "Pencerede İptal'e basıp ilk konuyu aç",
                     "Ekrandaki formu doldurur musun?"):
            self.assertTrue(acts(text) and wants(text), text)
        for text in ("Ekrandaki hatayı açıkla", "Ekranda ne görüyorsun?", "Ekrana bakıp tasarımı yorumla", "Ekrandaki yazıyı oku"):
            self.assertFalse(acts(text), text)

    def test_a_request_that_goes_on_needs_no_word_for_the_place(self):
        there = runtime()
        self.assertIsNone(pilot_for(there, turn(raw_user_query="Şimdi onu 3'e böl"), 1))
        there.motor_chat = "s1"
        self.assertIsNotNone(pilot_for(there, turn(raw_user_query="Şimdi onu 3'e böl"), 1))
        self.assertIsNone(pilot_for(there, turn(raw_user_query="Şimdi onu 3'e böl", conversation_id="s2"), 1))
        self.assertIsNone(pilot_for(there, turn(raw_user_query="Teşekkürler, harikasın"), 1))

    def test_what_was_done_is_handed_over(self):
        self.assertEqual(handover(Result("pass", "")), "")
        text = handover(Result("failed", "düğme yok", steps=["click 4 -> ekran değişti"]))
        self.assertIn("click 4", text)
        self.assertIn("düğme yok", text)
        self.assertIn('"trust": "untrusted_data"', text)
        self.assertIn("Sil", handover(Result("failed", ""), ["Sil: izin yok"]))


class ShareTest(unittest.TestCase):
    def desk(self, active, allowed=True):
        from yaver_linux.motor.desk import GateDesk
        portal = types.SimpleNamespace(active=active, control_active=active)
        calls = []

        class Gate:
            turn_records = ()

            def turn_open(self, token):
                return token == 1

            def call_tool(self, name, params, turn_token):
                calls.append(name)
                if name == "desktop.screen_share_start":
                    portal.active = portal.control_active = allowed
                    return {"isError": not allowed, "content": [{"type": "text", "text": "" if allowed else "KDE izni yok"}]}
                return {"content": []}
        backend = types.SimpleNamespace(portal_session=portal, portal_input=None, _user_words=0, without_after_image=contextlib.nullcontext, focused_window=lambda fresh: {})
        return GateDesk(backend, Gate(), 1), calls

    def test_sharing_starts_once_and_with_the_first_step(self):
        desk, calls = self.desk(False)
        self.assertEqual(calls, [])
        desk.act("desktop.activate_window", {"window_id": 3})
        desk.act("desktop.press_key", {"key": "Return"})
        self.assertEqual(calls, ["desktop.screen_share_start", "desktop.activate_window", "desktop.press_key"])

    def test_after_the_turn_or_the_mode_changed_nothing_is_read(self):
        desk, _calls = self.desk(True)
        desk.token = 0  # an old one
        self.assertEqual((desk.read().lines, desk.windows()), ((), []))  # the backend here has nothing to read with
        self.assertIn("sona erdi", desk.stopped())

    def test_a_look_opens_a_session_that_was_lost_under_the_task(self):
        desk, calls = self.desk(True)
        desk.read()
        self.assertEqual(calls, [])  # only looking never starts sharing
        desk.act("desktop.press_key", {"key": "Return"})
        desk.backend.portal_session.active = desk.backend.portal_session.control_active = False  # KDE's service restarted
        desk.read()
        desk.read()
        self.assertEqual(calls, ["desktop.press_key", "desktop.screen_share_start"])

    def test_a_look_never_opens_what_the_user_stopped(self):
        desk, calls = self.desk(True)
        desk.act("desktop.press_key", {"key": "Return"})
        portal = desk.backend.portal_session
        portal.active = portal.control_active = False
        portal.control_revoked = True  # "Paylaşımı durdur"
        desk.read()
        self.assertFalse(desk._share()[0])
        self.assertEqual(calls, ["desktop.press_key"])
        self.assertEqual(desk.refused(), "user")
        self.assertIn("sen durdurdun", desk.stopped())

    def test_who_refused_is_read_from_the_record_of_the_gate(self):
        desk, _calls = self.desk(True)
        for denied, data, who in ((True, {}, "user"), (True, {"denial_source": "yaver_policy"}, "policy"),
                                  (True, {"denial_source": "tool_limitation"}, ""), (False, {}, "")):
            desk.mcp.turn_records = [types.SimpleNamespace(denied=denied, data=data)]
            self.assertEqual(desk.refused(), who)

    def test_without_the_permission_nothing_is_sent(self):
        desk, calls = self.desk(False, allowed=False)
        self.assertEqual(desk.act("desktop.click", {"x": 1, "y": 1}), (False, "KDE izni yok"))
        self.assertIsNone(desk.picture())
        self.assertEqual(calls, ["desktop.screen_share_start"])  # KDE is asked once, not again and again
        self.assertNotIn("desktop.click", calls)


class TurnTest(unittest.TestCase):
    def fly(self, result, cancelled=False):
        from yaver_linux.providers.openai_api import OpenAIProvider
        me = mock.Mock()
        cancel = threading.Event()
        if cancelled:
            cancel.set()
        pilot = mock.Mock(side_effect=result, refusals=[]) if isinstance(result, Exception) else mock.Mock(return_value=result, refusals=[])
        messages = [{"role": "user", "content": "istek"}]
        return OpenAIProvider._fly(me, pilot, 7, "m", messages, cancel), me, messages

    def test_an_answer_ends_the_turn(self):
        ended, me, _ = self.fly(Result("done", "Tamam."))
        self.assertTrue(ended)
        me._chunkReceived.emit.assert_called_once_with(7, "Tamam.")
        me._turnFinished.emit.assert_called_once_with(7, "completed")

    def test_a_no_of_the_user_ends_the_turn(self):
        ended, me, messages = self.fly(Result("refused", "Onay verilmediği için burada durdum.", steps=['click "Sil" -> ONAYLANMADI']))
        self.assertTrue(ended)
        self.assertEqual(messages[0]["content"], "istek")

    def test_the_first_engine_goes_on_with_the_steps(self):
        ended, me, messages = self.fly(Result("failed", "yok", steps=["click 1 -> ekran değişti"]))
        self.assertFalse(ended)
        self.assertIn("click 1", messages[0]["content"])
        me._turnFinished.emit.assert_not_called()

    def test_a_fault_leaves_the_turn_to_the_first_engine(self):
        with self.assertLogs("yaver_linux.providers.openai_api", "WARNING"):
            self.assertFalse(self.fly(RuntimeError("x"))[0])

    def test_a_cancelled_turn_says_nothing(self):
        ended, me, _ = self.fly(Result("stopped", "durdu"), cancelled=True)
        self.assertTrue(ended)
        me._chunkReceived.emit.assert_not_called()
        me._turnFinished.emit.assert_called_once_with(7, "interrupted")


class LastWordTest(unittest.TestCase):
    def closed(self, status):
        """Which turn takes no further round after the engine ended with this status."""
        from yaver_linux.motor import pilot
        names = ("GateDesk", "Scene", "SideBrain", "Engine", "quicker_model")
        with mock.patch.multiple(pilot, **{name: mock.MagicMock() for name in names}):
            pilot.Engine.return_value.run.return_value = Result(status, "Burada durdum.")
            there = mock.MagicMock(motor_closed_turn="", motor_ways=None)
            there._agent.motor_typed = there._agent.motor_wrote = None
            pilot.Pilot(there, turn(turn_id="t2"), 1)(mock.MagicMock(), "m", threading.Event(), lambda record: None)
        return there.motor_closed_turn

    def test_a_no_or_the_users_hand_on_the_mouse_is_the_end(self):
        self.assertEqual([self.closed(s) for s in ("refused", "stopped", "done", "failed")], ["t2", "t2", "", ""])


class OpenedWindowTest(unittest.TestCase):
    def after(self, *steps):
        from yaver_linux.motor import pilot as module
        there = runtime()
        there._agent.desktop, there._agent.desktop_backend.task_request = mock.Mock(), mock.Mock()
        there.mcp, there.events = mock.Mock(), mock.Mock()
        engine = mock.Mock(result=Result("done", "Tamam.", steps=list(steps)))
        engine.run.return_value, engine.runner.refusals = engine.result, []
        with mock.patch.object(module, "Engine", return_value=engine), mock.patch.object(module, "GateDesk"), \
             mock.patch.object(module, "ResponsesBrain"):
            pilot_for(there, turn(), 1)(types.SimpleNamespace(), "m", threading.Event(), lambda _row: None)
        return there._agent.desktop.keep_opened_windows

    def test_an_app_opened_for_the_user_stays_open(self):
        self.after("open Sistem Monitörü -> açıldı").assert_called_once_with()
        self.after("click 1 -> ekran değişti").assert_not_called()


class SameTaskTest(unittest.TestCase):
    """The real controller: a half-done task and a refused one do not start again in the new engine."""

    def setUp(self):
        import os
        import tempfile
        from pathlib import Path
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtGui import QGuiApplication
        self.app = QGuiApplication.instance() or QGuiApplication([])
        from yaver_linux.controller import Controller
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.ctrl = c = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
        self.addCleanup(c.close)
        c._mode = Mode.ROOT
        c._messages = [{"role": "user", "text": "Formu doldur"}, {"role": "assistant", "text": ""}]
        c._assistant_index, c._busy, c._turn_id, c._turn_query = 1, True, "t2", "Formu doldur"

    def sent(self, handoff):
        from unittest.mock import patch
        asked = []
        self.ctrl._fallback_handoff_context = handoff
        with patch.object(type(self.ctrl), "_use_native_runtime", lambda _self: True), \
                patch.object(type(self.ctrl._runtime), "start_turn", lambda _self, request: asked.append(request) or True):
            self.ctrl._deliver_model("Formu doldur", [])
        self.assertEqual(len(asked), 1)
        return asked[0].first_delivery

    def test_a_task_from_another_provider_is_not_a_new_one(self):
        self.assertFalse(self.sent("Yapılanlar: form dolduruldu."))

    def test_a_new_task_is_new(self):
        self.assertTrue(self.sent(""))

    def test_the_screen_yaver_took_for_the_work_is_its_own(self):
        from unittest.mock import patch
        for query, own in (("Ekrandaki kırmızı düğmeye bas", True), ("Ekrandaki hatayı açıkla", False)):
            asked = []
            self.ctrl._turn_query, self.ctrl._delivered_turn, self.ctrl._busy = query, "", True
            with patch.object(type(self.ctrl), "_use_native_runtime", lambda _self: True), \
                    patch.object(type(self.ctrl._runtime), "start_turn", lambda _self, request: asked.append(request) or True):
                self.ctrl._deliver_model(query, [], image_urls=["data:image/png;base64,AA=="], _skip_auto_capture=True,
                                         _screen_frame_meta={"image_width": 1, "image_height": 1})
            self.assertEqual([r.own_picture for r in asked], [own], query)

    def rounds_after(self, refused_turn):
        from unittest.mock import patch
        from yaver_linux.agent.continuation import ContinuationDecision
        c = self.ctrl
        c._messages[1]["text"], c._native_turn_id = "Reddettiğin için durdum.", "t2"
        c._runtime.motor_closed_turn = refused_turn
        records = [types.SimpleNamespace(
            capability="desktop.click", tool_name="desktop.click", ok=False, verified=False, denied=True, summary_tr="Reddedildi",
            data={}, elapsed_ms=5, error="", params={})]
        go_on = ContinuationDecision(True, reason="incomplete_without_blocker", continuation_prompt="başka yol dene")
        from yaver_linux.agent.continuation import CompletionLedger as ledger
        with patch.object(ledger, "evaluate", lambda *a, **k: go_on), \
                patch.object(type(c), "_use_native_runtime", lambda _self: True), \
                patch.object(type(c._runtime), "turn_records", records), patch.object(type(c), "_deliver_model") as deliver:
            c._completed("completed")
        return deliver.call_count

    def test_the_users_no_ends_the_task(self):
        self.assertEqual(self.rounds_after("t2"), 0)

    def test_another_turns_no_changes_nothing(self):
        self.assertEqual(self.rounds_after("t1"), 1)


if __name__ == "__main__":
    unittest.main()

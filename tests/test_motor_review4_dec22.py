"""Findings of the fourth independent review of the V2 engine (22 December 2026)."""
import contextlib
import json
import threading
import types
import unittest
from unittest import mock

from test_motor_engine import FakeBrain
from test_motor_runner import FakeDesk, page
from yaver_linux.agent.policy import classify_error_denial_source
from yaver_linux.agent.portal_dialogs import asks_the_user
from yaver_linux.motor.desk import GateDesk
from yaver_linux.motor.engine import Engine
from yaver_linux.motor.program import ProgramError, parse_line
from yaver_linux.motor.runner import Refused, Runner
from yaver_linux.motor.tour import Tour


def record(ok=False, denied=False, **data):
    return types.SimpleNamespace(ok=ok, denied=denied, data=data)


class PointTest(unittest.TestCase):
    def test_a_point_in_quotation_marks_is_no_text(self):
        for line in ('click "@640,410"', 'click " @640, 410 "', 'type "@640,410" "merhaba"', 'show "@4,5" "Yıldız."'):
            with self.assertRaises(ProgramError, msg=line):
                parse_line(line)
        self.assertEqual(parse_line('type "merhaba @5,6"').text, "merhaba @5,6")


class IconTest(unittest.TestCase):
    def proved(self, said="ok simgesi", label="", hint="", refusal="", typed=True):
        desk = FakeDesk(page("Sohbet", (10, 10, "Merhaba")))
        desk.label_at = lambda *_a: label
        desk.hint_at = lambda *_a: hint
        desk.refusal = refusal
        runner = Runner(desk, typed={desk.now.window} if typed else set())
        runner.look()
        return runner._proved(said, 500, 500)

    def test_a_name_that_says_nothing_is_no_proof(self):
        for label in ("\uf1d8", "button", "icon"):
            with self.assertRaisesRegex(Exception, "doğrulanamadı"):
                self.proved(label=label)
        with self.assertRaisesRegex(Exception, "doğrulanamadı"):
            self.proved(hint="\uf1d8")
        self.assertIn("Kalın", self.proved(label="Kalın"))

    def test_no_to_the_look_at_the_hint_ends_the_task(self):
        with self.assertRaises(Refused):
            self.proved(refusal="user")

    def test_the_name_of_a_whole_card_is_not_the_icons(self):
        from yaver_linux.agent.interaction import AtSpiBridge
        for size, name in (((600, 200), ""), ((90, 30), "Kart")):
            bridge = mock.Mock(spec=AtSpiBridge)
            bridge.find_application.return_value = {"bus_name": "b"}
            bridge.find_toplevel.return_value = {"bus_name": "b", "path": "/link"}
            answers = iter([(True, ("b", "/image")), (True, ("b", "/null"))])
            bridge._call_qt.side_effect = lambda *_a, **_k: next(answers)
            bridge._get_role.side_effect = lambda _b, path: "link" if path == "/link" else "image"
            bridge._get_prop.return_value = "Kart"
            bridge.get_extents.return_value = {"x": 0, "y": 0, "width": size[0], "height": size[1]}
            self.assertEqual(AtSpiBridge.label_at(bridge, "app", "t", 5, 5), name)


class TypedTest(unittest.TestCase):
    def test_the_window_counts_as_written_into_before_the_answer(self):
        desk = FakeDesk(page("Not", (10, 10, "Metin")))
        desk.refuse = ("desktop.type_text",)
        runner = Runner(desk)
        runner.run([parse_line('type "x"')])
        self.assertIn(desk.now.window, runner._typed_in)
        pasted = Runner(FakeDesk(page("Not", (10, 10, "Metin"))))
        pasted.run([parse_line("key ctrl+v")])
        self.assertTrue(pasted._typed_in)


class RefusalTest(unittest.TestCase):
    def desk(self, answer=None, app="org.kde.kate", active=True, records=()):
        portal = types.SimpleNamespace(active=active, control_active=active)
        gate = types.SimpleNamespace(turn_records=list(records), turn_open=lambda _t: True, call_tool=lambda *_a, **_k: answer)
        backend = types.SimpleNamespace(portal_session=portal, _user_words=0, without_after_image=contextlib.nullcontext,
                                        focused_window=lambda fresh=False: {"window": {"app_id": app, "title": "x"}})
        return GateDesk(backend, gate, 1)

    def test_only_a_forbidden_window_makes_a_tools_own_stop_final(self):
        failed = [record(denial_source="yaver_policy", policy_limited=True)]
        self.assertEqual(self.desk(app="polkit-kde-authentication-agent-1", records=failed).refused(), "policy")
        self.assertEqual(self.desk(records=failed).refused(), "")  # many ordinary faults are raised as PolicyError too

    def test_closing_kdes_window_is_a_no(self):
        def said(**told):
            return {"isError": True, "content": [{"type": "text", "text": json.dumps({"ok": False, "summary": "Paylaşım yok", **told})}]}
        for told, who in (({"requires_portal_consent": True}, "user"), ({"requires_portal_consent": True, "pending": True}, ""), ({}, "")):
            desk = self.desk(said(**told), active=False)
            self.assertIsNone(desk.picture())
            self.assertEqual(desk.refused(), who, told)

    def test_no_picture_after_a_no_and_no_question_to_the_model(self):
        desk, brain = FakeDesk(page("Defter", (10, 10, "Dosya"))), FakeBrain("look\n", 'done "x"')
        desk.refusal = "user"
        result = Engine(desk, brain).run("Defter'de dosya menüsünü aç")
        self.assertEqual((result.status, len(brain.prompts)), ("refused", 1))

    def test_password_windows_wait_for_the_user_but_an_open_manager_does_not(self):
        for app in ("org.kde.polkit-kde-authentication-agent-1", "pinentry-qt", "org.kde.kwalletd6"):
            self.assertTrue(asks_the_user(app), app)
        self.assertFalse(asks_the_user("org.keepassxc.KeePassXC", "Kasa"))

    def test_only_the_message_itself_is_the_exception(self):
        self.assertEqual(classify_error_denial_source("PolicyError: Bu adla kurulu uygulama bulamadım."), "tool_limitation")
        self.assertEqual(classify_error_denial_source("PolicyError: Betik açılmaz: kurulu uygulama bulamadım.sh"), "yaver_policy")


class TourTest(unittest.TestCase):
    def test_a_finished_tour_does_not_claim_every_word(self):
        tour = Tour("c", "tanıt", ["A"], now=1, told={1: ["x"]})
        self.assertTrue(tour.open_for("c", "Bu düğme ne?"))
        tour.at -= 200
        self.assertFalse(tour.open_for("c", "Evet, bu olsun"))
        self.assertTrue(tour.open_for("c", "Önceki bölüme dön"))
        tour.over = True
        self.assertFalse(tour.open_for("c", "Önceki bölüme dön"))


class MovingTaskTest(unittest.TestCase):
    """The real controller: the steps go along with the task that changes its provider, never with a new one."""

    def setUp(self):
        import os
        import tempfile
        from pathlib import Path
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtGui import QGuiApplication
        self.app = QGuiApplication.instance() or QGuiApplication([])
        from yaver_linux.controller import Controller
        from yaver_linux.motor.pilot import Left
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.c = c = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
        self.addCleanup(c.close)
        c._authenticated, c._models, c._model = True, [{"id": "m", "default": True}], "m"
        c._turn_id, c._turn_fallback_active = "eski", True
        c._agent.motor_left = Left("eski", "yapılanlar", ("a",), (), True)

    def send(self, text):
        with mock.patch.object(type(self.c), "_deliver_model", lambda *_a, **_k: None), \
             mock.patch.object(type(self.c), "_maybe_return_to_preferred_provider", lambda _s: False):
            self.c.sendMessage(text)
        self.assertNotEqual(self.c._turn_id, "eski")
        return self.c._agent.motor_left.turn == self.c._turn_id

    def test_the_same_task_keeps_its_steps(self):
        self.c._task_moving = "eski", "Forumda ilk konuyu aç"
        self.assertTrue(self.send("Forumda ilk konuyu aç"))

    def test_a_new_message_that_waited_for_a_provider_does_not(self):
        self.assertFalse(self.send("Forumda ilk konuyu aç"))


class QuotaTest(unittest.TestCase):
    def test_the_wall_is_written_to_the_model_that_was_asked(self):
        from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider
        provider = AntigravityAcpProvider()
        self.addCleanup(provider.close)
        provider.requested_model, provider.busy = "gemini-4-hydrogen-medium", True
        provider.quota_wall("Individual quota reached. Resets in 5h0m0s.", "claude-sonnet")
        self.assertEqual(list(provider._model_quota_limits), ["claude-sonnet"])

    def test_the_next_turn_waits_for_what_the_last_one_cost(self):
        from yaver_linux.motor.brain import ResponsesBrain
        provider = types.SimpleNamespace(late_costs=[])
        first = ResponsesBrain(provider, "m")
        first._late.append(threading.Thread())
        self.assertEqual(len(ResponsesBrain(provider, "m")._late), 1)


if __name__ == "__main__":
    unittest.main()

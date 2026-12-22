"""The control engine on a subscription's own connection: a fake Codex app-server and a fake Antigravity ACP."""
import os
import threading
import time
import types
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QObject, Signal

from yaver_linux.motor import host as host_module
from yaver_linux.motor.brain import BrainError
from yaver_linux.motor.engine import Result
from yaver_linux.motor.pilot import Left, left_note, pilot_for
from yaver_linux.motor.program import LineFeed
from yaver_linux.motor.side_brain import SideBrain
from yaver_linux.providers.side_talk import side_talk

APP = QCoreApplication.instance() or QCoreApplication([])


class Cli(QObject):
    """Answers like the real programs do; `script` holds what the model says, one entry per question."""
    delta, completed = Signal(str), Signal(str)

    def __init__(self, script, acp):
        super().__init__()
        self.script, self.acp = list(script), acp
        if not acp:
            self._threads = {}
        self.ready = self.authenticated = True
        self.busy, self.side, self.sequence, self.sent, self.opened, self.leaked = False, None, 0, [], 0, []

    def say(self, data):
        if not self.side.takes(data):
            self.leaked.append(data)

    def _write(self, data):
        self.sent.append(data)
        method, number, params = data.get("method"), data.get("id"), data.get("params") or {}
        if method == "thread/start":
            self.opened += 1
            self.say({"id": number, "result": {"thread": {"id": f"t{self.opened}", "ephemeral": True}, "model": params.get("model")}})
        elif method == "session/new":
            self.opened += 1
            self.say({"id": number, "result": {"sessionId": f"s{self.opened}", "models": {"currentModelId": "other"}}})
        elif method == "session/set_model":
            self.say({"id": number, "result": {}})
        elif method == "turn/start":
            talk, said = params["threadId"], self.script.pop(0)
            self.say({"id": number, "result": {"turn": {"id": "u1"}}})
            self.say({"id": 900, "method": "item/commandExecution/requestApproval", "params": {"threadId": talk}})
            if isinstance(said, dict):
                self.say({"method": "turn/completed", "params": {"threadId": talk, "turn": {"id": "u1", "status": "failed", "error": said}}})
                return
            for part in (p for p in said if p != "…"):
                self.say({"method": "item/agentMessage/delta", "params": {"threadId": talk, "delta": part}})
            if said[-1] != "…":
                self.say({"method": "turn/completed", "params": {"threadId": talk, "turn": {"id": "u1", "status": "completed"}}})
        elif method == "session/prompt":
            talk = params["sessionId"]
            self.say({"id": 901, "method": "session/request_permission", "params": {"sessionId": talk, "options": [{"optionId": "a", "kind": "allow_once"}]}})
            for part in self.script.pop(0):
                self.say({"method": "session/update", "params": {"sessionId": talk, "update": {
                    "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": part}}}})
            self.say({"id": number, "result": {"stopReason": "end_turn"}})


def pump(until, seconds=5):
    end = time.monotonic() + seconds
    while not until() and time.monotonic() < end:
        APP.processEvents()
        time.sleep(.002)
    return until()


def ask(brain, steps=0):
    """The program as the engine gets it, read on another thread as in the application."""
    got, fault = [], []

    def work():
        feed = LineFeed()
        try:
            for part in brain.write("TASK"):
                got.extend(feed.feed(part))
                if steps and len(got) >= steps:
                    return
            got.extend(feed.close())
        except BrainError as exc:
            fault.append(exc.category)
    thread = threading.Thread(target=work)
    thread.start()
    pump(lambda: not thread.is_alive())
    thread.join(1)
    return [str(step) for step in got], fault


class SideBrainTest(unittest.TestCase):
    def test_both_protocols_give_steps_and_refuse_every_tool(self):
        for acp in (False, True):
            cli = Cli([["click ", "3\ncl", "ick 4\n"], ["done \"Bitti.\"\n"]], acp)
            brain = SideBrain(side_talk(cli), "m")
            self.assertEqual(ask(brain), (["click 3", "click 4"], []))
            self.assertEqual(ask(brain), (['done "Bitti."'], []))
            APP.processEvents()
            self.assertEqual(cli.leaked, [])
            talks = {d["params"].get("sessionId") or d["params"].get("threadId") for d in cli.sent if d.get("method") in ("turn/start", "session/prompt")}
            self.assertEqual(len(talks), 2)  # nothing piles up in one conversation
            refused = [d for d in cli.sent if d.get("id") in (900, 901)]
            self.assertEqual(len(refused), 2)
            for answer in refused:
                self.assertTrue("error" in answer or answer["result"]["outcome"]["outcome"] == "cancelled")
            for opening in (d["params"] for d in cli.sent if d.get("method") in ("thread/start", "session/new")):
                self.assertEqual(opening.get("mcpServers", []) + opening.get("dynamicTools", []) + opening.get("environments", []), [])

    def test_the_end_of_the_program_stops_the_model(self):
        cli = Cli([["done \"Tamam.\"\n", "…"]], False)
        self.assertEqual(ask(SideBrain(side_talk(cli), "m"), steps=1)[0], ['done "Tamam."'])
        self.assertTrue(pump(lambda: any(d.get("method") == "turn/interrupt" for d in cli.sent)))

    def test_a_full_quota_is_told_apart(self):
        cli = Cli([{"message": "You've hit your usage limit.", "codexErrorInfo": "usageLimitExceeded"}], False)
        self.assertEqual(ask(SideBrain(side_talk(cli), "m")), ([], ["model_quota"]))
        cli = Cli([["⚠ Individual quota", " reached. Resets in 5h"]], True)
        self.assertEqual(ask(SideBrain(side_talk(cli), "m")), ([], ["model_quota"]))

    def test_stop_and_a_lost_connection_end_the_wait(self):
        cli = Cli([["…"]], False)
        cancel = threading.Event()
        threading.Timer(.2, cancel.set).start()
        started = time.monotonic()
        self.assertEqual(ask(SideBrain(side_talk(cli), "m", cancel)), ([], []))
        self.assertLess(time.monotonic() - started, 1)
        cli = Cli([["…"]], False)
        threading.Timer(.2, setattr, (cli, "ready", False)).start()
        self.assertEqual(ask(SideBrain(side_talk(cli), "m")), ([], ["network"]))

    def test_a_dropped_connection_is_freed_at_once_and_not_by_the_collector(self):
        import gc
        import weakref
        gc.disable()
        self.addCleanup(gc.enable)
        cli = Cli([], False)
        gone, side = weakref.ref(cli), side_talk(cli)
        del cli
        self.assertIsNone(gone())
        self.assertFalse(side.alive)

    def test_a_question_to_a_provider_that_is_gone_gets_an_answer(self):
        for acp in (False, True):
            cli = Cli([], acp)
            talk = cli.side = side_talk(cli)
            talk.tell("x", {})
            del cli
            self.assertIn("error", talk.ask("session/new", {}).get(timeout=1))
            talk.tell("x", {})

    def test_conversations_that_ended_are_not_kept_for_ever(self):
        cli = Cli([], False)
        talk = side_talk(cli)
        talk.listen("open")
        for number in range(500):
            talk.listen(f"t{number}")
            talk.leave(f"t{number}")
        self.assertLess(len(talk._talks), 40)
        self.assertIn("open", talk._talks)
        self.assertTrue(talk.takes({"method": "item/agentMessage/delta", "params": {"threadId": "t499"}}))

    def test_the_chat_keeps_its_own_messages(self):
        cli = Cli([], False)
        side = side_talk(cli)
        self.assertFalse(side.takes({"id": 5, "result": {}}))
        self.assertFalse(side.takes({"method": "item/agentMessage/delta", "params": {"threadId": "chat", "delta": "x"}}))
        self.assertFalse(side.takes({"method": "account/updated", "params": {}}))


class HostTest(unittest.TestCase):
    def fly(self, result, cancelled=False):
        cli, host, went, heard = Cli([], False), host_module.Host(), [], []
        cli.delta.connect(heard.append)
        cli.completed.connect(heard.append)

        class Pilot:
            request = types.SimpleNamespace(conversation_id="c", raw_user_query="Sayfayı aç", user_text="")

            def __call__(self, _provider, _model, cancel, _recorded):
                if cancelled:
                    cancel.wait(2)
                self.result = result
        host.take(cli, Pilot(), "m", lambda: went.append(1))
        self.assertTrue(cli.busy)
        if cancelled:
            self.assertTrue(host.cancel())
        pump(lambda: not cli.busy)
        return heard, went, host

    def test_an_answer_ends_the_turn_and_the_provider_hears_of_it_once(self):
        heard, went, host = self.fly(Result("done", "Açtım."))
        self.assertEqual((heard, went), (["Açtım.", "completed"], []))
        self.assertIn("Sayfayı aç", host.missed("c"))
        self.assertEqual(host.missed("c"), "")

    def test_what_is_left_goes_to_the_provider(self):
        heard, went, host = self.fly(Result("failed", "x"))
        self.assertEqual((heard, went, host.missed("c")), ([], [1], ""))

    def test_a_full_subscription_is_not_asked_again_for_the_same_turn(self):
        walls = []
        Cli.quota_wall = lambda cli, raw, model="": (walls.append(raw), setattr(cli, "busy", False), cli.completed.emit("failed"))
        self.addCleanup(delattr, Cli, "quota_wall")
        heard, went, _host = self.fly(Result("failed", "x", category="model_quota", raw="Resets in 5h"))
        self.assertEqual((heard, went, walls), (["failed"], [], ["Resets in 5h"]))

    def test_the_wall_ends_the_turn_the_way_the_chat_does(self):
        from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider
        from yaver_linux.providers.codex import CodexProvider
        for kind in (AntigravityAcpProvider, CodexProvider):
            provider, ends = kind(), []
            provider.completed.connect(ends.append)
            provider.busy = True
            provider.quota_wall("Individual quota reached. Resets in 5h0m0s.")
            self.assertEqual((ends, provider.busy, provider.failure_category), (["failed"], False, "model_quota"))
            provider.close()

    def test_stop_ends_the_turn_without_an_answer(self):
        heard, went, _host = self.fly(Result("done", "geç kaldı"), cancelled=True)
        self.assertEqual((heard, went), (["interrupted"], []))


class OtherProviderTest(unittest.TestCase):
    def test_the_next_provider_goes_on_only_when_nothing_happened_since(self):
        from yaver_linux.security import Mode
        agent = types.SimpleNamespace(control_engine=lambda: "v2", desktop_backend=types.SimpleNamespace(portal_session=object()), gate_calls=4)
        runtime = types.SimpleNamespace(_agent=agent)
        request = types.SimpleNamespace(mode=Mode.ROOT, first_delivery=False, allow_screen_tools=True, scope="chat", image_urls=(), own_picture=False,
                                        conversation_id="c", turn_id="t1", raw_user_query="Tarayıcıda sayfayı aç", user_text="")
        self.assertIsNone(pilot_for(runtime, request, 1))
        agent.motor_left = Left("t1", "yapılanlar", ("click 1 -> ekran değişti",), ("ret",), True, 4)
        self.assertEqual(pilot_for(runtime, request, 1).left.refusals, ("ret",))
        self.assertEqual(left_note(agent, request), "yapılanlar")
        agent.gate_calls = 5  # another engine did something meanwhile: only it knows what
        self.assertIsNone(pilot_for(runtime, request, 1))
        agent.gate_calls, request.turn_id = 4, "t2"
        self.assertIsNone(pilot_for(runtime, request, 1))
        self.assertEqual(left_note(agent, request), "")


if __name__ == "__main__":
    unittest.main()

import json
import threading
import time
import types
import unittest

from yaver_linux.motor.brain import BrainError, ResponsesBrain
from yaver_linux.motor import brain as brain_module
from yaver_linux.motor.wire import Waiting, Wire, WireClosed


class Line:
    """A connection that takes a while to open and refuses to be used before that."""
    made: list = []

    def __init__(self, *_a, **_k):
        self.open, self.asked = False, 0
        Line.made.append(self)

    def connect(self):
        time.sleep(.08)
        self.open = True

    def request(self, *_a, **_k):
        if not self.open:
            raise ConnectionError("yarım bağlantı")
        self.asked += 1

    def getresponse(self):
        return types.SimpleNamespace(status=200, read=lambda *_: b"")

    def close(self):
        self.open = False


def provider(factory, records):
    events = [{"type": "response.output_text.delta", "delta": "pass"},
              {"type": "response.completed", "response": {"model": "m", "usage": {"x": 1}}}]
    return types.SimpleNamespace(
        watch_connection=lambda _c: None, connection_factory=factory, usage_summary=lambda: {"budget_exceeded": False}, store=types.SimpleNamespace(get=lambda _n: "k"),
        _endpoint=lambda: ("", "", "k"), _sse_events=lambda _r, _c: iter(events), _model_label=lambda m: m,
        _extract_usage=lambda _u, _l: {"input_tokens": 5, "cached_input_tokens": 0, "output_tokens": 1},
        usage_store=types.SimpleNamespace(record=lambda **k: records.append(k) or k))


class BrainTest(unittest.TestCase):
    def setUp(self):
        Line.made = []

    def test_a_request_waits_for_the_connection_that_is_being_opened(self):
        records = []
        brain = ResponsesBrain(provider(Line, records), "gpt-6-luna")
        ahead = threading.Thread(target=brain.warm)
        ahead.start()
        time.sleep(.02)
        self.assertIn("pass", "".join(brain.write("x")))
        ahead.join()
        self.assertEqual([line.asked for line in Line.made], [1])
        self.assertEqual(len(records), 1)

    def test_an_answer_given_up_early_is_counted_as_it_was(self):
        records = []
        brain = ResponsesBrain(provider(Line, records), "gpt-6-luna")
        program = brain.write("x")
        next(program)
        program.close()
        for _ in range(100):
            if records:
                break
            time.sleep(.01)
        self.assertEqual([(r["input_tokens"], r["output_tokens"], r["status"]) for r in records], [(5, 1, "completed")])

    def test_a_stop_while_the_connection_opens_sends_nothing(self):
        records, cancel = [], threading.Event()
        brain = ResponsesBrain(provider(Line, records), "gpt-6-luna", "low", cancel)
        threading.Timer(.03, cancel.set).start()
        self.assertEqual(list(brain.write("x")), [])
        self.assertEqual(([line.asked for line in Line.made if line.asked], records), ([], []))

    def test_what_never_left_is_not_counted_as_spent(self):
        def none(*_a, **_k):
            raise OSError("ağ yok")
        records = []
        with self.assertRaises(BrainError):
            list(ResponsesBrain(provider(none, records), "gpt-6-luna").write("x"))
        self.assertEqual(records, [])


class LimitTest(unittest.TestCase):
    def test_near_the_limit_the_real_cost_of_the_last_answer_counts_first(self):
        spent = []

        def summary():
            return {"budget_exceeded": bool(spent), "remaining_usd": .01}
        p = provider(Line, [])
        p.usage_summary = summary
        brain = ResponsesBrain(p, "m")

        def late():
            time.sleep(.1)
            spent.append(1)
        brain._late = [threading.Thread(target=late)]
        brain._late[0].start()
        with self.assertRaises(BrainError) as caught:
            list(brain.write("x"))
        self.assertEqual(caught.exception.category, "model_quota")


class FakeWire(Wire):
    """The open line without a network: every question is answered from `script`."""
    made: list = []
    status_code, script = 101, []

    def __init__(self, host, path, headers, factory=None):
        self.status, self.sent, self.closed, self.left = self.status_code, [], False, []
        self.sock = types.SimpleNamespace(settimeout=lambda _s: None)
        FakeWire.made.append(self)

    def send(self, message):
        self.sent.append(message)
        self.left = list(FakeWire.script.pop(0))

    def receive(self):
        if not self.left:
            raise WireClosed("kapandı")
        return self.left.pop(0)

    def close(self):
        self.closed = True


TEXT = {"type": "response.output_text.delta", "delta": "pass"}
DONE = {"type": "response.completed", "response": {"model": "m", "usage": {"x": 1}}}


class WireTest(unittest.TestCase):
    def setUp(self):
        Line.made, FakeWire.made, FakeWire.status_code, FakeWire.script = [], [], 101, []
        self.records = []
        service = provider(Line, self.records)
        service._classify_http_error = lambda status, raw: ("model_quota" if status == 429 else "invalid_request", raw.decode())
        self.service = service
        self.brain = ResponsesBrain(service, "gpt-6-luna", line=FakeWire)
        waiting = brain_module.WAITING
        brain_module.WAITING = Waiting(.2)
        self.addCleanup(setattr, brain_module, "WAITING", waiting)

    def test_one_line_serves_the_whole_task(self):
        FakeWire.script = [[TEXT, DONE], [TEXT, DONE]]
        for _ in range(2):
            self.assertIn("pass", "".join(self.brain.write("x")))
        self.assertEqual(([len(w.sent) for w in FakeWire.made], Line.made, len(self.records)), ([2], [], 2))
        self.assertNotIn("stream", FakeWire.made[0].sent[0])

    def test_after_an_answer_given_up_early_the_same_line_goes_on(self):
        FakeWire.script = [[TEXT, TEXT, DONE], [TEXT, DONE]]
        program = self.brain.write("x")
        next(program)
        program.close()
        self.assertIn("pass", "".join(self.brain.write("y")))
        self.assertEqual([len(w.sent) for w in FakeWire.made], [2])
        self.assertEqual([r["status"] for r in self.records], ["completed", "completed"])

    def test_a_service_without_it_is_asked_over_http(self):
        FakeWire.status_code = 404
        self.assertIn("pass", "".join(self.brain.write("x")))
        self.assertEqual((len(FakeWire.made), FakeWire.made[0].closed, len(Line.made)), (1, True, 1))

    def test_a_line_that_was_closed_while_idle_is_opened_again_once(self):
        FakeWire.script = [[TEXT, DONE], [], [TEXT, DONE]]
        list(self.brain.write("x"))
        self.assertIn("pass", "".join(self.brain.write("y")))
        self.assertEqual(len(FakeWire.made), 2)

    def test_an_error_keeps_its_kind(self):
        FakeWire.script = [[{"type": "error", "status": 429, "error": {"code": "insufficient_quota"}}]]
        with self.assertRaises(BrainError) as caught:
            list(self.brain.write("x"))
        self.assertEqual(caught.exception.category, "model_quota")

    def _task(self, early):
        """One whole task with a brain of its own; early: the program ends before the answer does, as with every done."""
        brain = ResponsesBrain(self.service, "gpt-6-luna", line=FakeWire)
        program = brain.write("x")
        if early:
            next(program)
            program.close()
        else:
            list(program)
        brain.leave()
        for thread in brain._late:
            thread.join(2)
        return brain

    def test_the_next_task_goes_on_over_the_same_line(self):
        for early in (False, True):
            FakeWire.made, FakeWire.script = [], [[TEXT, TEXT, DONE], [TEXT, TEXT, DONE]]
            self._task(early)
            self.assertFalse(FakeWire.made[0].closed)
            self._task(early)
            self.assertEqual([len(w.sent) for w in FakeWire.made], [2], early)
            time.sleep(.35)
            self.assertTrue(FakeWire.made[0].closed, "a line nobody needs is closed")

    def test_a_waiting_line_the_service_closed_costs_no_question(self):
        FakeWire.script = [[TEXT, DONE], [], [TEXT, DONE]]
        self._task(False)
        self._task(False)
        self.assertEqual((len(FakeWire.made), FakeWire.made[0].closed, len(self.records)), (2, True, 2))

    def test_another_key_or_a_stop_never_gets_the_old_line(self):
        FakeWire.script = [[TEXT, DONE]] * 2
        self._task(False)
        self.service.store.get = lambda _n: "başka"
        self._task(False)
        self.assertEqual((len(FakeWire.made), FakeWire.made[0].closed), (2, True))
        FakeWire.made, FakeWire.script = [], [[TEXT, DONE]]
        brain = ResponsesBrain(self.service, "gpt-6-luna", line=FakeWire)
        brain_module.WAITING.take("")
        list(brain.write("x"))
        brain.cancel.set()
        brain.leave()
        self.assertTrue(FakeWire.made[0].closed)

    def test_nothing_stays_open_after_the_task(self):
        FakeWire.script = [[TEXT, TEXT, DONE]]
        program = self.brain.write("x")
        next(program)
        self.brain.stop()
        program.close()
        for thread in self.brain._late:
            thread.join(2)
        self.assertTrue(all(w.closed for w in FakeWire.made))


class NumberRuleTest(unittest.TestCase):
    def test_the_decimal_sign_is_that_of_this_computer(self):
        from unittest import mock
        from yaver_linux.motor import brain
        for sign, name in ((",", "comma"), (".", "point")):
            with mock.patch("PySide6.QtCore.QLocale.system", return_value=mock.Mock(decimalPoint=lambda sign=sign: sign)):
                self.assertIn(f"decimal {name}: 12{sign}5", brain._number_rule())


class FrameTest(unittest.TestCase):
    def test_messages_of_every_length_arrive_whole_and_masked(self):
        import io
        for size in (3, 300, 70_000):
            wire, sent = Wire.__new__(Wire), []
            wire.sock = types.SimpleNamespace(sendall=sent.append)
            wire.send({"a": "ş" * size})
            data = bytearray(sent[0])
            at = {126: 4, 127: 10}.get(data[1] & 127, 2)
            self.assertTrue(data[1] & 0x80)
            mask, body = data[at:at + 4], data[at + 4:]
            plain = bytes(b ^ mask[i % 4] for i, b in enumerate(body))
            # The answer comes back in two parts, with a ping between them.
            half = len(plain) // 2
            head = lambda kind, n: bytes([kind]) + (bytes([n]) if n < 126 else bytes([126]) + n.to_bytes(2, "big") if n < 65536 else bytes([127]) + n.to_bytes(8, "big"))  # noqa: E731
            wire._in = io.BytesIO(head(1, half) + plain[:half] + head(0x89, 2) + b"hi" + head(0x80, len(plain) - half) + plain[half:])
            self.assertEqual(wire.receive(), {"a": "ş" * size})
            self.assertEqual(sent[1][0], 0x8A)


if __name__ == "__main__":
    unittest.main()

import json
import threading
import time
import types
import unittest

from yaver_linux.motor.brain import BrainError, ResponsesBrain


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

if __name__ == "__main__":
    unittest.main()

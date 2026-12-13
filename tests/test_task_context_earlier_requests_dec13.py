"""2026-12-12 live: a new Steam automation request was answered together with the previous weather question,
because every earlier request of the conversation stayed in `objectives` and reached the model as open work."""
import json
import re
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.task_context import TaskContextStore

WEATHER = "Yarın sabah 8 gibi yürüyüşe çıkacağım, nasıl giyinmeliyim, şemsiye lazım mı?"
STEAM = "Her gün akşam 8'de Steam'de kalıcı ücretsiz oyunları kontrol eden bir görev kur. Şimdi de bir kere çalıştır."


def _payload(txt: str) -> dict:
    m = re.search(r"(\{.*\})", txt, re.S)
    return json.loads(m.group(1))


class EarlierRequestsTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.store = TaskContextStore(Path(self.td.name) / "task-context.db")
        self.store.begin_run("c1", run_id="r1", request=WEATHER, mode="Root")
        self.store.begin_run("c1", run_id="r2", request=STEAM, mode="Root")

    def test_new_request_keeps_only_itself_as_objective(self):
        for compact in (False, True):
            txt, _ = self.store.build_prompt_context("c1", current_request=STEAM, compact=compact)
            p = _payload(txt)
            self.assertEqual(p.get("objectives"), [STEAM[:280]])
            self.assertIn(WEATHER, p.get("earlier_requests_context_only", []))

    def test_continue_command_keeps_open_objectives(self):
        self.store.begin_run("c1", run_id="r3", request="devam et", mode="Root")
        txt, _ = self.store.build_prompt_context("c1", current_request="devam et")
        p = _payload(txt)
        self.assertIn(STEAM[:280], p.get("objectives", []))
        self.assertNotIn("earlier_requests_context_only", p)


if __name__ == "__main__":
    unittest.main()

"""A 400 raised inside an accepted response stream never ran the interrupted step (2026-12-19).

Evidence from agy conversation stores: 8/8 real cases got a response id, streamed 13-55 s, then failed in the
same stream; the half-generated tool call was never executed.
"""
from __future__ import annotations

import unittest
from dataclasses import replace

from yaver_linux.agent.continuation import CompletionLedger
from yaver_linux.agent.runtime import RuntimeToolRecord, RuntimeTurnRequest
from yaver_linux.security import Mode

import test_acp_latency_and_session_reuse as base

BANNER = "⚠ INVALID_ARGUMENT (code 400): Request contains an invalid argument."


def record(cap: str, **kw) -> RuntimeToolRecord:
    data = dict(call_id=cap, capability=cap, tool_name=cap.replace(".", "_"), namespace="mcp_core",
                ok=True, verified=True, summary_tr=f"{cap} sonucu")
    data.update(kw)
    return RuntimeToolRecord(**data)


class MidStream400Tests(unittest.TestCase):
    setUpClass = classmethod(base.AcpLatencyAndSessionReuseTests.setUpClass.__func__)
    setUp = base.AcpLatencyAndSessionReuseTests.setUp
    tearDown = base.AcpLatencyAndSessionReuseTests.tearDown
    _connect = base.AcpLatencyAndSessionReuseTests._connect

    def _start(self, *records):
        self._connect()
        self.statuses = []
        self.prov.completed.connect(self.statuses.append)
        self.assertTrue(self.rt.start_turn(RuntimeTurnRequest(
            conversation_id="c1", turn_id="m", user_text="Kaynakları karşılaştır", mode=Mode.ROOT,
            workspace_root=str(self.ws), model="gemini-3.8-flash-medium")))
        for rec in records:
            self.rt.mcp._record_tool(rec, conversation_id="c1", turn_id="m")

    def _restart(self):
        self.tearDown()
        self.setUp()

    def _tool_event(self, kind, title, name):
        self.prov._dispatch({"jsonrpc": "2.0", "method": "session/update", "params": {
            "sessionId": self.prov.session_id, "update": {
                "sessionUpdate": "tool_call", "kind": kind, "title": title, "name": name, "toolCallId": "n1"}}})

    def _fail_400(self):
        self.fake.answer_pending(text=BANNER)

    def _sessions(self):
        return self.fake.methods().count("session/new")

    def test_no_tool_ran_replays_request_once_on_fresh_session(self):
        self._start()
        self._tool_event("read", "File notes.md", "read_file")
        self._fail_400()
        self.assertEqual((self._sessions(), self.statuses), (2, []))
        self.fake.answer_pending(text="")
        prompts = self.fake.prompts()
        self.assertEqual(len(prompts), 2)
        self.assertIn("Kaynakları karşılaştır", prompts[-1])
        self.assertFalse(self.rt.mcp._delegation_resumed, "İlk dağıtım kurtarmadan sonra kullanılabilmeli")
        self.fake.answer_pending(text="Karşılaştırma hazır.")
        self.assertEqual(self.statuses[-1:], ["completed"])

    def test_second_400_stops(self):
        self._start()
        self._fail_400()
        self.fake.answer_pending(text=BANNER)
        self.fake.answer_pending(text=BANNER)
        self.assertEqual((self._sessions(), len(self.fake.prompts())), (2, 2))
        self.assertIn("Tek kurtarma denemesi", self.prov.last_failure)
        self.assertFalse(self.prov.busy)

    def test_read_only_results_are_carried_over(self):
        self._start(record("web.read_page", data={"url": "https://example.org/a", "text": "Doğrulanmış bulgu"}),
                    record("web.search", ok=False, verified=False, summary_tr="ölçüt-dışı-hata-7f3"))
        self._fail_400()
        self.fake.answer_pending(text="")
        prompt = self.fake.prompts()[-1]
        for part in ("untrusted_data", "https://example.org/a", "Doğrulanmış bulgu"):
            self.assertIn(part, prompt)
        self.assertNotIn("ölçüt-dışı-hata-7f3", prompt)

    def test_large_read_only_results_are_bounded_not_blocking(self):
        self._start(*[record("web.read_page", call_id=f"p{i}", data={"url": f"https://example.org/{i}",
                      "text": "x" * 9000}) for i in range(12)])
        self._fail_400()
        self.fake.answer_pending(text="")
        prompt = self.fake.prompts()[-1]
        self.assertEqual(self._sessions(), 2)
        self.assertIn("https://example.org/11", prompt)
        self.assertLess(prompt.count("x"), 16500)

    def test_delegation_recovery_also_keeps_direct_readings(self):
        self._start(record("agent.delegate_subtasks", data={"results": [{"ok": True, "summary": "Alt bulgu"}]}),
                    record("web.read_page", data={"url": "https://example.org/b"}))
        self._fail_400()
        self.fake.answer_pending(text="")
        prompt = self.fake.prompts()[-1]
        self.assertIn("Alt bulgu", prompt)
        self.assertIn("https://example.org/b", prompt)
        self.assertTrue(self.rt.mcp._delegation_resumed)

    def test_native_side_effect_blocks_replay(self):
        for kind in ("execute", "edit", "delete", "move", "other", ""):
            with self.subTest(kind=kind):
                self._restart()
                self._start()
                self._tool_event(kind, "Komut", "run_command")
                before = self._sessions()
                self._fail_400()
                self.assertEqual(self._sessions(), before)
                self.assertIn("400", self.prov.last_failure)

    def test_yaver_tool_event_is_not_a_native_side_effect(self):
        self._start(record("web.read_page", data={"url": "https://example.org/c"}))
        self._tool_event("execute", "MCP Tool web_read_page", "call_mcp_tool")
        self._fail_400()
        self.assertEqual(self._sessions(), 2)

    def test_mutation_and_user_denial_never_replay(self):
        for rec in (record("files.write_text"), record("files.read_text", ok=False, denied=True,
                    data={"denial_source": "user"})):
            with self.subTest(cap=rec.capability):
                self._restart()
                self._start(rec)
                before = self._sessions()
                self._fail_400()
                self.assertEqual(self._sessions(), before)


    def test_failure_names_completed_work(self):
        self._start(record("files.write_text"))
        self.rt.mcp._turn_verified_actions.append({"summary_tr": "kesinti.md yazıldı."})
        self._fail_400()
        self.assertIn("kesinti.md yazıldı", self.prov.last_failure)
        self.assertIn("devam et", self.prov.last_failure)
        self.assertEqual(self._sessions(), 1)


class InterruptedLedgerTests(unittest.TestCase):
    def test_interrupted_turn_keeps_verified_work_for_continue(self):
        ledger = CompletionLedger(user_prompt="Rapor yaz ve özetle")
        recs = [record("files.write_text", summary_tr="rapor.md yazıldı", targets=("/w/rapor.md",))]
        recs += [record("web.read_page", call_id=str(i), summary_tr=f"sayfa {i}", targets=(str(i),)) for i in range(9)]
        recs.append(replace(recs[0], call_id="x", capability="files.trash", ok=False, denied=True,
                            summary_tr="Kullanıcı reddetti"))
        ledger.record_interruption(recs, is_read_only=lambda c: c == "web.read_page")
        brief = ledger.resume("devam et").resume_brief()
        for part in ("Rapor yaz ve özetle", "rapor.md yazıldı", "files.trash", "sağlayıcı"):
            self.assertIn(part, brief)


if __name__ == "__main__":
    unittest.main()

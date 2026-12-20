"""Faz 6 Görev 3/11 — araç döngüsü tur/kullanım sınırı kök neden düzeltmesi (modelsiz).

18 Aralık "Forumda konuyu önizle" turu OpenAI API araç döngüsünde 48 tur sınırına
çarpıp yanıtsız "başarısız" bitti; ortak devam mekanizması hiç çalışmadı. Bu testler
genel mimariyi doğrular: sınırda araçsız ara rapor + devam bayrağı, eksik kullanım
bilgisinde tahmini kayıt, eski araç çıktılarının sıkıştırılması, ortak defterin
güvenli devamı, art arda aynı çağrı koruması ve ACP max_turn_requests.
"""
from __future__ import annotations

import json
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtGui import QGuiApplication  # noqa: E402

from yaver_linux.agent.continuation import CompletionLedger  # noqa: E402
from yaver_linux.agent.strategy_monitor import TurnStrategyMonitor  # noqa: E402
from yaver_linux.providers import openai_api  # noqa: E402
from yaver_linux.providers.openai_api import OpenAIProvider  # noqa: E402


def _usage(n=1000):
    return {"response_model": "gpt-6-luna", "input_tokens": n, "cached_input_tokens": 0, "output_tokens": 20}


class _Harness:
    """Drives OpenAIProvider._send_worker with a scripted model; no network, no key."""

    def __init__(self, tmp: Path, *, responses=True, usage_missing_rounds=()):
        self.prov = OpenAIProvider(tmp)
        self.prov.store = SimpleNamespace(get=lambda _k: "sk-test-never-sent")
        self.payloads: list[dict] = []
        self.executed: list[str] = []
        self.finished: list[str] = []
        self.failed: list[tuple[str, str]] = []
        self.chunks: list[str] = []
        self.usage_missing_rounds = set(usage_missing_rounds)
        self.model = "gpt-6-luna" if responses else "gpt-4o-mini"
        self.prov._turnFinished.connect(lambda _g, s: self.finished.append(s))
        self.prov._turnFailed.connect(lambda _g, c, m: self.failed.append((c, m)))
        self.prov._chunkReceived.connect(lambda _g, t: self.chunks.append(t))
        n = {"i": 0}

        def _round(_gen, payload, _key, _ev):
            i = n["i"]
            n["i"] += 1
            snap = json.loads(json.dumps(payload))
            self.payloads.append(snap)
            usage = None if i in self.usage_missing_rounds else _usage(1000 + i)
            if payload.get("tool_choice") == "none":
                text = "Ara rapor: forum taslağı hazırlandı ve önizleme açıldı; kalan: görsellerin doğrulanması."
                return (text, [], "stop", usage, []) if responses else (text, [], "stop", usage)
            call = {"id": f"call-{i}", "function": {"name": "browser_screenshot", "arguments": json.dumps({"n": i})}}
            return ("", [call], "tool_calls", usage, []) if responses else ("", [call], "tool_calls", usage)

        if responses:
            self.prov._responses_round = _round
        else:
            self.prov._completion_round = _round

    def handler(self, name, args):
        self.executed.append(f"{name}:{args.get('n')}")
        return {"content": [{"type": "text", "text": "x" * 2000 + f" sonuç {args.get('n')}"}]}

    def run(self):
        messages = [{"role": "system", "content": "sistem"}, {"role": "user", "content": "Forumda konuyu önizle"}]
        tools = [{"type": "function", "function": {"name": "browser_screenshot", "parameters": {"type": "object"}}}]
        self.prov._send_worker(1, self.model, messages, threading.Event(), "low", tools, self.handler)


class OpenAIToolLoopBudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QGuiApplication.instance() or QGuiApplication([])

    def _run(self, **kw):
        td = TemporaryDirectory(prefix="yaver-toolloop-")
        self.addCleanup(td.cleanup)
        h = _Harness(Path(td.name), **kw)
        h.run()
        return h

    def test_round_limit_ends_with_tool_free_report_not_failure(self):
        with mock.patch.object(openai_api, "_MAX_TOOL_ROUNDS", 4):
            h = self._run()
        self.assertEqual(h.failed, [], h.failed)
        self.assertEqual(h.finished, ["completed"])
        self.assertTrue(h.prov.tool_budget_exhausted)
        # Exactly the budgeted rounds ran tools; the limit request itself could not call tools.
        self.assertEqual(len(h.executed), 4)
        last = h.payloads[-1]
        self.assertEqual(last.get("tool_choice"), "none")
        self.assertIn("tools", last, "tool list stays for the prompt-cache prefix")
        note = json.dumps(last["input"][-1], ensure_ascii=False)
        self.assertIn("araç turu sınırına ulaşıldı", note)
        # Every function_call in the final input has its output (no dangling call), and only N+1 requests ran.
        calls = {it["call_id"] for it in last["input"] if it.get("type") == "function_call"}
        outs = {it["call_id"] for it in last["input"] if it.get("type") == "function_call_output"}
        self.assertEqual(calls, outs)
        self.assertEqual(len(h.payloads), 5)

    def test_round_limit_chat_completions_path(self):
        with mock.patch.object(openai_api, "_MAX_TOOL_ROUNDS", 3):
            h = self._run(responses=False)
        self.assertEqual(h.failed, [])
        self.assertEqual(h.finished, ["completed"])
        self.assertEqual(h.payloads[-1].get("tool_choice"), "none")
        self.assertEqual(h.payloads[-1]["messages"][-1]["role"], "user")

    def test_flag_resets_on_next_normal_turn(self):
        td = TemporaryDirectory(prefix="yaver-toolloop-")
        self.addCleanup(td.cleanup)
        with mock.patch.object(openai_api, "_MAX_TOOL_ROUNDS", 2):
            h = _Harness(Path(td.name))
            h.run()
        self.assertTrue(h.prov.tool_budget_exhausted)
        h.prov._responses_round = lambda *_a: ("Tamam.", [], "stop", _usage(), [])
        h.run()
        self.assertFalse(h.prov.tool_budget_exhausted)

    def test_missing_usage_is_estimated_not_fatal(self):
        with mock.patch.object(openai_api, "_MAX_TOOL_ROUNDS", 3):
            h = self._run(usage_missing_rounds={1})
        self.assertEqual(h.failed, [])
        self.assertEqual(h.finished, ["completed"])
        summary = h.prov.usage_summary()
        # Every model call (3 tool rounds + 1 wrap-up) is accounted, the estimated one included.
        self.assertEqual(int(summary["calls"]), 4)

    def test_old_tool_outputs_are_compacted_periodically(self):
        with mock.patch.object(openai_api, "_MAX_TOOL_ROUNDS", 20), \
                mock.patch.object(openai_api, "_COMPACT_EVERY_ROUNDS", 6), \
                mock.patch.object(openai_api, "_KEEP_RECENT_TOOL_OUTPUTS", 3):
            h = self._run()
        outs = [it for it in h.payloads[-1]["input"] if it.get("type") == "function_call_output"]
        self.assertGreaterEqual(len(outs), 18)
        short = [o for o in outs if "kısaltıldı" in o["output"]]
        self.assertTrue(short, "older outputs are compacted")
        for o in outs[-3:]:
            self.assertNotIn("kısaltıldı", o["output"])
        # The head (verified result context) is preserved and pairing with calls is intact.
        self.assertTrue(all(o["output"].startswith("x") for o in short))
        ids = {it["call_id"] for it in h.payloads[-1]["input"] if it.get("type") == "function_call"}
        self.assertEqual(ids, {o["call_id"] for o in outs})
        # Compaction is stepwise (prompt-cache friendly): between two compaction rounds the prefix is unchanged.
        a, b = h.payloads[7]["input"], h.payloads[8]["input"]
        self.assertEqual(a, b[: len(a)])


class _Rec(SimpleNamespace):
    pass


def _rec(cap, summary, *, ok=True, verified=True, data=None):
    return _Rec(capability=cap, summary_tr=summary, ok=ok, verified=verified, denied=False, data=data or {},
                params={}, not_executed=False)


class LedgerToolBudgetContinuationTests(unittest.TestCase):
    def test_tool_budget_stop_continues_with_preserved_context(self):
        led = CompletionLedger(user_prompt="Forumda konuyu önizle ve görselleri doğrula")
        recs = [_rec("files.write_text", "Konu taslağı yazıldı: konu.html"),
                _rec("browser.open_local_preview", "Önizleme açıldı")]
        dec = led.evaluate("Ara rapor: taslak hazır.", recs, tool_budget_stop=True)
        self.assertTrue(dec.should_continue, dec.reason)
        self.assertIn("araç turu sınırında", dec.continuation_prompt)
        self.assertIn("Forumda konuyu önizle", dec.continuation_prompt)
        self.assertIn("Konu taslağı yazıldı", dec.continuation_prompt)
        self.assertIn("TEKRARLAMA", dec.continuation_prompt.upper())
        # The previous section's own report travels with the prompt (stateless providers have no history).
        self.assertIn("Ara rapor: taslak hazır.", dec.continuation_prompt)

    def test_tool_budget_stop_with_fully_completed_plan_needs_no_extra_round(self):
        led = CompletionLedger(user_prompt="Forumda konuyu önizle")
        recs = [_rec("files.write_text", "Konu taslağı yazıldı: konu.html")]
        plan = [{"step": "Taslağı yaz", "status": "completed"}, {"step": "Önizle", "status": "completed"}]
        dec = led.evaluate("Tüm adımlar tamamlandı.", recs, plan_items=plan, tool_budget_stop=True)
        self.assertFalse(dec.should_continue)
        self.assertEqual(dec.reason, "complete")

    def test_tool_budget_stop_with_pending_plan_continues(self):
        led = CompletionLedger(user_prompt="Forumda konuyu önizle")
        recs = [_rec("files.write_text", "Konu taslağı yazıldı: konu.html")]
        plan = [{"step": "Taslağı yaz", "status": "completed"}, {"step": "Önizle", "status": "pending"}]
        dec = led.evaluate("Ara rapor.", recs, plan_items=plan, tool_budget_stop=True)
        self.assertTrue(dec.should_continue)

    def test_no_tool_budget_flag_keeps_old_completion(self):
        led = CompletionLedger(user_prompt="Forumda konuyu önizle")
        recs = [_rec("files.write_text", "Konu taslağı yazıldı: konu.html")]
        dec = led.evaluate("Konu hazır ve önizlendi.", recs)
        self.assertFalse(dec.should_continue)
        self.assertEqual(dec.reason, "complete")

    def test_repeated_budget_stops_without_progress_end_bounded(self):
        led = CompletionLedger(user_prompt="Forumda konuyu önizle")
        recs = [_rec("files.write_text", "Konu taslağı yazıldı: konu.html")]
        decisions = []
        for _ in range(10):
            recs = recs + [_rec("browser.screenshot", "Ekran görüntüsü")]  # observation only, no progress
            d = led.evaluate("Ara rapor.", recs, tool_budget_stop=True)
            decisions.append(d)
            if not d.should_continue:
                break
        self.assertFalse(decisions[-1].should_continue)
        self.assertLessEqual(len(decisions), 4)
        self.assertIn(decisions[-1].reason, {"stagnated", "budget_exhausted", "no_new_action"})

    def test_hard_blocker_is_not_overridden_by_budget_flag(self):
        led = CompletionLedger(user_prompt="Forumda konuyu önizle")
        recs = [_rec("browser.navigate", "Sayfa açıldı")]
        dec = led.evaluate("Devam için CAPTCHA doğrulaması gerekiyor; kullanıcının çözmesi lazım.", recs,
                           tool_budget_stop=True)
        self.assertFalse(dec.should_continue)


class ConsecutiveIdenticalCallGuardTests(unittest.TestCase):
    def test_third_identical_consecutive_call_is_not_executed(self):
        m = TurnStrategyMonitor()
        for _ in range(2):
            self.assertIsNone(m.preflight("web.read_page", {"url": "u"}, arguments_digest="d1", read_only=True))
        blocked = m.preflight("web.read_page", {"url": "u"}, arguments_digest="d1", read_only=True)
        self.assertIsNotNone(blocked)
        self.assertTrue(blocked["not_executed"])
        self.assertIn("art arda", blocked["error"])

    def test_different_call_in_between_resets_chain(self):
        m = TurnStrategyMonitor()
        for dig in ("d1", "d1", "d2", "d1", "d1"):
            self.assertIsNone(m.preflight("web.read_page", {}, arguments_digest=dig, read_only=True))

    def test_waiting_and_scrolling_are_exempt(self):
        m = TurnStrategyMonitor()
        for _ in range(5):
            self.assertIsNone(m.preflight("browser.wait_for", {}, arguments_digest="w", read_only=True))
            m2 = None
        for _ in range(5):
            res = m.preflight("desktop.scroll", {"dy": 3}, arguments_digest="s", read_only=False)
            # Physical inputs keep their own effect-based breaker (not this chain guard).
            self.assertTrue(res is None or "art arda" not in str(res.get("error")))
        self.assertIsNone(m2)

    def test_reset_clears_chain(self):
        m = TurnStrategyMonitor()
        m.preflight("files.read_text", {}, arguments_digest="r", read_only=True)
        m.preflight("files.read_text", {}, arguments_digest="r", read_only=True)
        m.reset()
        self.assertIsNone(m.preflight("files.read_text", {}, arguments_digest="r", read_only=True))


class AcpMaxTurnRequestsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QGuiApplication.instance() or QGuiApplication([])

    def _provider(self):
        from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider
        prov = AntigravityAcpProvider()
        prov.ready = prov.authenticated = prov.busy = True
        prov.session_id = "sid-1"
        prov.configured_model = "gemini-4-hydrogen-medium"
        self.deltas, self.completed, self.errors = [], [], []
        prov.delta.connect(self.deltas.append)
        prov.completed.connect(self.completed.append)
        prov.error.connect(self.errors.append)
        self.addCleanup(prov.close)
        return prov

    @staticmethod
    def _chunk(text):
        return {"jsonrpc": "2.0", "method": "session/update",
                "params": {"sessionId": "sid-1", "update": {"sessionUpdate": "agent_message_chunk",
                                                             "content": {"type": "text", "text": text}}}}

    def test_max_turn_requests_with_text_completes_resumable(self):
        prov = self._provider()
        prov._dispatch(self._chunk("Taslak yazıldı, önizleme açıldı."))
        prov._prompt_completed({"stopReason": "max_turn_requests"})
        self.assertEqual(self.errors, [])
        self.assertEqual(self.completed, ["completed"])
        self.assertTrue(prov.tool_budget_exhausted)

    def test_max_turn_requests_without_text_still_resumable(self):
        prov = self._provider()
        prov._prompt_completed({"stopReason": "max_turn_requests"})
        self.assertEqual(self.errors, [])
        self.assertEqual(self.completed, ["completed"])
        self.assertTrue(any("sınır" in d for d in self.deltas))

    def test_other_stop_reasons_still_fail(self):
        prov = self._provider()
        prov._dispatch(self._chunk("yarım"))
        prov._prompt_completed({"stopReason": "refusal"})
        self.assertNotIn("completed", self.completed)
        self.assertFalse(getattr(prov, "tool_budget_exhausted", False))


if __name__ == "__main__":
    unittest.main()

"""Subscriptions are always used before the paid API, and the paid API is left as soon as any subscription renews.

Offscreen real Controller with a temporary profile; no provider request leaves the process."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QGuiApplication

from yaver_linux.providers.fallback import FallbackContext, choose_fallback


def _ctx(**over):
    base = dict(
        enabled=True, order=["openai_api", "codex", "antigravity_acp"], allow_paid_api=True,
        current_provider="codex", tried_providers=set(), mutating_actions=[], manual_disconnect={},
        codex_available=True, codex_provider=SimpleNamespace(failure_category="", _rate_limits={}),
        acp_available=True, acp_provider=SimpleNamespace(_agy_quota_buckets={}, _model_quota_limits={}),
        acp_models=[{"id": "gemini-4-hydrogen-medium"}], openai_api_configured=True,
        openai_api_provider=SimpleNamespace(usage_summary=lambda: {"budget_exceeded": False, "budget_usd": 5.0}),
        openai_api_model="gpt-5-mini", now=1000.0)
    base.update(over)
    return FallbackContext(**base)


class PaidApiIsLastTests(unittest.TestCase):
    def test_saved_order_cannot_put_the_paid_api_before_a_subscription(self):
        self.assertEqual(choose_fallback(_ctx()).target_provider, "antigravity_acp")

    def test_paid_api_is_used_once_every_subscription_is_exhausted(self):
        acp = SimpleNamespace(_agy_quota_buckets={"gemini-5h": {"remaining_pct": 0, "reset_ts": 5000.0}},
                              _model_quota_limits={})
        self.assertEqual(choose_fallback(_ctx(acp_provider=acp)).target_provider, "openai_api")

    def test_spending_limit_still_blocks_the_paid_api(self):
        acp = SimpleNamespace(_agy_quota_buckets={"gemini-5h": {"remaining_pct": 0, "reset_ts": 5000.0}},
                              _model_quota_limits={})
        api = SimpleNamespace(usage_summary=lambda: {"budget_exceeded": True, "budget_usd": 5.0})
        self.assertFalse(choose_fallback(_ctx(acp_provider=acp, openai_api_provider=api)).should_fallback)


class LeavePaidApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QGuiApplication.instance() or QGuiApplication([])

    def _controller(self):
        from yaver_linux.controller import Controller
        td = tempfile.TemporaryDirectory(prefix="yaver-abonelik-")
        self.addCleanup(td.cleanup)
        d = Path(td.name)
        c = Controller(d / "rt", auto_connect=False, memory_directory=d / "mem")
        self.addCleanup(c.close)
        c.preferences.set(chatProvider="codex", autoFallbackEnabled=True, openaiApiConfigured=True)
        c.setChatProvider("codex")
        for prov in (c.codex_provider, c.acp_provider, c.openai_provider):
            prov.send = lambda *a, **k: None
        return c

    def _on_paid_api(self, c, codex_reset, acp_reset):
        now = time.time()
        c._quota_ledger.mark_exhausted("codex", reset_ts=now + codex_reset, message_tr="Codex kotası tükendi.")
        c._quota_ledger.mark_exhausted("antigravity_acp", scope="account", reset_ts=now + acp_reset,
                                       message_tr="Google AI Pro kota sınırında.")
        c._preferred_provider_before_fallback = ("codex", "")
        c._fallback_return_after = now + codex_reset
        c._turn_fallback_active = False
        c.setChatProvider("openai_api", preserve_conversation=True, automatic=True)
        self.assertEqual(c._chat_provider, "openai_api")

    def test_second_hop_keeps_the_preferred_providers_own_reset_time(self):
        c = self._controller()
        now = time.time()
        c._quota_ledger.mark_exhausted("codex", reset_ts=now + 900, message_tr="Codex kotası tükendi.")
        c._quota_ledger.mark_exhausted("antigravity_acp", scope="account", reset_ts=now + 5 * 86400,
                                       message_tr="Google AI Pro kota sınırında.")
        c._preferred_provider_before_fallback = ("codex", "")
        c._fallback_return_after = now + 900
        c.setChatProvider("antigravity_acp", preserve_conversation=True, automatic=True)
        api = SimpleNamespace(should_fallback=True, target_provider="openai_api", target_model="", skipped={})
        c._quota_fallback_choice = lambda *_a: setattr(c, "_last_fallback_decision", api) or api
        self.assertIs(c._preroute_exhausted_provider(), True)
        self.assertEqual(c._chat_provider, "openai_api")
        self.assertLess(c._fallback_return_after, now + 1000, "Gemini's later reset must not hold back Codex")

    def test_paid_api_is_left_for_another_renewed_subscription(self):
        c = self._controller()
        self._on_paid_api(c, codex_reset=5 * 86400, acp_reset=3600)
        self.assertFalse(c._maybe_return_to_preferred_provider(), "both subscriptions are still exhausted")
        c._quota_ledger.clear("antigravity_acp")
        self.assertTrue(c._maybe_return_to_preferred_provider())
        self.assertEqual(c._chat_provider, "antigravity_acp")
        self.assertEqual(c._preferred_provider_before_fallback[0], "codex", "the owner's own choice is still the goal")
        # Codex renews later: from the interim subscription back to the preferred one.
        c._quota_ledger.clear("codex")
        c._fallback_return_after = 0.0
        self.assertTrue(c._maybe_return_to_preferred_provider())
        self.assertEqual(c._chat_provider, "codex")
        self.assertIsNone(c._preferred_provider_before_fallback)

    def test_disconnected_subscription_is_not_woken_to_leave_the_paid_api(self):
        c = self._controller()
        self._on_paid_api(c, codex_reset=5 * 86400, acp_reset=3600)
        c._quota_ledger.clear("antigravity_acp")
        c.preferences.set(manualDisconnect={"antigravity_acp": True})
        self.assertFalse(c._maybe_return_to_preferred_provider())
        self.assertEqual(c._chat_provider, "openai_api")

    def _probed(self, c, answer, age=7 * 3600):
        """The wall was recorded `age` seconds ago; the subscription answers the tiny question with `answer`."""
        import yaver_linux.controller as controller
        from yaver_linux.providers import quota_probe
        self._on_paid_api(c, codex_reset=5 * 86400, acp_reset=5 * 86400)
        c._quota_ledger._locked_update(lambda e: [v.update(recorded_at=time.time() - age) for v in e.values()] and None)
        asked = []

        class Brain:
            def __init__(self, _talk, model, _cancel):
                self.model = model

            def write(self, text):
                asked.append((self.model, text))
                if isinstance(answer, Exception) or (answer == "leaks" and len(asked) == 3):
                    raise RuntimeError("quota")
                yield answer
        c.acp_provider.connect_service = lambda: (setattr(c.acp_provider, "ready", True), setattr(c.acp_provider, "authenticated", True))
        old = controller.check_agy_availability
        controller.check_agy_availability = lambda *a, **k: (True, "")
        self.addCleanup(setattr, controller, "check_agy_availability", old)
        c._quota_probe = quota_probe.QuotaProbe(c.acp_provider, c, brain=Brain)
        c._quota_probe.finished.connect(c._subscription_probed)
        c._probe_subscription()
        until = time.monotonic() + 5
        while c._quota_probe.running and time.monotonic() < until:
            self._app.processEvents()
            time.sleep(.01)
        return asked

    def test_a_wall_that_fell_early_is_noticed_between_tasks(self):
        c = self._controller()
        asked = self._probed(c, 'done "ok"')
        self.assertEqual(len(asked), 5)
        self.assertFalse(c.acp_provider.ready, "opened only for the question")
        self.assertTrue(c._maybe_return_to_preferred_provider())
        self.assertEqual(c._chat_provider, "antigravity_acp")

    def test_a_connection_left_from_the_question_is_opened_anew_for_the_chat(self):
        c = self._controller()
        self._on_paid_api(c, codex_reset=5 * 86400, acp_reset=5 * 86400)
        closed = []
        c.acp_provider.stage, c.acp_provider.ready = "server", True
        close = c.acp_provider.close
        c.acp_provider.close = lambda: (closed.append(1), close())
        c.setChatProvider("antigravity_acp", preserve_conversation=True, automatic=True)
        self.assertTrue(closed, "a ready provider sends no news, so the waiting question would hang")

    def test_a_wall_that_stands_costs_one_question_and_changes_nothing(self):
        c = self._controller()
        self.assertEqual(len(self._probed(c, RuntimeError("quota"))), 1)
        self.assertFalse(c._maybe_return_to_preferred_provider())
        c._probe_subscription()
        self.assertFalse(c._quota_probe.running, "not asked again for hours")

    def test_a_full_quota_that_lets_single_questions_through_is_still_full(self):
        c = self._controller()
        self.assertEqual(len(self._probed(c, "leaks")), 3)
        self.assertFalse(c._maybe_return_to_preferred_provider())

    def test_a_fresh_wall_is_believed(self):
        self.assertEqual(self._probed(self._controller(), 'done "ok"', age=60), [])


if __name__ == "__main__":
    unittest.main()

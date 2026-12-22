import tempfile
import time
import unittest
from types import SimpleNamespace

from yaver_linux.preferences import Preferences
from yaver_linux.providers.fallback import (
    DEFAULT_ACP_FALLBACK_MODEL,
    DEFAULT_FALLBACK_ORDER,
    FallbackContext,
    can_return_to_preferred,
    choose_fallback,
    normalize_fallback_order,
)


def _ctx(**overrides):
    now = overrides.pop("now", 1000.0)
    base = dict(
        enabled=True,
        order=list(DEFAULT_FALLBACK_ORDER),
        allow_paid_api=False,
        current_provider="codex",
        tried_providers=set(),
        mutating_actions=[],
        manual_disconnect={},
        codex_available=True,
        codex_provider=SimpleNamespace(failure_category="", _rate_limits={}),
        acp_available=True,
        acp_provider=SimpleNamespace(quota_left=lambda: {}, _model_quota_limits={}),
        acp_models=[{"id": "gemini-4-hydrogen-medium"}, {"id": "claude-opus-4-6-thinking"}],
        openai_api_configured=True,
        openai_api_provider=SimpleNamespace(usage_summary=lambda: {"budget_exceeded": False, "budget_usd": 4.84}),
        openai_api_model="gpt-5-mini",
        now=now,
    )
    base.update(overrides)
    return FallbackContext(**base)


class ProviderFallbackTests(unittest.TestCase):
    def test_preferences_default_off_and_order_validation(self):
        with tempfile.TemporaryDirectory() as td:
            prefs = Preferences(td)
            self.assertFalse(prefs.values["autoFallbackEnabled"])
            self.assertFalse(prefs.values["autoFallbackAllowPaidApi"])
            self.assertEqual(prefs.values["autoFallbackOrder"], ["codex", "antigravity_acp", "openai_api"])
            prefs.set(autoFallbackOrder=["antigravity_acp", "invalid", "codex"])
            self.assertEqual(prefs.values["autoFallbackOrder"], ["antigravity_acp", "codex", "openai_api"])
            self.assertEqual(normalize_fallback_order(None), ["codex", "antigravity_acp", "openai_api"])

    def test_disabled_by_default_never_switches(self):
        decision = choose_fallback(_ctx(enabled=False))
        self.assertFalse(decision.should_fallback)
        self.assertEqual(decision.target_provider, "")

    def test_codex_falls_back_to_gemini_4_hydrogen_then_authorized_paid_api(self):
        # Step 1: Codex quota hit -> Gemini 4 Hydrogen
        d1 = choose_fallback(_ctx(current_provider="codex"))
        self.assertTrue(d1.should_fallback)
        self.assertEqual(d1.target_provider, "antigravity_acp")
        self.assertEqual(d1.target_model, DEFAULT_ACP_FALLBACK_MODEL)

        # Step 2: Gemini also exhausted, paid API consent OFF -> blocked!
        d2 = choose_fallback(
            _ctx(
                current_provider="antigravity_acp",
                tried_providers={"codex"},
                allow_paid_api=False,
            )
        )
        self.assertFalse(d2.should_fallback)
        self.assertIn("openai_api", d2.skipped)

        # Step 3: Paid API consent ON + budget available -> selects openai_api
        d3 = choose_fallback(
            _ctx(
                current_provider="antigravity_acp",
                tried_providers={"codex"},
                allow_paid_api=True,
            )
        )
        self.assertTrue(d3.should_fallback)
        self.assertEqual(d3.target_provider, "openai_api")

        # Step 4: Paid API spending limit exceeded -> blocked!
        d4 = choose_fallback(
            _ctx(
                current_provider="antigravity_acp",
                tried_providers={"codex"},
                allow_paid_api=True,
                openai_api_provider=SimpleNamespace(usage_summary=lambda: {"budget_exceeded": True, "budget_usd": 2.0}),
            )
        )
        self.assertFalse(d4.should_fallback)
        self.assertIn("harcama sınırı", d4.skipped["openai_api"])

    def test_respects_actual_quota_groups_gemini_vs_3p(self):
        # Claude (3p-5h) exhausted, Gemini (gemini-5h) still 80% -> Gemini 4 Hydrogen IS eligible!
        acp_3p_only_empty = SimpleNamespace(
            quota_left=lambda: {
                "3p-5h": {"remaining_pct": 0, "reset_ts": 5000.0},
                "gemini-5h": {"remaining_pct": 80, "reset_ts": 5000.0},
            },
            _model_quota_limits={},
        )
        d_ok = choose_fallback(_ctx(current_provider="codex", acp_provider=acp_3p_only_empty, now=1000.0))
        self.assertTrue(d_ok.should_fallback)
        self.assertEqual(d_ok.target_provider, "antigravity_acp")

        # Gemini (gemini-5h) exhausted -> skips antigravity_acp!
        acp_gemini_empty = SimpleNamespace(
            quota_left=lambda: {
                "gemini-5h": {"remaining_pct": 0, "reset_ts": 5000.0},
                "3p-5h": {"remaining_pct": 90, "reset_ts": 5000.0},
            },
            _model_quota_limits={},
        )
        d_skip = choose_fallback(_ctx(current_provider="codex", acp_provider=acp_gemini_empty, allow_paid_api=False, now=1000.0))
        self.assertFalse(d_skip.should_fallback)
        self.assertIn("gemini-5h", d_skip.skipped["antigravity_acp"])

    def test_prevents_duplicate_mutating_actions(self):
        decision = choose_fallback(_ctx(current_provider="codex", mutating_actions=["files.write_file"]))
        self.assertFalse(decision.should_fallback)
        self.assertTrue(decision.blocked_by_mutation)

    def test_return_to_preferred_provider_when_quota_recovers(self):
        codex_exhausted = SimpleNamespace(
            failure_category="",
            _rate_limits={"primary": {"usedPercent": 100, "resetsAt": 2000.0}},
        )
        ok_before, _ = can_return_to_preferred(
            "codex",
            manual_disconnect={},
            codex_available=True,
            codex_provider=codex_exhausted,
            acp_available=True,
            acp_provider=None,
            now=1500.0,
        )
        self.assertFalse(ok_before)

        ok_after, _ = can_return_to_preferred(
            "codex",
            manual_disconnect={},
            codex_available=True,
            codex_provider=codex_exhausted,
            acp_available=True,
            acp_provider=None,
            now=2500.0,
        )
        self.assertTrue(ok_after)


if __name__ == "__main__":
    unittest.main()

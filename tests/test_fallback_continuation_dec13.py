"""A quota cut in the middle of a task continues on the next provider without repeating completed actions.

Root cause (2026-12-13, live THT forum task): Gemini hit its quota after the turn had clicked, scrolled and typed
in the forum editor. The fallback guard then refused any provider switch ("tekrarlanan işlem koruması"), so the
task stopped although Codex and the budgeted OpenAI API were allowed. The guard exists to prevent *replaying* the
turn; continuing with an explicit record of the completed actions and an observe-first instruction does not replay.
"""
import unittest
from types import SimpleNamespace

from yaver_linux.providers.fallback import FallbackContext, build_handoff_context, choose_fallback


def _ctx(**kw):
    base = dict(
        enabled=True, order=["codex", "antigravity_acp", "openai_api"], allow_paid_api=True,
        current_provider="antigravity_acp", tried_providers=set(), mutating_actions=["desktop.click"],
        manual_disconnect={}, codex_available=True,
        codex_provider=SimpleNamespace(authenticated=True, ready=True, _quota_reset_at=0.0, rate_limit_reached=False),
        acp_available=True, acp_provider=SimpleNamespace(), acp_models=[], openai_api_configured=True,
        openai_api_provider=SimpleNamespace(), openai_api_model="gpt-6-luna",
    )
    base.update(kw)
    return FallbackContext(**base)


class ContinuationDecisionTests(unittest.TestCase):
    def test_default_still_blocks_replay_after_mutation(self):
        d = choose_fallback(_ctx())
        self.assertFalse(d.should_fallback)
        self.assertTrue(d.blocked_by_mutation)

    def test_continuation_switches_and_marks_it(self):
        d = choose_fallback(_ctx(allow_continuation=True))
        self.assertTrue(d.should_fallback, d.reason)
        self.assertTrue(d.continuation)
        self.assertNotEqual(d.target_provider, "antigravity_acp")

    def test_no_mutation_is_a_plain_replay(self):
        d = choose_fallback(_ctx(allow_continuation=True, mutating_actions=[]))
        self.assertTrue(d.should_fallback)
        self.assertFalse(d.continuation)

    def test_tried_providers_prevent_a_loop(self):
        d = choose_fallback(_ctx(allow_continuation=True, tried_providers={"codex", "openai_api"}))
        self.assertFalse(d.should_fallback)


class HandoffContextTests(unittest.TestCase):
    def _rec(self, cap, ok, summary):
        return SimpleNamespace(capability=cap, ok=ok, summary_tr=summary)

    def test_lists_completed_actions_and_forbids_repeating(self):
        recs = [self._rec("desktop.open_url", True, "THT yeni konu sayfası açıldı."),
                self._rec("desktop.type_text", True, "Rehber metni editöre yazıldı (8.000 karakter)."),
                self._rec("desktop.click", False, "Önizleme düğmesi bulunamadı.")]
        text = build_handoff_context(recs, ["desktop.open_url", "desktop.type_text", "desktop.click"])
        self.assertIn("desktop.type_text", text)
        self.assertIn("Rehber metni editöre yazıldı", text)
        self.assertIn("başarısız", text)
        self.assertIn("tekrarlama", text.casefold())
        self.assertIn("gözlem", text.casefold())

    def test_is_bounded(self):
        recs = [self._rec(f"desktop.click", True, "x" * 500) for _ in range(200)]
        self.assertLess(len(build_handoff_context(recs, ["desktop.click"])), 6000)



class ControllerContinuationTests(unittest.TestCase):
    def setUp(self):
        import os
        import tempfile
        from pathlib import Path
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtGui import QGuiApplication
        self.app = QCoreApplication.instance() or QGuiApplication([])
        from yaver_linux.controller import Controller
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.ctrl = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
        self.ctrl.preferences.set(chatProvider="antigravity_acp", autoFallbackEnabled=True,
                                  autoFallbackAllowPaidApi=False)
        self.ctrl.setChatProvider("antigravity_acp", preserve_conversation=True, automatic=True)
        c = self.ctrl
        c._messages = [{"role": "user", "text": "THT taslağını bitir"}, {"role": "assistant", "text": ""}]
        c._assistant_index = 1
        c._busy = True
        c._turn_id = "t1"
        c._turn_requested_provider = "t1"
        c._turn_query = "THT taslağını bitir"
        c._turn_mutating_actions = ["desktop.type_text", "desktop.click"]

    def tearDown(self):
        self.ctrl.close()
        self.tmp.cleanup()

    def test_quota_after_mutation_switches_with_a_handoff_record(self):
        from unittest.mock import patch
        c = self.ctrl
        rec = SimpleNamespace(capability="desktop.type_text", ok=True, summary_tr="Rehber editöre yazıldı.")
        c._runtime = SimpleNamespace(turn_records=[rec], pending_approvals=[])
        with patch("shutil.which", return_value="/usr/bin/codex"), \
                patch("yaver_linux.providers.fallback.is_codex_quota_exhausted", return_value=(False, "")), \
                patch.object(type(c), "_resume_fallback_turn"):
            switched = c._try_auto_fallback("model_quota", "kota")
        self.assertTrue(switched)
        self.assertEqual(c._chat_provider, "codex")
        self.assertIn("Rehber editöre yazıldı", c._fallback_handoff_context)
        self.assertIn("tekrarlama", c._fallback_handoff_context)


if __name__ == "__main__":
    unittest.main()

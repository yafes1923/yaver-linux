"""Autonomous verification rounds (2026-12-12) never erase the answer already on screen.

Seen in the real GUI: a full multi-section report vanished when round 1/4 started and was replaced by a
one-paragraph correction ("Ev dizini raporunu düzelttim…"), so the final message lost the report.
"""
import unittest

from yaver_linux.agent.continuation import assess_turn_completion
from yaver_linux.controller import continuation_display_text


class ContinuationDisplayTests(unittest.TestCase):
    def test_previous_answer_stays_and_correction_goes_below(self):
        base = continuation_display_text("# Rapor\n\nGünlük: 3 hata.", 1)
        self.assertTrue(base.startswith("# Rapor\n\nGünlük: 3 hata."))
        self.assertIn("Ek doğrulama", base)
        self.assertTrue(base.endswith("\n\n"))

    def test_empty_previous_answer_starts_clean(self):
        self.assertEqual(continuation_display_text("   ", 1), "")

    def test_prompt_asks_only_for_the_correction(self):
        from types import SimpleNamespace
        rec = SimpleNamespace(capability="system.inspect_disk_hogs", tool_name="system.inspect_disk_hogs", ok=False,
                              verified=None, denied=False, summary_tr="Tarama sınırına ulaşıldı", data={},
                              elapsed_ms=5, error="timeout")
        dec = assess_turn_completion(
            "Rapor hazır.", [rec], continuation_round=0, max_rounds=4,
            unresolved_items=[{"capability": "system.inspect_disk_hogs", "summary": "Tarama sınırına ulaşıldı"}],
            user_prompt="ev dizinimdeki en büyük klasörleri incele ve rapor yaz",
        )
        self.assertTrue(dec.should_continue)
        self.assertIn("ekranında kalıyor", dec.continuation_prompt)


if __name__ == "__main__":
    unittest.main()

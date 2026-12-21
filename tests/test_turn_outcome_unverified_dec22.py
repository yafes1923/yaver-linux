"""2026-12-21 live: a turn made of unverified clicks was shown as "Tamamlandı" although nothing had changed.

Since 2026-12-20 a click's answer carries the next screen frame. That frame shows the click was sent, not that the
requested result was reached, so a turn may not end on it."""
from __future__ import annotations

import unittest

from yaver_linux.agent.continuation import CompletionLedger
from yaver_linux.agent.runtime import RuntimeToolRecord
from yaver_linux.agent.turn_outcome import assess_turn_outcome, incomplete_status

_READ_ONLY = {"desktop.capture_screen", "desktop.inspect_region", "desktop.get_app_state",
              "desktop.wait_for_change", "desktop.screen_share_status", "files.read_text", "clipboard.read",
              "web.search", "weather.forecast"}


def read_only(cap):
    return cap in _READ_ONLY


def rec(cap, *, ok=True, verified=None, **data):
    if verified is None:
        verified = read_only(cap)
    return RuntimeToolRecord(cap, cap, cap.replace(".", "_"), "mcp", ok=ok, summary_tr=cap, verified=verified, data=data)


def click():
    return rec("desktop.click", fresh_image=True)


def assess(*records):
    return assess_turn_outcome(records, is_read_only=read_only)


def decide(ledger, text, *records):
    unresolved = [{"capability": r.capability, "summary": r.summary_tr} for r in assess(*records).unresolved]
    return ledger.evaluate(text, list(records), unresolved_items=unresolved, is_read_only=read_only)


LOOK = rec("desktop.capture_screen")
FOCUS = rec("desktop.activate_window", verified=True)


class UnreadInputTests(unittest.TestCase):
    def test_turn_ending_on_an_unverified_click_is_not_completed(self):
        records = [LOOK, FOCUS, click(), click(), rec("desktop.inspect_region"), click()]
        out = assess(*records)
        self.assertEqual(out.status, "failed")
        self.assertEqual(out.unresolved, records[-1:])  # the earlier clicks were read afterwards
        self.assertEqual(incomplete_status(out, "Bitti.", records, is_read_only=read_only), "partial")

    def test_result_read_after_the_click_stays_completed(self):
        for check in ("desktop.capture_screen", "desktop.inspect_region", "desktop.get_app_state"):
            with self.subTest(check):
                out = assess(LOOK, click(), click(), rec(check))
                self.assertEqual((out.status, out.unresolved), ("completed", []))

    def test_a_read_that_never_looked_at_the_screen_does_not_settle_the_click(self):
        for other in ("web.search", "weather.forecast", "desktop.screen_share_status"):
            with self.subTest(other):
                self.assertEqual(assess(LOOK, click(), rec(other)).status, "failed")

    def test_reading_the_saved_file_or_clipboard_settles_the_input(self):
        for other in ("files.read_text", "clipboard.read"):
            with self.subTest(other):
                self.assertEqual(assess(LOOK, click(), rec(other)).status, "completed")

    def test_wait_that_returned_the_current_frame_is_a_read(self):
        waited = rec("desktop.wait_for_change", verified=False, fresh_image=True)
        self.assertEqual(assess(LOOK, click(), waited).status, "completed")
        blind = rec("desktop.wait_for_change", verified=False)
        self.assertEqual(assess(LOOK, click(), blind).status, "failed")

    def test_click_verified_by_the_tool_itself_stays_completed(self):
        self.assertEqual(assess(LOOK, rec("desktop.click", verified=True, fresh_image=True)).status, "completed")

    def test_scrolling_is_reading_and_its_own_frame_is_enough(self):
        self.assertEqual(assess(FOCUS, rec("desktop.scroll", fresh_image=True)).status, "completed")

    def test_read_only_turn_and_plain_chat_are_untouched(self):
        self.assertEqual(assess(LOOK, rec("web.search")).status, "completed")
        self.assertEqual(assess().status, "completed")


class ReadBackRoundTests(unittest.TestCase):
    """A finished click must not be left as a false "Kısmen": the ledger first asks for the missing read."""

    def test_unread_click_asks_for_a_read_and_the_read_completes_it(self):
        ledger, records = CompletionLedger(user_prompt="Müziği duraklat"), [LOOK, click()]
        first = decide(ledger, "Duraklatıldı.", *records)
        self.assertTrue(first.should_continue)
        self.assertIn("yineleme", first.detected_issues[0])
        second = decide(ledger, "Duraklatıldı.", *records, LOOK)
        self.assertEqual((second.should_continue, second.reason), (False, "complete"))

    def test_unread_batch_asks_for_a_read_too(self):
        ledger, records = CompletionLedger(user_prompt="Müziği duraklat"), [LOOK, rec("desktop.run_batch")]
        first = decide(ledger, "Duraklatıldı.", *records)
        self.assertTrue(first.should_continue)
        self.assertEqual(decide(ledger, "Duraklatıldı.", *records, LOOK).reason, "complete")

    def test_offline_as_the_requested_result_is_not_a_blocker(self):
        text = "Steam'i çevrimdışı moda aldım."
        ledger = CompletionLedger(user_prompt="Steam'i çevrimdışı moda al")
        self.assertTrue(decide(ledger, text, LOOK, click()).should_continue)
        self.assertEqual(decide(CompletionLedger(user_prompt="x"), "Site çevrimdışı.", LOOK).reason, "text_blocker")
        self.assertEqual(decide(CompletionLedger(user_prompt="x"), "Steam çevrimdışı; CAPTCHA çıktı.", LOOK, click()).reason,
                         "text_blocker")

    def test_no_loop_when_the_model_does_not_read(self):
        ledger, records = CompletionLedger(user_prompt="Müziği duraklat"), [LOOK, click()]
        decide(ledger, "Duraklatıldı.", *records)
        self.assertEqual(decide(ledger, "Duraklatıldı.", *records).reason, "no_new_action")

    def test_read_result_needs_no_extra_round(self):
        done = decide(CompletionLedger(user_prompt="Müziği duraklat"), "Duraklatıldı.", LOOK, click(), LOOK)
        self.assertEqual((done.should_continue, done.reason), (False, "complete"))


if __name__ == "__main__":
    unittest.main()

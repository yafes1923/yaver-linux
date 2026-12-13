"""Live 2026-12-13: Pixelorama closed after its save dialog and `is_running` confirmed it, yet the turn ended
"partial/stagnated" because the first unconfirmed close and two focus-refused clicks (nothing sent) stayed open."""
import unittest

from yaver_linux.agent.runtime import RuntimeToolRecord
from yaver_linux.agent.turn_outcome import assess_turn_outcome


_SEQ = iter(range(10**6))


def rec(cap, ok, verified, **data):
    n = next(_SEQ)  # every call has its own arguments, as in a live turn
    return RuntimeToolRecord(call_id=f"{cap}-{n}", capability=cap, tool_name=cap.replace(".", "_"),
                             namespace="mcp_core", ok=ok, summary_tr="", elapsed_ms=1, verified=verified,
                             data=data, arguments_digest=f"args-{n}")


READ_ONLY = {"desktop.is_running", "desktop.list_windows", "desktop.capture_screen"}


class RecoveredCloseTests(unittest.TestCase):
    def assess(self, records):
        return assess_turn_outcome(records, is_read_only=lambda c: c in READ_ONLY)

    def test_close_confirmed_by_later_not_running(self):
        out = self.assess([
            rec("desktop.close_app", False, False, app_id="pixelorama.desktop", unsaved_changes_suspected=True),
            rec("desktop.click", False, False, input_sent=False),
            rec("desktop.click", True, True),
            rec("desktop.is_running", True, True, app_id="pixelorama.desktop", running=False),
        ])
        self.assertEqual(out.status, "completed")
        self.assertFalse(out.unresolved)

    def test_still_running_stays_unresolved(self):
        out = self.assess([
            rec("desktop.close_app", False, False, app_id="pixelorama.desktop"),
            rec("desktop.is_running", True, True, app_id="pixelorama.desktop", running=True),
        ])
        self.assertEqual(out.status, "failed")

    def test_other_app_not_running_does_not_count(self):
        out = self.assess([
            rec("desktop.close_app", False, False, app_id="a.desktop"),
            rec("desktop.is_running", True, True, app_id="b.desktop", running=False),
        ])
        self.assertEqual(out.status, "failed")

    def test_unsent_input_without_later_success_stays_open(self):
        out = self.assess([rec("desktop.click", False, False, input_sent=False)])
        self.assertEqual(out.status, "failed")


if __name__ == "__main__":
    unittest.main()


class WindowCloseClickTests(unittest.TestCase):
    """Second live run: the close click raised Pixelorama's save dialog (postcondition failed); the next click on
    the dialog removed the window, yet the turn stayed partial."""

    def assess(self, records):
        return assess_turn_outcome(records, is_read_only=lambda c: c in READ_ONLY)

    def test_dialog_confirm_closing_same_window_resolves(self):
        out = self.assess([
            rec("desktop.click", False, False, postcondition_failed=True, expected_window_close=True, window_id=7),
            rec("desktop.click", True, True, window_closed=True, window_id=7),
        ])
        self.assertEqual(out.status, "completed")

    def test_other_window_closing_does_not_resolve(self):
        out = self.assess([
            rec("desktop.click", False, False, postcondition_failed=True, expected_window_close=True, window_id=7),
            rec("desktop.click", True, True, window_closed=True, window_id=8),
        ])
        self.assertEqual(out.status, "failed")


class WindowListAbsenceTests(unittest.TestCase):
    """Third live run: the save dialog was answered by keyboard; a later complete window list no longer had it."""

    def assess(self, records):
        return assess_turn_outcome(records, is_read_only=lambda c: c in READ_ONLY)

    def test_complete_window_list_without_window_resolves(self):
        out = self.assess([
            rec("desktop.click", False, False, postcondition_failed=True, expected_window_close=True, window_id=7),
            rec("desktop.press_key", True, False),
            rec("desktop.list_windows", True, True, windows=[{"window_id": 1}, {"window_id": 2}]),
        ])
        self.assertEqual(out.status, "completed")

    def test_window_still_listed_or_truncated_list_does_not_resolve(self):
        for windows in ([{"window_id": 7}], [{"window_id": i} for i in range(100, 125)]):
            out = self.assess([
                rec("desktop.click", False, False, postcondition_failed=True, expected_window_close=True, window_id=7),
                rec("desktop.list_windows", True, True, windows=windows),
            ])
            self.assertEqual(out.status, "failed")

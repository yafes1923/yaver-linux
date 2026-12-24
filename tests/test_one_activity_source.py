"""2026-12-24: every place that shows what Yaver is doing reads one source, and looking at the screen is told apart from acting."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QObject, Signal  # noqa: E402

from yaver_linux import activity as act  # noqa: E402
from yaver_linux.rich_content import friendly_tool_progress, progress_kind  # noqa: E402
from yaver_linux.status_orb import STATE_SPECS  # noqa: E402


class Voice(QObject):
    changed = Signal(); levelsChanged = Signal()
    state = "idle"; enabled = True; microphoneActive = False


class Controller(QObject):
    stateChanged = Signal(); messagesChanged = Signal(); toolTextChanged = Signal(); turnFinished = Signal(str)

    def __init__(self):
        super().__init__()
        self.voice = Voice()
        self.busy, self.toolText, self.statusOrbTurnPhase, self.statusOrbApprovalPending, self.errorMessage = False, "", "", False, ""

    def tool(self, capability, **params):
        self.toolText, self.statusOrbTurnPhase = friendly_tool_progress(capability, "", params), "tool"
        self.toolTextChanged.emit(); self.stateChanged.emit()

    def think(self):
        self.statusOrbTurnPhase = "thinking"; self.stateChanged.emit()


class ActivityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.clock = 100.0
        p = patch.object(act.time, "monotonic", lambda: self.clock); p.start(); self.addCleanup(p.stop)
        self.c = Controller(); self.a = act.Activity(self.c); self.seen = []
        self.a.changed.connect(lambda: self.seen.append(self.a.state))

    def start(self): self.c.busy = True; self.c.think(); self.clock += 1

    def test_names_and_colours_are_the_owners_table(self):
        self.assertEqual({k: v for k, v in act.ACTIVITY_SPECS.items() if k in STATE_SPECS}, STATE_SPECS)

    def test_the_kind_is_the_tools_even_when_the_model_words_the_sentence(self):
        text = friendly_tool_progress("desktop.capture_screen", "", {"progress_tr": "Belgeyi kaydedip etmediğimi denetliyorum"})
        self.assertEqual((progress_kind(text), progress_kind("hiç görülmedi")), ("look", "act"))

    def test_looking_acting_and_waiting_are_told_apart(self):
        self.start(); self.assertEqual(self.a.state, "thinking")
        for tool, state, label in (("desktop.capture_screen", "looking", "Ekrana bakıyor"), ("desktop.click", "processing", "İşlem yapıyor"),
                                   ("desktop.wait_for_change", "waiting", "Ekranı bekliyor")):
            self.c.tool(tool); self.assertEqual((self.a.state, self.a.label), (state, label)); self.assertTrue(self.a.detail); self.clock += 1
        self.c.think(); self.assertEqual((self.a.state, self.a.detail), ("thinking", ""))

    def test_approval_is_shown_at_once_and_wins(self):
        self.start(); self.c.tool("desktop.click"); self.c.statusOrbApprovalPending = True; self.c.stateChanged.emit()
        self.assertEqual(self.a.state, "approval")

    def test_steps_too_short_to_read_do_not_flicker_and_the_last_one_is_shown(self):
        self.start(); self.c.tool("desktop.capture_screen"); self.seen.clear()
        for tool in ("desktop.click", "desktop.capture_screen", "desktop.click"):
            self.clock += .03; self.c.tool(tool)
        self.assertEqual(self.seen, [])
        self.clock += .3; self.a._evaluate()
        self.assertEqual(self.seen, ["processing"])

    def test_nothing_is_claimed_after_the_turn(self):
        self.start(); self.c.tool("desktop.click"); self.clock += 1
        self.c.busy, self.c.statusOrbTurnPhase = False, ""; self.c.stateChanged.emit()
        self.assertEqual((self.a.state, self.a.detail, self.a.working), ("idle", "", False))
        self.c.turnFinished.emit("completed"); self.assertEqual(self.a.state, "completed")
        self.clock += 2; self.a._evaluate(); self.assertEqual(self.a.state, "idle")


if __name__ == "__main__":
    unittest.main()

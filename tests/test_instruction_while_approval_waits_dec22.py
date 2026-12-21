"""Onay kartı açıkken veya görev sürerken yazılan düzeltme (2026-12-22, gerçek KDE denemesi).

Kök nedenler: `canRedirectTurn` onay beklerken kapalıydı, Enter sessizce hiçbir şey yapmıyordu. "Son cümleyi sil" gibi
eldeki işe ait düzeltmeler yeni bağımsız görev sanılıp süren görevi iptal ediyordu.
"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QCoreApplication

from yaver_linux.agent.continuation import classify_turn_relation


class RunningTaskCorrectionTests(unittest.TestCase):
    def kind(self, text, **kw):
        return classify_turn_relation(text, active_goal="Forumda konu aç", **kw).kind

    def test_correction_of_the_running_work_is_not_a_new_task(self):
        for text in ("son cümleyi sil", "İçeriği daha samimi yaz", "ikinci paragrafı yeniden oluştur",
                     "Lütfen başlığı küçük harfle yaz", "listeye bir madde daha yaz"):
            for pending in (False, True):
                with self.subTest(text=text, pending=pending):
                    self.assertEqual(self.kind(text, active_turn_running=True, pending_approval=pending),
                                     "active_task_followup")

    def test_unrelated_commands_stay_independent(self):
        for text in ("disk alanını kontrol et", "Yarın Ankara'da hava nasıl olacak?", "yeni bir dosya oluştur",
                     "İndirilenler klasöründeki görselleri sil", "bana bir e-posta metni yaz"):
            with self.subTest(text=text):
                self.assertEqual(self.kind(text, active_turn_running=True), "new_independent_task")

    def test_finished_task_does_not_swallow_the_next_request(self):
        self.assertEqual(self.kind("İçeriği daha samimi yaz", last_task_status="cancelled"), "new_independent_task")


class InstructionWhileApprovalWaitsTests(unittest.TestCase):
    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        self._td = tempfile.TemporaryDirectory(prefix="yaver-onayda-")
        self.addCleanup(self._td.cleanup)
        from yaver_linux.agent.codex_runtime import PendingToolApproval
        from yaver_linux.controller import Controller
        self.c = c = Controller(Path(self._td.name), auto_connect=False)
        self.addCleanup(c.close)
        c._busy = True
        c._turn_id = c._native_turn_id = "turn-1"
        c._turn_query = c._turn_goal = "Forumda konu aç ve yayınla"
        c._messages.append({"role": "user", "text": c._turn_query, "time": "", "status": "", "turn_id": "turn-1"})
        c._messages.append({"role": "assistant", "text": "", "time": "", "status": "Yanıt bekleniyor", "turn_id": "turn-1"})
        c._assistant_index = len(c._messages) - 1
        self.order = []
        self.rt = c._runtime
        self.rt._provider = SimpleNamespace(
            busy=True, cancel=lambda *a, **k: None, reply_tool_call=lambda req, **kw: self.order.append(("sonuc", kw["success"], kw["content_items"][0]["text"])))
        self.steer_ok = True
        c.provider.steer_turn = lambda text, **k: (self.order.append(("yonlendirme", text)), self.steer_ok)[1]
        self.approval = mock.Mock(spec=PendingToolApproval, approval_id="rt-1", req_id="r1", call_id="c1", params={},
                                  capability="desktop.click", title_tr="Fiziksel tıklama", resolved=False)
        self.rt._pending_approvals["rt-1"] = self.approval
        self.rt._active = True
        # As in the running app: the card is mirrored into the agent plan (the first live retry was blocked by it).
        c._agent._plan = mock.MagicMock(public=lambda: {}, plan_id="p1")
        c._agent._awaiting_approval = True
        self.addCleanup(lambda: (setattr(c._agent, "_awaiting_approval", False), setattr(c._agent, "_plan", None)))
        self.ran = []
        self.rt._dispatch_validated_tool = lambda **kw: self.ran.append(kw)

    def test_instruction_reaches_the_task_and_withdraws_the_stale_action(self):
        self.assertTrue(self.c.canRedirectTurn)
        self.assertTrue(self.c.sendMessage("Yayınlamadan önce listeye üçüncü bir madde ekle"))
        self.assertEqual([o[0] for o in self.order], ["yonlendirme", "sonuc"], "the instruction must arrive first")
        self.assertFalse(self.order[1][1])
        self.assertEqual(self.rt.pending_approvals, [])
        self.assertEqual(self.ran, [], "a typed instruction must never run the waiting action")
        self.assertIn("üçüncü", self.c._messages[-2]["text"])

    def test_a_separate_plan_still_blocks_typing_over_it(self):
        self.rt._pending_approvals.clear()
        self.assertFalse(self.c.canRedirectTurn)

    def test_withdrawn_action_may_be_asked_again(self):
        self.c.sendMessage("Başlığı kısalt")
        rec = self.rt.turn_records[-1]
        self.assertFalse(rec.ok)
        self.assertFalse(rec.denied, "a denial would forbid publishing for the rest of the task")

    def test_typed_yes_never_approves(self):
        for text in ("evet", "tamam", "onaylıyorum"):
            with self.subTest(text=text):
                self.assertFalse(self.c.sendMessage(text))
                self.assertEqual(self.ran, [])
                self.assertEqual(len(self.rt.pending_approvals), 1, "the card stays open")
                self.assertEqual(self.order, [])

    def test_typed_no_rejects_the_waiting_action(self):
        self.assertTrue(self.c.sendMessage("hayır"))
        self.assertEqual(self.rt.pending_approvals, [])
        self.assertTrue(self.rt.turn_records[-1].denied)
        self.assertEqual(self.ran, [])

    def test_refused_steer_still_drops_the_stale_action(self):
        self.steer_ok = False
        resumed = []
        self.c._resume_redirection = lambda text, scope, deadline: resumed.append(text)
        self.assertTrue(self.c.sendMessage("Başlığı kısalt"))
        self.assertEqual(resumed, ["Başlığı kısalt"])
        self.assertEqual(self.rt.pending_approvals, [])
        self.assertEqual(self.ran, [])


if __name__ == "__main__":
    unittest.main()

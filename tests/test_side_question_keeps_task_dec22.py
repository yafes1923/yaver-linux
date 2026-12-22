"""Süren görev sırasında ilgisiz soru görevi kapatmaz; araya giren iş bitince "önceki işine devam et" çalışır."""
import unittest

import test_instruction_while_approval_waits_dec22 as base
from yaver_linux.agent.continuation import is_continue_command, is_progress_question, is_side_question


class SideQuestionTextTests(unittest.TestCase):
    def test_questions_and_commands(self):
        for text in ("bu arada pull request nedir", "GitHub'da fork ne demek?", "İstanbul'da hava nasıl?", "saat kaç"):
            self.assertTrue(is_side_question(text), text)
        for text in ("hesap makinesini aç", "nasıl yapıldığını anlatan bir dosya oluştur", "Bana kaç tane dosya varsa hepsini sil"):
            self.assertFalse(is_side_question(text), text)

    def test_progress_questions(self):
        for text in ("ne yapıyorsun", "Ne yapıyorsun şu an?", "ne kadar işin kaldı", "daha ne kadar sürer?", "bitti mi", "Yaver, ne durumdasın"):
            self.assertTrue(is_progress_question(text), text)
        for text in ("ne yapıyorsun bu dosyayla, sil onu", "Linux ne yapıyor", "indirme bitti mi kontrol et"):
            self.assertFalse(is_progress_question(text), text)

    def test_previous_work_can_be_named_as_job_or_task(self):
        for text in ("önceki işine devam et", "Yarım kalan işe devam et", "önceki göreve devam et", "asıl işine dön"):
            self.assertTrue(is_continue_command(text), text)
        self.assertFalse(is_continue_command("iş ilanlarını listele"))


class RunningTaskTests(base.InstructionWhileApprovalWaitsTests):
    def test_question_goes_into_the_running_turn(self):
        self.rt._pending_approvals.clear()
        self.c._agent._awaiting_approval = False
        self.c._agent._plan = None
        cancelled = []
        self.c._cancel_active_turn = lambda **k: cancelled.append(k)
        self.assertTrue(self.c.sendMessage("bu arada pull request nedir"))
        self.assertEqual(cancelled, [])
        self.assertIn("devam", self.order[0][1])
        self.assertEqual(self.c._turn_redirections, [], "a side question is not a correction of the work")

    def test_progress_question_is_answered_without_the_model_and_keeps_the_card(self):
        self.assertTrue(self.c.sendMessage("ne yapıyorsun şu an"))
        self.assertEqual(self.order, [], "neither the model nor the waiting action is touched")
        self.assertEqual(len(self.rt.pending_approvals), 1)
        self.assertIn("Onayını bekliyorum: Fiziksel tıklama", self.c._messages[-2]["text"])
        self.assertEqual(self.c._messages[self.c._assistant_index]["status"], "Yanıt bekleniyor")

    def test_progress_question_after_partial_text_opens_a_new_bubble(self):
        self.rt._pending_approvals.clear()
        self.c._agent._awaiting_approval = False
        self.c._agent._plan = None
        self.c._messages[-1].update(text="İlk bölüm hazır.", progressText="Sayfayı açıyorum.")
        self.assertTrue(self.c.sendMessage("ne kadar işin kaldı"))
        self.assertEqual([m["role"] for m in self.c._messages[-4:]], ["assistant", "user", "assistant", "assistant"])
        self.assertIn("Sayfayı açıyorum", self.c._messages[-2]["text"])
        self.assertEqual(self.c._messages[-1]["turn_id"], "turn-1")

    def test_a_message_gives_control_back(self):
        presence = self.c._agent.control_presence
        for text in ("ne yapıyorsun", "Başlığı kısalt"):
            presence._taken_at = presence._clock()
            self.assertTrue(self.c.sendMessage(text))
            self.assertFalse(presence.taken_over, text)

    def test_input_waits_only_while_the_owner_writes_in_yavers_window(self):
        self.assertFalse(self.c._owner_is_talking())
        self.c._own_focus_changed(object())
        self.assertFalse(self.c._owner_is_talking(), "an open Yaver window alone must not stop the work")
        self.c.noteComposing("baş")
        self.assertTrue(self.c._owner_is_talking())
        self.c._own_focus_changed(None)
        self.assertFalse(self.c._owner_is_talking())

    def test_unrelated_command_parks_the_task_and_it_resumes(self):
        self.rt._pending_approvals.clear()
        self.c._agent._awaiting_approval = False
        self.c._agent._plan = None

        def cancel(**k):
            self.c._active_checkpoint_id = "cp-eski"
            self.c._busy = False
        self.c._cancel_active_turn = cancel
        real, sent, resumed = self.c.sendMessage, [], []
        self.c.provider = base.SimpleNamespace(busy=False, steer_turn=lambda *a, **k: True, close=lambda: None, cancel=lambda: None)
        with base.mock.patch.object(type(self.c), "sendMessage", lambda s, text: sent.append(text)):
            real("hesap makinesini aç")
        self.assertEqual(sent, ["hesap makinesini aç"])
        self.assertEqual(self.c._parked_checkpoint_id, "cp-eski")
        self.c._active_checkpoint_id = ""
        self.c._agent.task_context.get_checkpoint = lambda cp: {"checkpoint_id": cp}
        self.c.resumeTaskCheckpoint = lambda cp: resumed.append(cp) or True
        with base.mock.patch.object(type(self.c), "resumeTaskCheckpoint", lambda s, cp: resumed.append(cp)):
            try:
                self.c.sendMessage("devam et")  # the last answer may have asked for this; the parked task is another one
            except Exception:
                pass
        self.assertEqual((resumed, self.c._parked_checkpoint_id), ([], "cp-eski"))
        self.c._busy = False
        self.c._active_checkpoint_id = ""
        self.assertTrue(self.c.sendMessage("önceki işine devam et"))
        self.assertEqual(resumed, ["cp-eski"])

    def test_answer_under_review_is_not_written_twice(self):
        asst = self.c._messages[self.c._assistant_index]
        asst["text"] = "İlk yanıt"
        self.c._continuation_shadow, self.c._continuation_buffer = "İlk yanıt", ""
        self.c._answer_progress_question("ne yapıyorsun")
        self.assertEqual(self.c._continuation_shadow, "")
        self.assertEqual([m["text"] for m in self.c._messages].count("İlk yanıt"), 1)

    def test_marker_goes_down_when_model_free_work_ends(self):
        """2026-12-22: "Yaver kullanıyor" stayed for 12 s after the calculator had answered."""
        from yaver_linux.agent.contracts import ExecutionState
        self.c._agent._state = ExecutionState.COMPLETED
        self.c._agent_chat_id = "kisa"
        self.c._local_skill_pending["kisa"] = {"slug": "", "capability": "desktop.quick_task", "user_text": "x"}
        with base.mock.patch.object(self.c._agent.control_presence, "end") as end:
            self.c._agent_result("kisa", "540")
        end.assert_called()


class SentenceRuleTests(unittest.TestCase):
    """Review findings: work was taken for a question, and a new task for a correction of the running one."""

    def test_work_is_not_a_side_question(self):
        from yaver_linux.agent.continuation import is_side_question
        for text in ("Hangi dosyalar en çok yer kaplıyor bul", "Hesap makinesini aç olur mu?", "Son mailimi okur musun?",
                     "Sıcaklığı kontrol eder misin?"):
            self.assertFalse(is_side_question(text), text)
        for text in ("Bu arada pull request nedir", "fork ne demek?", "Dolar kaç TL?"):
            self.assertTrue(is_side_question(text), text)

    def test_a_new_thing_is_not_a_part_of_the_running_work(self):
        from yaver_linux.agent.continuation import classify_turn_relation

        def kind(text):
            return classify_turn_relation(text, active_turn_running=True, last_task_status="running", active_goal="rehber").kind
        for text in ("Alışveriş listesi hazırla", "Spotify çalma listesini aç", "Kedi görseli oluştur"):
            self.assertEqual(kind(text), "new_independent_task", text)
        for text in ("başlığı değiştir", "ikinci başlığı mavi yap", "son paragrafı kaldır", "içeriği Türkçe hazırla", "görsel ekle"):
            self.assertEqual(kind(text), "active_task_followup", text)


if __name__ == "__main__":
    unittest.main()

"""22 Aralık: yazılı "dur" modele yönlendirme olarak gidiyordu; iş ancak 4 saniye sonra, bir devam turundan sonra bitti."""
import unittest

import test_instruction_while_approval_waits_dec22 as base
from yaver_linux.agent.continuation import is_stop_command


class StopWords(unittest.TestCase):
    def test_only_a_bare_stop(self):
        for text in ("dur", "Dur!", "durdur", "Yaver dur", "tamam dur artık", "görevi durdur", "iptal et", "vazgeçtim"):
            self.assertTrue(is_stop_command(text), text)
        for text in ("videoyu durdur", "dur bakalım başlığı değiştir", "durum ne", "servisi durdur", "iptal olan siparişi bul", "devam et"):
            self.assertFalse(is_stop_command(text), text)

    def test_with_a_card_open_cancel_answers_the_card(self):
        self.assertFalse(is_stop_command("iptal", card_open=True))
        self.assertTrue(is_stop_command("dur", card_open=True))


class RunningTurn(base.InstructionWhileApprovalWaitsTests):
    def stop(self, partial=""):
        self.c._messages[self.c._assistant_index]["text"] = partial
        reasons = []
        self.c._cancel_active_turn = lambda **k: reasons.append(k["reason"]) or "confirmed"
        self.assertTrue(self.c.sendMessage("dur"))
        self.assertEqual(reasons, ["text_cancel"])
        self.assertEqual([o for o in self.order if o[0] == "yonlendirme"], [], "the model is not asked")
        return [(m["role"], m["text"]) for m in self.c._messages[-2:]]

    def test_the_line_stands_before_an_empty_answer(self):
        self.assertEqual(self.stop(), [("user", "dur"), ("assistant", "")])
        self.assertEqual(self.c._messages[self.c._assistant_index]["role"], "assistant")

    def test_the_line_stands_after_a_partial_answer(self):
        self.assertEqual(self.stop("Yarım metin"), [("assistant", "Yarım metin"), ("user", "dur")])


if __name__ == "__main__":
    unittest.main()

"""A user's "devam" resumes the same task; a method switch must try something new (2026-12-13).

Real failure (owner profile, 2026-12-12 16:11–16:17): "Turkey grubunda 50 seviye üstü 5 kişiye istek yolla".
Every "devam" turn rebuilt the ledger from the word "devam", the switch round told the model it could just
explain why it cannot continue, so round 2 made no tool call (no_new_action) five times in a row, and one
turn ended "Tamamlandı" with no request sent because "göndermedim" was read as a publication boundary.
"""
import unittest
from types import SimpleNamespace as NS

from yaver_linux.agent.continuation import CompletionLedger, is_continue_command


def rec(cap, ok=True, verified=True, digest="", denied=False, data=None):
    return NS(capability=cap, ok=ok, verified=verified, denied=denied, arguments_digest=digest or cap, targets=(),
              summary_tr=cap, data=data or {}, elapsed_ms=10)


def ro(cap):
    return cap.startswith(("desktop.capture", "desktop.inspect", "desktop.list", "desktop.get_app_state"))


GOAL = "steam uygulamasını aç turkey grubuna gir 50 seviye üstü 5 kişiye istek yolla"
PARTIAL = "Grubu açtım, 3 üyenin seviyesini okudum.\n\nKısmi sonuç: 5 kişiden yalnız 3'ü bulundu."


class ContinueCommandTests(unittest.TestCase):
    def test_short_continue_commands(self):
        for t in ("devam", "devam et", "Devam et lütfen", "devam niye duruyon", "bir daha dene", "tekrar dene",
                  "kaldığın yerden devam et", "devam et, fareyle üzerine gelince seviye görünüyor"):
            self.assertTrue(is_continue_command(t), t)

    def test_new_requests_are_not_continue_commands(self):
        for t in ("Brave'i aç", "devam eden indirmeleri göster", "steam grubunda kaç kişi var",
                  "dünkü rapora devam etmeden önce bana haftalık özeti çıkar ve kaydet lütfen sonra konuşuruz"):
            self.assertFalse(is_continue_command(t), t)


class ResumeTests(unittest.TestCase):
    def test_resume_keeps_goal_criteria_evidence_and_tried_methods(self):
        led = CompletionLedger(user_prompt=GOAL)
        recs = [rec("desktop.launch_app"), rec("desktop.capture_screen", digest="a"), rec("desktop.click", digest="c1")]
        self.assertTrue(led.evaluate(PARTIAL, recs, is_read_only=ro).should_continue)
        nxt = led.resume("devam niye duruyon")
        self.assertEqual(nxt.user_prompt, GOAL)
        self.assertEqual(nxt.open, led.open)
        self.assertEqual(nxt.evidence, led.evidence)
        self.assertIn("desktop.click", nxt.tried_caps)
        self.assertEqual(nxt.rounds, 0)
        brief = nxt.resume_brief()
        self.assertIn(GOAL, brief)
        self.assertIn("desktop.click", brief)
        self.assertIn("TEKRARLAMA", brief)

    def test_switch_prompt_demands_an_untried_method_not_an_explanation(self):
        led = CompletionLedger(user_prompt=GOAL)
        base = [rec("desktop.capture_screen", digest="a"), rec("desktop.inspect_region", digest="b")]
        led.evaluate(PARTIAL, base, is_read_only=ro)
        d1 = led.evaluate(PARTIAL, base + [rec("desktop.capture_screen", digest="c")], is_read_only=ro)
        self.assertTrue(d1.strategy_switch_required)
        p = d1.continuation_prompt
        self.assertIn("DENENMEMİŞ", p)
        self.assertIn("desktop_hover", p)           # never tried -> offered
        self.assertIn("desktop_scroll", p)
        self.assertNotIn("ya da eksik kriterin neden karşılanamadığını", p)

    def test_not_sent_is_not_complete_when_the_user_asked_to_send(self):
        led = CompletionLedger(user_prompt=GOAL)
        text = "5 uygun üye buldum. Arkadaşlık isteği göndermedim; açık onay olmadan gönderemem."
        d = led.evaluate(text, [rec("desktop.capture_screen"), rec("desktop.hover", digest="h")], is_read_only=ro)
        self.assertTrue(d.should_continue)
        self.assertNotEqual(d.reason, "publication_boundary")
        self.assertIn("onay kartı", d.continuation_prompt)

    def test_preview_only_request_still_stops_at_the_publication_boundary(self):
        led = CompletionLedger(user_prompt="THT'de rehber taslağı hazırla, önizlemede göster ama yayınlama")
        text = "Taslak hazır ve önizlemede doğrulandı. Yayınlamadım."
        d = led.evaluate(text, [rec("desktop.open_url"), rec("desktop.type_text")], is_read_only=ro)
        self.assertFalse(d.should_continue)

    def test_user_rejected_the_send_card_ends_cleanly(self):
        led = CompletionLedger(user_prompt=GOAL)
        text = "Arkadaşlık isteğini göndermedim; onay reddedildi."
        recs = [rec("desktop.hover"), rec("desktop.click", ok=False, verified=False, denied=True)]
        d = led.evaluate(text, recs, is_read_only=ro)
        self.assertFalse(d.should_continue)




class ResumeAfterStallTests(unittest.TestCase):
    def test_resume_after_no_progress_starts_with_a_method_switch(self):
        led = CompletionLedger(user_prompt=GOAL)
        base = [rec("desktop.capture_screen", digest="a")]
        led.evaluate(PARTIAL, base, is_read_only=ro)
        led.evaluate(PARTIAL, base, is_read_only=ro)          # nothing new -> no_new_action
        self.assertEqual(led.last_reason, "no_new_action")
        nxt = led.resume("devam, fareyle üzerine gelince seviye görünüyor")
        self.assertIn("fareyle üzerine gelince seviye görünüyor", nxt.resume_brief())
        d = nxt.evaluate(PARTIAL, [rec("desktop.capture_screen", digest="z")], is_read_only=ro)
        self.assertTrue(d.should_continue)
        self.assertTrue(d.strategy_switch_required)
        self.assertIn("fareyle üzerine gelince", d.continuation_prompt)


if __name__ == "__main__":
    unittest.main()

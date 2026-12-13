"""Criteria-based completion ledger (2026-12-12): no repeated reports, no stale-issue rounds."""
import unittest
from types import SimpleNamespace as NS

from yaver_linux.agent.continuation import CompletionLedger


def rec(cap, ok=True, verified=True, digest="", summary=""):
    return NS(capability=cap, ok=ok, verified=verified, denied=False, arguments_digest=digest, targets=(),
              summary_tr=summary or cap, data={}, elapsed_ms=10)


def ro(cap):
    return cap.startswith(("desktop.capture", "desktop.inspect", "desktop.list", "desktop.get_app_state"))


PARTIAL = "WAN durumu sayfasını açtım.\n\nKısmi sonuç: Bağlantı süresini henüz okuyamadım."
DONE = "Modem internete bağlı; PPPoE 10 gün 5 saattir açık. Ayar değiştirmedim."


class LedgerTests(unittest.TestCase):
    def test_modem_round_that_resolves_the_gap_finishes_without_more_rounds(self):
        led = CompletionLedger(user_prompt="modem arayüzünü aç ve bağlantı durumunu oku")
        r0 = [rec("desktop.open_local_device", digest="gw"), rec("desktop.capture_screen", digest="a")]
        d0 = led.evaluate(PARTIAL, r0, is_read_only=ro)
        self.assertTrue(d0.should_continue)
        self.assertIn("AÇIK kriterler", d0.continuation_prompt)
        self.assertIn("TEK ve BÜTÜNLEŞİK", d0.continuation_prompt)
        # Round 1 only re-reads the screen but its own report no longer declares a gap: done.
        r1 = r0 + [rec("desktop.capture_screen", digest="a"), rec("desktop.click", verified=False, digest="wan")]
        d1 = led.evaluate(DONE, r1, is_read_only=ro)
        self.assertFalse(d1.should_continue)
        self.assertEqual(d1.reason, "complete")
        self.assertEqual(led.open, {})
        self.assertIn("text:partial", led.met)

    def test_rereading_same_evidence_is_not_progress_and_stops_after_method_switch(self):
        led = CompletionLedger(user_prompt="modem arayüzünü oku")
        base = [rec("desktop.open_local_device", digest="gw"), rec("desktop.capture_screen", digest="a")]
        self.assertTrue(led.evaluate(PARTIAL, base, is_read_only=ro).should_continue)
        # Same partial claim, only new screenshots (observations): no progress -> switch method once.
        r1 = base + [rec("desktop.capture_screen", digest="b"), rec("desktop.inspect_region", digest="c")]
        d1 = led.evaluate(PARTIAL, r1, is_read_only=ro)
        self.assertTrue(d1.should_continue)
        self.assertTrue(d1.strategy_switch_required)
        self.assertIn("TEKRARLAMA", d1.continuation_prompt)
        r2 = r1 + [rec("desktop.capture_screen", digest="d")]
        d2 = led.evaluate(PARTIAL, r2, is_read_only=ro)
        self.assertFalse(d2.should_continue)
        self.assertEqual(d2.reason, "stagnated")

    def test_new_verified_state_change_counts_as_progress(self):
        led = CompletionLedger(user_prompt="forum taslağı hazırla")
        base = [rec("desktop.open_url", digest="u"), rec("desktop.type_text", digest="t1")]
        led.evaluate(PARTIAL, base, is_read_only=ro)
        d1 = led.evaluate(PARTIAL, base + [rec("desktop.type_text", digest="t2")], is_read_only=ro)
        self.assertTrue(d1.progress_made)
        self.assertFalse(d1.strategy_switch_required and not d1.repeated_issues)

    def test_resolved_tool_failure_does_not_reopen_and_budget_is_not_raised(self):
        led = CompletionLedger(user_prompt="paketi kur")
        r0 = [rec("packages.install_user_release", ok=False, verified=False, digest="x")]
        d0 = led.evaluate("Kurulum başarısız oldu.", r0, is_read_only=ro,
                          unresolved_items=[{"capability": "packages.install_user_release"}])
        self.assertTrue(d0.should_continue)
        r1 = r0 + [rec("packages.install_user_release", digest="x2")]
        d1 = led.evaluate("Kuruldu ve doğrulandı.", r1, is_read_only=ro, unresolved_items=[])
        self.assertFalse(d1.should_continue)
        self.assertEqual(d1.reason, "complete")
        self.assertIn("tool:packages.install_user_release", led.met)

    def test_budget_exhausted_reports_open_criteria(self):
        led = CompletionLedger(user_prompt="x")
        records = [rec("files.write_text", digest="0")]
        reasons = []
        for i in range(10):
            records = records + [rec("files.write_text", digest=str(i + 1))]  # real progress every round
            d = led.evaluate(PARTIAL, records, is_read_only=ro, max_rounds=2)
            reasons.append(d.reason)
            if not d.should_continue:
                break
        self.assertEqual(reasons[-1], "budget_exhausted")
        self.assertLessEqual(led.rounds, 6)

    def test_blockers_stop_immediately(self):
        led = CompletionLedger(user_prompt="ekranı oku")
        d = led.evaluate("KDE ekran paylaşımı izni bekleniyor.", [rec("desktop.screen_share_start")], is_read_only=ro)
        self.assertFalse(d.should_continue)
        self.assertTrue(d.blocker_detected)

    def test_user_given_stop_condition_is_a_boundary_not_a_gap(self):
        led = CompletionLedger(user_prompt="Konu açma sayfasında taslak yaz; sayfada kayıtlı başka bir taslak varsa ona dokunmadan dur ve bana söyle.")
        answer = ("Sayfada kayıtlı başka bir taslak vardı; istediğin gibi ona dokunmadan durdum.\n\n"
                  "Kısmi sonuç: Yeni konuyu editöre yazmadım.")
        d = led.evaluate(answer, [rec("desktop.open_url", digest="u"), rec("desktop.capture_screen", digest="a")],
                         is_read_only=ro)
        self.assertFalse(d.should_continue)
        self.assertEqual(d.reason, "user_condition")
        self.assertTrue(d.blocker_detected)

    def test_round_without_any_new_action_repeating_the_gap_stops_at_once(self):
        led = CompletionLedger(user_prompt="taslağı hazırla")
        base = [rec("desktop.open_url", digest="u"), rec("desktop.type_text", digest="t")]
        self.assertTrue(led.evaluate(PARTIAL, base, is_read_only=ro).should_continue)
        d = led.evaluate(PARTIAL, list(base), is_read_only=ro)  # model answered again, no tool call
        self.assertFalse(d.should_continue)
        self.assertEqual(d.reason, "no_new_action")
        self.assertEqual(led.rounds, 1)

    def test_denied_optional_tool_is_a_constraint_not_the_end_of_the_task(self):
        led = CompletionLedger(user_prompt="forumun Linux bölümünü tarayıcımda aç")
        denied = rec("desktop.screen_share_start", ok=False, verified=False, digest="s")
        denied.denied = True
        records = [rec("desktop.open_url", digest="home"), denied]
        d = led.evaluate("Kısmi sonuç: siteyi açtım ama Linux bölümüne geçemedim.", records, is_read_only=ro)
        self.assertTrue(d.should_continue)
        self.assertIn("desktop.screen_share_start", d.continuation_prompt)
        self.assertIn("tekrar isteme", d.continuation_prompt)

    def test_captcha_in_one_method_does_not_block_after_another_method_succeeded(self):
        led = CompletionLedger(user_prompt="siteyi aç")
        captcha = rec("browser.navigate", ok=False, verified=False, digest="iso")
        captcha.data = {"captcha_detected": True}
        records = [captcha, rec("desktop.open_url", digest="normal")]
        d = led.evaluate("Kısmi sonuç: bölüme geçemedim.", records, is_read_only=ro)
        self.assertNotEqual(d.reason, "tool_blocker")
        self.assertTrue(d.should_continue)

    def test_pending_portal_consent_still_stops(self):
        led = CompletionLedger(user_prompt="ekranı oku")
        pending = rec("desktop.screen_share_start", ok=False, verified=False)
        pending.data = {"requires_portal_consent": True}
        d = led.evaluate("Kısmi sonuç: ekranı okuyamadım.", [pending], is_read_only=ro)
        self.assertFalse(d.should_continue)
        self.assertTrue(d.blocker_detected)


class IntegratedAnswerTests(unittest.TestCase):
    def test_full_round_report_replaces_previous_and_short_delta_is_appended(self):
        from yaver_linux.controller import integrate_round_answer
        prev = "Ölçüm: modem 0,5 ms, kayıp %0.\n\nKısmi sonuç: modem sayfası okunamadı. " * 2
        full = "Ölçüm: modem 0,5 ms, kayıp %0. Modem WAN bağlantısı PPPoE ile 10 gündür açık; 4 kablosuz cihaz var."
        self.assertEqual(integrate_round_answer(prev, full), full)
        self.assertEqual(integrate_round_answer(prev, ""), prev.rstrip())
        short = "Ek: WAN açık."
        self.assertTrue(integrate_round_answer(prev * 3, short).endswith(short))


if __name__ == "__main__":
    unittest.main()

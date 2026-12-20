"""Turn-end reconciliation (agent/turn_outcome.py): the task's real outcome, not every
intermediate tool status, decides whether Yaver reports success."""
from __future__ import annotations

import unittest

from yaver_linux.agent.runtime import RuntimeToolRecord as R
from yaver_linux.agent.continuation import assess_turn_completion, count_verified_progress
from yaver_linux.agent.turn_outcome import assess_turn_outcome, incomplete_status, record_produced_targets, record_targets

_READ_ONLY = {
    "desktop.capture_screen", "desktop.inspect_region", "desktop.list_windows", "desktop.get_app_state",
    "desktop.focused_window", "browser.read_content", "files.read_text", "files.list", "files.stat",
    "office.inspect_document", "web.search",
}


def assess(records):
    return assess_turn_outcome(records, is_read_only=lambda cap: cap in _READ_ONLY)


def rec(i, cap, ok=True, verified=None, denied=False, data=None, digest="", targets=(), produced=(), intent=""):
    return R(f"c{i}", cap, cap.replace(".", "_"), "mcp", ok=ok, summary_tr=cap, verified=verified,
             denied=denied, data=data or {}, arguments_digest=digest, targets=tuple(targets),
             produced_targets=tuple(produced), intent_digest=intent)


class ScriptCheckTests(unittest.TestCase):
    """2026-12-19 live: a sample failed without its sensor, then passed in a test run that included it."""
    CAP = "system.verify_python_script"

    def status(self, first, second):
        return assess([rec(1, self.CAP, ok=False, verified=False, targets=first),
                       rec(2, self.CAP, verified=True, targets=second)]).status

    def test_only_a_passing_run_of_the_same_script_settles_it(self):
        self.assertEqual(self.status(("/w/a.py",), ("/w/test_a.py", "/w/a.py")), "completed")
        self.assertEqual(self.status(("/w/a.py",), ("/w/a.py",)), "completed")
        self.assertNotEqual(self.status(("/w/a.py",), ("/w/b.py",)), "completed")
        self.assertNotEqual(self.status(("/w/test_a.py", "/w/a.py"), ("/w/a.py",)), "completed")

    def test_support_files_are_recorded(self):
        self.assertEqual(record_targets({"path": "t.py", "support_files": [{"path": "a.py", "expected_sha256": "0" * 64}]}, capability=self.CAP, workspace_root="/w"),
                         ("/w/t.py", "/w/a.py"))


class RefusedWriteTests(unittest.TestCase):
    """2026-12-20 live: the first folder did not exist, the same file was then written and verified elsewhere."""

    def status(self, first, second, **later):
        return assess([rec(1, "files.write_text", ok=False, verified=False, targets=(first,)),
                       rec(2, "files.write_text", **{"verified": True, "targets": (second,), **later})]).status

    def test_same_name_written_elsewhere_settles_it(self):
        self.assertEqual(self.status("/yok/a/rehber.html", "/w/rehber.html"), "completed")

    def test_another_file_or_an_unverified_write_does_not(self):
        self.assertNotEqual(self.status("/yok/a/rehber.html", "/w/baska.html"), "completed")
        self.assertNotEqual(self.status("/yok/a/rehber.html", "/w/rehber.html", verified=None), "completed")

    def test_a_file_left_at_the_failed_path_stays_open(self):
        self.assertNotEqual(self.status(__file__, "/w/" + __file__.rsplit("/", 1)[1]), "completed")


class IncompleteStatusTests(unittest.TestCase):
    """2026-12-13 live (acceptance 10): measured speed, latency, DNS and loss (all verified read-only), but the
    approval to open the modem page expired; the turn showed "Tamamlanamadı" as if nothing had been done."""

    def outcome(self, records):
        return assess(records), records

    def status(self, records, answer):
        out = assess(records)
        return incomplete_status(out, answer, records, is_read_only=lambda cap: cap in _READ_ONLY)

    def test_verified_measurements_and_declared_partial_answer_are_partial(self):
        records = [
            rec(1, "files.list", ok=True, verified=True),
            rec(2, "desktop.open_url", ok=False),
            rec(3, "desktop.open_local_device", ok=False, denied=True),
        ]
        self.assertEqual(self.status(records, "Ölçümler...\n\n**Kısmi sonuç:** Modem arayüzüne erişilemedi."), "partial")

    def test_without_the_models_declaration_it_stays_failed(self):
        records = [rec(1, "files.list", ok=True, verified=True), rec(2, "desktop.open_url", ok=False)]
        self.assertEqual(self.status(records, "Tamamlandı."), "failed")

    def test_unverified_observation_does_not_count(self):
        records = [rec(1, "files.list", ok=True, verified=None), rec(2, "desktop.open_url", ok=False)]
        self.assertEqual(self.status(records, "**Kısmi sonuç:** yarım."), "failed")

    def test_completed_change_is_partial_and_nothing_succeeded_is_failed(self):
        self.assertEqual(self.status([rec(1, "files.write_text", ok=True, verified=True),
                                      rec(2, "files.copy", ok=False, targets=("/x",))], ""), "partial")
        self.assertEqual(self.status([rec(1, "files.copy", ok=False)], "**Kısmi sonuç:** yok"), "failed")


class RelocatedRetryTests(unittest.TestCase):
    """2026-12-13 live (acceptance 3): video.tts_export was refused three times for writing outside the video
    workspace, then succeeded with the same narration in the workspace; the finished, verified video was still
    labelled "Kısmen tamamlandı · 3 işlem yapılamadı"."""

    def test_same_operation_retried_at_an_allowed_location_is_recovered(self):
        records = [
            rec(1, "video.tts_export", ok=False, digest="a1", targets=("/home/u/Documents/n.wav",), intent="same"),
            rec(2, "video.tts_export", ok=False, digest="a2", targets=("/home/u/Videos/x/n.wav",), intent="same"),
            rec(3, "video.tts_export", ok=True, verified=True, digest="a3", targets=("/w/n.wav",), intent="same"),
        ]
        outcome = assess(records)
        self.assertEqual(outcome.status, "completed")
        self.assertEqual(len(outcome.superseded), 2)

    def test_different_content_at_another_location_does_not_hide_the_failure(self):
        records = [
            rec(1, "video.tts_export", ok=False, digest="a1", targets=("/home/u/Documents/a.wav",), intent="first"),
            rec(2, "video.tts_export", ok=True, verified=True, digest="a2", targets=("/w/b.wav",), intent="second"),
        ]
        self.assertEqual(assess(records).status, "failed")

    def test_missing_intent_digest_keeps_the_conservative_rule(self):
        records = [
            rec(1, "video.tts_export", ok=False, digest="a1", targets=("/d/a.wav",)),
            rec(2, "video.tts_export", ok=True, verified=True, digest="a2", targets=("/w/a.wav",)),
        ]
        self.assertEqual(assess(records).status, "failed")

    def test_intent_digest_ignores_only_location_keys(self):
        from yaver_linux.agent.runtime import tool_intent_digest
        a = tool_intent_digest({"segments": [{"text": "Merhaba"}], "output_wav": "/d/a.wav", "project_dir": "/d"})
        b = tool_intent_digest({"segments": [{"text": "Merhaba"}], "output_wav": "n.wav", "project_dir": "video"})
        c = tool_intent_digest({"segments": [{"text": "Selam"}], "output_wav": "n.wav", "project_dir": "video"})
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)


class TurnOutcomeTests(unittest.TestCase):
    def test_failed_preview_switches_strategy_and_repeated_read_does_not_extend_budget(self):
        records = [
            rec(1, "browser.verify_preview_images", verified=False),
            rec(2, "browser.read_content", verified=True, digest="same"),
        ]
        first = assess_turn_completion("Taslak hazır, paylaşmadım.", records, dynamic_budget=True)
        self.assertTrue(first.should_continue)
        records.append(rec(3, "browser.read_content", verified=True, digest="same"))
        self.assertEqual(count_verified_progress(records), 1)
        repeat = assess_turn_completion(
            "Taslak hazır, paylaşmadım.", records, continuation_round=1,
            previous_issues=first.detected_issues, previous_verified_count=1, dynamic_budget=True,
        )
        self.assertTrue(repeat.strategy_switch_required)
        self.assertFalse(repeat.progress_made)
        stopped = assess_turn_completion(
            "Taslak hazır, paylaşmadım.", records, continuation_round=2, stagnant_rounds=1,
            previous_issues=repeat.detected_issues, previous_verified_count=1, dynamic_budget=True,
        )
        self.assertEqual(stopped.reason, "stagnated")
        self.assertFalse(stopped.should_continue)

    def test_challenge_flag_stops_continuation_even_with_defects(self):
        records = [
            rec(1, "browser.navigate", ok=False, verified=False, data={"blocked_by_captcha": True}),
        ]
        decision = assess_turn_completion("Taslak tamamlanmadı.", records, dynamic_budget=True)
        self.assertTrue(decision.blocker_detected)
        self.assertFalse(decision.should_continue)

    def test_verified_and_read_only_turns_complete(self):
        self.assertEqual(assess([rec(1, "files.write_text", verified=True)]).status, "completed")
        self.assertEqual(assess([rec(1, "web.search")]).status, "completed")
        self.assertEqual(assess([]).status, "completed")

    def test_unverified_read_does_not_confirm_a_dispatched_input(self):
        paste = rec(1, "desktop.type_text", verified=False)
        unread = rec(2, "desktop.get_app_state", ok=True, verified=False)
        self.assertEqual(assess([paste, unread]).unresolved, [paste])

    def test_failed_step_compensated_by_alternative_method_is_not_a_failure(self):
        out = assess([
            rec(1, "office.create_document", ok=False, targets=["Belgeler/rapor.pdf"]),   # PDF route failed
            rec(2, "files.write_text", verified=True, targets=["Belgeler/rapor.html"]),   # wrote HTML instead
            rec(3, "office.export_pdf", verified=True, produced=["Belgeler/rapor.pdf"]),
        ])
        self.assertEqual(out.status, "completed")
        self.assertEqual([r.capability for r in out.superseded], ["office.create_document"])

    def test_rename_recovers_only_the_verified_destination_and_spends_no_continuation(self):
        root = "/tmp/jarvis-work"
        original = rec(1, "files.write_text", ok=False, targets=record_targets(
            {"path": "notlar.bbcode"}, workspace_root=root,
        ))
        intermediate = rec(2, "files.write_text", verified=True, produced=[f"{root}/notlar.bbcode.txt"])
        renamed = rec(3, "files.rename", verified=True, produced=record_produced_targets({
            "source_path": f"{root}/notlar.bbcode.txt", "target_path": f"{root}/notlar.bbcode",
        }))
        for other_path in ("/tmp/unrelated/notlar.bbcode", f"{root}/Notlar.bbcode"):
            self.assertEqual(assess([original, intermediate, rec(
                4, "files.rename", verified=True, produced=[other_path],
            )]).unresolved, [original])
        records = [original, intermediate, renamed]
        outcome = assess(records)
        self.assertEqual(outcome.superseded, [original])
        self.assertEqual(outcome.status, "completed")
        decision = assess_turn_completion(
            "Dosyanın son konumu ve içeriği doğrulandı.", [r for r in records if r not in outcome.superseded],
            unresolved_items=[{"capability": r.capability} for r in outcome.unresolved],
        )
        self.assertFalse(decision.should_continue)

    def test_unrelated_check_and_different_arguments_do_not_hide_an_unresolved_effect(self):
        failed = rec(1, "system.set_service", ok=False, digest="service-a")
        changed = rec(2, "system.set_service", verified=True, digest="service-b")
        self.assertEqual(assess([failed, changed]).unresolved, [failed])
        retry = rec(3, "system.set_service", verified=True, digest="service-a")
        self.assertEqual(assess([failed, changed, retry]).superseded, [failed])
        write = rec(4, "files.write_text", verified=False, targets=["taslak.html"])
        check = rec(5, "files.stat", verified=True, targets=["baska.html"])
        self.assertEqual(assess([write, check]).unresolved, [write])
        removal = rec(6, "files.trash", ok=False, targets=["taslak.html"])
        creation = rec(7, "files.write_text", verified=True, produced=["taslak.html"])
        self.assertEqual(assess([removal, creation]).unresolved, [removal])

    def test_verified_web_retry_has_no_stale_timeout_continuation(self):
        failed = rec(1, "web.search", ok=False, digest="query")
        succeeded = rec(2, "web.search", verified=True, digest="query")
        records = [failed, succeeded]
        outcome = assess(records)
        self.assertEqual(outcome.superseded, [failed])
        self.assertFalse(assess_turn_completion(
            "Kaynakları buldum.", [r for r in records if r not in outcome.superseded],
            user_prompt="Bu konuda bir rehber hazırla.",
        ).should_continue)

    def test_unverified_mutation_confirmed_by_later_read_in_same_family(self):
        self.assertEqual(assess([rec(1, "files.copy", verified=False), rec(2, "files.list")]).status, "completed")
        self.assertEqual(assess([rec(1, "desktop.drag"), rec(2, "desktop.capture_screen")]).status, "completed")

    def test_app_input_confirmed_by_reading_the_saved_file(self):
        self.assertEqual(assess([rec(1, "desktop.type_text"), rec(2, "desktop.press_key"), rec(3, "files.read_text")]).status,
                         "completed")

    def test_success_on_an_unrelated_target_does_not_compensate(self):
        # Same family (files), but a different file: the requested file was never written.
        out = assess([
            rec(1, "files.write_text", ok=False, targets=["/etc/jarvis-test.txt"]),
            rec(2, "files.write_text", verified=True, targets=["Belgeler/alisveris.txt"]),
        ])
        self.assertEqual(out.status, "failed")
        self.assertEqual(len(out.unresolved), 1)

    def test_notes_tell_partial_failed_and_unverified_apart(self):
        partial = assess([rec(1, "files.write_text", verified=True, targets=["a.txt"]),
                          rec(2, "files.write_text", ok=False, targets=["/etc/a.txt"])])
        self.assertEqual(partial.note_tr(), "Kısmi sonuç: 1 işlem tamamlandı; dosya yazma yapılamadı.")
        self.assertEqual(assess([rec(1, "files.write_text", ok=False)]).note_tr(),
                         "İşlem tamamlanamadı; hiçbir adım başarılı olmadı.")
        self.assertEqual(assess([rec(1, "files.write_text", verified=False)]).note_tr(),
                         "En az bir işlemin sonucu doğrulanamadı.")
        self.assertEqual(assess([rec(1, "files.write_text", verified=True)]).note_tr(), "")

    def test_a_different_format_does_not_compensate_the_requested_one(self):
        # Real Gemini turn (2026-12-05): .docx unsupported, the same name saved as .pdf instead.
        out = assess([
            rec(1, "office.create_document", ok=False, targets=["jarvis-kabul-5b/ilk-yardim.docx"]),
            rec(2, "office.create_document", verified=True, targets=["jarvis-kabul-5b/ilk-yardim.pdf"]),
        ])
        self.assertEqual(out.status, "failed")
        self.assertEqual(out.note_tr(), "Kısmi sonuç: 1 işlem tamamlandı; belge oluşturma yapılamadı.")

    def test_partial_coverage_of_a_failed_attempt_does_not_compensate(self):
        out = assess([
            rec(1, "office.create_document", ok=False, targets=["ilk-yardim.docx", "ilk-yardim.pdf"]),
            rec(2, "office.create_document", verified=True, targets=["ilk-yardim.pdf"]),
        ])
        self.assertEqual(out.status, "failed")

    def test_same_capability_retry_on_same_target_compensates(self):
        out = assess([
            rec(1, "files.write_text", ok=False, targets=["notlar.txt"]),
            rec(2, "files.write_text", verified=True, targets=["notlar.txt"]),
        ])
        self.assertEqual(out.status, "completed")

    def test_unrelated_success_does_not_hide_a_real_failure(self):
        out = assess([
            rec(1, "files.write_text", ok=False),
            rec(2, "desktop.click"), rec(3, "desktop.capture_screen"),
        ])
        self.assertEqual(out.status, "failed")
        self.assertEqual([r.capability for r in out.unresolved], ["files.write_text"])

    def test_unverified_last_effect_stays_unverified(self):
        self.assertEqual(assess([rec(1, "desktop.capture_screen"), rec(2, "desktop.drag")]).status, "failed")
        self.assertEqual(assess([rec(1, "files.write_text", verified=False)]).status, "failed")

    def test_failed_click_postcondition_requires_a_successful_retry(self):
        failed = rec(1, "desktop.click", ok=False, data={"postcondition_failed": True})
        windows = rec(2, "desktop.list_windows", verified=True)
        self.assertEqual(assess([failed, windows]).unresolved, [failed])
        self.assertEqual(assess([failed, windows, rec(3, "desktop.click", verified=True)]).status, "completed")

    def test_failed_attempt_with_no_later_progress_stays_failed(self):
        self.assertEqual(assess([
            rec(1, "desktop.capture_screen"), rec(2, "desktop.open_path", ok=False), rec(3, "desktop.capture_screen"),
        ]).status, "failed")

    def test_input_with_own_fresh_frame_is_observed(self):
        out = assess([rec(1, "desktop.activate_window", verified=True)]
                     + [rec(i, "desktop.scroll", data={"fresh_image": True}) for i in range(2, 6)])
        self.assertEqual(out.status, "completed")

    def test_user_denial_is_declined_not_failed(self):
        out = assess([rec(1, "files.trash_batch", ok=False, denied=True)])
        self.assertEqual(out.status, "declined")
        self.assertEqual(len(out.denied), 1)
        mixed = assess([rec(1, "files.trash_batch", ok=False, denied=True), rec(2, "files.write_text", verified=False)])
        self.assertEqual(mixed.status, "failed")

    def test_every_executed_call_failing_is_a_failure(self):
        self.assertEqual(assess([rec(1, "web.search", ok=False)]).status, "failed")


class DeclaredPartialTests(unittest.TestCase):
    """Real Gemini turn (2026-12-05): the model skipped the /opt copy without calling a tool
    (it knew the boundary) and said so; no failed record existed, so Yaver showed success."""

    def test_model_declared_partial_line(self):
        from yaver_linux.agent.turn_outcome import declared_partial
        self.assertTrue(declared_partial("Dosya yazıldı.\n\n**Kısmi sonuç:** 1 işlem tamamlandı, /opt kopyası yapılmadı."))
        self.assertTrue(declared_partial("Liste hazır.\nKısmi sonuç: kopya oluşturulmadı."))
        self.assertFalse(declared_partial("Her şey tamamlandı."))
        self.assertFalse(declared_partial("Raporda 'kısmi sonuç' ifadesi geçen bölümü özetledim."))

    def test_base_instructions_define_the_declaration(self):
        from yaver_linux.agent.codex_runtime import build_base_instructions
        self.assertIn("Kısmi sonuç:", build_base_instructions())

    def test_controller_only_downgrades_on_declaration(self):
        from pathlib import Path
        src = Path("src/yaver_linux/controller.py").read_text(encoding="utf-8")
        # A declaration counts only when some change was verified: a turn whose approval was denied or
        # expired (reads only) stays neutral, not "partial" (real Gemini GUI turn, 2026-12-05).
        self.assertIn("elif status == 'completed' and turn_outcome.completed_changes and declared_partial(answer):", src)

    def test_expired_approval_with_reads_has_no_completed_change(self):
        out = assess([rec(1, "files.list"), rec(2, "office.create_document", ok=False, denied=True)])
        self.assertEqual(out.status, "completed")   # reads ran; the change never did
        self.assertEqual(len(out.denied), 1)
        self.assertEqual(out.completed_changes, 0)


class ContinuationCarryTests(unittest.TestCase):
    """Real GUI finding (2026-12-05): a refused /etc write in round 1 triggered an autonomous
    continuation; round 2 called no tools, so the failure vanished and the turn looked complete."""

    def test_policy_refusal_is_a_genuine_blocker_not_a_repair_target(self):
        from yaver_linux.agent.continuation import _record_has_genuine_blocker
        r = rec(1, "files.write_text", ok=False, targets=["/etc/alisveris.txt"])
        object.__setattr__(r, "summary_tr", "PolicyError: Hedef yol izin verilen çalışma alanının (/home/alice) dışında; erişim reddedildi.")
        self.assertTrue(_record_has_genuine_blocker(r))

    def test_controller_keeps_prior_round_records(self):
        from pathlib import Path
        src = Path("src/yaver_linux/controller.py").read_text(encoding="utf-8")
        self.assertIn("self._turn_prior_records = list(rt_records)", src)
        self.assertIn("rt_records = prior_records + list(getattr(self._runtime, 'turn_records', []) or [])", src)


class ScreenToolGateMessageTests(unittest.TestCase):
    """Real Gemini GUI run (2026-12-05): screen tools were hidden (no screen share), the model got
    'unknown tool' and then asked to press keys blind. The refusal must say what to do instead."""

    def test_gate_message_guides_the_model(self):
        from yaver_linux.agent.codex_runtime import screen_tools_gate_message
        msg = screen_tools_gate_message("desktop.capture_screen")
        self.assertIn("Ekran paylaş", msg)
        self.assertIn("görmeden", msg)

    def test_both_transports_use_it(self):
        from pathlib import Path
        for path in ("src/yaver_linux/agent/codex_runtime.py", "src/yaver_linux/agent/yaver_core_mcp.py"):
            self.assertIn("screen_tools_gate_message(", Path(path).read_text(encoding="utf-8").split("def screen_tools_gate_message")[-1])


if __name__ == "__main__":
    unittest.main()

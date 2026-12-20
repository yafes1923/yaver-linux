"""Common provider contract, evidence isolation and bounded handoff."""
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.continuation import CompletionLedger
from yaver_linux.agent.preference_contract import TaskContractStore, resolve_active_preferences
from yaver_linux.agent.runtime import RuntimeToolRecord
from yaver_linux.agent.strategy_monitor import TurnStrategyMonitor
from yaver_linux.agent.turn_outcome import assess_turn_outcome, declared_partial
from yaver_linux.learning.shared_runtime import SharedLearningRuntimeBridge
from yaver_linux.learning.store import LearningStore


def record(cap, verified=True, digest="a", **data):
    return RuntimeToolRecord(digest, cap, cap, "yaver", True, cap, verified=verified,
                             arguments_digest=digest, data=data)


def preview_task():
    ledger = CompletionLedger(user_prompt="Tasarımın gerçek önizlemesini kontrol et")
    ledger.attach_contract_criteria([dict(criterion_id="query:target_preview", kind="target_preview")])
    return ledger


class DecisionEvidenceTests(unittest.TestCase):
    def test_provider_override_does_not_leak_via_advisory(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = LearningStore(Path(tmp) / "learning.sqlite3")
            self.addCleanup(store.close)
            text = "Terminal komutlarını fish kabuğuna uygun yaz."
            store.upsert_lesson(kind="working_method", scope_key="shell:commands", title_tr="Terminal",
                                lesson_tr=text, status="active", trust_tier="verified_auto")
            contracts = TaskContractStore(Path(tmp) / "contracts.json")
            bridge = SharedLearningRuntimeBridge(store, contract_store=contracts,
                                                 memory_notes_getter=lambda: [dict(id="s", text=text)])
            for provider in ("codex", "antigravity_acp", "openai_api"):
                with self.subTest(provider=provider):
                    def run(query):
                        return bridge.build_per_turn_advisory_context(
                            provider=provider, conversation_id="chat", user_query=query)
                    self.assertIn("shell_preference", str(run("Terminal komutlarını açıkla")["contract_criteria"]))
                    result = run("Bu kez Bash sözdizimi ile terminal komutlarını ver")
                    self.assertNotIn(text, result["turn_context_block"])
                    self.assertNotIn("shell_preference", str(result["contract_criteria"]))
                    run("Eski taslağı sil ve gerçek önizlemeyi doğrula")
                    self.assertNotIn("explicit_replace_draft", str(run("Devam et")["contract_criteria"]))
                    self.assertFalse(run("Hava bugün nasıl?")["contract_criteria"])
                    self.assertFalse(contracts.load_criteria("chat"))

    def test_memory_scope_and_expiration(self):
        notes = [dict(text="Komut tercihi fish", id=str(i), **flags) for i, flags in enumerate([
            dict(scopeType="conversation", scopeId="other"), dict(trustTier="external_research"),
            dict(trust_tier="quarantined"), dict(validUntil="2000-01-01"), dict(supersededBy="new")])]
        contract = resolve_active_preferences(conversation_id="c", user_query="Terminal komutu ver",
                                              memory_notes=notes)
        self.assertFalse(contract.personal_preferences)

    def test_no_delete_on_conflicting_turn(self):
        c = resolve_active_preferences(conversation_id="c", user_query="Taslağı koru, sadece sondaki boş satırı sil")
        self.assertNotIn("explicit_replace_draft", [item.kind for item in c.criteria])

    def test_offer_and_screenshot_are_not_insertion(self):
        rows = [record("desktop.paste_image", False, image_offered=True), record("desktop.capture_screen")]
        outcome = assess_turn_outcome(rows, is_read_only=lambda cap: cap.endswith("capture_screen"))
        self.assertEqual(outcome.unresolved, rows[:1])
        ledger = preview_task()
        self.assertTrue(ledger.evaluate("Bitti", rows).should_continue)
        self.assertIn("query:target_preview", ledger.open)

    def test_paste_is_settled_when_the_same_image_went_in_another_way(self):
        """2026-12-20, live: the image was visible in the forum preview, yet the first paste kept the turn "partial"."""
        from dataclasses import replace
        from yaver_linux.agent.strategy_monitor import compact_record_data
        hosted = compact_record_data({"ok": True, "verified": True, "url": "https://h.example/a.png",
                                      "bbcode": "[IMG]https://h.example/a.png[/IMG]"})
        paste = replace(record("desktop.paste_image", False, image_offered=True), targets=("/ws/a.png",))
        look = record("desktop.capture_screen")
        def run(data, target="/ws/a.png", after=(look,)):
            moved = replace(record("media.transfer_image", digest="b"), targets=(target,), data=data)
            return assess_turn_outcome([paste, moved, *after], is_read_only=lambda cap: cap.endswith("capture_screen"))
        self.assertEqual(run(hosted).status, "completed")
        self.assertEqual(run(hosted, target="/ws/b.png").unresolved, [paste])
        self.assertEqual(run(hosted, after=()).unresolved, [paste])
        self.assertEqual(run({"ok": True}).unresolved, [paste])  # only prepared locally

    def test_preview_must_follow_edit_on_same_document(self):
        rows = [record("browser.fill_input", tab_id="page", nav_generation=1)]
        ledger = preview_task()
        for tab, gen in [("other", 1), ("page", 2), ("page", 1)]:
            rows.append(record("browser.verify_preview_images", tab_id=tab, nav_generation=gen, preview_visible=True))
            ledger.evaluate("Kontrol", rows)
            self.assertEqual("query:target_preview" in ledger.met, (tab, gen) == ("page", 1))
        ledger.evaluate("Kontrol", rows + rows[:1])
        self.assertNotIn("query:target_preview", ledger.met)

    def test_contract_only_gap_at_zero_quota_is_not_complete(self):
        ledger = preview_task()
        d = ledger.evaluate("Hazır", [record("files.write_text")], remaining_quota_pct=0)
        self.assertFalse(d.should_continue)
        self.assertEqual(d.reason, "budget_exhausted")
        self.assertTrue(ledger.resume().open)
        self.assertFalse(ledger.verified_subtasks())

    def test_semantic_plan_needs_distinct_evidence_without_keyword_match(self):
        monitor = TurnStrategyMonitor()
        monitor.update_plan([dict(step=s, status="completed", verify_with="files.stat")
                             for s in ("Alfa", "Beta")])
        ledger = CompletionLedger(user_prompt="İkisini de denetle")
        one = record("files.stat")
        self.assertTrue(ledger.evaluate("Bitti", [one, one], plan_items=monitor.plan_steps).should_continue)
        two = record("files.stat", digest="b")
        self.assertEqual(ledger.evaluate("Bitti", [one, two], plan_items=monitor.plan_steps).reason, "complete")
        self.assertEqual(ledger.resume().verified_subtasks(), ["Alfa", "Beta"])

    def test_unverified_result_is_partial(self):
        self.assertTrue(declared_partial("Modül toplamını doğrulamadım."))

    def test_pending_approval_precedes_contract(self):
        decision = preview_task().evaluate("Hazır", [record("browser.upload_file")], has_pending_approval=True)
        self.assertFalse(decision.should_continue)
        self.assertTrue(decision.blocker_detected)

    def test_insufficient_privilege_preserves_unverified_measurement(self):
        ledger = CompletionLedger(user_prompt="Ölçümü yap")
        d = ledger.evaluate("Yönetici yetkisi gerektiği için doğrulanamadı.", [record("system.hardware_inventory")])
        self.assertFalse(d.should_continue)
        self.assertTrue(d.blocker_detected)
        self.assertTrue(ledger.open)

    def test_installed_memory_requires_complete_public_slot_data(self):
        from unittest.mock import patch
        from yaver_linux.system_info import _installed_ram_bytes
        first = "MEMORY_ARRAY_NUM_DEVICES=2"
        sizes = "MEMORY_DEVICE_0_SIZE=4294967296\n"
        for second, expected in [("MEMORY_DEVICE_1_PRESENT=0", 4 << 30),
                                 ("MEMORY_DEVICE_1_SIZE=8589934592", 12 << 30),
                                 ("MEMORY_DEVICE_1_PRESENT=1", None), ("", None),
                                 ("MEMORY_DEVICE_1_SIZE=unknown", None)]:
            with patch("yaver_linux.system_info._run_readonly_cmd",
                       side_effect=[(True, first), (True, sizes + second)]) as read:
                self.assertEqual(_installed_ram_bytes(), expected)
                for call in read.call_args_list:
                    self.assertNotIn("SERIAL", str(call))
                    self.assertIn("--property=", str(call))

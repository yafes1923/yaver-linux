"""Birleşik Etkin Tercih Katmanı, Kalıcı Görev Sözleşmesi ve Genel Çıktı Denetimi Testleri."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import tempfile
import unittest

from yaver_linux.agent.continuation import CompletionLedger
from yaver_linux.agent.preference_contract import (
    TaskContractStore,
    resolve_active_preferences,
)
from yaver_linux.learning.shared_runtime import SharedLearningRuntimeBridge
from yaver_linux.learning.store import LearningStore


@dataclass
class _Rec:
    capability: str
    ok: bool = True
    verified: bool = True
    denied: bool = False
    summary_tr: str = ""
    arguments_digest: str = ""
    targets: tuple[str, ...] = ()


class UnifiedPreferenceContractTests(unittest.TestCase):
    def test_merges_memory_and_learning_separates_categories_and_respects_current_override(self):
        mem_notes = [
            {"id": "m1", "text": "Forum rehberlerinde şema veya yazılı görsel kullanılırken mümkün olduğunca Türkçe olanlar tercih edilsin", "updated_ts": 200.0},
            {"id": "m2", "text": "Komut tercihi: Linux komutları fish kabuğuna uygun verilsin.", "updated_ts": 100.0},
            {"id": "m3", "text": "İşletim sistemi: CachyOS (Linux).", "updated_ts": 50.0},
        ]
        lessons = [
            {"id": "l1", "kind": "user_correction", "lesson_tr": "Rehber ve sunumlarda başlıklar renkli, anlatım emojisiz olsun.", "updated_at": 210.0},
            {"id": "l2", "kind": "working_method", "lesson_tr": "Taslak önizlemesinde görseller aynı boyutta ve başlık rengi gövde renginden farklı olmalı.", "updated_at": 150.0},
        ]
        skills = [{"slug": "pdf_export", "title_tr": "PDF Dışa Aktar", "description_tr": "Temiz PDF üretir"}]

        # 1. PDF / Presentation / Forum content task -> merges memory + learning preferences cleanly
        c_doc = resolve_active_preferences(
            conversation_id="conv-1",
            user_query="Linux güvenlik sunumu ve PDF rehberi hazırla",
            memory_notes=mem_notes,
            learning_lessons=lessons,
            skills=skills,
        )
        kinds = {c.kind for c in c_doc.criteria}
        self.assertIn("visual_language", kinds)
        self.assertIn("heading_color", kinds)
        self.assertIn("no_emoji", kinds)
        self.assertNotIn("shell_preference", kinds)
        block = c_doc.to_prompt_block()
        self.assertIn("[ETKİN KULLANICI TERCİHLERİ", block)
        self.assertIn("[ÖĞRENİLMİŞ YÖNTEMLER]", block)
        self.assertIn("[DOĞRULANMIŞ BECERİLER]", block)

        # 2. Shell task -> recalls fish shell preference, NOT forum visual rules
        c_sh = resolve_active_preferences(
            conversation_id="conv-2",
            user_query="pacman paket güncelleme komutu ver",
            memory_notes=mem_notes,
            learning_lessons=lessons,
        )
        self.assertEqual({c.kind for c in c_sh.criteria}, {"shell_preference"})

        # 3. Current-turn user instruction overrides conflicting old preference
        c_ov = resolve_active_preferences(
            conversation_id="conv-3",
            user_query="İngilizce infografik oluştur ve renksiz başlık olsun",
            memory_notes=mem_notes,
            learning_lessons=lessons,
        )
        ov_kinds = {c.kind for c in c_ov.criteria}
        self.assertNotIn("visual_language", ov_kinds)
        self.assertNotIn("heading_color", ov_kinds)
        self.assertGreaterEqual(len(c_ov.overridden_notes), 2)

        # 4. Casual greeting -> zero bloat
        c_hey = resolve_active_preferences(
            conversation_id="conv-4",
            user_query="hey",
            memory_notes=mem_notes,
            learning_lessons=lessons,
        )
        self.assertEqual(c_hey.criteria, [])
        self.assertEqual(c_hey.personal_preferences, [])

    def test_contract_persists_across_continuation_provider_switch_restart_and_enforces_in_ledger(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = LearningStore(root / "learning.sqlite3")
            cstore = TaskContractStore(root / "task-contracts.json")
            mem_notes = [
                {"id": "m1", "text": "Forum rehberlerinde şema veya yazılı görsel kullanılırken mümkün olduğunca Türkçe olanlar tercih edilsin", "updated_ts": 200.0},
            ]
            bridge = SharedLearningRuntimeBridge(
                store,
                memory_notes_getter=lambda: mem_notes,
                contract_store=cstore,
            )

            # Turn 1 on Codex: builds and persists contract
            adv1 = bridge.build_per_turn_advisory_context(
                provider="codex",
                user_query="TurkHackTeam'de Linux başlangıç rehberi konusu aç",
                conversation_id="conv-tht-99",
            )
            self.assertTrue(adv1["injected"])
            self.assertTrue(any(c["kind"] == "visual_language" for c in adv1["contract_criteria"]))

            # Restart + provider switch to Antigravity ACP + short verification turn ("e doğrula ama yayınlama")
            cstore2 = TaskContractStore(root / "task-contracts.json")
            bridge2 = SharedLearningRuntimeBridge(
                store,
                memory_notes_getter=lambda: mem_notes,
                contract_store=cstore2,
            )
            adv2 = bridge2.build_per_turn_advisory_context(
                provider="antigravity_acp",
                user_query="e doğrula ama yayınlama",
                conversation_id="conv-tht-99",
            )
            self.assertTrue(any(c["kind"] == "visual_language" for c in adv2["contract_criteria"]))

            # CompletionLedger flags open visual_language criterion when web.search_images used instead of media.generate_image
            ledger = CompletionLedger(user_prompt="TurkHackTeam'de Linux rehberi aç")
            ledger.attach_contract_criteria(adv2["contract_criteria"])
            ledger.evaluate(
                "Taslak hazırlandı.",
                [_Rec("web.search_images"), _Rec("desktop.type_text")],
            )
            self.assertIn("pref:visual_language_tr", ledger.open)

            # Once media.generate_image succeeds, criterion is met and closed
            ledger.evaluate(
                "Türkçe görsel üretildi ve eklendi.",
                [_Rec("media.generate_image"), _Rec("desktop.paste_image")],
            )
            self.assertIn("pref:visual_language_tr", ledger.met)
            self.assertNotIn("pref:visual_language_tr", ledger.open)

            # Anti-loop guard: >=10 redundant screenshots sets stagnant >= 1
            ledger_loop = CompletionLedger(user_prompt="Kontrol et")
            ledger_loop.attach_contract_criteria(adv2["contract_criteria"])
            ledger_loop.evaluate(
                "İnceliyorum.",
                [_Rec("desktop.capture_screen") for _ in range(11)],
            )
            self.assertGreaterEqual(ledger_loop.stagnant, 1)


if __name__ == "__main__":
    unittest.main()

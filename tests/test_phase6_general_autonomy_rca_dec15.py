"""Focused unit tests for the 2026-12-15 general agent architecture root-cause fixes.

Covers:
1. Full-prompt lesson retrieval (>28 distinct tokens) so tail clauses ('önizleme', 'taslak', 'doğrula')
   are not silently truncated.
2. General multi-section visual coverage detection with intermediate adjectives
   ('kapsamlı ve profesyonel bir rehber'), plus explicit current-turn directives
   ('taslak konu varsa sil', 'gerçek önizlemeyi doğrula').
3. CompletionLedger contract criteria merging into continuation_prompt even when another criterion
   is already open, plus target_preview verification and non-round-0 visual_coverage checks.
4. Quota-aware continuation budget does not hard-stop at 1/1 while verified progress is being made
   under low-but-non-critical quota (e.g. 10% remaining).
5. Base runtime instructions prioritize explicit current-turn draft deletion/replacement and
   document keyboard+clipboard fallback when DOM/AT-SPI is unavailable.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import tempfile
import unittest

from yaver_linux.agent.codex_runtime import build_base_instructions
from yaver_linux.agent.continuation import (
    CompletionLedger,
    compute_dynamic_continuation_budget,
)
from yaver_linux.agent.preference_contract import resolve_active_preferences
from yaver_linux.learning.store import LearningStore


@dataclass
class _Rec:
    capability: str
    ok: bool = True
    verified: bool | None = True
    denied: bool = False
    summary_tr: str = ""
    targets: tuple[str, ...] = ()
    arguments_digest: str = ""
    data: dict = field(default_factory=dict)


class GeneralAutonomyRcaTests(unittest.TestCase):
    def test_long_prompt_does_not_truncate_tail_keywords_in_lesson_search(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                store.upsert_lesson(
                    kind="working_method",
                    scope_key="browser:rendered_draft_quality",
                    title_tr="Forum ve belge taslağında önizleme doğrulaması",
                    lesson_tr=(
                        "Taslağın son düzenlemesinden sonra görünür önizlemeyi aç ve yerleşimi denetle. "
                        "Görseller ekranda aynı boyutta, başlık rengi gövde renginden farklı."
                    ),
                    status="active",
                    trust_tier="verified_auto",
                )
                long_query = (
                    "Örnek topluluğun bilgi bankasında Linux'ta modern sistem güvenliği: Secure Boot, TPM 2.0, LUKS2, "
                    "AppArmor, SELinux ve Flatpak sandbox teknolojileri hakkında kapsamlı ve profesyonel "
                    "bir rehber hazırla. Güncel birincil kaynakları araştır ve daha önce öğrendiğin "
                    "tercihlerimi uygula. Karşılaştığın teknik sorunları bağımsız çöz. "
                    "forumda gerçek önizlemeyi doğrula ancak yayınlama. taslak konu varsa sil"
                )
                hits = store.search_lessons(long_query, limit=6, include_candidates=False, require_relevance=True)
                scopes = [h.get("scope_key") for h in hits]
                self.assertIn("browser:rendered_draft_quality", scopes)
            finally:
                store.close()

    def test_preference_contract_extracts_visual_coverage_and_explicit_directives(self) -> None:
        query = (
            "Örnek topluluğun bilgi bankasında Linux'ta modern sistem güvenliği: Secure Boot, TPM 2.0, LUKS2, AppArmor, "
            "SELinux ve Flatpak sandbox teknolojileri hakkında kapsamlı ve profesyonel bir rehber hazırla. "
            "forumda gerçek önizlemeyi doğrula ancak yayınlama. taslak konu varsa sil"
        )
        contract = resolve_active_preferences(
            conversation_id="conv-1",
            user_query=query,
            memory_notes=[
                {
                    "id": "m1",
                    "text": "Forum rehberlerinde şema veya yazılı görsel kullanılırken mümkün olduğunca Türkçe olanlar tercih edilsin",
                    "updated_ts": 100.0,
                }
            ],
            learning_lessons=[
                {
                    "id": "les-example-preview",
                    "kind": "working_method",
                    "lesson_tr": (
                        "Taslağın son düzenlemesinden sonra görünür önizlemeyi aç ve yerleşimi denetle. "
                        "Görseller ekranda aynı boyutta, başlık rengi gövde renginden farklı."
                    ),
                    "updated_at": 100.0,
                }
            ],
        )
        kinds = {c.kind for c in contract.criteria}
        self.assertIn("visual_coverage", kinds)
        self.assertIn("explicit_replace_draft", kinds)
        self.assertIn("target_preview", kinds)
        self.assertIn("visual_language", kinds)
        self.assertIn("heading_color", kinds)
        block = contract.to_prompt_block()
        self.assertIn("açık-talimat", block)
        self.assertIn("kapsam", block)

    def test_contract_criteria_merged_into_continuation_prompt_when_other_issue_open(self) -> None:
        ledger = CompletionLedger(
            user_prompt="Kapsamlı ve profesyonel bir rehber hazırla, gerçek önizlemeyi doğrula."
        )
        ledger.attach_contract_criteria([
            {"criterion_id": "query:visual_coverage", "kind": "visual_coverage", "description_tr": "Bölüm bazlı görsel"},
            {"criterion_id": "query:target_preview", "kind": "target_preview", "description_tr": "Hedef editörde gerçek önizleme doğrula"},
        ])
        recs = [
            _Rec(capability="files.write_text", ok=True, verified=True, targets=("/tmp/guide.md",), arguments_digest="w1"),
        ]
        dec = ledger.evaluate(
            "Yerel dosya hazır ancak hedef editörde önizleme tamamlanmadı.",
            recs,
            remaining_quota_pct=12.0,
        )
        self.assertTrue(dec.should_continue)
        self.assertIn("query:visual_coverage", ledger.open)
        self.assertIn("query:target_preview", ledger.open)
        self.assertIn("görsel kapsamı", dec.continuation_prompt)
        self.assertIn("gerçek önizleme", dec.continuation_prompt)

    def test_low_non_critical_quota_allows_progress_continuations_beyond_round_one(self) -> None:
        recs = [
            _Rec(capability="web.search", ok=True, verified=True, arguments_digest="s1"),
            _Rec(capability="files.write_text", ok=True, verified=True, arguments_digest="w1"),
            _Rec(capability="desktop.capture_screen", ok=True, verified=True, arguments_digest="c1"),
            _Rec(capability="desktop.open_url", ok=True, verified=True, arguments_digest="o1"),
        ]
        budget = compute_dynamic_continuation_budget(
            "Kapsamlı ve profesyonel bir rehber hazırla, gerçek önizlemeyi doğrula",
            recs,
            remaining_quota_pct=12.0,
        )
        self.assertGreaterEqual(budget, 3)
        self.assertGreaterEqual(
            compute_dynamic_continuation_budget("Kapsamlı rehber hazırla", recs, remaining_quota_pct=2.0),
            2,
        )
        self.assertEqual(
            compute_dynamic_continuation_budget("Kapsamlı rehber hazırla", recs, remaining_quota_pct=0.0),
            0,
        )

    def test_visual_and_media_capabilities_exposed_at_core_top_level(self) -> None:
        from yaver_linux.agent.codex_runtime import CORE_TOP_LEVEL_CAPABILITIES
        for cap in ("media.generate_image", "media.edit_image", "desktop.paste_image", "web.search_images"):
            self.assertIn(cap, CORE_TOP_LEVEL_CAPABILITIES)

    def test_base_instructions_honor_explicit_draft_delete_and_clipboard_fallback(self) -> None:
        from yaver_linux.agent.domain_guides import guides_for
        instr = guides_for("desktop.get_app_state", set())
        self.assertIn("açıkça sil/temizle/üzerine yaz", instr)
        self.assertIn("clipboard_read", instr)


if __name__ == "__main__":
    unittest.main()

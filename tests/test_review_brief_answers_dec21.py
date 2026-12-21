"""'Yaver ile incele' cevapları: varsayılan kısa (sonuç, risk, çözüm); teknik veri açılır ayrıntıda."""
from __future__ import annotations

import tempfile
import unittest

from tests.test_muhafiz_cve_and_report_dec20 import InspectReportSixBlocksAndInvestigationTests as _Seed
from yaver_linux.agent.domain_guides import DOMAIN_GUIDES
from yaver_linux.answer_policy import response_instructions


class ReviewRuleTest(unittest.TestCase):
    def test_review_turn_gets_brief_rule_over_balanced(self) -> None:
        rule = response_instructions(False, {"textResponseLength": "balanced"}, "Muhafız durumunu incele", review=True)
        self.assertIn("60–100 kelime", rule)
        self.assertIn("yaver-details", rule)
        self.assertIn("güvenli", rule)  # bilinen açık yok != güvenli
        self.assertIn("tamamlandı", rule)

    def test_explicit_detail_or_detailed_pref_keeps_long_answer(self) -> None:
        self.assertNotIn("60–100", response_instructions(False, {}, "ayrıntılı anlat", review=True))
        self.assertNotIn("60–100", response_instructions(False, {"textResponseLength": "detailed"}, "incele", review=True))
        self.assertNotIn("60–100", response_instructions(False, {}, "incele"))  # normal sohbet değişmez


class GuardianBundleTest(unittest.TestCase):
    def test_bundle_does_not_push_exhaustive_reading_and_carries_freshness(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            g = _Seed._seed_guardian(self, td)
            for kind, tid in (("card", "vulnerabilities"), ("overview", ""), ("block", "verified_vulnerabilities")):
                b = g.build_investigation_bundle(kind, target_id=tid)
                self.assertNotIn("Eksiksiz", b["context_text"])
                self.assertIn("ayrıntı isterse", b["context_payload"]["inspect_report_hint"])
                self.assertIn("freshness", b["context_payload"])
                self.assertIn("recommended_actions", b["context_payload"])
                self.assertIn("freshness", b["context_text"][:1500])
                self.assertNotIn("ayrıntı", b["prompt"].casefold())  # görünür istem uzun yanıtı tetiklemez
                self.assertLess(len(b["prompt"]), 200)

    def test_domain_guide_no_longer_demands_paginated_full_read(self) -> None:
        text = DOMAIN_GUIDES["guardian"][1]
        self.assertNotIn("kesilme yaşamamak için", text)
        self.assertIn("ayrıntı", text)


LONG = """Muhafız’ın **Doğrulanmış Açıklar** bölümünde şu an yalnızca **`python-orjson` (`orjson` 3.13.0)** paketi için 4 adet OSV PyPI güvenlik kaydı bulunuyor; diğer 78 Python bağımlılığında kayıt görünmüyor. Önbellek 1604 dakikadır güncellenmediği için kesin hüküm verilemiyor.

**Seni etkiliyor mu?**
Kısmen etkiliyor. `python-orjson` paketi kurulu ve `glances` tarafından zorunlu bağımlılık olarak kullanılıyor; risk bu kütüphaneyi kullanan programlarla sınırlı. Kaynaklarda önem derecesi belirtilmemiş ve etkin bir istismar bildirilmemiş. Canlı kontrolde (`checkupdates`) 13 olağan paket güncellemesi görünmesine karşın `python-orjson` için yayımlanmış kararlı bir yama henüz yok.

**Ne yapmalısın?**
1. **Yeniden tarama çalıştır:** Önbellek bayat olduğu için Akıllı Tarama başlat.
2. **Pakete dokunma:** `python-orjson` pacman ile kurulu; `pip` ile değiştirme, resmî güncellemeyi bekle.
3. **İsteğe bağlı:** Bekleyen 13 olağan güncelleme için onaylı güncelleme önizlemesini başlat."""


class FoldReviewAnswerTest(unittest.TestCase):
    def test_long_answer_keeps_result_risk_action_and_moves_rest_to_details(self) -> None:
        import json, re
        from yaver_linux.answer_policy import fold_review_answer, review_body_words
        out = fold_review_answer(LONG)
        body, _, rest = out.partition("```yaver-details")
        self.assertLessEqual(review_body_words(out), 110)
        self.assertIn("kesin hüküm verilemiyor", body)          # bayatlık uyarısı gövdede
        self.assertIn("Kısmen etkiliyor", body)                 # risk
        self.assertIn("Akıllı Tarama", body)                    # çözüm
        self.assertIn("güncelleme önizlemesini", body)
        payload = json.loads(rest.split("```", 1)[0])
        moved = " ".join(i["value"] for i in payload["items"])
        for frag in ("etkin bir istismar bildirilmemiş", "13 olağan paket"):
            self.assertIn(frag, moved)                          # hiçbir bilgi silinmez
        self.assertTrue(all(len(i["value"]) <= 240 for i in payload["items"]))

    def test_short_or_already_detailed_answers_untouched(self) -> None:
        from yaver_linux.answer_policy import fold_review_answer
        short = "Sonuç: bilinen açık kaydı yok.\n\nNe yapmalı: Akıllı Tarama çalıştır."
        self.assertEqual(fold_review_answer(short), short)
        with_details = LONG + '\n\n```yaver-details\n{"title":"x","items":[]}\n```'
        self.assertEqual(fold_review_answer(with_details), with_details)


if __name__ == "__main__":
    unittest.main()

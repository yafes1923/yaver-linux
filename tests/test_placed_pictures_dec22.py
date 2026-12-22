"""22 Aralık: Reddit tanıtımında üç yerel görsel yerleşmişken "0 görsel kaynağı" denip gereksiz ikinci tur açıldı."""
import unittest
from types import SimpleNamespace as Rec

from yaver_linux.agent.continuation import (
    CompletionLedger, _asked_pictures, _placed_pictures, continuation_progress_tr,
)

CRITERION = {"criterion_id": "query:visual_coverage", "kind": "visual_coverage", "description_tr": "Bölüm görselleri"}


def rec(cap, ok=True, verified=True, targets=(), **data):
    return Rec(capability=cap, ok=ok, verified=verified, denied=False, targets=targets, produced_targets=(), data=data,
               summary_tr="", arguments_digest="", intent_digest="", elapsed_ms=1, call_id="")


def paste(name, verified=False):
    return rec("desktop.paste_image", verified=verified, source_path=f"/r/{name}.png", image_offered=True)


def seen(*names):
    return rec("desktop.capture_screen", pictures_seen=[f"/r/{n}.png" for n in names])


class PlacedPictures(unittest.TestCase):
    def ledger(self, prompt):
        ledger = CompletionLedger(user_prompt=prompt)
        ledger.attach_contract_criteria([CRITERION])
        return ledger

    def test_pictures_seen_later_count_once(self):
        records = [paste("a"), seen("a"), paste("b", verified=True), paste("b", verified=True), paste("c")]
        self.assertEqual(_placed_pictures(records), {"/r/a.png", "/r/b.png"})  # c was never seen

    def test_files_chosen_in_the_dialog_count(self):
        chosen = rec("desktop.file_dialog_select", targets=("/r/a.png", "/r/b.png", "/r/c.pdf"))
        self.assertEqual(_placed_pictures([chosen]), {"/r/a.png", "/r/b.png"})

    def test_failed_paste_is_not_a_placed_picture(self):
        bad = paste("a")
        bad.ok = False
        self.assertEqual(_placed_pictures([bad, seen("a")]), set())

    def test_three_own_pictures_complete_the_coverage(self):
        ledger = self.ledger("Yaver'i tanıtan kapsamlı bir gönderi hazırla, bölümlere görseller koy.")
        records = [rec("desktop.type_text")] + [paste(n) for n in "abc"] + [seen(*"abc")]
        ledger.evaluate("Gönderi hazır.", records)
        self.assertIn("query:visual_coverage", ledger.met)

    def test_unseen_pictures_leave_it_open(self):
        ledger = self.ledger("Yaver'i tanıtan kapsamlı bir gönderi hazırla, bölümlere görseller koy.")
        ledger.evaluate("Gönderi hazır.", [rec("files.write_text")] + [paste(n) for n in "abc"])
        self.assertIn("query:visual_coverage", ledger.open)

    def test_the_number_the_user_named_is_enough(self):
        ledger = self.ledger("Rehber hazırla, bölümlere iki görsel koy.")
        ledger.evaluate("Hazır.", [rec("files.write_text"), paste("a"), paste("b"), seen("a", "b")])
        self.assertIn("query:visual_coverage", ledger.met)

    def test_asked_number(self):
        for text, count in (("3 gerçek ekran görüntüsü olsun", 3), ("İki görsel koy", 2), ("3–4 gerçek proje ekran görüntüsü", 3),
                            ("üç adet resim", 3), ("bölümlere görseller koy", 0), ("2026 yılında çıkan sürümleri yaz", 0)):
            self.assertEqual(_asked_pictures(text), count, text)

    def test_progress_text_follows_the_missing_part(self):
        self.assertEqual(continuation_progress_tr(["görsel kapsamı yetersiz"]), "Görseller tamamlanıyor…")
        self.assertEqual(continuation_progress_tr(["Kaynak bağlantısı eksik"]), "Eksik adımlar tamamlanıyor…")
        self.assertIn("Alternatif", continuation_progress_tr(["görsel"], True))


if __name__ == "__main__":
    unittest.main()

"""Dec 6: a scheduled Steam task said "ücretsiz hafta sonu ve standart ücretsiz oyunları dahil etme" but the
report still listed Free Weekend events. User exclusions are parsed generically and the matching results are
removed; Steam Free Weekend events are labelled as such (temporary play, not free-to-keep)."""
from __future__ import annotations

import unittest

from yaver_linux.agent.automation import _apply_user_exclusions, _user_exclusions

GOAL = ("Çalışma anında Steam Türkiye mağazasında aktif %100 indirimli ürünleri doğrula. Tam oyun ve ek paketleri "
        "ayır; ücretsiz hafta sonu ve standart ücretsiz oyunları dahil etme. Satın alma yapma.")
ITEMS = [
    {"title": "Steam Ücretsiz Promosyon: World of Warships — Starter Pack: Ishizuchi", "snippet": ""},
    {"title": "Steam Ücretsiz Hafta Sonu (geçici oynama, kalıcı değil): Fallout 76 (Free Weekend)", "snippet": ""},
    {"title": "Steam Ücretsiz Promosyon: Edge of Memories - Legacy Costume Pack", "snippet": ""},
]


class ExclusionTests(unittest.TestCase):
    def test_free_weekend_is_removed_promotions_kept(self):
        kept, dropped = _apply_user_exclusions(ITEMS, _user_exclusions(GOAL))
        self.assertEqual([i["title"][:24] for i in dropped], ["Steam Ücretsiz Hafta Son"])
        self.assertEqual(len(kept), 2)

    def test_other_phrasings_and_english(self):
        self.assertTrue(_user_exclusions("Linux haberleri, Ubuntu haberleri hariç"))
        self.assertTrue(_user_exclusions("GPU fiyatları; ikinci el olmasın"))
        self.assertTrue(_user_exclusions("laptops except refurbished ones"))
        items = [{"title": "Ubuntu 26.04 çıktı", "snippet": ""}, {"title": "Fedora 45 duyuruldu", "snippet": ""}]
        kept, dropped = _apply_user_exclusions(items, _user_exclusions("Linux dağıtım haberleri, Ubuntu haberleri hariç"))
        self.assertEqual([i["title"] for i in kept], ["Fedora 45 duyuruldu"])

    def test_no_exclusion_words_keeps_everything(self):
        self.assertEqual(_user_exclusions("Steam'deki ücretsiz oyunları araştır, varsa bildir."), [])
        kept, dropped = _apply_user_exclusions(ITEMS, [])
        self.assertEqual((len(kept), dropped), (3, []))

    def test_unrelated_action_negations_are_not_filters(self):
        ex = _user_exclusions("Ürün adlarını ver. Satın alma veya kütüphaneye ekleme yapma.")
        self.assertEqual(ex, [])


if __name__ == "__main__":
    unittest.main()

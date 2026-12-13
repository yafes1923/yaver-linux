"""Dec 6 live finding: a scheduled "Steam'de şu an %100 indirimli ürün var mı" task (run headless with the GUI
closed) notified "8 doğrulanmış sonuç: Steam's free-to-keep promotion explained; ... (2025-12, 2026-05 news)"
while the official store hits that answered the question were ranked last. For current-state goals, stale
dated articles are dropped and primary/official sources lead."""
from __future__ import annotations

import unittest
from datetime import datetime, timezone

from yaver_linux.agent.automation import _prioritize_current_sources

NOW = datetime(2026, 12, 6, 14, 10, tzinfo=timezone.utc)
ITEMS = [
    {"title": "Steam's free-to-keep promotion explained", "url": "https://www.msn.com/a", "published": "2026-05-04T17:12:00+03:00"},
    {"title": "Steam Officially Makes 4 Games 100% Free Until December 7", "url": "https://www.msn.com/b", "published": "2026-12-03T19:00:14+03:00"},
    {"title": "Steam RPG Is 100% Free to Keep Forever", "url": "https://comicbook.com/c", "published": "2025-12-13T08:12:00+03:00"},
    {"title": "Steam Ücretsiz Promosyon: World of Warships", "url": "https://store.steampowered.com/app/844890/", "published": "2026-12-06T17:10:02+03:00", "provider": "Steam Mağazası (resmî)"},
]


class CurrentPriorityTests(unittest.TestCase):
    def test_current_goal_drops_stale_and_puts_official_first(self):
        out, dropped = _prioritize_current_sources(ITEMS, "Steam aktif %100 indirim", "Çalışma anında aktif ürünleri doğrula", now=NOW)
        self.assertEqual(dropped, 2)
        self.assertIn("store.steampowered.com", out[0]["url"])
        self.assertEqual(len(out), 2)

    def test_non_current_goal_keeps_history_but_still_ranks_official_first(self):
        out, dropped = _prioritize_current_sources(ITEMS, "Steam ücretsiz oyun tarihçesi", "Geçmiş kampanyaları listele", now=NOW)
        self.assertEqual(dropped, 0)
        self.assertEqual(len(out), 4)
        self.assertIn("store.steampowered.com", out[0]["url"])

    def test_undated_items_are_kept(self):
        out, dropped = _prioritize_current_sources([{"title": "x", "url": "https://e.org"}], "şu an", "güncel", now=NOW)
        self.assertEqual((len(out), dropped), (1, 0))


if __name__ == "__main__":
    unittest.main()

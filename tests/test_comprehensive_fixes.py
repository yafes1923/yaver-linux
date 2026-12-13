import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

from yaver_linux.network import live_status, research_policy as policy
from yaver_linux.presentation import message_html
from yaver_linux.storage import EventStore


class ComprehensiveFixesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication(["jarvis-test"])

    def test_1_steam_free_promotions_live_status_distinction_active_and_empty(self):
        plan = live_status.direct_plan("steamde şu an ücretsiz verilen oyun var mı")
        self.assertIsNotNone(plan)
        self.assertEqual(plan["_live_status"], "steam_free_promotions")

        # Case A: 0 active Free-to-Keep on official Steam Store
        def fake_fetch_empty(url, **kw):
            if "search/results" in url:
                return 200, {}, json.dumps({"total_count": 0, "results_html": ""}).encode()
            if "featuredcategories" in url:
                return 200, {}, json.dumps({"specials": {"items": []}}).encode()
            return 404, {}, b""

        pages = live_status.fetch_steam_free_promotions(fetch=fake_fetch_empty)
        self.assertGreaterEqual(len(pages), 2)
        claims = live_status.steam_free_claims(pages)
        self.assertGreaterEqual(len(claims), 3)
        joined = " ".join(c["text"] for c in claims)
        self.assertIn("Free to Keep", joined)
        self.assertIn("Free to Play", joined)
        self.assertIn("Free Weekend", joined)
        self.assertIn("https://store.steampowered.com/search/?maxprice=free&specials=1", joined)

        # Case B: 1 active 100%-off Free-to-Keep verified via appdetails
        sample_html = '<a data-ds-appid="12345"><span class="title">Example Free Game</span></a>'
        def fake_fetch_active(url, **kw):
            if "search/results" in url:
                return 200, {}, json.dumps({"total_count": 1, "results_html": sample_html}).encode()
            if "appdetails" in url:
                return 200, {}, json.dumps({
                    "12345": {
                        "success": True,
                        "data": {
                            "name": "Example Free Game",
                            "is_free": False,
                            "price_overview": {"discount_percent": 100, "initial": 1999, "final": 0},
                        },
                    }
                }).encode()
            if "featuredcategories" in url:
                return 200, {}, json.dumps({"specials": {"items": []}}).encode()
            return 404, {}, b""

        pages_active = live_status.fetch_steam_free_promotions(fetch=fake_fetch_active)
        claims_active = live_status.steam_free_claims(pages_active)
        self.assertEqual(len(claims_active), 1)
        self.assertIn("Example Free Game", claims_active[0]["text"])
        self.assertIn("https://store.steampowered.com/app/12345/", claims_active[0]["text"])

    def test_2_comparison_deduplication_merges_repeated_claims(self):
        c1 = {"id": "C1", "text": "CachyOS x86-64-v3 ve v4 optimize edilmiş paketler ile özelleştirilmiş çekirdek sunar.", "support": [{"source": "S1", "quote": "q1"}]}
        c2 = {"id": "C2", "text": "CachyOS optimize edilmiş paketler ve özelleştirilmiş çekirdek sunar.", "support": [{"source": "S2", "quote": "q2"}]}
        c3 = {"id": "C3", "text": "Fedora 6 aylık öngörülebilir sürüm döngüsü ve varsayılan SELinux güvenliği sunar.", "support": [{"source": "S3", "quote": "q3"}]}
        deduped = policy._deduplicate_claims([c1, c2, c3])
        self.assertEqual(len(deduped), 2)
        self.assertEqual({c["id"] for c in deduped}, {"C1", "C3"})
        self.assertEqual(deduped[0]["support"], c1["support"])

    def test_related_claims_keep_distinct_entities_and_complete_attributions(self):
        first = dict(id='C1', text='Ara yazılımı şifreli uzak depo kullandığını belirtir.',
                     support=[dict(source='S1', quote='First source')])
        second = dict(id='C2', text='BirAra yazılımı şifreli uzak depo kullandığını belirtir.',
                      support=[dict(source='S2', quote='Second source')])
        # The product names are essential even when the rest is identical.
        self.assertEqual(policy._deduplicate_claims([first, second]), [first, second])
        text = 'Ara, yedeklemede yalnızca değişen dosya bölümlerini sakladığını belirtir.'
        self.assertEqual(policy._strip_repeated_attribution(text, {'S1'}, 'S1')[0], text)

    def test_3_markdown_table_and_verified_links_render_cleanly_in_both_themes(self):
        md = (
            "| Özellik | CachyOS | Fedora |\n"
            "| --- | --- | --- |\n"
            "| Model | Rolling (Arch) | 6 aylık sürüm |\n\n\n\n"
            "Doğrudan link: [Steam](https://store.steampowered.com/search/?maxprice=free&specials=1)"
        )
        src = [{"url": "https://store.steampowered.com/search/?maxprice=free&specials=1"}]
        html_obs = message_html(md, show_sources=False, source_items=src, theme="obsidian")
        html_obs_src = message_html(md, show_sources=True, source_items=src, theme="obsidian")
        html_blue = message_html(md, show_sources=False, source_items=src, theme="classic_blue")
        self.assertIn("<table", html_obs)
        self.assertIn("<th", html_obs)
        self.assertIn("CachyOS", html_obs)
        # Normal answers hide clickable links until sources are explicitly requested
        self.assertNotIn("href=\"https://store.steampowered.com/search/?maxprice=free&amp;specials=1\"", html_obs)
        self.assertIn("href=\"https://store.steampowered.com/search/?maxprice=free&amp;specials=1\"", html_obs_src)
        self.assertIn("#292929", html_obs)
        self.assertIn("#294256", html_blue)

    def test_4_wal_event_store_fast_non_blocking_writes(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-wal-") as td:
            store = EventStore(Path(td))
            try:
                mode = store.db.execute("PRAGMA journal_mode").fetchone()[0]
                self.assertEqual(mode.lower(), "wal")
                for i in range(60):
                    store.add("araştırma_tanı", f"event-{i}")
                self.assertEqual(len(store.recent()), 60)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()

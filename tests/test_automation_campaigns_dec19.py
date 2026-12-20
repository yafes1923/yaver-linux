"""Campaign cards: sharp official cover, ended offers kept apart, quiet runs folded (2026-12-19)."""
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from yaver_linux.agent.automation import current_results, ended_results
from yaver_linux.agent.automation_summary import group_runs, presentation
from yaver_linux.network import public_search

NOW = datetime(2026, 12, 19, 20, 0, tzinfo=timezone.utc)
APP = "https://store.steampowered.com/app/{}/"


def item(app, **kw):
    return {"title": f"Oyun {app}", "url": APP.format(app), "image_url": "", "ends_at": "", **kw}


class StoreDetails(unittest.TestCase):
    def fetch(self, rows):
        raw = json.dumps({"response": {"store_items": rows}}).encode()
        with patch.object(public_search, "_http_get_bytes", return_value=raw):
            return public_search.steam_store_details(["10", "20", "30", "x;1"])

    def test_cover_price_and_end(self):
        got = self.fetch([
            {"success": 1, "appid": 10, "is_free": True,
             "assets": {"asset_url_format": "steam/apps/10/${FILENAME}?t=5", "header": "ab/header.jpg"},
             "purchase_options": [{"final_price_in_cents": "0", "active_discounts": [{"discount_end_date": 1797700000}]}]},
            {"success": 1, "appid": 20, "purchase_options": [{"final_price_in_cents": "299"}]},
            {"success": 1, "appid": 30},
            {"success": 1, "appid": 99, "is_free": True},
        ])
        self.assertEqual(got["10"]["image_url"],
                         "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/10/ab/header.jpg?t=5")
        self.assertTrue(got["10"]["ends_at"].startswith("2026-12-19"))
        self.assertEqual([got[a]["free"] for a in ("10", "20", "30")], [True, False, None])
        self.assertNotIn("99", got)

    def test_foreign_asset_path_is_refused(self):
        for path in ("../../evil/${FILENAME}", "steam/apps/11/${FILENAME}", "//evil.example/${FILENAME}"):
            got = self.fetch([{"success": 1, "appid": 10, "is_free": True,
                               "assets": {"asset_url_format": path, "header": "header.jpg"}}])
            self.assertEqual(got["10"]["image_url"], "")

    def test_only_a_clear_price_drops_a_hit(self):
        hits = [item(10), item(20), item(30), item(40), item(20, item_type="temporary_free")]
        info = {"10": {"free": True, "image_url": "https://x/h.jpg", "ends_at": "2026-12-25T10:00+03:00"},
                "20": {"free": False, "image_url": "", "ends_at": ""}, "30": {"free": None, "image_url": "", "ends_at": ""}}
        with patch.object(public_search, "steam_store_details", return_value=info):
            kept = public_search._apply_official_steam_details(hits, timeout=1)
        self.assertEqual([h["url"] for h in kept], [APP.format(a) for a in (10, 30, 40, 20)])
        self.assertEqual((kept[0]["image_url"], kept[0]["ends_at"]), ("https://x/h.jpg", "2026-12-25T10:00+03:00"))


class EndedOffers(unittest.TestCase):
    def test_split(self):
        asked = []

        def details(ids):
            asked.extend(ids)
            return {"20": {"free": False}, "30": {"free": True, "image_url": "https://x/30.jpg"}}

        before = [item(10), item(20), item(30), item(40), item(50, ends_at="2026-12-19T10:00+03:00"),
                  {"title": "Haber", "url": "https://example.org/a"}]
        still, ended = ended_results(before, [item(10)], [item(60), item(10)], now=NOW, details=details)
        self.assertEqual(asked, ["20", "30", "40"])
        self.assertEqual([x["url"] for x in still], [APP.format(30)])
        self.assertEqual([x["url"] for x in ended], [APP.format(a) for a in (50, 20, 60)])
        self.assertTrue(ended[0]["ended_at"])

    def test_no_answer_is_not_called_ended(self):
        self.assertEqual(ended_results([item(20)], [], now=NOW, details=lambda ids: {}), ([], []))

    def test_old_thumbnail_is_not_stretched(self):
        base = "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/10/"
        row = current_results([item(10, image_url=base + "ab/capsule_sm_120.jpg")], now=NOW)[0]
        self.assertEqual(row["image_url"], base + "header.jpg")


class Cards(unittest.TestCase):
    def test_same_source_number_from_two_runs_keeps_both(self):
        rows = [item(10, source_index=4, item_type="dlc"), item(20, source_index=4, item_type="dlc")]
        self.assertEqual([c["url"] for c in presentation(rows, "Yeni değişiklik yok (2 kaynak)")[0]],
                         [APP.format(10), APP.format(20)])


class History(unittest.TestCase):
    def test_quiet_and_same_failure_runs_fold(self):
        def run(n, status="completed", summary="Yeni değişiklik yok (5 kaynak)", error="", task="t"):
            return {"run_id": n, "task_id": task, "status": status, "summary": summary, "error": error, "started_tr": str(n)}
        rows = [run(9), run(8), run(7, summary="5 doğrulanmış sonuç"), run(6, summary="4 doğrulanmış sonuç"),
                run(5, "failed", "", "x"), run(4, "failed", "", "x"), run(3, "failed", "", "y"), run(2), run(1, task="u")]
        got = group_runs(rows)
        self.assertEqual([(g["kind"], g["count"], g["first_tr"]) for g in got],
                         [("quiet", 2, "8"), ("result", 1, "7"), ("result", 1, "6"), ("failed", 2, "4"),
                          ("failed", 1, "3"), ("quiet", 1, "2"), ("quiet", 1, "1")])
        self.assertEqual(sum(g["count"] for g in got), len(rows))


if __name__ == "__main__":
    unittest.main()

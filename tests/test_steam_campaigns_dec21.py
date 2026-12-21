import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from yaver_linux.agent.automation import ended_results
from yaver_linux.network import public_search
from test_automation_official_results_dec13 import _svc


APP = "https://store.steampowered.com/app/42/"
NOW = datetime.now(timezone.utc)


def offer(**overrides):
    item = {
        "title": "Steam ücretsiz oyun kampanyası", "url": APP, "snippet": "Steam ücretsiz kalıcı lisans",
        "is_official": True, "item_type": "base_game", "offer_kind": "free_to_keep",
        "steam_app_id": "42", "official_app_type": "game", "linux_native": True,
        "ends_at": (NOW + timedelta(days=2)).isoformat(), "ends_at_source": "steam_discount",
    }
    return dict(item, **overrides)


class SteamCampaignTests(unittest.TestCase):
    def test_same_app_discount_and_weekend_get_independent_dates(self):
        weekend_end = int((NOW + timedelta(days=1)).timestamp())
        sale_end = int((NOW + timedelta(days=3)).timestamp())

        def fetch(url, **_kwargs):
            if "featuredcategories" in url:
                return json.dumps({"spotlight": {"items": [{
                    "id": 42, "name": "Example Free Weekend", "expiration": weekend_end,
                    "discount_expiration": sale_end,
                }]}}).encode()
            if "search/results" in url:
                return b'{"items":[{"name":"Example","logo":"https://x.example/apps/42/item.jpg"}]}'
            if "GetItems" in url:
                return json.dumps({"response": {"store_items": [{
                    "success": 1, "appid": 42, "purchase_options": [{
                        "final_price_in_cents": "0", "original_price_in_cents": "200",
                        "active_discounts": [{"discount_end_date": sale_end}],
                    }],
                }]}}).encode()
            return b'{"42":{"success":true,"data":{"type":"game","platforms":{"linux":true}}}}'

        with patch.object(public_search, "_http_get_bytes", side_effect=fetch):
            rows = public_search.search_steam_store_official("Steam ücretsiz oyun")
        by_kind = {x["offer_kind"]: x for x in rows}
        self.assertEqual(set(by_kind), {"free_weekend", "free_to_keep"})
        self.assertEqual(by_kind["free_weekend"]["ends_at"], public_search.steam_offer_end({"expiration": weekend_end}))
        self.assertEqual(by_kind["free_to_keep"]["ends_at"], public_search.steam_offer_end({"expiration": sale_end}))
        self.assertTrue(all(item["official_app_type"] == "game" and item["linux_native"] for item in rows))

    def test_regular_paid_price_cannot_end_a_weekend_offer(self):
        item = offer(offer_kind="free_weekend", item_type="temporary_free", ends_at="", ends_at_source="")
        with patch.object(public_search, "steam_store_details",
                          return_value={"42": {"free": False, "ends_at": offer()["ends_at"], "image_url": ""}}):
            self.assertEqual(public_search._apply_official_steam_details([item], timeout=1)[0]["ends_at"], "")
        still, ended = ended_results([item], [], details=lambda _: self.fail("Sale price does not apply to weekends"))
        self.assertEqual((still, ended), ([], []))

    @patch("yaver_linux.agent.automation.check_network_online", return_value=True)
    def test_linux_filter_and_notified_history_distinguish_manual_run(self, _online):
        with tempfile.TemporaryDirectory() as directory:
            rows = [offer(), offer(url=APP.replace("42", "43"), linux_native=None)]
            service = _svc(Path(directory), rows)
            query = "Steam Linux uyumlu ücretsiz oyun kampanyaları"
            task = service.store.create_task(
                title=query, description=query, task_type="recurring",
                schedule={"kind": "daily", "time_hhmm": "20:00"}, notify_desktop=True,
                steps=[{"id": "r", "capability": "agent.research_summary", "arguments": {
                    "query": query, "goal": query, "notify_if": "always", "use_ai_summary": False,
                }}],
            )
            with patch.object(service, "_notify", return_value=True):
                for source, expected in (("manual", False), ("background_timer", False), ("manual", True)):
                    result = service.execute_task(task["id"], trigger_source=source)
                    self.assertEqual(result["status"], "completed", result)
                    rows = service.store.get_task(task["id"])["last_result"]["items"]
                    self.assertEqual([row["url"] for row in rows], [APP])
                    self.assertEqual(rows[0]["previously_notified"], expected)

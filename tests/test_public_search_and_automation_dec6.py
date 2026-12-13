"""Tests for zero-API-key general public web search fallback and automation reliability."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from yaver_linux.agent.automation import AutomationService, compute_next_run, to_iso_utc
from yaver_linux.agent.web_research import WebResearchToolService
from yaver_linux.network.public_search import (
    _unwrap_bing_url,
    search_arch_packages_official,
    search_bing_news_rss,
    search_public_web,
    search_steam_store_official,
)
from yaver_linux.network.search import SearchBroker


class PublicSearchParsingTests(unittest.TestCase):
    def test_unwrap_bing_canonical_url(self):
        wrapped = "http://www.bing.com/news/apiclick.aspx?ref=FexRss&url=https%3a%2f%2fshiftdelete.net%2facross-the-obelisk-steam-ucretsiz"
        self.assertEqual(
            _unwrap_bing_url(wrapped),
            "https://shiftdelete.net/across-the-obelisk-steam-ucretsiz",
        )

    def test_bing_news_rss_parses_canonical_urls_and_dates_and_blocks_ssrf(self):
        xml = b"""<?xml version="1.0" encoding="utf-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>KDE Plasma 6.8.4 Yayinlandi</title>
            <link>http://www.bing.com/news/apiclick.aspx?url=https%3A%2F%2Fkdenews.example.org%2Fplasma-6-8-4</link>
            <description>Wayland ve HDR iyilestirmeleri.</description>
            <pubDate>Tue, 01 Dec 2026 09:00:00 GMT</pubDate>
          </item>
          <item>
            <title>Internal SSRF Attempt</title>
            <link>http://127.0.0.1/secret</link>
            <description>Should be blocked</description>
            <pubDate>Tue, 01 Dec 2026 09:00:00 GMT</pubDate>
          </item>
        </channel></rss>"""
        with patch("yaver_linux.network.public_search._http_get_bytes", return_value=xml):
            hits = search_bing_news_rss("KDE Plasma 6.8.4", language="tr", limit=5)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["url"], "https://kdenews.example.org/plasma-6-8-4")
        self.assertIn("2026-12-01", hits[0]["published"])
        self.assertEqual(hits[0]["published_source"], "publisher_feed")

    def test_steam_official_parser_extracts_free_specials_and_spotlights(self):
        specials = json.dumps({
            "items": [
                {
                    "name": "Example Free Pack",
                    "logo": "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/840030/capsule.jpg",
                }
            ]
        }).encode()
        featured = json.dumps({
            "0": {
                "id": "cat_spotlight",
                "items": [
                    {
                        "name": "Ücretsiz Hafta Sonu",
                        "body": "Across the Obelisk",
                        "url": "https://store.steampowered.com/app/1385380/",
                    }
                ],
            }
        }).encode()

        def fake_get(url, **_kw):
            return specials if "search/results" in url else featured

        with patch("yaver_linux.network.public_search._http_get_bytes", side_effect=fake_get):
            hits = search_steam_store_official("Steam ücretsiz oyunlar", language="tr", limit=5)
        urls = [h["url"] for h in hits]
        self.assertIn("https://store.steampowered.com/app/840030/", urls)
        self.assertIn("https://store.steampowered.com/app/1385380/", urls)
        self.assertTrue(all(h["is_official"] for h in hits))

    def test_arch_official_parser_extracts_package_info(self):
        payload = json.dumps({
            "results": [
                {
                    "repo": "extra",
                    "arch": "x86_64",
                    "pkgname": "plasma-desktop",
                    "pkgver": "6.8.3",
                    "pkgrel": "1",
                    "pkgdesc": "KDE Plasma Desktop",
                    "last_update": "2026-12-01T10:00:00Z",
                }
            ]
        }).encode()
        with patch("yaver_linux.network.public_search._http_get_bytes", return_value=payload):
            hits = search_arch_packages_official("arch linux plasma-desktop paketi", limit=3)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["url"], "https://archlinux.org/packages/extra/x86_64/plasma-desktop/")
        self.assertTrue(hits[0]["is_official"])

    def test_search_public_web_prefers_direct_urls_over_google_redirects(self):
        direct = [
            {"title": f"Direct {i}", "url": f"https://pub{i}.example.org/post", "snippet": "ok", "published": "2026-12-05T10:00:00+03:00"}
            for i in range(3)
        ]
        gnews = [
            {"title": "GNews Redirect", "url": "https://news.google.com/rss/articles/CBMiTest", "snippet": "Kaynak: X", "published": "2026-12-05T11:00:00+03:00"}
        ]
        with patch("yaver_linux.network.public_search.search_bing_news_rss", return_value=direct), \
             patch("yaver_linux.network.public_search.search_google_news_rss", return_value=gnews), \
             patch("yaver_linux.network.public_search.search_wikipedia_official", return_value=[]):
            hits = search_public_web("Linux kernel yeni sürüm", language="tr", limit=6)
        urls = [h["url"] for h in hits]
        self.assertEqual(len(urls), 3)
        self.assertFalse(any("news.google.com" in u for u in urls))


class WebResearchFallbackIntegrationTests(unittest.TestCase):
    def test_web_search_falls_back_to_zero_api_public_search_when_keys_missing(self):
        broker = SearchBroker()
        svc = WebResearchToolService(
            search_broker=broker,
            preferences_getter=lambda: {
                "searchProvider": "auto",
                "searxngUrl": "",
            },
        )
        fake_hits = [
            {
                "title": "Steam Ücretsiz Promosyon: Across the Obelisk",
                "url": "https://store.steampowered.com/app/1385380/",
                "snippet": "Steam'de hafta sonu ücretsiz oyun kampanyası",
                "published": "2026-12-05T12:00:00+03:00",
                "published_source": "official_api",
                "provider": "Steam Resmî Mağaza API",
            }
        ]
        with patch("yaver_linux.network.public_search.search_public_web", return_value=fake_hits):
            res = svc.web_search("Steam ücretsiz oyunlar", language="tr")
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        self.assertEqual(res["results"][0]["url"], "https://store.steampowered.com/app/1385380/")
        self.assertIn("Ücretsiz Resmî/RSS Arama", res["provider"])


class AutomationRetryAndMisfireTests(unittest.TestCase):
    def test_intermediate_retry_suppresses_duplicate_failure_notification_and_recurring_stays_active(self):
        notifs: list[tuple[str, str]] = []

        def fail_search(*_a, **_kw):
            return {"ok": False, "error": "geçici ağ hatası"}

        def empty_digest(*_a, **_kw):
            return {"ok": False, "items": []}

        with tempfile.TemporaryDirectory() as d:
            reg = {
                "web.search": SimpleNamespace(handler=fail_search),
                "research.news_digest": SimpleNamespace(handler=empty_digest),
                "web.read_pages": None,
            }
            agent = SimpleNamespace(registry=SimpleNamespace(get=lambda n: reg.get(n)), workspace_root=d)
            svc = AutomationService(
                Path(d),
                agent_service=agent,
                on_notify=lambda title, body, *args: notifs.append((title, body)),
            )
            task = svc.store.create_task(
                title="Steam ücretsiz oyun takibi",
                description="Her gün Türkiye saatiyle 22.00'de Steam'deki ücretsiz oyunları araştır, varsa bildir.",
                task_type="recurring",
                schedule={"kind": "daily", "time_hhmm": "22:00"},
                misfire_policy="run_once",
                max_retries=2,
                steps=[{
                    "capability": "agent.research_summary",
                    "arguments": {
                        "query": "Steam ücretsiz oyunlar",
                        "goal": "Steam ücretsiz oyunları bul",
                        "notify_if": "on_match",
                        "keywords": ["Steam", "ücretsiz oyun"],
                    },
                }],
            )
            # First scheduled failure -> retry_count=1 <= max_retries=2 -> NO failure notification spam yet
            svc.execute_task(task["id"], trigger_source="schedule")
            self.assertEqual(len(notifs), 0)
            t1 = svc.store.get_task(task["id"])
            self.assertEqual(t1["retry_count"], 1)
            self.assertEqual(t1["status"], "active")

            # Second retry -> retry_count=2 <= max_retries=2 -> STILL NO duplicate notification
            svc.execute_task(task["id"], trigger_source="retry")
            self.assertEqual(len(notifs), 0)

            # Third attempt -> retries exhausted (3 > 2) -> EXACTLY ONE notification, and recurring task stays active for next 22:00!
            svc.execute_task(task["id"], trigger_source="retry")
            self.assertEqual(len(notifs), 1)
            t3 = svc.store.get_task(task["id"])
            self.assertEqual(t3["status"], "active")
            self.assertEqual(t3["retry_count"], 0)
            self.assertTrue(bool(t3["next_run_at"]))
            runs = svc.store.list_runs(task_id=task["id"])
            self.assertEqual(len(runs), 3)
            self.assertTrue(all(r["status"] == "failed" for r in runs))

    def test_misfire_recovery_runs_once_without_duplication(self):
        calls = {"n": 0}

        def ok_search(*_a, **_kw):
            calls["n"] += 1
            return {
                "ok": True,
                "results": [
                    {
                        "title": "Steam'de ücretsiz oyun: Across the Obelisk",
                        "url": "https://store.steampowered.com/app/1385380/",
                        "snippet": "Steam hafta sonu ücretsiz oyun kampanyası",
                        "published": "2026-12-05T12:00:00+03:00",
                    }
                ],
            }

        with tempfile.TemporaryDirectory() as d:
            reg = {
                "web.search": SimpleNamespace(handler=ok_search),
                "research.news_digest": None,
                "web.read_pages": None,
            }
            agent = SimpleNamespace(registry=SimpleNamespace(get=lambda n: reg.get(n)), workspace_root=d)
            notifs: list[tuple[str, str]] = []
            svc = AutomationService(
                Path(d),
                agent_service=agent,
                on_notify=lambda title, body, *args: notifs.append((title, body)),
            )
            task = svc.store.create_task(
                title="Steam ücretsiz oyun takibi",
                description="Her gün Türkiye saatiyle 22.00'de Steam'deki ücretsiz oyunları araştır.",
                task_type="recurring",
                schedule={"kind": "daily", "time_hhmm": "22:00"},
                misfire_policy="run_once",
                steps=[{
                    "capability": "agent.research_summary",
                    "arguments": {
                        "query": "Steam ücretsiz oyunlar",
                        "goal": "Steam ücretsiz oyunları bul",
                        "notify_if": "on_match",
                        "keywords": ["Steam", "ücretsiz oyun"],
                    },
                }],
            )
            # Simulate a missed run from yesterday 22:00
            past = to_iso_utc(datetime.now(timezone.utc) - timedelta(hours=18))
            with svc.store._lock, svc.store._connect() as conn:
                conn.execute("UPDATE automation_tasks SET next_run_at = ? WHERE id = ?", (past, task["id"]))
                conn.commit()
            # First tick catches up the missed run ONCE
            claimed = svc.store.claim_due_tasks()
            self.assertEqual(len(claimed), 1)
            res = svc.execute_task(task["id"], trigger_source="misfire")
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "completed")
            self.assertEqual(calls["n"], 1)
            self.assertEqual(len(notifs), 1)
            # Second tick immediately after must claim ZERO tasks (next_run_at moved cleanly to future 22:00)
            self.assertEqual(len(svc.store.claim_due_tasks()), 0)
            # If manually re-run with identical items, cross-run deduplication suppresses duplicate notification
            res2 = svc.execute_task(task["id"], trigger_source="manual")
            self.assertTrue(res2["ok"])
            self.assertEqual(len(notifs), 1)


if __name__ == "__main__":
    unittest.main()

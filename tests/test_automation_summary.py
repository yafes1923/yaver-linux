import tempfile
import unittest
from unittest.mock import Mock
from yaver_linux.agent.automation_summary import paid_allowed, validated_summary
from test_automation_official_results_dec13 import _svc, HITS


class SummaryTests(unittest.TestCase):
    def test_only_new_even_for_always(self):
        with tempfile.TemporaryDirectory() as td:
            hits = [HITS[0], HITS[0], dict(HITS[0], url="http://127.0.0.1/local")]
            svc = _svc(td, hits)
            svc._ai_summarizer = Mock(return_value="[1] Yeni oyun çıktı.")
            task = svc.store.create_task(title="Steam", description="", task_type="recurring",
                schedule={"kind": "daily", "time_hhmm": "20:00"},
                steps=[{"id": "r", "capability": "agent.research_summary",
                        "arguments": {"query": "Steam", "notify_if": "always"}}])
            def run():
                return svc.execute_task(task["id"], trigger_source="manual")
            self.assertEqual(run()["status"], "completed")
            self.assertEqual(len(svc._ai_summarizer.call_args.args[1]), 1)
            self.assertIn("Yeni gelişme yok", run()["summary"])
            svc._ai_summarizer.assert_called_once()
            hits.append(HITS[1])
            run()
            self.assertEqual([x["url"] for x in svc._ai_summarizer.call_args.args[1]], [HITS[1]["url"]])
            hits.clear()
            self.assertEqual(run()["status"], "failed")
            self.assertEqual(svc._ai_summarizer.call_count, 2)
            self.assertTrue(svc.store.get_task(task["id"])["last_result"]["previous_results"])

    def test_citations(self):
        good = "[1] Güncelleme yayımlandı."
        self.assertEqual(validated_summary(good, 1), good)
        for bad in (good, good + "\n" + good, "Özet yok", "[1] https://example.com"):
            self.assertFalse(validated_summary(bad, 0 if bad == good else 1))

    def test_paid_gate(self):
        settings = dict(autoFallbackEnabled=True, autoFallbackAllowPaidApi=True,
                        openaiApiConfigured=True, openaiApiAutoConnect=True, openaiApiBudgetUsd=1)
        def allowed(spent):
            return paid_allowed(settings, {"estimated_cost_usd": spent}, "gpt-4o-mini", "test")
        self.assertTrue(allowed(0))
        self.assertFalse(allowed(.999999))
        settings["autoFallbackAllowPaidApi"] = False
        self.assertFalse(allowed(0))

    def test_recent_news_rejects_stale_and_future_sources(self):
        from datetime import datetime, timezone
        from yaver_linux.agent.automation import _prioritize_current_sources
        now = datetime(2026, 12, 13, tzinfo=timezone.utc)
        for query in ("latest desktop news", "son gelişmeleri", "son 3 haber"):
            items = [{"published": date} for date in ("2026-10-15", "2026-12-12", "2027-01-02")]
            self.assertEqual(_prioritize_current_sources(items, query, "", now=now), ([items[1]], 2))

    def test_cards_bind_citations_and_hide_raw_headlines(self):
        from yaver_linux.agent.automation_summary import presentation
        raw = [{"url": "https://example.org/a", "title": "Foreign title", "snippet": "Original", "source_index": 3},
               {"url": "https://example.org/b", "title": "Related title", "source_index": 4}]
        cards, caption = presentation(raw, "[3] Sürüm yayımlandı.\n[4] Sürüm yayımlandı.")
        self.assertEqual(caption, "")
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["url"], raw[0]["url"])
        self.assertEqual(cards[0]["title"], "Sürüm yayımlandı.")
        self.assertEqual(cards[0]["snippet"], "")
        self.assertEqual(raw[0]["title"], "Foreign title")

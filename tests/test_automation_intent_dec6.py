"""Owner's Steam task (real profile, 2026-12-03..05):

- Description "Her gün Türkiye saatiyle 22.00'de …" was stored as kind=first_login_of_day, so it ran
  at the first login (07:33, 04:35) instead of 22:00.
- web.search failed, the step fell back to the general RSS news digest and stored national news
  headlines (minimum wage, parliament…) as "Araştırma doğrulandı (8 kaynak)".
"""
from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from yaver_linux.agent.automation import AutomationService, explicit_clock_time


class ExplicitClockTimeTests(unittest.TestCase):
    def test_clock_forms(self):
        cases = {
            "Her gün Türkiye saatiyle 22.00'de Steam'i araştır": "22:00",
            "her akşam 7 de steamde ücretsiz oyun var mı bak": "19:00",
            "Sabah 9'da hava durumunu bildir": "09:00",
            "saat 21:30'da hatırlat": "21:30",
            "her gün saat 8de": "08:00",
            "öğlen 12.15'te kontrol et": "12:15",
        }
        for text, want in cases.items():
            self.assertEqual(explicit_clock_time(text), want, text)

    def test_no_clock(self):
        for text in ("Her oturum açılışında haberleri özetle", "5 dakikada bir RAM kontrol et", "Steam fiyat 200 TL altına düşerse"):
            self.assertIsNone(explicit_clock_time(text), text)


class ScheduleFollowsStatedTimeTests(unittest.TestCase):
    def test_login_schedule_with_a_stated_clock_becomes_daily_at_that_time(self):
        with tempfile.TemporaryDirectory() as d:
            svc = AutomationService(Path(d), on_notify=lambda *_: None)
            t = svc.store.create_task(
                title="Steam ücretsiz oyun takibi",
                description="Her gün Türkiye saatiyle 22.00'de Steam'deki ücretsiz oyunları araştır, varsa bildir.",
                task_type="recurring", schedule={"kind": "first_login_of_day"})
            self.assertEqual(t["schedule"]["kind"], "daily")
            self.assertEqual(t["schedule"]["time_hhmm"], "22:00")

    def test_daily_with_wrong_time_is_aligned_to_the_request(self):
        with tempfile.TemporaryDirectory() as d:
            svc = AutomationService(Path(d), on_notify=lambda *_: None)
            t = svc.store.create_task(title="Oyun", description="her akşam 7 de steamde ücretsiz oyun var mı bak",
                                      task_type="recurring", schedule={"kind": "daily", "time_hhmm": "07:00"})
            self.assertEqual(t["schedule"]["time_hhmm"], "19:00")

    def test_login_request_stays_login(self):
        with tempfile.TemporaryDirectory() as d:
            svc = AutomationService(Path(d), on_notify=lambda *_: None)
            t = svc.store.create_task(title="Açılış özeti", description="Her gün bilgisayar açılınca ilk oturumda haberleri özetle",
                                      task_type="recurring", schedule={"kind": "first_login_of_day"})
            self.assertEqual(t["schedule"]["kind"], "first_login_of_day")


def _spec(handler):
    return SimpleNamespace(handler=handler)


class ResearchRelevanceTests(unittest.TestCase):
    NEWS = {"ok": True, "items": [
        {"title": "Asgari ücret için kritik veri belli oldu", "url": "https://www.birgun.net/a", "snippet": "Rakamlar gündemde"},
        {"title": "TBMM'de kabul edildi... GSS prim borçları siliniyor", "url": "https://www.hurriyet.com.tr/b", "snippet": ""},
    ]}

    def _svc(self, d, search, digest):
        registry = {"web.search": _spec(search), "research.news_digest": _spec(digest), "web.read_pages": None}
        agent = SimpleNamespace(registry=SimpleNamespace(get=lambda n: registry.get(n)), workspace_root=d)
        return AutomationService(Path(d), agent_service=agent, on_notify=lambda *_: None)

    def _run(self, svc, query="Steam ücretsiz oyunlar bedava oyunlar"):
        task = {"id": "t1", "title": "Steam ücretsiz oyun takibi", "description": "", "task_type": "recurring",
                "workspace_root": "", "last_result": {}}
        step = {"capability": "agent.research_summary", "arguments": {
            "query": query,
            "goal": "Steam'de o anda ücretsiz edinilebilen oyunları araştır", "notify_if": "on_match",
            "keywords": ["Steam", "ücretsiz oyun"]}}
        return svc._execute_step(step, task=task, prev_outputs={}, cancel_event=threading.Event())

    def test_unrelated_news_fallback_is_not_a_verified_result(self):
        with tempfile.TemporaryDirectory() as d:
            svc = self._svc(d, lambda *a: {"ok": False, "error": "arama kotası doldu"}, lambda *a: self.NEWS)
            out = self._run(svc)
            self.assertFalse(out["ok"])
            self.assertFalse(out.get("verified"))
            self.assertIn("ilgili", out["error"])

    def test_relevant_results_are_kept_and_unrelated_ones_dropped(self):
        with tempfile.TemporaryDirectory() as d:
            mixed = {"ok": True, "results": [
                {"title": "Steam'de bu hafta ücretsiz oyun: Example Quest", "url": "https://store.steampowered.com/app/1",
                 "snippet": "Sınırlı süre ücretsiz"},
                {"title": "Asgari ücret için kritik veri", "url": "https://www.birgun.net/a", "snippet": ""},
            ]}
            svc = self._svc(d, lambda *a: mixed, lambda *a: self.NEWS)
            out = self._run(svc)
            self.assertTrue(out["ok"])
            urls = [s["url"] for s in out.get("verified_sources", [])]
            self.assertIn("https://store.steampowered.com/app/1", urls)
            self.assertNotIn("https://www.birgun.net/a", urls)


if __name__ == "__main__":
    unittest.main()

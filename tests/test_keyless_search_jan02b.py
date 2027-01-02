"""Keyless search: each question goes to the official open source that can answer it. Every server here is a fake."""
import json
import threading
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from yaver_linux.agent import web_research as W
from yaver_linux.network import keyless_sources as K
from yaver_linux.network import public_search as P
from yaver_linux.network.ranking import rrf_merge
from yaver_linux.network.search import SearchBroker, is_fresh_query

NO_NET = mock.Mock(side_effect=AssertionError("test ağa çıkamaz"))


def wiki(*pages):
    return {"query": {"pages": [{"title": t, "index": i, "extract": x} for i, (t, x) in enumerate(pages, 1)]}}


class Servers:
    """Answers by host; remembers what was asked."""

    def __init__(self, **answers):
        self.answers, self.asked = {k.replace("_", "."): v for k, v in answers.items()}, []

    def __call__(self, url, **kw):
        host = urlsplit(url).hostname
        self.asked.append((host, parse_qs(urlsplit(url).query)))
        answer = next((v for k, v in self.answers.items() if k in host), None)
        if callable(answer):
            answer = answer(parse_qs(urlsplit(url).query))
        if isinstance(answer, Exception):
            raise answer
        status, headers, body = answer if isinstance(answer, tuple) else (200, {}, answer) if answer is not None else (404, {}, {})
        return status, headers, json.dumps(body).encode()

    def hosts(self):
        return {h for h, _ in self.asked}


class Keyless(unittest.TestCase):
    def setUp(self):
        K._RETRY.clear()
        self.feeds = []
        for target, value in ((P, {"urlopen": NO_NET}), (P, {"search_bing_news_rss": self.feed("bing"), "search_google_news_rss": self.feed("google")})):
            patcher = mock.patch.multiple(target, **value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def feed(self, name):
        return lambda q, **_: self.feeds.append(name) or []

    def serve(self, **answers):
        servers = Servers(**answers)
        patcher = mock.patch.object(K, "request", servers)
        patcher.start()
        self.addCleanup(patcher.stop)
        return servers


class Routing(Keyless):
    def test_each_question_goes_to_its_own_source(self):
        for text, names in {"son depremler": ["earthquakes"], "Debian firefox-esr paketi hangi sürümde": ["debian"],
                            "python asyncio timeout hatası nasıl yakalanır": ["stack_exchange"],
                            "Arch Linux pacman kilit hatası nasıl çözülür": ["stack_exchange", "archwiki"],
                            "transformer akademik makale": ["scholar"], "deprem nedir": [], "İstanbul nüfusu kaç": [],
                            "eve git nasıl denir": [], "deprem çantası nasıl hazırlanır": []}.items():
            self.assertEqual([n for _, n, _ in K.routes(text)], names, text)

    def test_a_plain_question_does_not_use_the_news_search_feeds(self):
        net = self.serve(wikipedia=wiki(("İstanbul", "İstanbul'un nüfusu 15,7 milyondur.")))
        hits = P.search_public_web("İstanbul'un nüfusu kaç")
        self.assertEqual([h["url"] for h in hits], ["https://tr.wikipedia.org/wiki/%C4%B0stanbul"])
        self.assertEqual(net.asked[0][1]["gsrsearch"], ["İstanbul nüfusu"])
        self.assertEqual(hits[0]["published"], "", "son düzenleme yayın tarihi değildir")
        self.assertEqual(self.feeds, [])

    def test_a_price_question_gets_no_unrelated_article(self):
        net = self.serve(wikipedia=wiki(("Kulaklık", "Kulaklık bir ses aygıtıdır.")))
        self.assertEqual(P.search_public_web("en iyi kablosuz kulaklık önerisi"), [])
        self.assertEqual(net.asked, [])

    def test_the_subject_wins_when_no_article_has_every_word(self):
        self.serve(wikipedia=lambda q: wiki(("Btrfs", "Bir dosya sistemi."), ("Ekran görüntüsü", "Ekran yakalama."))
                   if " OR " in q["gsrsearch"][0] else wiki(("SSE4", "Anlık görüntü komutları.")))
        self.assertEqual(P.search_public_web("Btrfs anlık görüntü nedir")[0]["title"], "Btrfs — Vikipedi")

    def test_the_answer_text_comes_from_the_api(self):
        q = {"question_id": 7, "title": "Python asyncio timeout", "link": "https://stackoverflow.com/questions/7/x", "is_answered": True}
        self.serve(stackexchange=lambda query: {"items": [{"question_id": 7, "body": "<p>Use <code>asyncio.timeout()</code>.</p>"}]}
                   if "filter" in query else {"items": [q, {**q, "question_id": 8, "is_answered": False}]})
        hits = P.search_public_web("python asyncio timeout hatası nasıl yakalanır")
        self.assertEqual([(h["url"], h["text"]) for h in hits], [(q["link"], "Use asyncio.timeout() .")])

    def test_no_quake_in_the_place_is_said_so(self):
        self.serve(afad=[{"eventID": "1", "magnitude": "3.3", "depth": "7", "date": "2027-01-02T05:46:56", "location": "Didim (Aydın)"}])
        self.assertIn("İzmir için son 2 günde 2 ve üzeri kayıt yok", P.search_public_web("İzmir'de deprem mi oldu")[0]["snippet"])
        self.assertNotIn("kayıt yok", P.search_public_web("az önce deprem mi oldu")[0]["snippet"])

    def test_debian_versions_come_from_debian(self):
        net = self.serve(sources_debian_org={"versions": [{"version": "153.9.0esr-1", "suites": ["sid"]}, {"version": "153.5.1esr-1", "suites": ["trixie"]}]})
        hit = P.search_public_web("Debian firefox-esr paketi hangi sürümde")[0]
        self.assertIn("trixie: 153.5.1esr-1", hit["snippet"])
        self.assertNotIn("archlinux.org", net.hosts())


class SwitchingOver(Keyless):
    def test_afad_is_replaced_by_usgs(self):
        self.serve(afad=TimeoutError("timed out"), usgs={"features": [{
            "properties": {"mag": 4.2, "place": "5 km W of Didim, Turkey", "time": 1798868816000, "url": "https://earthquake.usgs.gov/earthquakes/eventpage/x1"},
            "geometry": {"coordinates": [27, 37, 7.1]}}]})
        hit = P.search_public_web("son depremler", recent=True)[0]
        self.assertEqual((hit["provider"], hit["url"]), ("USGS", "https://earthquake.usgs.gov/earthquakes/eventpage/x1"))

    def test_afad_time_is_shown_in_turkish_time_and_the_place_is_kept(self):
        row = {"eventID": "1", "magnitude": "3.3", "depth": "7", "date": "2027-01-02T05:46:56"}
        self.serve(afad=[{**row, "location": "Didim (Aydın)"}, {**row, "eventID": "2", "location": "Buca (İzmir)"}])
        hits = P.search_public_web("İzmir'de deprem mi oldu")
        self.assertEqual([h["url"] for h in hits], ["https://deprem.afad.gov.tr/event-detail/2"])
        self.assertIn("02.01.2027 08:46", hits[0]["snippet"])

    def test_openalex_is_replaced_by_crossref(self):
        self.serve(openalex=(429, {"retry-after": "120"}, {}), crossref={"message": {"items": [
            {"title": ["Attention"], "URL": "https://doi.org/10.1/x", "issued": {"date-parts": [[2026, 1, 31]]}, "container-title": ["Dergi"]}]}})
        hit = K.search_scholar("attention akademik makale")[0]
        self.assertEqual((hit["provider"], hit["published"]), ("Crossref", "2026-01-31"))

    def test_a_server_that_refuses_is_left_alone(self):
        net = self.serve(wikipedia=(429, {"retry-after": "30"}, {}))
        for _ in range(3):
            self.assertEqual(P.search_public_web("Ankara tarihi"), [])
        self.assertEqual(len(net.asked), 1)

    def test_stack_exchange_backoff_is_kept(self):
        net = self.serve(stackexchange={"items": [], "backoff": 20})
        for _ in range(2):
            P.search_public_web("python asyncio timeout hatası nasıl yakalanır")
        self.assertEqual(len(net.asked), 1)

    def test_a_stuck_source_does_not_lose_or_delay_the_others(self):
        release = threading.Event()
        self.addCleanup(release.set)
        good = [{"url": "https://tr.wikipedia.org/wiki/Ankara", "title": "Ankara"}]
        start = time.monotonic()
        with mock.patch.object(P, "GRACE_S", .2):
            out = P._gather([(1, "takılan", lambda: release.wait(20) and []), (3, "iyi", lambda: good)], 6.0)
        self.assertEqual(out, [(3, good)])
        self.assertLess(time.monotonic() - start, 3)

    def test_the_deadline_keeps_what_has_arrived(self):
        release = threading.Event()
        self.addCleanup(release.set)
        good = [{"url": "https://tr.wikipedia.org/wiki/Ankara", "title": "Ankara"}]
        out = P._gather([(0, "takılan", lambda: release.wait(20) and []), (3, "iyi", lambda: good)], -2.0)
        self.assertEqual(out, [(3, good)])


class WholeSearch(Keyless):
    def service(self, searx=None, **prefs):
        broker = SearchBroker(searx=searx or mock.Mock(search=mock.Mock(side_effect=ValueError("sunucu yok"))))
        return W.WebResearchToolService(search_broker=broker, preferences_getter=lambda: prefs), broker

    def test_open_sources_are_asked_before_the_shared_server(self):
        self.serve(wikipedia=wiki(("Ankara", "Ankara Türkiye'nin başkentidir.")))
        svc, broker = self.service()
        out = svc.web_search("Ankara nedir", language="tr")
        self.assertTrue(out["ok"], out)
        broker.searx.search.assert_not_called()
        self.assertIn("Vikipedi", out["provider"])
        self.assertIn("bütün web'i taramaz", out["coverage_note_tr"])
        self.assertTrue(all(r["url"].startswith("https://") and r["provider"] for r in out["results"]))

    def test_the_users_own_server_stays_first(self):
        net = self.serve(wikipedia=wiki(("Ankara", "Başkent.")))
        searx = mock.Mock(search=mock.Mock(return_value={"provider": "SearXNG", "hits": [{"url": "https://ornek.example/a", "title": "Ankara", "snippet": "x"}]}))
        svc, _ = self.service(searx, searchEndpoint="https://arama.ornek.example/search")
        self.assertEqual(svc.web_search("Ankara nedir", language="tr")["results"][0]["url"], "https://ornek.example/a")
        self.assertEqual(net.asked, [])

    def test_nothing_found_says_what_keyless_search_cannot_do(self):
        self.serve()
        svc, _ = self.service()
        out = svc.web_search("en iyi kablosuz kulaklık önerisi", language="tr")
        self.assertFalse(out["ok"])
        self.assertEqual(out["results"], [])
        self.assertIn("Anahtarsız arama bu soruya kaynak bulamadı", out["error"])

    def test_news_about_another_subject_is_no_source(self):
        svc, _ = self.service()
        items = [{"title": "MTV takvimi belli oldu", "url": "https://haber.example/mtv", "published": "2027-01-02T10:00:00+03:00"},
                 {"title": "Galatasaray transferi açıkladı", "url": "https://haber.example/gs", "published": "2027-01-02T10:00:00+03:00"}]
        with mock.patch.object(svc, "research_news_digest", return_value={"ok": True, "items": items}):
            self.assertEqual([r["url"] for r in svc.web_search("Galatasaray haberleri", kind="news")["results"]], ["https://haber.example/gs"])
            self.assertEqual(len(svc.web_search("bugünkü ekonomi haberleri", kind="news")["results"]), 2)

    def test_brave_text_reaches_the_model_but_not_the_saved_sources(self):
        from yaver_linux.agent.codex_runtime import model_tool_payload
        from yaver_linux.agent.runtime import collect_runtime_sources
        text = "Debian 13 kurulumu için önce kurulum görüntüsünü indirip USB belleğe yazmak gerekir. " * 2
        broker = mock.Mock(search=lambda *_a, **_k: {"provider": "Brave LLM Context", "hits": [
            {"url": "https://www.debian.org/releases/", "title": "Debian kurulum", "snippet": text, "from_llm_context": True}]})
        out = W.WebResearchToolService(search_broker=broker).web_search("Debian 13 kurulum rehberi")
        self.assertIn("USB belleğe", model_tool_payload("web.search", out)["results"][0]["excerpt"])
        saved = []
        collect_runtime_sources(saved, set(), out, "web.search")
        self.assertEqual([(s["url"], s["snippet"]) for s in saved], [("https://www.debian.org/releases/", "")])


class DirectSearch(Keyless):
    """`/ara` goes through the network worker, not through the model's tool."""

    def test_without_a_key_the_open_sources_answer(self):
        self.serve(wikipedia=wiki(("Ankara", "Başkent.")))
        found = P.open_sources({"query": "Ankara nedir", "endpoint": "https://search.lumy.live/search"})
        self.assertEqual(found["hits"][0]["url"], "https://tr.wikipedia.org/wiki/Ankara")

    def test_a_chosen_provider_and_private_text_are_left_alone(self):
        net = self.serve(wikipedia=wiki(("Ankara", "Başkent.")))
        for more in ({"configured": True}, {"endpoint": "https://arama.ornek.example/search"}, {"force": True}, {"kind": "images"},
                     {"query": "ali@ornek.example kimdir"}, {"query": "/home/test/rapor.txt nedir"}):
            self.assertIsNone(P.open_sources({"query": "Ankara nedir", "endpoint": "", **more}), more)
        self.assertEqual(net.asked, [])


class DuplicatesAndAge(unittest.TestCase):
    def test_one_page_is_one_source(self):
        rows = rrf_merge([[{"url": "https://www.ornek.example/a/?utm_source=x", "title": "A"}, {"url": "https://ornek.example/a", "title": "A"}],
                          [{"url": "https://ornek.example/a#bolum", "title": "A"}, {"url": "https://ornek.example/oku?id=1"}, {"url": "https://ornek.example/oku?id=2"}]])
        self.assertEqual(len(rows), 3)

    def test_age_follows_the_question(self):
        for text in ("son depremler", "İzmir'de deprem mi oldu", "GTA 6 çıktı mı", "euro kuru", "Linux kernel yeni sürüm"):
            self.assertTrue(is_fresh_query(text), text)
        for text in ("Debian kurulum rehberi", "Btrfs anlık görüntü nedir", "deprem nedir", "kurumsal kimlik nedir"):
            self.assertFalse(is_fresh_query(text), text)

    def test_a_server_that_said_too_many_requests_rests_longer(self):
        now = [0.0]
        searx = mock.Mock(search=mock.Mock(side_effect=ValueError("Arama sunucusu JSON erişimine izin vermedi veya kullanım sınırına ulaşıldı.")))
        broker = SearchBroker(searx=searx, clock=lambda: now[0])
        for at in (0.0, 120.0):
            now[0] = at
            with self.assertRaises(ValueError):
                broker.search("Ankara nedir", provider="searxng", endpoint="https://arama.ornek.example/search")
        self.assertEqual(searx.search.call_count, 1)


if __name__ == "__main__":
    unittest.main()

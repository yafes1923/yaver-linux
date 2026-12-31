"""Fake-provider regression tests for search speed, dedup, cooldown, cache, fresh queries,
provider failover, quota/rate-limit enforcement, SecretStore key handling, and MCP schema hardening.
"""
from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.web_research import WebResearchToolService
from yaver_linux.network.brave import BraveSearch
from yaver_linux.network.budget import SearchBudget
from yaver_linux.network.errors import ResearchError
from yaver_linux.network.exa import ExaSearch
from yaver_linux.network.exa_budget import ExaBudget
from yaver_linux.network.search import SearchBroker, is_fresh_query
from yaver_linux.network.search_order import RECOMMENDED, available_order
from yaver_linux.network.serper import SerperSearch
from yaver_linux.network.serper_budget import SerperBudget
from yaver_linux.network.tavily import TavilySearch
from yaver_linux.network.tavily_budget import TavilyBudget


def _hit(url: str = "https://example.org/doc", title: str = "Örnek Kaynak") -> dict:
    return {
        "title": title,
        "url": url,
        "snippet": "Doğrulanmış test özeti.",
        "published": "2026-12-30T10:00:00+03:00",
    }


def _fake_http_factory(status: int, body: bytes, headers: dict[str, str] | None = None):
    recorded = []
    hdrs = {"Content-Type": "application/json", **(headers or {})}

    class _Resp:
        def __init__(self):
            self.status = status

        def getheader(self, name, default=""):
            for k, v in hdrs.items():
                if k.lower() == str(name).lower():
                    return v
            return default

        def read(self, n=-1):
            return body[:n] if n and n > 0 else body

    class _Conn:
        def request(self, method, path, body=None, headers=None):
            recorded.append({
                "method": method,
                "path": path,
                "body": body,
                "headers": dict(headers or {}),
            })

        def getresponse(self):
            return _Resp()

        def close(self):
            pass

    def _factory(host, **kw):
        return _Conn()

    return _factory, recorded


class _CountingFakeSearX:
    def __init__(self, fail_with: Exception | None = None, delay: float = 0.0):
        self.calls = 0
        self.fail_with = fail_with
        self.delay = delay
        self.lock = threading.Lock()

    def search(self, query, endpoint, recent=False, kind="web", language="tr-TR"):
        if self.delay:
            time.sleep(self.delay)
        with self.lock:
            self.calls += 1
        if self.fail_with is not None:
            raise self.fail_with
        return {"hits": [_hit(f"https://example.org/{self.calls}", f"Sonuç {self.calls}")], "images": [], "provider": "SearXNG"}


class _CountingFakeIndex:
    def __init__(self, name: str, fail_with: Exception | None = None):
        self.name = name
        self.calls = 0
        self.fail_with = fail_with

    def search(self, query, *, kind, mode, locale, plan, reserve):
        reserve()
        self.calls += 1
        if self.fail_with is not None:
            raise self.fail_with
        return {"hits": [_hit(f"https://{self.name}.example.org/{self.calls}")], "images": [], "provider": self.name.title()}


class TestSearchSpeedDec30(unittest.TestCase):
    def test_is_fresh_query_keywords(self) -> None:
        for q in ("Ankara hava durumu", "altın fiyatı", "Türkiye haberleri", "bugün dolar ne kadar", "son gelişmeler"):
            self.assertTrue(is_fresh_query(q), q)
        self.assertTrue(is_fresh_query("Linux", recent=True))
        self.assertTrue(is_fresh_query("Linux", kind="news"))
        self.assertFalse(is_fresh_query("Python nedir"))

    def test_valid_cache_avoids_network_and_deduplicates_concurrent_queries(self) -> None:
        now = [100.0]
        searx = _CountingFakeSearX(delay=0.05)
        broker = SearchBroker(searx=searx, clock=lambda: now[0], budget=SearchBudget())

        results = []
        errors = []

        def worker():
            try:
                results.append(broker.search("Python belgeleme", provider="searxng", endpoint="https://searx.example.org/search"))
            except Exception as exc:
                errors.append(exc)

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join(timeout=3.0)
        t2.join(timeout=3.0)

        self.assertFalse(errors)
        self.assertEqual(len(results), 2)
        # Singleflight coalescing: only 1 network call for two concurrent identical queries
        self.assertEqual(searx.calls, 1)
        self.assertTrue(any(r["cached"] for r in results))

        # Sequential repeat within TTL hits cache without calling provider
        r3 = broker.search("Python belgeleme", provider="searxng", endpoint="https://searx.example.org/search")
        self.assertTrue(r3["cached"])
        self.assertEqual(searx.calls, 1)

    def test_unresponsive_searxng_enters_cooldown_and_recovers(self) -> None:
        now = [500.0]
        searx = _CountingFakeSearX(fail_with=TimeoutError("timeout"))
        broker = SearchBroker(searx=searx, clock=lambda: now[0], budget=SearchBudget())

        with self.assertRaises(ValueError):
            broker.search("Linux kernel", provider="searxng", endpoint="https://dead.example.org/search")
        self.assertEqual(searx.calls, 1)

        # Second call during cooldown must NOT hit the unresponsive endpoint again
        with self.assertRaises(ValueError) as ctx:
            broker.search("Arch Linux", provider="searxng", endpoint="https://dead.example.org/search")
        self.assertIn("beklemede", str(ctx.exception))
        self.assertEqual(searx.calls, 1)

        # After cooldown expires, provider is retried and clears cooldown on success
        now[0] += 61.0
        searx.fail_with = None
        ok = broker.search("Arch Linux", provider="searxng", endpoint="https://dead.example.org/search")
        self.assertEqual(searx.calls, 2)
        self.assertEqual(ok["provider"], "SearXNG")

    def test_unresponsive_index_provider_enters_cooldown_on_timeout_and_quota(self) -> None:
        now = [1000.0]
        exa = _CountingFakeIndex("exa", fail_with=ResearchError("timeout", "Exa zamanında yanıt vermedi."))
        broker = SearchBroker(exa=exa, clock=lambda: now[0], budget=SearchBudget())

        with self.assertRaises(ResearchError) as ctx1:
            broker.search("Linux", provider="exa", exa_configured=True)
        self.assertEqual(ctx1.exception.code, "timeout")
        self.assertEqual(exa.calls, 1)

        # During cooldown, no second network call is made
        with self.assertRaises(ResearchError) as ctx2:
            broker.search("Rust", provider="exa", exa_configured=True)
        self.assertEqual(ctx2.exception.code, "rate_limit")
        self.assertEqual(exa.calls, 1)

        # Quota exhaustion enters 300s cooldown; success after expiry clears it
        now[0] += 61.0
        exa.fail_with = ResearchError("quota", "Exa kotası doldu.", 402)
        with self.assertRaises(ResearchError) as ctx_q:
            broker.search("Wayland", provider="exa", exa_configured=True)
        self.assertEqual(ctx_q.exception.code, "quota")
        self.assertEqual(exa.calls, 2)

        now[0] += 120.0
        with self.assertRaises(ResearchError) as ctx_q2:
            broker.search("KDE", provider="exa", exa_configured=True)
        self.assertEqual(ctx_q2.exception.code, "rate_limit")
        self.assertEqual(exa.calls, 2)

        now[0] += 181.0
        exa.fail_with = None
        ok = broker.search("KDE", provider="exa", exa_configured=True)
        self.assertEqual(ok["provider"], "Exa")
        self.assertEqual(exa.calls, 3)

        # Unconfigured provider is never attempted
        tavily = _CountingFakeIndex("tavily")
        broker2 = SearchBroker(tavily=tavily, clock=lambda: now[0], budget=SearchBudget())
        with self.assertRaises(ResearchError) as ctx3:
            broker2.search("Rust", provider="tavily", tavily_configured=False)
        self.assertEqual(ctx3.exception.code, "auth")
        self.assertEqual(tavily.calls, 0)

    def test_fresh_query_uses_short_ttl_in_broker(self) -> None:
        now = [2000.0]
        searx = _CountingFakeSearX()
        broker = SearchBroker(searx=searx, clock=lambda: now[0], budget=SearchBudget())

        first = broker.search("İstanbul hava durumu", provider="searxng", endpoint="https://searx.example.org/search")
        self.assertFalse(first["cached"])
        self.assertEqual(searx.calls, 1)

        # Past 60s fresh TTL (would still be cached at 300s for evergreen queries!)
        now[0] += 65.0
        second = broker.search("İstanbul hava durumu", provider="searxng", endpoint="https://searx.example.org/search")
        self.assertFalse(second["cached"])
        self.assertEqual(searx.calls, 2)

    def test_web_research_bypasses_cache_for_fresh_queries(self) -> None:
        calls = 0

        class _FakeBroker:
            def search(self, q, **kw):
                nonlocal calls
                calls += 1
                return {"provider": "FakeSearch", "hits": [_hit(f"https://example.org/{calls}")]}

        svc = WebResearchToolService(search_broker=_FakeBroker())
        for q in ("Ankara hava durumu", "altın fiyatı", "bugün haberler", "son gelişmeler"):
            r1 = svc.web_search(q)
            r2 = svc.web_search(q)
            self.assertTrue(r1["ok"] and r2["ok"])
            self.assertFalse(r2.get("cached", False), q)
        self.assertEqual(calls, 8)

        # Evergreen query still hits cache
        e1 = svc.web_search("Btrfs snapshot rehberi")
        e2 = svc.web_search("Btrfs snapshot rehberi")
        self.assertTrue(e1["ok"] and e2["ok"])
        self.assertTrue(e2.get("cached", False))
        self.assertEqual(calls, 9)

    def test_web_research_no_duplicate_public_or_wikipedia_fallback(self) -> None:
        pub_calls = 0
        wiki_calls = 0

        def _fake_pub(q, **kw):
            nonlocal pub_calls
            pub_calls += 1
            return []

        def _fake_wiki(q, **kw):
            nonlocal wiki_calls
            wiki_calls += 1
            return []

        class _EmptyBroker(SearchBroker):
            def search(self, q, **kw):
                raise ValueError("Sonuç yok")

        svc = WebResearchToolService(search_broker=_EmptyBroker())
        with patch("yaver_linux.network.public_search.search_public_web", side_effect=_fake_pub), \
             patch.object(svc, "_wikipedia_public_search", side_effect=_fake_wiki):
            res = svc.web_search("Steam ücretsiz oyun kampanyası", language="tr")
        self.assertFalse(res["ok"])
        # Must NOT call search_public_web twice in the same turn
        self.assertEqual(pub_calls, 1)
        # Must NOT call _wikipedia_public_search after search_public_web already ran
        self.assertEqual(wiki_calls, 0)

    def test_web_research_timeout_does_not_wait_for_stalled_thread(self) -> None:
        release = threading.Event()

        class _HangingBroker(SearchBroker):
            def search(self, q, **kw):
                release.wait(timeout=30.0)
                return {"provider": "SearXNG", "hits": [_hit()]}

        svc = WebResearchToolService(
            search_broker=_HangingBroker(),
            public_search_fallback=lambda *a, **kw: [_hit("https://fallback.example.org/doc")],
        )
        # Trigger TimeoutError from Future.result(timeout=...) immediately without waiting 9s
        real_submit = None
        from concurrent.futures import ThreadPoolExecutor

        def _fast_timeout_search():
            orig_wait = ThreadPoolExecutor.shutdown
            calls = []

            def spy_shutdown(self_pool, wait=True, *, cancel_futures=False):
                calls.append((wait, cancel_futures))
                return orig_wait(self_pool, wait=wait, cancel_futures=cancel_futures)

            with patch("concurrent.futures.Future.result", side_effect=TimeoutError("stalled")), \
                 patch.object(ThreadPoolExecutor, "shutdown", spy_shutdown):
                t0 = time.monotonic()
                res = svc.web_search("PipeWire Linux belgeleme")
                elapsed = time.monotonic() - t0
            return res, elapsed, calls

        try:
            res, elapsed, shutdown_calls = _fast_timeout_search()
        finally:
            release.set()

        self.assertTrue(res["ok"])
        self.assertLess(elapsed, 2.0)
        self.assertEqual(shutdown_calls, [(False, True)])


class TestProvidersFailoverQuotasAndSchemas(unittest.TestCase):
    def test_secret_store_key_handling_and_zero_plaintext_leaks(self) -> None:
        # Verify Brave, Serper, Exa, Tavily read keys only via SecretStore, pass in headers only,
        # never leak in URLs/error messages, and refuse network I/O when missing.
        secret_val = "yaver-test-secret-token-xyz987"
        cases = [
            ("brave", BraveSearch, "brave-search", "X-Subscription-Token",
             {"web": {"results": [{"url": "https://example.org/b", "title": "B", "description": "desc"}]}},
             lambda c: c.search("Linux kernel", "web", False)),
            ("serper", SerperSearch, "serper-search", "X-API-KEY",
             {"organic": [{"link": "https://example.org/s", "title": "S", "snippet": "desc", "position": 1}], "credits": 1},
             lambda c: c.search("Linux kernel", kind="web")),
            ("exa", ExaSearch, "exa-search", "x-api-key",
             {"results": [{"url": "https://example.org/e", "title": "E", "highlights": ["desc"]}]},
             lambda c: c.search("Linux kernel", kind="web", mode="lite", locale={}, plan={}, reserve=lambda: None)),
            ("tavily", TavilySearch, "tavily-search", "Authorization",
             {"results": [{"url": "https://example.org/t", "title": "T", "content": "desc"}]},
             lambda c: c.search("Linux kernel", kind="web", mode="basic", locale={}, plan={}, reserve=lambda: None)),
        ]
        for label, cls, svc_key, expected_hdr, ok_payload, invoke in cases:
            with self.subTest(provider=label):
                store = Mock()
                store.get.return_value = secret_val
                factory, reqs = _fake_http_factory(200, json.dumps(ok_payload).encode())
                client = cls(store, factory)
                out = invoke(client)
                self.assertTrue(out["hits"])
                store.get.assert_called_once_with(svc_key)
                self.assertEqual(len(reqs), 1)
                self.assertNotIn(secret_val, reqs[0]["path"])
                hdr_val = reqs[0]["headers"].get(expected_hdr, "")
                self.assertIn(secret_val, hdr_val)

                # Missing key -> zero network connections
                empty_store = Mock()
                empty_store.get.return_value = ""
                factory2, reqs2 = _fake_http_factory(200, b"{}")
                client2 = cls(empty_store, factory2)
                with self.assertRaises(ValueError):
                    invoke(client2)
                self.assertEqual(reqs2, [])

                # HTTP 401/429 error response body containing secret-like text never leaks into exception
                factory3, _ = _fake_http_factory(429, b'{"error": "LEAK_GUARD_BODY_SECRET"}', {"Retry-After": "45"})
                client3 = cls(store, factory3)
                with self.assertRaises(ResearchError) as err_ctx:
                    invoke(client3)
                self.assertNotIn("LEAK_GUARD_BODY_SECRET", str(err_ctx.exception))
                self.assertNotIn(secret_val, str(err_ctx.exception))

    def test_broker_auto_mode_failover_chain_and_cooldowns(self) -> None:
        now = [100.0]
        serper = Mock(spec=SerperSearch)
        serper.search.side_effect = ResearchError("rate_limit", "Serper 429", 429, 60)
        brave = Mock(spec=BraveSearch)
        brave.llm_context.side_effect = ResearchError("timeout", "Brave context timeout")
        brave.search.side_effect = ResearchError("timeout", "Brave timeout")
        exa = _CountingFakeIndex("exa", fail_with=ResearchError("quota", "Exa 402", 402))
        tavily = _CountingFakeIndex("tavily")
        searx = _CountingFakeSearX()

        broker = SearchBroker(
            brave=brave, serper=serper, exa=exa, tavily=tavily, searx=searx,
            clock=lambda: now[0], budget=SearchBudget(), serper_budget=SerperBudget(),
            exa_budget=ExaBudget(), tavily_budget=TavilyBudget(),
        )
        res = broker.search(
            "Linux kernel documentation",
            provider="auto",
            configured=True,
            serper_configured=True,
            exa_configured=True,
            tavily_configured=True,
            endpoint="https://searx.example.org/search",
        )
        self.assertEqual(res["provider"], "Tavily")
        self.assertTrue(res["routing"]["fallback_used"])
        self.assertEqual(res["routing"]["attempted"], ["serper", "brave", "exa", "tavily"])

        # Subsequent call while Serper, Brave, and Exa are in cooldown skips straight to Tavily
        res2 = broker.search(
            "Wayland compositor docs",
            provider="auto",
            configured=True,
            serper_configured=True,
            exa_configured=True,
            tavily_configured=True,
            endpoint="https://searx.example.org/search",
        )
        self.assertEqual(res2["provider"], "Tavily")
        self.assertEqual(serper.search.call_count, 1)
        self.assertEqual(exa.calls, 1)
        self.assertEqual(tavily.calls, 2)

        # If Tavily also fails with timeout, SearXNG fallback succeeds
        tavily.fail_with = ResearchError("timeout", "Tavily timeout")
        res3 = broker.search(
            "PipeWire guide",
            provider="auto",
            configured=True,
            serper_configured=True,
            exa_configured=True,
            tavily_configured=True,
            endpoint="https://searx.example.org/search",
        )
        self.assertEqual(res3["provider"], "SearXNG")
        self.assertEqual(searx.calls, 1)

    def test_quota_and_rate_limit_enforcement_across_budgets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # SerperBudget: exhausted stops network calls before HTTP
            sb = SerperBudget(root / "serper.sqlite3", total_credits=1)
            sb.reserve_attempt()
            sb.finalize("confirmed", credits=1)
            with self.assertRaises(ResearchError) as sc:
                sb.preflight()
            self.assertEqual(sc.exception.code, "quota")

            # ExaBudget: 10,000 mills cap enforced
            eb = ExaBudget(root / "exa.sqlite3")
            for _ in range(2):
                eb.reserve("lite")  # 4 mills * 2 = 8
            eb._limits = lambda: (8, 6)
            with self.assertRaises(ResearchError) as ec:
                eb.reserve("lite")
            self.assertEqual(ec.exception.code, "quota_monthly")

            # TavilyBudget: 1,000 credit cap enforced
            tb = TavilyBudget(root / "tavily.sqlite3")
            tb._limits = lambda: (2, 1)
            tb.reserve("advanced")  # 2 credits
            with self.assertRaises(ResearchError) as tc:
                tb.reserve("basic")
            self.assertEqual(tc.exception.code, "quota_monthly")

    def test_web_research_mcp_schemas_preserve_95487f1_additional_properties_false(self) -> None:
        svc = WebResearchToolService()
        reg = CapabilityRegistry()
        svc.register_capabilities(reg)
        expected_tools = {
            "web.search",
            "web.search_images",
            "web.search_videos",
            "web.inspect_video_transcript",
            "web.read_page",
            "web.read_pages",
            "research.software_release",
            "research.package_release_notes",
            "research.evidence_inspect",
            "research.ai_benchmarks",
            "research.news_digest",
        }
        registered_names = {s.name for s in reg.list_capabilities()}
        self.assertTrue(expected_tools.issubset(registered_names))
        for name in expected_tools:
            spec = reg.get(name)
            schema = spec.input_schema
            self.assertEqual(schema.get("type"), "object", name)
            self.assertIs(schema.get("additionalProperties"), False, f"{name} missing additionalProperties=False")
        # Reject unknown properties at schema validation time too
        from yaver_linux.agent.contracts import SchemaValidationError
        with self.assertRaises(SchemaValidationError):
            reg.validate_params("web.search", {"query": "Linux", "unexpected_extra_param": True})
        # Nested object in research.package_release_notes
        pkg_items = reg.get("research.package_release_notes").input_schema["properties"]["packages"]["items"]
        self.assertIs(pkg_items.get("additionalProperties"), False)

    def test_search_order_contract_between_web_research_and_broker(self) -> None:
        # search_order.available_order uses RECOMMENDED = ('exa', 'serper', 'tavily', 'brave')
        self.assertEqual(RECOMMENDED, ("exa", "serper", "tavily", "brave"))
        order = available_order({
            "searchRoutingMode": "auto",
            "exaConfigured": True,
            "serperConfigured": True,
            "tavilyConfigured": False,
            "braveConfigured": True,
            "searchDisabledProviders": ["exa"],
        })
        self.assertEqual(order, ("serper", "brave"))
        # SearchBroker.choose_auto_order preserves news/comparison -> brave first, general -> serper first
        self.assertEqual(
            SearchBroker.choose_auto_order("Türkiye haberleri", "news", True, {"risk": "news"}, True, True)[0],
            ["brave", "serper"],
        )
        self.assertEqual(
            SearchBroker.choose_auto_order("PipeWire Arch Linux", "web", False, {}, True, True)[0],
            ["serper", "brave"],
        )


if __name__ == "__main__":
    unittest.main()

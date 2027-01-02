"""General-purpose internet research capabilities for the unified AgentService.

Connects Yaver's existing SearchBroker, safe SSRF/robots-checked `web.read_page`,
general BM25/authority ranker (`network/ranking.py`), software release lookup,
and structured TaskContextStore directly into the agent's CapabilityRegistry.

Security & Privacy Invariants:
- All capabilities are R0 (read-only) with zero local mutation.
- Every external search query is sanitized BEFORE leaving the machine:
  personal home paths, credentials/tokens, emails, and private IPs are stripped
  or blocked via `memory_store.credential()`.
- Every external web result and page body is wrapped in
  `UntrustedContent(TrustBoundary.EXTERNAL_WEB)` to defend against prompt injection.
- Wall-clock deadlines propagate into parallel page reading so time budgets
  are genuinely enforced rather than advisory.
- Never activates paid search providers automatically; respects configured
  preferences, existing budgets, and free SearXNG defaults.
"""
from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from datetime import datetime
import os
import re
import threading
import time
from typing import Any, Callable
from urllib.parse import urlsplit

from ..memory_store import credential
from ..network.providers import VERIFIED_PUBLIC_PROVIDERS
from ..network.ranking import classify_source_authority, rrf_merge, score_and_rank_hits
from ..network.relevance import cross_lingual_technical_terms
from ..network.search import SearchBroker, is_fresh_query
from ..network.search_order import PROVIDER_LABELS, available_order, effective_provider, valid_order
from ..network.web import read_page as default_read_page, request as default_http_request
from ..security import PolicyError
from .contracts import CapabilitySpec, RiskLevel, TrustBoundary, UntrustedContent
from .registry import CapabilityRegistry
from ..time_format import TURKEY_TZ, source_timestamp

from ..sensitive_text import contains_secret, mask_personal

_PRIVATE_IP_RE = re.compile(
    r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|"
    r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|127\.\d{1,3}\.\d{1,3}\.\d{1,3})\b"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_HOME_PATH_RE = re.compile(r"/(?:home|root|tmp)/[^\s'\"<>]+")
_TOKEN_LIKE_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{16,}|AIza[0-9A-Za-z_-]{20,}|"
    r"Bearer\s+[A-Za-z0-9._-]{16,}|eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,})\b",
    re.I,
)


def sanitize_external_query(raw_query: str) -> tuple[str, list[str]]:
    """Sanitize a query before sending it to any external search provider.

    Raises PolicyError if the query appears to carry credentials/secrets.
    Strips local home paths, emails, and private IPs cleanly.
    """
    q = " ".join(str(raw_query or "").strip().split())
    if not q:
        raise PolicyError("Boş arama sorgusu dış sağlayıcıya gönderilemez.")
    if credential(q) or _TOKEN_LIKE_RE.search(q) or contains_secret(q):
        raise PolicyError(
            "Arama sorgusu parola, erişim belirteci veya API anahtarı içerdiği için dış arama sağlayıcısına gönderilmedi."
        )
    redactions: list[str] = []
    if _HOME_PATH_RE.search(q):
        q = _HOME_PATH_RE.sub("", q)
        redactions.append("local_path")
    if _EMAIL_RE.search(q):
        q = _EMAIL_RE.sub("", q)
        redactions.append("email")
    if _PRIVATE_IP_RE.search(q):
        q = _PRIVATE_IP_RE.sub("", q)
        redactions.append("private_ip")
    public = mask_personal(q)
    if public != q:
        q = re.sub(r"\[(?:IBAN|telefon|kimlik no) gizlendi\]", "", public)
        redactions.append("personal_number")
    q = " ".join(q.split())[:180].strip()
    if len(q) < 2:
        raise PolicyError("Hassas yerel bilgiler çıkarıldıktan sonra geçerli bir arama sorgusu kalmadı.")
    return q, redactions


def _https(url: str) -> str:
    """Old links still say http; the page is only ever read over a verified https connection."""
    return "https://" + url[7:] if url[:7].lower() == "http://" else url


# Kayıtlı sırada bir aramanın yapabileceği en çok sağlayıcı isteği: her sorgu bütün sırayı denerse kota boşa gider.
MAX_ORDERED_CALLS = 6
# A provider that has not answered by then gets company; the first one with results wins.
HEDGE_AFTER_S = 3.0
# Değişmeyen bilgi için bellekteki sonucun ömrü; güncel sorular hiç saklanmaz.
CACHE_S = 600.0
KEYLESS_NOTE_TR = ("Anahtarsız arama yalnız Vikipedi, haber akışları ve açık resmî kaynakları tarar; bütün web'i taramaz. "
                   "Fiyat, mağaza, yer ve öneri sorularında yetersiz kalabilir.")
KEYLESS_EMPTY_TR = ("Anahtarsız arama bu soruya kaynak bulamadı. Ayarlar → İnternet ve konum bölümünden bir arama anahtarı "
                    "ya da kendi SearXNG adresini eklersen bütün web taranır.")


def _on_topic(query: str, hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """News about the subject that was asked; a general question ("bugünkü ekonomi haberleri") keeps them all."""
    from ..network.keyless_sources import _about, key_terms
    from ..network.relevance import fold
    general = re.compile(r"haber\w*|gundem\w*|gelisme\w*|son|dakika|bugun\w*|dun\w*|hafta\w*|onemli|guncel|yeni|news|turkiye\w*|dunya\w*|"
                         r"ekonomi\w*|piyasa\w*|borsa|teknoloji\w*|bilim\w*|spor\w*|siyaset\w*|linux|saglik|kultur|neler|oldu|var|ozet\w*|basliklar\w*")
    subject = [t for t in key_terms(query) if not general.fullmatch(fold(t)) and not t.isdigit()]
    return [h for h in hits if _about(subject, f"{h.get('title')} {h.get('snippet')}")] if subject else hits


class WebResearchToolService:
    """Reusable, read-only internet research tool suite for the unified agent registry."""

    def __init__(
        self,
        *,
        search_broker: SearchBroker | None = None,
        page_reader: Callable[..., dict[str, Any]] | None = None,
        preferences_getter: Callable[[], dict[str, Any]] | None = None,
        task_context_store=None,
        conversation_id_getter: Callable[[], str] | None = None,
        research_cache_path=None,
        public_search_fallback: Callable[..., list[dict[str, Any]]] | None = None,
    ) -> None:
        self._broker = search_broker or SearchBroker()
        self._read_page = page_reader or (lambda url, **kw: default_read_page(url, structured_tables=True, **kw))
        self._preferences_getter = preferences_getter
        self._task_context_store = task_context_store
        self._conversation_id_getter = conversation_id_getter
        self._research_cache_path = research_cache_path
        self._public_search_fallback = public_search_fallback
        self._search_cache: dict[tuple, tuple[float, dict[str, Any]]] = {}
        self._page_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._digest_cache: dict[tuple[str, str, int], tuple[float, dict[str, Any]]] = {}
        self._hit_meta_cache: dict[str, dict[str, Any]] = {}
        self._secret_presence_cache: dict[str, tuple[float, bool]] = {}

    def _has_stored_secret(self, service_name: str) -> bool:
        """Check whether `service_name` actually has a key in OS SecretStore (cached 60s; never logs values)."""
        now = time.monotonic()
        cached = self._secret_presence_cache.get(service_name)
        if cached is not None and (now - cached[0]) <= 60.0:
            return cached[1]
        present = False
        try:
            from ..credentials import SecretStore
            present = bool(SecretStore().get(service_name))
        except Exception:
            present = False
        self._secret_presence_cache[service_name] = (now, present)
        return present

    def _manual_search_order(self, flags: dict[str, Any]) -> tuple[str, ...]:
        """Ayarlar'da görünen sıra (elle kaydedilen ya da otomatik); yalnız etkin ve anahtarı bulunan sağlayıcılar."""
        try:
            prefs = dict(self._preferences_getter() or {}) if callable(self._preferences_getter) else {}
        except Exception:
            return ()
        provider = effective_provider(prefs)
        # Tek sağlayıcı seçip sıra kaydetmemiş kullanıcının seçmediği sağlayıcılara geçilmez.
        if provider == "searxng" or provider != "auto" and not (
                valid_order(prefs.get("searchProviderOrder")) or provider in (prefs.get("searchDisabledProviders") or ())):
            return ()
        ready = {"brave": "configured", "serper": "serper_configured", "exa": "exa_configured", "tavily": "tavily_configured"}
        return tuple(p for p in available_order(prefs) if flags.get(ready[p]))

    def _active_search_config(self) -> tuple[str, str, dict[str, Any]]:
        prefs = {}
        if callable(self._preferences_getter):
            try:
                prefs = dict(self._preferences_getter() or {})
            except Exception:
                prefs = {}
        raw_provider = effective_provider(prefs) if prefs else "searxng"
        provider = str(raw_provider or "searxng").strip().lower() or "searxng"
        endpoint = str(prefs.get("searchEndpoint") or "").strip()
        if not endpoint:
            endpoint = VERIFIED_PUBLIC_PROVIDERS[0] if VERIFIED_PUBLIC_PROVIDERS else ""
        disabled = set(prefs.get("searchDisabledProviders") or [])
        verify_live_secrets = isinstance(self._broker, SearchBroker) and type(self._broker) is SearchBroker
        def _flag_ready(pref_key: str, prov_key: str, secret_svc: str) -> bool:
            if prov_key in disabled or not bool(prefs.get(pref_key)):
                return False
            if verify_live_secrets:
                return self._has_stored_secret(secret_svc)
            return True
        flags = {
            "configured": _flag_ready("braveConfigured", "brave", "brave-search"),
            "serper_configured": _flag_ready("serperConfigured", "serper", "serper-search"),
            "exa_configured": _flag_ready("exaConfigured", "exa", "exa-search"),
            "exa_mode": prefs.get("exaSearchMode", "lite"),
            "tavily_configured": _flag_ready("tavilyConfigured", "tavily", "tavily-search"),
            "tavily_mode": prefs.get("tavilySearchMode", "basic"),
        }
        any_api_cfg = bool(
            flags["configured"]
            or flags["serper_configured"]
            or flags["exa_configured"]
            or flags["tavily_configured"]
        )
        # Seçilen sağlayıcının anahtarı yoksa sorgu, kullanıcının seçmediği bir sağlayıcıya gönderilmez;
        # elle kaydedilmiş sıra varsa onu _manual_search_order uygular.
        provider_ready = {
            "brave": flags["configured"],
            "serper": flags["serper_configured"],
            "exa": flags["exa_configured"],
            "tavily": flags["tavily_configured"],
        }
        if provider in provider_ready and not provider_ready[provider]:
            provider = "searxng"
        elif provider in disabled or (provider == "auto" and not any_api_cfg):
            provider = "searxng"
        return provider, endpoint, flags

    @staticmethod
    def _wikipedia_public_search(query: str, *, language: str = "en", limit: int = 6) -> list[dict[str, Any]]:
        """Free, zero-key, SSRF-safe MediaWiki public reference fallback when all search engines fail."""
        import json as _json
        from urllib.parse import quote as _quote, urlencode as _urlencode

        # Strip site: operators and punctuation noise that MediaWiki search rejects
        cleaned = re.sub(r"(?i)\bsite:\S+", " ", str(query or ""))
        cleaned = " ".join(cleaned.split()).strip()[:160]
        if len(cleaned) < 2:
            return []
        langs = ["tr", "en"] if str(language or "").lower().startswith("tr") else ["en", "tr"]
        lim = max(1, min(8, int(limit or 6)))
        for lang in langs:
            params = _urlencode({
                "action": "query",
                "list": "search",
                "srsearch": cleaned,
                "srlimit": lim,
                "format": "json",
            })
            url = f"https://{lang}.wikipedia.org/w/api.php?{params}"
            try:
                status, _, raw = default_http_request(url, accept="application/json", timeout=6)
                if status != 200:
                    continue
                data = _json.loads(raw)
                items = (data.get("query") or {}).get("search") or []
                hits: list[dict[str, Any]] = []
                for it in items[:lim]:
                    title = str(it.get("title") or "").strip()
                    if not title:
                        continue
                    page_url = f"https://{lang}.wikipedia.org/wiki/{_quote(title.replace(' ', '_'), safe='/:@!$&\'()*+,;=-._~%')}"
                    snippet = re.sub(r"<[^>]+>", " ", str(it.get("snippet") or ""))
                    snippet = " ".join(snippet.split())[:300]
                    hits.append({
                        "url": page_url,
                        "title": f"{title} — Wikipedia",
                        "snippet": snippet,
                        "published": str(it.get("timestamp") or "")[:32],
                        "provider": f"Wikipedia ({lang.upper()} ücretsiz yedek)",
                        "search_engine": "wikipedia",
                    })
                if hits:
                    return hits
            except Exception:
                continue
        return []

    def _record_evidence_to_task_context(
        self,
        citations: list[dict[str, Any]],
        summary_tr: str = "",
        capability: str = "web.read_page",
    ) -> None:
        if self._task_context_store is None or not callable(self._conversation_id_getter):
            return
        cid = str(self._conversation_id_getter() or "").strip()
        if not cid:
            return
        try:
            for c in citations[:8]:
                u = str(c.get("url") or "").strip()
                if u.startswith(("http://", "https://")):
                    self._task_context_store.record_citation(
                        cid,
                        url=u,
                        title=str(c.get("title") or "")[:180],
                        snippet=str(c.get("snippet") or "")[:320],
                        published=source_timestamp(c.get("published")),
                        provenance={"web.search": "search_lead", "research.news_digest": "publisher_feed",
                                    "web.read_page": "page_read"}.get(capability, ""),
                    )
            if summary_tr:
                self._task_context_store.record_finding(
                    cid,
                    capability=capability,
                    summary_tr=summary_tr[:360],
                    verified=True,
                )
        except Exception:
            pass

    def web_search(
        self,
        query: str,
        *,
        language: str = "en",
        recent: bool = False,
        kind: str = "web",
        max_results: int = 8,
        extra_queries: list[str] | None = None,
        allow_retail: bool = False,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Search the public web safely via SearchBroker and rank results with BM25 + authority."""
        if cancel_event and cancel_event.is_set():
            return {"ok": False, "verified": False, "error": "Web araması iptal edildi."}
        t0 = time.monotonic()
        clean_q, redactions = sanitize_external_query(query)
        provider, endpoint, flags = self._active_search_config()
        manual_order = self._manual_search_order(flags)
        if manual_order:
            provider = manual_order[0]
        lang_code = "tr" if str(language or "").strip().lower().startswith("tr") else "en"
        search_kind = "news" if str(kind or "").strip().lower() == "news" or (
            recent and bool(re.search(r'\b(?:haber\w*|g[üu]ndem\w*|news|son\s+dakika|geli[şs]me\w*)\b', clean_q, re.I))
        ) else "web"
        max_n = max(1, min(12, int(max_results or 8)))

        queries_to_run = [clean_q]
        for eq in (extra_queries or [])[:2]:
            try:
                ceq, _ = sanitize_external_query(str(eq))
                if ceq and ceq.casefold() not in {x.casefold() for x in queries_to_run}:
                    queries_to_run.append(ceq)
            except PolicyError:
                continue

        fresh_q = is_fresh_query(clean_q, recent=bool(recent), kind=search_kind)
        cache_key = (tuple(q.casefold() for q in queries_to_run), lang_code, bool(recent), search_kind, provider, manual_order,
                     endpoint, tuple(flags.items()), max_n, bool(allow_retail))
        if not fresh_q:
            cached_hit = self._search_cache.get(cache_key)
            if cached_hit and (time.monotonic() - cached_hit[0]) <= CACHE_S:
                return dict(cached_hit[1], cached=True, elapsed_ms=0)

        ranked_lists: list[list[dict[str, Any]]] = []
        used_providers: list[str] = []
        errors: list[str] = []
        http_calls = 0

        # Run search calls with strict wall-clock cap (9s per query) so a stalling public SearXNG
        # instance fails fast instead of blocking the conversation for 40+ seconds.
        order_lock = threading.Lock()
        order_calls = [0]

        def _run_one_search(q_item: str, prov_override: str = "") -> dict[str, Any]:
            started = time.monotonic()
            plan = {
                "query": q_item,
                "user_query": q_item,
                "_source_language": lang_code,
                "time": "week" if recent else "none",
                **({"risk": "news"} if search_kind == "news" else {}),
            }
            def _ask(name: str) -> dict[str, Any]:
                return self._broker.search(
                    q_item,
                    provider=name,
                    # Yedek SearXNG sunucusu ancak kayıtlı sıranın tamamı başarısız olursa, aşağıda denenir.
                    endpoint="" if manual_order and not prov_override else endpoint,
                    recent=bool(recent),
                    kind=search_kind,
                    language=lang_code,
                    plan=plan,
                    **flags,
                )

            if prov_override or not manual_order:
                return _ask(prov_override or provider)
            failures: list[str] = []
            # Yalnız kullanıcının asıl sorusu bütün sırayı dener; ek sorgular ilk sağlayıcıyla yetinir. Böylece
            # çalışan tek sağlayıcı sonuncu olsa bile istek sınırı ona sıra gelmeden dolmaz.
            waiting = list(manual_order if q_item == clean_q else manual_order[:1])
            running: dict[Any, str] = {}
            race = ThreadPoolExecutor(max_workers=max(1, len(waiting)), thread_name_prefix="jarvis-wsearch-yedek")
            try:
                while waiting or running:
                    # Hata veren sağlayıcının yerine sıradaki hemen, yanıtı geciken sağlayıcının yanına HEDGE_AFTER_S sonra başlar.
                    # Çağıran 9 saniyeden sonra beklemiyor; sonucu okunmayacak bir istek kota harcamasın.
                    if waiting:
                        with order_lock:
                            allowed = order_calls[0] < MAX_ORDERED_CALLS and not (failures and time.monotonic() - started > 8.0)
                            order_calls[0] += allowed
                        if allowed:
                            name = waiting.pop(0)
                            running[race.submit(_ask, name)] = name
                        else:
                            waiting.clear()
                    left = 8.7 - (time.monotonic() - started)
                    if not running or left <= 0:
                        break
                    done, _ = wait(running, timeout=min(left, HEDGE_AFTER_S) if waiting else left, return_when=FIRST_COMPLETED)
                    for fut in done:
                        name = running.pop(fut)
                        try:
                            res = fut.result()
                        except (ValueError, OSError) as exc:
                            if getattr(exc, "code", "") == "request_budget":
                                raise
                            failures.append(str(exc))
                            continue
                        if (res or {}).get("hits"):
                            return res
                        failures.append(f"{PROVIDER_LABELS[name]} sonuç döndürmedi.")
                failures += [f"{PROVIDER_LABELS[name]} zamanında yanıt vermedi." for name in running.values()]
            finally:
                race.shutdown(wait=False, cancel_futures=True)
            raise ValueError(" ".join(failures)[:600] or "Bu arama için istek sınırına ulaşıldı.")

        # Zero-cost authoritative public API fast path for Steam free games / promotions (avoids consuming paid search credits!)
        public_search_attempted = False
        is_steam_free_query = bool(
            re.search(r"(?i)\bsteam\b", clean_q)
            and re.search(r"(?i)(?:ücretsiz|ucretsiz|bedava|free|indirim|kampanya|hafta\s*sonu|weekend|giveaway|dağıt|dagit)", clean_q)
        )
        if is_steam_free_query and not callable(self._public_search_fallback) and isinstance(self._broker, SearchBroker):
            public_search_attempted = True
            try:
                from ..network import public_search as _ps
                steam_hits = list(_ps.search_public_web(clean_q, language=lang_code, limit=min(max_n, 8)) or [])
                if steam_hits:
                    ranked_lists.append(steam_hits)
                    src_p = str(steam_hits[0].get("provider") or "Steam Resmî Mağaza API")
                    used_providers.append(f"Ücretsiz Resmî/RSS Arama ({src_p})")
            except Exception:
                pass

        def _search_public() -> None:
            """Official open sources and feeds; an extra query is asked only when the one before it found nothing."""
            nonlocal public_search_attempted
            public_search_attempted = True
            from ..network.public_search import search_public_web
            for q_item in queries_to_run:
                try:
                    pub_hits = list(search_public_web(q_item, language=lang_code, kind=search_kind, recent=bool(recent), limit=min(max_n, 8)) or [])
                except Exception:
                    continue
                if pub_hits:
                    ranked_lists.append(pub_hits)
                    names = list(dict.fromkeys(str(h.get("provider") or "").removeprefix("Ücretsiz RSS Arama (").removesuffix(" RSS)")
                                               for h in pub_hits if h.get("provider")))
                    used_providers.append("Ücretsiz Resmî/RSS Arama" + (f" ({', '.join(names)})" if names else ""))
                    return

        def _search_feeds() -> None:
            """Publisher feeds already built into Yaver."""
            nonlocal feeds_attempted
            feeds_attempted = True
            try:
                rss_fallback = self.research_news_digest(topic=clean_q, max_items=min(max_n, 8))
            except Exception:
                return
            rss_hits = _on_topic(clean_q, [
                {
                    "url": it["url"],
                    "title": it["title"],
                    "snippet": it.get("snippet") or "",
                    "published": it.get("published") or "",
                    "published_source": "publisher_feed" if it.get("published") else "",
                    "provider": "RSS",
                    "search_engine": "rss",
                }
                for it in (rss_fallback.get("items") or [] if rss_fallback.get("ok") else []) if it.get("url")
            ])
            if rss_hits:
                ranked_lists.append(rss_hits)
                if "RSS (doğrulanmış akış)" not in used_providers:
                    used_providers.append("RSS (doğrulanmış akış)")

        feeds_attempted = False
        # Without a key and without an own server the open sources come first: the shared public server mostly refuses.
        keyless = (provider == "searxng" and endpoint in ("", *VERIFIED_PUBLIC_PROVIDERS) and isinstance(self._broker, SearchBroker)
                   and not callable(self._public_search_fallback))
        if keyless and not ranked_lists:
            if search_kind == "news":
                _search_feeds()
            if not ranked_lists and not public_search_attempted:
                _search_public()

        if not ranked_lists and not (cancel_event and cancel_event.is_set()):
            pool = ThreadPoolExecutor(max_workers=min(3, len(queries_to_run)), thread_name_prefix="jarvis-wsearch")
            timed_out = False
            try:
                futs = [(q_item, pool.submit(_run_one_search, q_item)) for q_item in queries_to_run]
                for q_item, fut in futs:
                    if cancel_event and cancel_event.is_set():
                        break
                    try:
                        res = fut.result(timeout=9.0)
                        http_calls += 1
                        hits = list((res or {}).get("hits") or [])
                        prov_lbl = str((res or {}).get("provider") or provider)
                        if prov_lbl and prov_lbl not in used_providers:
                            used_providers.append(prov_lbl)
                        if hits:
                            ranked_lists.append(hits)
                    except Exception as exc:
                        http_calls += 1
                        err_s = "Arama sunucusu 9 sn içinde yanıt vermedi (timeout)." if isinstance(exc, TimeoutError) else str(exc)[:180]
                        errors.append(err_s)
                        if "timeout" in err_s.casefold() or "timed out" in err_s.casefold():
                            timed_out = True
                            break
            finally:
                # Never block exiting on a stalled provider thread after timeout
                pool.shutdown(wait=not timed_out, cancel_futures=timed_out)

        # Verified alternative source fallback when primary provider fails or yields 0 usable dated news leads
        has_any_hits = bool(ranked_lists and any(ranked_lists))
        has_dated_news = search_kind != "news" or any(
            h.get("published") for lst in ranked_lists for h in lst
        )
        if (not has_any_hits or not has_dated_news) and not (cancel_event and cancel_event.is_set()):
            if search_kind == "news" and not feeds_attempted:
                _search_feeds()
            if not ranked_lists and provider != "searxng" and endpoint:
                try:
                    fb = _run_one_search(clean_q, prov_override="searxng")
                    fb_hits = list((fb or {}).get("hits") or [])
                    if fb_hits:
                        ranked_lists.append(fb_hits)
                        used_providers.append("SearXNG (yedek)")
                except Exception as exc:
                    errors.append(str(exc)[:140])
            # General/shopping/changelog fallback: broaden overly specific query (drop quotes/noise)
            if not ranked_lists and not (cancel_event and cancel_event.is_set()):
                broad_tokens = [
                    tok for tok in re.findall(r"[A-Za-zÇĞİÖŞÜçğıöşü0-9._+-]{2,}", clean_q)
                    if tok.casefold() not in {
                        "ve", "ile", "için", "icin", "olan", "en", "bir", "bu", "şu", "su",
                        "nedir", "nasıl", "nasil", "link", "linki", "fiyatları", "fiyatlari",
                    }
                ][:6]
                broad_q = " ".join(broad_tokens)
                if broad_q and broad_q.casefold() != clean_q.casefold():
                    try:
                        fb2 = _run_one_search(broad_q)
                        fb2_hits = list((fb2 or {}).get("hits") or [])
                        if fb2_hits:
                            ranked_lists.append(fb2_hits)
                            used_providers.append(f"{str((fb2 or {}).get('provider') or provider)} (genişletilmiş)")
                    except Exception as exc:
                        errors.append(str(exc)[:140])
            # Package/software changelog fallback via existing structured release researcher
            if (
                not ranked_lists
                and search_kind != "news"
                and not (cancel_event and cancel_event.is_set())
                and re.search(r"(?i)\b(?:changelog|release\s*notes?|sürüm\s*not|surum\s*not|son\s+sürüm|son\s+surum|güncelleme\s+not|pacman|arch\s+linux|cachyos|flatpak|github\s+release)\b", clean_q)
            ):
                try:
                    rel_fb = self.research_software_release(clean_q, cancel_event=cancel_event)
                    rel_sources = list((rel_fb or {}).get("sources") or [])
                    if rel_sources:
                        ranked_lists.append([
                            {
                                "url": s.get("url") or "",
                                "title": s.get("title") or clean_q,
                                "snippet": s.get("snippet") or "",
                                "published": s.get("published") or "",
                                "provider": "software_release",
                            }
                            for s in rel_sources if s.get("url")
                        ])
                        used_providers.append("Sürüm/Changelog (yedek)")
                except Exception:
                    pass
            # Free, zero-paid-API public search fallback (standard public RSS search + official public APIs
            # + Wikipedia) when no paid search API keys are configured and SearXNG is unavailable/fails.
            has_dated_now = search_kind != "news" or any(
                h.get("published") for lst in ranked_lists for h in lst
            )
            if (
                (not ranked_lists or not has_dated_now)
                and not public_search_attempted
                and not (cancel_event and cancel_event.is_set())
                and (callable(self._public_search_fallback) or isinstance(self._broker, SearchBroker))
            ):
                if callable(self._public_search_fallback):
                    try:
                        pub_hits = list(self._public_search_fallback(clean_q, language=lang_code, limit=min(max_n, 8)) or [])
                        if pub_hits:
                            ranked_lists.append(pub_hits)
                            pub_label = str(pub_hits[0].get("provider") or "").strip() or "Kamusal Arama (ücretsiz yedek)"
                            if pub_label not in used_providers:
                                used_providers.append(pub_label)
                    except Exception:
                        pass
                else:
                    _search_public()

        # Auto-enable retail results for shopping/product/price queries so shopping links aren't filtered out
        effective_allow_retail = bool(allow_retail) or bool(
            re.search(
                r"(?i)\b(?:fiyat\w*|tl\b|lira|sat[ıi]n|ma[ğg]aza\w*|ürün\w*|urun\w*|akak[çc]e|cimri|"
                r"hepsiburada|trendyol|amazon|n11|vatan|itopya|incehesap|shopping|price|buy\b|stok\w*)\b",
                clean_q,
            )
        )
        merged = rrf_merge(ranked_lists, max_items=max(max_n * 2, 16))
        exp_terms = tuple(cross_lingual_technical_terms(clean_q))
        ranked = score_and_rank_hits(
            clean_q,
            merged,
            recent=bool(recent),
            allow_retail=effective_allow_retail,
            query_expansion_terms=exp_terms,
        )
        # Drop unfetchable google.com/goto redirects cleanly
        usable = [h for h in ranked if h.get("_authority_tier") != "redirect_unfetchable"][:max_n]
        elapsed_ms = int(round((time.monotonic() - t0) * 1000))

        rows = []
        for idx, h in enumerate(usable, start=1):
            url = str(h.get("url") or "")
            host = (urlsplit(url).hostname or "").casefold().removeprefix("www.")
            pub_ts = source_timestamp(h.get("published"))
            pub_src = str(h.get("published_source") or ("provider_metadata" if pub_ts else ""))
            prov_name = str(h.get("provider") or ", ".join(used_providers) or provider)
            if url and pub_ts:
                if len(self._hit_meta_cache) >= 256:
                    self._hit_meta_cache.pop(next(iter(self._hit_meta_cache)))
                self._hit_meta_cache[url] = {
                    "published": pub_ts,
                    "published_source": pub_src,
                    "provider": prov_name,
                    "title": str(h.get("title") or "")[:180],
                }
            rows.append({
                "rank": idx,
                "title": str(h.get("title") or host or "Kaynak")[:180],
                "url": url,
                "host": host,
                "authority": str(h.get("_authority_tier") or "general_web"),
                "score": h.get("_rank_score", 0.0),
                "published": pub_ts,
                "published_source": pub_src,
                "provider": prov_name,
                **({k: str(h[k])[:40] for k in ("ends_at", "offer_kind") if h.get(k)}
                   if host == "store.steampowered.com" else {}),
                # First-party structured APIs classify the product themselves (DLC, demo, temporary offer); keep it so
                # automations can honour "DLC/hafta sonu hariç" (2026-12-13 live: a free weekend was reported).
                **({"is_official": True,
                    **{k: str(h[k])[:60] for k in ("item_type", "item_type_label_tr", "official_app_type") if h.get(k)},
                    **({"image_url": str(h["image_url"])[:300]} if str(h.get("image_url") or "").startswith("https://") else {})}
                   if h.get("is_official") is True else {}),
                # Brave allows its extracts only in transient storage. `snippet` is saved with the sources of the chat,
                # so the extract goes to the model alone, under the name that page readings use.
                **({"snippet": "", "text_snippet": " ".join(str(h.get("snippet") or h.get("text") or "").split())[:600]}
                   if h.get("from_llm_context") else {
                       "snippet": " ".join(str(h.get("snippet") or "").split())[:260],
                       **({"text_snippet": str(h["text"])[:600]} if h.get("search_engine") == "official_api" and h.get("text") else {})}),
            })

        if not rows:
            err_msg = KEYLESS_EMPTY_TR if keyless else "; ".join(dict.fromkeys(errors[:2])) or "Erişilebilir arama sonucu bulunamadı."
            return {
                "ok": False,
                "verified": False,
                "query": clean_q,
                "redactions": redactions,
                "provider": ", ".join(used_providers) or provider,
                "http_calls": http_calls,
                "elapsed_ms": elapsed_ms,
                "results": [],
                "error": err_msg,
                "error_category": "empty_results",
                "safe_alternatives": ["web.read_pages", "browser.navigate", "desktop.open_url"],
                "fallback_guidance_tr": (
                    "Arama sağlayıcıları ve sorgu yedekleri bu çağrıda denendi. Bilinen birincil URL’leri önce "
                    "web_read_pages ile doğrula. Yalnız eksik kaynak için farklı keşif yolunu veya gereken tarayıcıyı kullan."
                ),
                "summary": f"'{clean_q}' aramasında kullanılabilir sonuç bulunamadı ({err_msg}).",
            }

        lines = [
            f"{r['rank']}. [{r['authority']}] {r['title']} ({r['host']}"
            + (f", yayın: {r['published']}" if r["published"] else ", yayın tarihi: belirtilmemiş")
            + f")\n   URL: {r['url']}\n   Özet: {r.get('text_snippet') or r['snippet']}"
            for r in rows
        ]
        wrapped = UntrustedContent.wrap(
            TrustBoundary.EXTERNAL_WEB,
            "\n".join(lines),
            origin_label=f"web.search:{','.join(used_providers) or provider}",
        )
        payload = {
            "ok": True,
            "verified": True,
            "query": clean_q,
            "kind": search_kind,
            "redactions": redactions,
            "provider": ", ".join(used_providers) or provider,
            "http_calls": http_calls,
            "elapsed_ms": elapsed_ms,
            "result_count": len(rows),
            "results": rows,
            **({"coverage_note_tr": KEYLESS_NOTE_TR} if keyless else {}),
            "untrusted": wrapped,
            "summary": f"'{clean_q}' için {len(rows)} kaynak bulundu ({', '.join(used_providers) or provider}).",
        }
        if not fresh_q:
            if len(self._search_cache) >= 32:
                oldest_k = min(self._search_cache, key=lambda k: self._search_cache[k][0])
                self._search_cache.pop(oldest_k, None)
            self._search_cache[cache_key] = (time.monotonic(), dict(payload))
        return payload

    def web_read_page(
        self,
        url: str,
        *,
        max_chars: int = 4500,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Safely read a single public web page (SSRF + robots.txt + untrusted wrapping)."""
        if cancel_event and cancel_event.is_set():
            return {"ok": False, "verified": False, "error": "Sayfa okuma iptal edildi."}
        u = _https(str(url or "").strip())
        if not u.startswith("https://"):
            raise PolicyError("Yalnızca geçerli http:// veya https:// adresleri okunabilir.")
        t0 = time.monotonic()
        cap_chars = max(500, min(9000, int(max_chars or 4500)))
        cached_pg = self._page_cache.get(u)
        cache_hit = bool(cached_pg and t0 - cached_pg[0] <= 120.0)
        if cache_hit:
            pg = cached_pg[1]
        else:
            last_exc: Exception | None = None
            pg = None
            for attempt in range(2):
                if cancel_event and cancel_event.is_set():
                    return {"ok": False, "verified": False, "error": "Sayfa okuma iptal edildi."}
                try:
                    pg = self._read_page(u)
                    last_exc = None
                    break
                except Exception as exc:
                    last_exc = exc
                    is_timeout = isinstance(exc, TimeoutError) or "timed out" in str(exc).casefold() or "zaman aşım" in str(exc).casefold()
                    if attempt == 0 and is_timeout:
                        continue
                    break
            if last_exc is not None or pg is None:
                elapsed_ms = int(round((time.monotonic() - t0) * 1000))
                err_s = str(last_exc)[:240] if last_exc else "Sayfa okunamadı."
                is_timeout = isinstance(last_exc, TimeoutError) or "timed out" in err_s.casefold() or "zaman aşım" in err_s.casefold()
                return {
                    "ok": False,
                    "verified": False,
                    "url": u,
                    "elapsed_ms": elapsed_ms,
                    "error": err_s,
                    "error_category": "network_timeout" if is_timeout else "inaccessible_source",
                    "safe_alternatives": ["browser.navigate", "desktop.open_url", "web.search"],
                    "fallback_guidance_tr": (
                        "Doğrudan sayfa okuma başarısız oldu; görevi yarım bırakma. "
                        "Görünür veya yalıtılmış tarayıcı (`desktop.open_url` + ekran okuma ya da `browser.navigate`) "
                        "veya güvenilir alternatif kaynaklarla araştırmaya devam et."
                    ),
                    "summary": f"Sayfa okunamadı ({u}): {err_s[:180]}",
                }
            text = str(pg.get("text") or "").strip()
            # The reader acquires the same page regardless of the requested excerpt length.
            pg = {key: pg[key] for key in ("url", "title", "published", "modified", "retrieved") if key in pg}
            pg.update(text=text[:9000], text_length=len(text))
            if len(self._page_cache) >= 32:
                self._page_cache.pop(next(iter(self._page_cache), ""), None)
            self._page_cache[u] = (time.monotonic(), pg)
        elapsed_ms = 0 if cache_hit else int(round((time.monotonic() - t0) * 1000))
        final_url = str(pg.get("url") or u)
        title = str(pg.get("title") or final_url)[:180]
        text = str(pg.get("text") or "").strip()
        published = source_timestamp(pg.get("published"))
        published_source = "page_read" if published else ""
        if not published and not pg.get("modified"):
            known_meta = self._hit_meta_cache.get(u) or self._hit_meta_cache.get(final_url) or {}
            if known_meta.get("published"):
                published = source_timestamp(known_meta["published"])
                published_source = str(known_meta.get("published_source") or "provider_metadata")
        retrieved = source_timestamp(pg.get("retrieved")) or datetime.now(TURKEY_TZ).isoformat(timespec="seconds")
        tier, _ = classify_source_authority(final_url)
        excerpt = text[:cap_chars]
        citation = {
            "url": final_url,
            "title": title,
            "published": published,
            "published_source": published_source,
            "retrieved": retrieved,
            "authority": tier,
            "snippet": " ".join(text.split())[:300],
        }
        self._record_evidence_to_task_context(
            [citation],
            summary_tr=f"Okunan kaynak ({tier}): {title} ({final_url})",
            capability="web.read_page",
        )
        wrapped = UntrustedContent.wrap(
            TrustBoundary.EXTERNAL_WEB,
            f"Başlık: {title}\nURL: {final_url}\nYayın: {published or 'belirtilmemiş'}"
            + (f" ({published_source})" if published_source else "")
            + f"\n\n{excerpt}",
            origin_label=f"web.read_page:{final_url}",
        )
        page_payload = {
            "ok": True,
            "verified": True,
            "url": final_url,
            "title": title,
            "published": published,
            "published_source": published_source,
            "retrieved": retrieved,
            "authority": tier,
            "text_length": pg["text_length"],
            "text_preview": excerpt,
            **({"cached": True} if cache_hit else {}),
            "citation": citation,
            "elapsed_ms": elapsed_ms,
            "untrusted": wrapped,
            "summary": (
                f"Kaynak okundu ({tier}, {pg['text_length']} karakter, {elapsed_ms} ms): **{title}**\n"
                f"URL: {final_url}" + (f" · Yayın: {published}" if published else "") + f"\n\n{excerpt[:1800]}"
            ),
        }
        return page_payload

    def web_read_pages(
        self,
        urls: list[str],
        *,
        max_chars_per_page: int = 2400,
        deadline_seconds: float = 18.0,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Read up to 5 public URLs in parallel with genuine wall-clock deadline enforcement."""
        asked = list(dict.fromkeys(
            url for entry in (urls or []) if (url := _https(str(entry).strip())).startswith("https://")))
        clean_urls, left_over = asked[:5], asked[5:]
        if not clean_urls:
            raise PolicyError("Okunacak en az bir geçerli http/https URL belirtilmelidir.")
        t0 = time.monotonic()
        deadline = t0 + max(3.0, min(30.0, float(deadline_seconds or 18.0)))
        per_cap = max(400, min(4000, int(max_chars_per_page or 2400)))

        results_by_url: dict[str, dict[str, Any]] = {}
        missing = []
        for url in clean_urls:
            cached = self._page_cache.get(url)
            if cached and t0 - cached[0] <= 119.0:
                results_by_url[url] = self.web_read_page(url, max_chars=per_cap, cancel_event=cancel_event)
            else:
                missing.append(url)
        pool = ThreadPoolExecutor(max_workers=min(4, len(missing))) if missing else None
        futs = {
            pool.submit(self.web_read_page, u, max_chars=per_cap, cancel_event=cancel_event): u
            for u in missing
        }
        try:
            for fut in as_completed(futs, timeout=max(0.1, deadline - time.monotonic())):
                if cancel_event and cancel_event.is_set():
                    break
                u = futs[fut]
                try:
                    results_by_url[u] = fut.result()
                except Exception:
                    results_by_url[u] = {"ok": False, "url": u, "error": "Sayfa işçisi başarısız oldu."}
        except TimeoutError:
            pass
        finally:
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)

        pages_out: list[dict[str, Any]] = []
        ok_count = 0
        fail_count = 0
        blocks: list[str] = []
        for u in clean_urls:
            r = results_by_url.get(u) or {"ok": False, "url": u, "error": "Süre sınırı nedeniyle atlandı."}
            if r.get("ok"):
                ok_count += 1
                pages_out.append({
                    "ok": True,
                    "url": r["url"],
                    "title": r["title"],
                    "published": r.get("published", ""),
                    "authority": r.get("authority", ""),
                    "text_snippet": r.get("text_preview", "")[:per_cap],
                })
                blocks.append(
                    f"### {r['title']} ({r.get('authority', '')})\nURL: {r['url']}\n"
                    + (f"Yayın: {r['published']}\n" if r.get("published") else "")
                    + r.get("text_preview", "")[:1200]
                )
            else:
                fail_count += 1
                pages_out.append({"ok": False, "url": u, "error": r.get("error", "")})

        failed_urls = [str(p.get("url") or "") for p in pages_out if not p.get("ok") and p.get("url")]
        elapsed_ms = int(round((time.monotonic() - t0) * 1000))
        wrapped = UntrustedContent.wrap(
            TrustBoundary.EXTERNAL_WEB,
            "\n\n---\n\n".join(blocks) if blocks else "Okunabilir sayfa içeriği elde edilemedi.",
            origin_label=f"web.read_pages:{ok_count}/{len(clean_urls)}",
        )
        fail_note = ""
        if failed_urls:
            fail_note = (
                "\n\nOkunamayan/zaman aşımına uğrayan adresler (görevi bırakma; görünür tarayıcı veya güvenilir "
                "alternatif kaynaklarla tamamla): " + "; ".join(
                    f"{p['url']} ({' '.join(str(p.get('error') or 'neden bilinmiyor').split())[:110]})" for p in pages_out if not p.get("ok"))
            )
        if left_over:
            fail_note += "\n\nTek çağrıda 5 sayfa okunur; gerekiyorsa şu adresleri ayrıca iste: " + ", ".join(left_over[:7])
        out_payload: dict[str, Any] = {
            "ok": ok_count > 0,
            "verified": ok_count > 0,
            "pages": pages_out,
            "read_ok": ok_count,
            "read_failed": fail_count,
            "failed_urls": failed_urls,
            "partial_failure": bool(fail_count > 0),
            "elapsed_ms": elapsed_ms,
            "untrusted": wrapped,
            "summary": (
                f"{len(clean_urls)} sayfadan {ok_count} tanesi paralel okundu ({fail_count} hata, {elapsed_ms} ms).\n\n"
                + "\n\n".join(blocks[:4])
                + fail_note
            ),
        }
        if fail_count > 0:
            out_payload["safe_alternatives"] = ["browser.navigate", "desktop.open_url", "web.search"]
            out_payload["fallback_guidance_tr"] = (
                "Bazı sayfalar zaman aşımına uğradı veya okunamadı; görevi bırakma. "
                "Eksik bilgiler için alternatif arama yollarını, görünür tarayıcıyı (`desktop.open_url` + ekran okuma) "
                "veya güvenilir alternatif kaynakları kullanarak görevi tamamla."
            )
        return out_payload

    def research_software_release(
        self,
        project: str,
        *,
        include_local: bool = True,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Check upstream stable release, Arch repo, and local CachyOS installed/repo versions."""
        if cancel_event and cancel_event.is_set():
            return {"ok": False, "verified": False, "error": "Sürüm denetimi iptal edildi."}
        name = str(project or "").strip()
        if not name:
            raise PolicyError("Sürümü kontrol edilecek proje veya paket adı belirtilmelidir.")
        t0 = time.monotonic()
        from ..network.software_release import lookup
        res = lookup({"name": name, "scope": "default"}, include_local=bool(include_local))
        elapsed_ms = int(round((time.monotonic() - t0) * 1000))
        if not res:
            return {
                "ok": False,
                "verified": False,
                "project": name,
                "elapsed_ms": elapsed_ms,
                "error": f"'{name}' için doğrulanmış resmî sürüm veya Arch/CachyOS paket kaydı bulunamadı.",
                "summary": f"'{name}' için doğrudan sürüm/paket kaydı bulunamadı; genel `web.search` ile araştırılabilir.",
            }
        srcs = list(res.get("sources") or ())
        self._record_evidence_to_task_context(srcs, summary_tr=str(res.get("text") or "")[:360], capability="research.software_release")
        return {
            "ok": True,
            "verified": bool(res.get("verified", True)),
            "project": name,
            "metadata": res.get("metadata") or {},
            "sources": srcs,
            "elapsed_ms": elapsed_ms,
            "summary": str(res.get("text") or ""),
        }

    def research_evidence_inspect(self, *, limit: int = 10) -> dict[str, Any]:
        """Return structured citations and verified findings stored for the current conversation."""
        if self._task_context_store is None or not callable(self._conversation_id_getter):
            return {"ok": True, "verified": True, "citations": [], "findings": [], "summary": "Kayıtlı görev kanıtı yok."}
        cid = str(self._conversation_id_getter() or "").strip()
        if not cid:
            return {"ok": True, "verified": True, "citations": [], "findings": [], "summary": "Aktif sohbet kimliği yok."}
        doc = self._task_context_store.get_context(cid) or {}
        lim = max(1, min(20, int(limit or 10)))
        cits = list(doc.get("citations") or [])[-lim:]
        finds = list(doc.get("verified_findings") or [])[-lim:]
        lines = []
        if finds:
            lines.append("Doğrulanmış bulgular:")
            for f in finds:
                txt = f.get("summary_tr") or f.get("text") or str(f) if isinstance(f, dict) else str(f)
                lines.append(f"• {txt[:220]}")
        if cits:
            lines.append("Kayıtlı kaynaklar:")
            for c in cits:
                if isinstance(c, dict) and c.get("url"):
                    lines.append(f"• {c.get('title') or c['url']} — {c['url']}")
        return {
            "ok": True,
            "verified": True,
            "citations": cits,
            "findings": finds,
            "summary": "\n".join(lines) if lines else "Bu sohbette henüz kayıtlı araştırma kanıtı bulunmuyor.",
        }

    def register_capabilities(self, registry: CapabilityRegistry) -> None:
        registry.register(
            CapabilitySpec(
                name="web.search",
                title_tr="İnternette genel arama yap",
                description_tr="Resmî belgeler, teknik hatalar, yazılım/donanım kıyaslamaları veya güncel bilgi için internette salt-okunur arama yapar ve sonuçları BM25+otorite ile sıralar.",
                category="research",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                input_schema={
                    "type": "object",
                    "required": ["query"],
                    "properties": {
                        "query": {"type": "string", "description": "Temiz teknik/bilgi arama sorgusu (özel dosya yolu veya sır içermez)."},
                        "language": {"type": "string", "enum": ["en", "tr"], "description": "Arama dili (teknik belgeler için 'en', Türkiye/Türkçe konular için 'tr')."},
                        "kind": {"type": "string", "enum": ["web", "news"], "description": "Arama türü: genel bilgi/belge için 'web', güncel haberler için 'news'."},
                        "recent": {"type": "boolean", "description": "Yalnız güncel/son dönem sonuçlarına öncelik ver."},
                        "max_results": {"type": "integer", "minimum": 1, "maximum": 12},
                        "allow_retail": {"type": "boolean", "description": "Alışveriş, ürün veya fiyat sorgularında mağaza sonuçlarını dahil et."},
                        "extra_queries": {"type": "array", "items": {"type": "string"}, "description": "İsteğe bağlı en fazla 2 ek sorgu (RRF ile birleştirilir)."},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.web_search(
                    p["query"],
                    language=p.get("language", "en"),
                    kind=str(p.get("kind") or "web"),
                    recent=bool(p.get("recent", False)),
                    max_results=int(p.get("max_results", 8)),
                    extra_queries=p.get("extra_queries"),
                    allow_retail=bool(p.get("allow_retail", False)),
                    cancel_event=getattr(h, "cancel_event", None),
                ),
            )
        )
        registry.register(
            CapabilitySpec(
                name="web.search_images",
                title_tr="İlgili doğrulanmış internet görselleri ara",
                description_tr=(
                    "Donanım, ürün, mekan, teknik şema veya görsel anlatım gerektiren sorularda meşru kamusal kaynaklardan "
                    "(yapılandırılmış Brave Görseller, Wikimedia Commons/Wikipedia veya doğrulanmış web sayfalarının og:image meta görselleri) "
                    "kaynak atıflı güvenli raster görseller getirir; asla görsel URL'si uydurmaz."
                ),
                category="research",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                input_schema={
                    "type": "object",
                    "required": ["query"],
                    "properties": {
                        "query": {"type": "string", "description": "Temiz görsel arama sorgusu (ör. 'AMD Radeon RX 9060 XT')."},
                        "max_images": {"type": "integer", "minimum": 1, "maximum": 4},
                        "source_urls": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "İsteğe bağlı: zaten okunan/bulunan kamusal kaynak sayfalarından og:image çıkarılacak URL listesi.",
                        },
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.web_search_images(
                    p["query"],
                    max_images=int(p.get("max_images", 3)),
                    source_urls=p.get("source_urls"),
                    cancel_event=getattr(h, "cancel_event", None),
                ),
            )
        )
        registry.register(
            CapabilitySpec(
                name="web.search_videos",
                title_tr="İlgili doğrulanmış internet videoları ara",
                description_tr=(
                    "YouTube/Vimeo/Dailymotion üzerinde gerçek video bağlantıları bulur (Türkçe içeriği önceliklendirir). "
                    "Yalnızca video bulur (`analyzed=false`); video içeriğini incelemek için `web.inspect_video_transcript` çağır."
                ),
                category="research",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                input_schema={
                    "type": "object",
                    "required": ["query"],
                    "properties": {
                        "query": {"type": "string", "description": "Temiz video arama sorgusu."},
                        "prefer_turkish": {"type": "boolean", "description": "Türkçe videoları önceliklendir (varsayılan true)."},
                        "max_results": {"type": "integer", "minimum": 1, "maximum": 10},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.web_search_videos(
                    p["query"],
                    prefer_turkish=bool(p.get("prefer_turkish", True)),
                    max_results=int(p.get("max_results", 6)),
                    cancel_event=getattr(h, "cancel_event", None),
                ),
            )
        )
        registry.register(
            CapabilitySpec(
                name="web.inspect_video_transcript",
                title_tr="Video altyazısını ve doğrulanabilir zaman damgalarını incele",
                description_tr=(
                    "Desteklenen kamusal video bağlantısının erişilebilir altyazılarını okur, ilgili konunun doğrulanmış "
                    "`?t=<saniye>s` zaman damgasını çıkarır. Altyazı yoksa `analyzed=false` döner; asla içerik uydurmaz."
                ),
                category="research",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                input_schema={
                    "type": "object",
                    "required": ["url"],
                    "properties": {
                        "url": {"type": "string", "description": "Kamusal video bağlantısı (ör. YouTube URL)."},
                        "topic": {"type": "string", "description": "Videoda aranacak belirli konu veya bölüm (isteğe bağlı)."},
                        "max_chars": {"type": "integer", "minimum": 500, "maximum": 9000},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.web_inspect_video_transcript(
                    p["url"],
                    topic=str(p.get("topic") or ""),
                    max_chars=int(p.get("max_chars", 5500)),
                    cancel_event=getattr(h, "cancel_event", None),
                ),
            )
        )
        registry.register(
            CapabilitySpec(
                name="web.read_page",
                title_tr="Web sayfası içeriğini oku",
                description_tr="Tek bir kamusal HTTP/HTTPS sayfasını SSRF ve robots.txt denetimiyle okur, yayın tarihini ve metnini döndürür.",
                category="research",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                input_schema={
                    "type": "object",
                    "required": ["url"],
                    "properties": {
                        "url": {"type": "string"},
                        "max_chars": {"type": "integer", "minimum": 500, "maximum": 9000},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.web_read_page(
                    p["url"],
                    max_chars=int(p.get("max_chars", 4500)),
                    cancel_event=getattr(h, "cancel_event", None),
                ),
            )
        )
        registry.register(
            CapabilitySpec(
                name="web.read_pages",
                title_tr="Birden çok web sayfasını paralel oku",
                description_tr="En fazla 5 kamusal URL'yi süre sınırı içinde paralel okur ve yapısal kanıt çıkarır.",
                category="research",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                input_schema={
                    "type": "object",
                    "required": ["urls"],
                    "properties": {
                        "urls": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 12},
                        "max_chars_per_page": {"type": "integer", "minimum": 400, "maximum": 4000},
                        "deadline_seconds": {"type": "number", "minimum": 3, "maximum": 30},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.web_read_pages(
                    p["urls"],
                    max_chars_per_page=int(p.get("max_chars_per_page", 2400)),
                    deadline_seconds=float(p.get("deadline_seconds", 18.0)),
                    cancel_event=getattr(h, "cancel_event", None),
                ),
            )
        )
        registry.register(
            CapabilitySpec(
                name="research.software_release",
                title_tr="Yazılım üst akış ve CachyOS/Arch sürümünü denetle",
                description_tr="Adı verilen yazılımın kararlı üst akış sürümünü, Arch/CachyOS depo sürümünü ve yerel kurulu sürümünü salt okunur karşılaştırır.",
                category="research",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                input_schema={
                    "type": "object",
                    "required": ["project"],
                    "properties": {
                        "project": {"type": "string"},
                        "include_local": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.research_software_release(
                    p["project"],
                    include_local=bool(p.get("include_local", True)),
                    cancel_event=getattr(h, "cancel_event", None),
                ),
            )
        )
        registry.register(
            CapabilitySpec(
                name="research.package_release_notes",
                title_tr="Bekleyen paket güncellemeleri için resmî sürüm notları ve güvenlik bültenlerini getir",
                description_tr=(
                    "Öne çıkan bekleyen paketlerin eski→yeni sürüm çiftleri için Arch Security Tracker ve resmî üst akış "
                    "sürüm notlarını (yenilikler, hata düzeltmeleri, güvenlik, performans) salt okunur doğrular; "
                    "yalnız pkgrel yenilemesini veya erişilemeyen sürüm notunu dürüstçe işaretler."
                ),
                category="research",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "packages": {
                            "type": "array",
                            "maxItems": 6,
                            "items": {
                                "type": "object",
                                "required": ["name"],
                                "properties": {
                                    "name": {"type": "string"},
                                    "old_version": {"type": "string"},
                                    "new_version": {"type": "string"},
                                    "upstream_url": {"type": "string"},
                                },
                                "additionalProperties": False,
                            },
                        },
                        "package": {"type": "string"},
                        "old_version": {"type": "string"},
                        "new_version": {"type": "string"},
                        "upstream_url": {"type": "string"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.research_package_release_notes(
                    packages=p.get("packages"),
                    package=str(p.get("package") or ""),
                    old_version=str(p.get("old_version") or ""),
                    new_version=str(p.get("new_version") or ""),
                    upstream_url=str(p.get("upstream_url") or ""),
                    cancel_event=getattr(h, "cancel_event", None),
                ),
            )
        )
        registry.register(
            CapabilitySpec(
                name="research.evidence_inspect",
                title_tr="Mevcut sohbetteki araştırma kanıtlarını incele",
                description_tr="Bu sohbette daha önce toplanmış kaynak bağlantılarını ve doğrulanmış bulguları ek ağ çağrısı yapmadan döndürür.",
                category="research",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.research_evidence_inspect(limit=int(p.get("limit", 10))),
            )
        )
        registry.register(
            CapabilitySpec(
                name="research.ai_benchmarks",
                title_tr="Bağımsız yapay zekâ model kıyaslama puanlarını getir",
                description_tr="Artificial Analysis ve Terminal-Bench 2.0 herkese açık bağımsız liderlik tablolarından güncel kesin model adlarını, zekâ/kodlama/ajan puanlarını, bağlam pencerelerini, maliyet/hız metriklerini ve metodoloji farklarını salt okunur getirir.",
                category="research",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Karşılaştırılacak model aileleri veya alan (ör. 'gemini vs chatgpt coding', 'claude vs gpt coding', 'en iyi kodlama modelleri').",
                        },
                        "focus": {
                            "type": "string",
                            "enum": ["coding", "general", "agentic", "cost_value"],
                        },
                        "limit": {"type": "integer", "minimum": 4, "maximum": 20},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.research_ai_benchmarks(
                    query=str(p.get("query") or "coding benchmarks"),
                    focus=str(p.get("focus") or "coding"),
                    limit=int(p.get("limit", 12)),
                ),
            )
        )
        registry.register(
            CapabilitySpec(
                name="research.news_digest",
                title_tr="Güncel haber ve gündem akışlarını oku",
                description_tr="Türkiye, dünya, teknoloji, ekonomi veya spor gündemindeki güncel doğrulanmış RSS haber başlıklarını ve kaynak bağlantılarını salt okunur getirir.",
                category="research",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "topic": {
                            "type": "string",
                            "description": "Gündem konusu (ör. 'türkiye', 'dünya', 'teknoloji', 'ekonomi', 'spor' veya belirli bir konu).",
                        },
                        "max_items": {"type": "integer", "minimum": 1, "maximum": 15},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.research_news_digest(
                    topic=str(p.get("topic") or "gündem"),
                    max_items=int(p.get("max_items", 8)),
                ),
            )
        )

    def research_ai_benchmarks(
        self,
        *,
        query: str = "coding benchmarks",
        focus: str = "coding",
        limit: int = 12,
    ) -> dict[str, Any]:
        """Fetch live independent AI benchmark scores (Artificial Analysis + Terminal-Bench 2.0) without paid APIs."""
        from ..network.artificial_analysis import (
            ArtificialAnalysisAdapter,
            LEADERBOARD_URL,
            TBENCH_URL,
            direct_ai_benchmark_answer,
        )

        q = " ".join(str(query or "coding benchmarks").strip().split())[:160]
        cap = max(4, min(20, int(limit or 12)))
        try:
            adapter = ArtificialAnalysisAdapter()
            snapshot = adapter.fetch_snapshot(force=False, allow_api=False)
            models = list((snapshot or {}).get("models") or [])
            tbench = list((snapshot or {}).get("coding_agents") or (snapshot or {}).get("terminal_bench") or [])
            if not models and not tbench:
                return {
                    "ok": False,
                    "verified": False,
                    "error_category": "inaccessible_source",
                    "error": "Bağımsız AI liderlik tablosu verisi şu anda alınamadı.",
                    "summary": "Artificial Analysis / Terminal-Bench liderlik tablosu alınamadı; web.search + web.read_pages ile alternatif birincil kaynakları incele.",
                }

            def _model_name(m: dict[str, Any]) -> str:
                return str(m.get("model") or m.get("name") or "").strip()

            def _family_of(m: dict[str, Any]) -> str:
                blob = f"{_model_name(m)} {m.get('creator', '')} {m.get('family', '')}".casefold()
                if any(k in blob for k in ("openai", "gpt-", "gpt ", "o3", "o4", "codex")):
                    return "openai"
                if any(k in blob for k in ("google", "gemini")):
                    return "google"
                if any(k in blob for k in ("anthropic", "claude")):
                    return "anthropic"
                if "deepseek" in blob:
                    return "deepseek"
                if any(k in blob for k in ("grok", "xai")):
                    return "xai"
                if any(k in blob for k in ("qwen", "alibaba")):
                    return "qwen"
                if any(k in blob for k in ("llama", "meta")):
                    return "meta"
                return "other"

            q_low = q.casefold()
            family_hints: list[str] = []
            for fam, toks in (
                ("openai", ("openai", "chatgpt", "gpt", "o3", "o4", "codex")),
                ("google", ("google", "gemini")),
                ("anthropic", ("anthropic", "claude")),
                ("deepseek", ("deepseek",)),
                ("xai", ("grok", "xai")),
                ("meta", ("llama", "meta")),
                ("qwen", ("qwen", "alibaba")),
            ):
                if any(t in q_low for t in toks):
                    family_hints.append(fam)

            def _score_tuple(m: dict[str, Any]) -> tuple[float, float, float]:
                intel = float(m["intelligence_index"]) if isinstance(m.get("intelligence_index"), (int, float)) else -1.0
                coding_vals = [
                    float(m[k]) for k in ("coding_index", "scicode", "livecodebench", "terminal_bench_hard")
                    if isinstance(m.get(k), (int, float))
                ]
                code_best = max(coding_vals) if coding_vals else -1.0
                if focus == "coding":
                    # Prioritize current flagship models with strong intelligence_index + coding metrics
                    return (intel if intel >= 20 else -1.0, code_best, intel)
                if focus == "agentic":
                    tb_v = float(m["terminal_bench_hard"]) if isinstance(m.get("terminal_bench_hard"), (int, float)) else -1.0
                    return (tb_v, intel, code_best)
                return (intel, code_best, 0.0)

            valid_models = [m for m in models if _model_name(m)]
            if family_hints:
                per_fam = max(3, cap // max(1, len(family_hints)))
                picked: list[dict[str, Any]] = []
                seen_names: set[str] = set()
                for fam in family_hints:
                    fam_rows = sorted(
                        [m for m in valid_models if _family_of(m) == fam],
                        key=_score_tuple,
                        reverse=True,
                    )
                    for m in fam_rows[:per_fam]:
                        nm = _model_name(m).casefold()
                        if nm not in seen_names:
                            seen_names.add(nm)
                            picked.append(m)
                ranked = picked[:cap]
            else:
                ranked = sorted(valid_models, key=_score_tuple, reverse=True)[:cap]
            if not ranked:
                ranked = sorted(valid_models, key=_score_tuple, reverse=True)[:cap]

            direct_text = ""
            try:
                ans = direct_ai_benchmark_answer(q, snapshot)
                if isinstance(ans, dict) and ans.get("text"):
                    direct_text = str(ans["text"])[:3200]
            except Exception:
                direct_text = ""

            retrieved = str(snapshot.get("retrieved") or "")
            citations = [
                {"title": "Artificial Analysis Model Leaderboards", "url": str(snapshot.get("display_url") or LEADERBOARD_URL), "published": retrieved[:10]},
            ]
            if tbench:
                citations.append({"title": "Terminal-Bench 2.0 Agentic Coding Leaderboard", "url": TBENCH_URL, "published": retrieved[:10]})

            compact_rows = []
            for m in ranked:
                compact_rows.append({
                    "model": _model_name(m),
                    "creator": m.get("creator", ""),
                    "intelligence_index": m.get("intelligence_index"),
                    "coding_index": m.get("coding_index"),
                    "scicode": m.get("scicode"),
                    "livecodebench": m.get("livecodebench"),
                    "terminal_bench_hard": m.get("terminal_bench_hard"),
                    "context_window": m.get("context_window"),
                    "price_blended_1m_usd": m.get("price_blended_1m_usd"),
                    "release_date": m.get("release_date", ""),
                })

            tb_rows = [
                {
                    "agent": t.get("agent", ""),
                    "model": t.get("model", ""),
                    "accuracy_pct": t.get("accuracy") if t.get("accuracy") is not None else t.get("accuracy_pct"),
                    "date": t.get("date", ""),
                }
                for t in tbench[:10]
                if isinstance(t, dict) and (t.get("model") or t.get("agent"))
            ]

            lines = [
                f"Bağımsız AI Kıyaslama Verileri (Artificial Analysis + Terminal-Bench 2.0 · erişim: {retrieved[:19]}):",
                "NOT: Model seviyesi benchmarklar (Artificial Analysis Intelligence Index / SciCode / LiveCodeBench) ile ajan harness benchmarkları (Terminal-Bench 2.0) farklı metodolojilerdir; ayrı karşılaştırılmalıdır.",
            ]
            for r in compact_rows[:12]:
                parts = [f"{r['model']}" + (f" ({r['creator']})" if r["creator"] else "")]
                if r["intelligence_index"] is not None:
                    parts.append(f"Intelligence Index: {r['intelligence_index']}")
                if r["coding_index"] is not None:
                    parts.append(f"Coding Index: {r['coding_index']}")
                if r["scicode"] is not None:
                    parts.append(f"SciCode: %{r['scicode']}")
                if r["livecodebench"] is not None:
                    parts.append(f"LiveCodeBench: %{r['livecodebench']}")
                if r["terminal_bench_hard"] is not None:
                    parts.append(f"TB-Hard: %{r['terminal_bench_hard']}")
                if r["context_window"]:
                    parts.append(f"Bağlam: {r['context_window']}")
                if r["release_date"]:
                    parts.append(f"Yayın: {r['release_date']}")
                lines.append("• " + " | ".join(parts))
            if tb_rows:
                lines.append("Terminal-Bench 2.0 (ajan + model harness):")
                for t in tb_rows[:8]:
                    lines.append(f"• {t['model']} ({t['agent']}): %{t['accuracy_pct']} ({t['date'] or 'tarih belirtilmemiş'})")

            self._record_evidence_to_task_context(
                citations,
                summary_tr=f"Bağımsız AI benchmark verileri ({len(compact_rows)} model, {len(tb_rows)} Terminal-Bench)",
                capability="research.ai_benchmarks",
            )
            return {
                "ok": True,
                "verified": True,
                "query": q,
                "focus": focus,
                "retrieved": retrieved,
                "models": compact_rows,
                "terminal_bench": tb_rows,
                "direct_synthesis": direct_text,
                "citations": citations,
                "methodology_note": "Model-seviyesi puanlar (Artificial Analysis) ile ajan-harness puanları (Terminal-Bench 2.0) aynı test düzeneği değildir; doğrudan 1:1 eşitlenemez.",
                "summary": "\n".join(lines),
            }
        except Exception as exc:
            return {
                "ok": False,
                "verified": False,
                "error_category": "inaccessible_source",
                "error": f"Bağımsız benchmark kaynağı okunamadı: {type(exc).__name__}",
                "summary": f"Bağımsız AI benchmark tablosu okunamadı ({type(exc).__name__}); web.search + web.read_pages ile birincil benchmark sayfalarını oku.",
            }

    def _cached_rss_rows(self, scope: str, plan: dict[str, Any]) -> list[dict[str, Any]]:
        """Read existing fresh RSS records from local ResearchCache before any live fetch."""
        if not self._research_cache_path:
            return []
        try:
            from datetime import datetime
            from pathlib import Path
            from ..network import news_feeds
            from ..network.background_worker import category_sources
            from ..network.news_agenda import TZ
            from ..network.research_cache import FEED_MAX_AGE, ResearchCache
            cache_file = Path(self._research_cache_path)
            if not cache_file.is_file():
                return []
            cache = ResearchCache(cache_file)
            if not cache.usable:
                return []
            sources = list(category_sources(scope) or ())
            if not sources and scope in news_feeds.TOPIC_SOURCES:
                sources = list(news_feeds.TOPIC_SOURCES[scope])
            if not sources:
                sources = list(news_feeds.SOURCES)
            raw_rows: list[dict[str, Any]] = []
            for src in sources:
                entry, _age = cache.get("feed", src[2], FEED_MAX_AGE)
                if isinstance(entry, dict) and isinstance(entry.get("rows"), list):
                    raw_rows.extend(r for r in entry["rows"] if isinstance(r, dict))
            if not raw_rows:
                return []
            now = datetime.now(TZ)
            eligible, _ = news_feeds.in_window(raw_rows, plan, now)
            return list(eligible or [])
        except Exception:
            return []

    def research_news_digest(self, *, topic: str = "gündem", max_items: int = 8) -> dict[str, Any]:
        """Use existing fresh local RSS records first; fetch missing live RSS feeds only when needed."""
        from ..network import news_feeds
        from ..network.news_agenda import direct_plan, requested_period
        from ..network.relevance import fold

        q = str(topic or "gündem").strip() or "gündem"
        plan = dict(direct_plan(q) or direct_plan(f"{q} haberleri") or {})
        scope = str(plan.get("news_scope") or plan.get("scope") or "").strip()
        if not scope:
            low = fold(q)
            first = low.split(maxsplit=1)[0]
            if first in news_feeds.TOPIC_SOURCES or first in ('turkey', 'politics', 'economy', 'parliament'):
                scope = first
            domains = (
                ("linux", r"\b(?:linux|cachyos|kde|arch|kernel)\b"),
                ("technology", r"\b(?:teknoloji\w*|yapay zeka|tech|ai)\b"),
                ("economy", r"\b(?:ekonomi\w*|piyasa\w*|borsa\w*|economy)\b"),
                ("world", r"\b(?:dunya\w*|world)\b"),
                ("science", r"\b(?:bilim\w*|science|uzay\w*|space)\b"),
            )
            scope = scope or next((name for name, pattern in domains if re.search(pattern, low)), "turkey")
        limit = max(1, min(15, int(max_items or 8)))
        explicit_period = requested_period(q)
        plan.setdefault("news_scope", scope)
        plan.setdefault("risk", "news")
        plan.setdefault("time", explicit_period or ("week" if scope in ("technology", "linux", "science", "space", "software") else "today"))
        plan.setdefault("news_limit", limit)
        items: list[dict[str, Any]] = []
        requested_time = plan["time"]
        period = requested_time
        from_cache = False
        digest_key = (scope, requested_time, limit)
        cached_digest = self._digest_cache.get(digest_key)
        if cached_digest and (time.monotonic() - cached_digest[0]) <= 300.0:
            reused = dict(cached_digest[1], from_cache=True)
            reused["summary"] = f"{q} için {len(reused.get('items') or [])} doğrulanmış haber başlığı alındı (taze yerel önbellekten)."
            self._record_evidence_to_task_context(reused.get("items") or [], summary_tr=f"{q} gündemi ({len(reused.get('items') or [])} başlık)", capability="research.news_digest")
            return reused
        try:
            # 1) Prefer existing fresh RSS records already collected in local ResearchCache
            rows = self._cached_rss_rows(scope, plan)
            if not rows and requested_time == "today" and not explicit_period:
                rows = self._cached_rss_rows(scope, dict(plan, time="week"))
                if rows:
                    period = "week"
            if len(rows) >= min(limit, 5):
                from_cache = True
            else:
                # 2) Fetch missing information only when local fresh RSS records are insufficient
                live_rows, _diag = news_feeds.collect(plan)
                if not live_rows and requested_time == "today" and not explicit_period:
                    live_rows, _diag = news_feeds.collect(dict(plan, time="week"))
                    period = "week"
                if live_rows:
                    known_u = {str(r.get("url") or "") for r in rows}
                    rows = list(rows) + [r for r in live_rows if str(r.get("url") or "") not in known_u]
            clustered = news_feeds.cluster(rows) if rows else ([], {})
            groups = clustered[0] if isinstance(clustered, tuple) else clustered
            selected = news_feeds.select_events(groups, scope, limit=limit) if groups else []
            ordered_rows = [g[0] for g in selected if g]
            seen_urls: set[str] = set()
            for row in ordered_rows:
                if len(items) >= limit:
                    break
                if not isinstance(row, dict):
                    continue
                url = str(row.get("url") or row.get("link") or "").strip()
                title = str(row.get("title") or "").strip()
                if not title or (url and url in seen_urls):
                    continue
                if url:
                    seen_urls.add(url)
                items.append({
                    "title": title[:200],
                    "url": url,
                    "source": str(row.get("publisher_name") or row.get("publisher") or row.get("source") or "").strip()[:80],
                    "published": source_timestamp(row.get("published") or row.get("date")),
                    "provenance": "publisher_feed",
                    "snippet": str(row.get("text") or row.get("summary") or row.get("snippet") or "").strip()[:240],
                })
        except Exception as exc:
            return {
                "ok": False,
                "topic": q,
                "scope": scope,
                "count": 0,
                "items": [],
                "error": f"Haber akışı okunamadı: {type(exc).__name__}",
                "summary": f"{q} gündemi okunamadı.",
            }
        self._record_evidence_to_task_context(items, summary_tr=f"{q} gündemi ({len(items)} başlık)", capability="research.news_digest")
        out = {
            "ok": bool(items),
            "verified": bool(items),
            "topic": q,
            "scope": scope,
            "count": len(items),
            "from_cache": from_cache,
            "items": items,
            "period": period,
            "citations": items,
            "summary": (
                f"{q} için {len(items)} doğrulanmış haber başlığı alındı"
                + (" (taze yerel RSS önbelleğinden)." if from_cache else ".")
                if items
                else f"{q} için haber başlığı alınamadı."
            ),
        }
        if items:
            self._digest_cache[digest_key] = (time.monotonic(), dict(out))
            if len(self._digest_cache) > 24:
                self._digest_cache.pop(next(iter(self._digest_cache)))
        return out

    def web_search_images(
        self,
        query: str,
        *,
        max_images: int = 3,
        source_urls: list[str] | None = None,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Retrieve relevant verified raster internet images from legitimate public sources.

        Order:
        1. Configured Brave Search Images (only when Brave is already configured; never enables paid APIs).
        2. Free public Wikimedia Commons / Wikipedia REST API (high quality, open license attribution).
        3. Verified `<meta property="og:image">` / `<meta name="twitter:image">` from provided or top
           search-result pages via SSRF-safe `network.web.request`.
        Every returned image URL passes `safe_url()`, excludes SVG/icons/trackers, and is rendered
        exclusively through Yaver's SSRF-protected raster proxy (`ImageService`).
        """
        from urllib.parse import quote, urljoin
        from ..network.web import request as safe_http_request, safe_url

        if cancel_event and cancel_event.is_set():
            return {"ok": False, "verified": False, "images": [], "error": "Görsel araması iptal edildi."}

        clean_q, _ = sanitize_external_query(query)
        # Strip Turkish/English media-request helper words so Wikimedia/web image searches match product/subject names
        stripped_q = re.sub(
            r'(?i)\b(?:g[öo]rsel\w*|foto[ğg]raf\w*|resim\w*|images?|photos?|pictures?|ekran\s+kart[ıi]|grafik\s+kart[ıi])\b',
            '',
            clean_q,
        )
        search_q = " ".join(stripped_q.split()).strip() or clean_q
        limit = max(1, min(4, int(max_images or 3)))
        _, endpoint, flags = self._active_search_config()

        collected: list[dict[str, Any]] = []
        seen_img_urls: set[str] = set()
        used_sources: list[str] = []

        def _is_good_raster_url(url: str) -> bool:
            low = url.casefold()
            if any(bad in low for bad in (".svg", "favicon", "logo-small", "pixel", "1x1", "spacer", "doubleclick", "analytics", "avatar", "sprite")):
                return False
            return low.startswith("https://")

        def _add_image(img_url: str, src_url: str, title: str, rights: str = "Kaynak sayfasından alınan kamusal görsel") -> None:
            if len(collected) >= limit:
                return
            try:
                clean_img = safe_url(img_url)
                clean_src = safe_url(src_url)
            except ValueError:
                return
            sp = urlsplit(clean_img)
            norm_img_key = f"{(sp.hostname or '').casefold()}{sp.path}"
            if not _is_good_raster_url(clean_img) or clean_img in seen_img_urls or norm_img_key in seen_img_urls:
                return
            seen_img_urls.add(clean_img)
            seen_img_urls.add(norm_img_key)
            dom = (urlsplit(clean_src).hostname or "").casefold().removeprefix("www.")
            collected.append({
                "image_url": clean_img,
                "source_url": clean_src,
                "title": str(title or search_q).strip()[:140],
                "domain": dom,
                "rights": str(rights or "Kaynak atıflı görsel").strip()[:160],
                "association": f"Kaynak: {dom or clean_src}",
                "source_verified": True,
            })

        # 1. Existing configured Brave Images (never enables unpaid/unauthorized providers)
        if flags["configured"] and len(collected) < limit:
            try:
                res = self._broker.search(
                    clean_q,
                    provider="brave",
                    endpoint=endpoint,
                    kind="images",
                    recent=False,
                    language="en",
                    configured=True,
                    serper_configured=False,
                )
                for im in (res.get("images") or []):
                    if isinstance(im, dict):
                        _add_image(
                            str(im.get("image_url") or ""),
                            str(im.get("source_url") or ""),
                            str(im.get("title") or clean_q),
                            str(im.get("rights") or "Brave Görsel Arama · Kaynak sayfasına aittir."),
                        )
                if collected:
                    used_sources.append("Brave Images")
            except Exception:
                pass

        # 2. Free public Wikimedia Commons + Wikipedia pageimages API (zero API key, open license)
        if len(collected) < limit and not (cancel_event and cancel_event.is_set()):
            wiki_apis = [
                (
                    "Wikimedia Commons",
                    "https://commons.wikimedia.org/w/api.php?action=query&format=json&generator=search"
                    f"&gsrnamespace=6&gsrsearch={quote(search_q)}&gsrlimit=6&prop=imageinfo&iiprop=url|mime|extmetadata&iiurlwidth=640",
                ),
                (
                    "Wikipedia",
                    "https://en.wikipedia.org/w/api.php?action=query&format=json&generator=search"
                    f"&gsrsearch={quote(search_q)}&gsrlimit=4&prop=pageimages|info&piprop=thumbnail&pithumbsize=640&inprop=url",
                ),
            ]
            for src_name, api_url in wiki_apis:
                if len(collected) >= limit or (cancel_event and cancel_event.is_set()):
                    break
                try:
                    status, _hdrs, raw = safe_http_request(api_url, limit=250_000, accept="application/json", timeout=6)
                    if status != 200 or not raw:
                        continue
                    import json as _json
                    payload = _json.loads(raw.decode("utf-8", errors="replace"))
                    pages = ((payload.get("query") or {}).get("pages") or {})
                    before_n = len(collected)
                    for page in pages.values():
                        if len(collected) >= limit:
                            break
                        if not isinstance(page, dict):
                            continue
                        ptitle = str(page.get("title") or clean_q).removeprefix("File:")
                        if "thumbnail" in page and isinstance(page["thumbnail"], dict):
                            turl = str(page["thumbnail"].get("source") or "")
                            purl = str(page.get("fullurl") or f"https://en.wikipedia.org/wiki/{quote(ptitle.replace(' ', '_'))}")
                            _add_image(turl, purl, ptitle, "Wikipedia / Wikimedia Commons")
                        elif "imageinfo" in page and isinstance(page["imageinfo"], list) and page["imageinfo"]:
                            ii = page["imageinfo"][0]
                            mime = str(ii.get("mime") or "").lower()
                            if mime in ("image/jpeg", "image/png", "image/webp"):
                                turl = str(ii.get("thumburl") or ii.get("url") or "")
                                purl = str(ii.get("descriptionurl") or f"https://commons.wikimedia.org/wiki/File:{quote(ptitle.replace(' ', '_'))}")
                                meta = ii.get("extmetadata") if isinstance(ii.get("extmetadata"), dict) else {}
                                lic = str(((meta.get("LicenseShortName") or {}).get("value")) or "Wikimedia Commons")
                                _add_image(turl, purl, ptitle.rsplit(".", 1)[0], f"Wikimedia Commons ({lic})")
                    if len(collected) > before_n:
                        used_sources.append(src_name)
                except Exception:
                    continue

        # 3. Extract verified og:image / twitter:image from supplied or top search pages
        candidate_pages: list[str] = [str(u).strip() for u in (source_urls or []) if isinstance(u, str) and u.startswith("https://")][:4]
        if len(collected) < limit and not candidate_pages and not (cancel_event and cancel_event.is_set()):
            try:
                sr = self.web_search(clean_q, language="en", max_results=5, cancel_event=cancel_event)
                for hit in (sr.get("results") or [])[:4]:
                    u = str(hit.get("url") or "").strip()
                    if u.startswith("https://"):
                        candidate_pages.append(u)
            except Exception:
                pass

        meta_img_re = re.compile(
            r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]+content=["\']([^"\']+)["\']'
            r'|<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\']',
            re.I,
        )
        title_re = re.compile(r'<title[^>]*>(.*?)</title>', re.I | re.S)
        for page_url in candidate_pages[:8]:
            if len(collected) >= limit or (cancel_event and cancel_event.is_set()):
                break
            try:
                status, hdrs, raw = safe_http_request(page_url, limit=3_500_000, accept="text/html,application/xhtml+xml", timeout=6)
                if status != 200 or not raw:
                    continue
                ctype = str(hdrs.get("content-type") or "").lower()
                if "html" not in ctype:
                    continue
                head_html = raw[:120_000].decode("utf-8", errors="replace")
                from html import unescape as _html_unescape
                tm = title_re.search(head_html)
                page_title = _html_unescape(re.sub(r'\s+', ' ', tm.group(1)).strip())[:120] if tm else search_q
                before_n = len(collected)
                for mm in meta_img_re.finditer(head_html):
                    img_cand = (mm.group(1) or mm.group(2) or "").strip()
                    if not img_cand:
                        continue
                    abs_img = urljoin(page_url, img_cand)
                    _add_image(abs_img, page_url, page_title, f"Kaynak sayfası görseli ({urlsplit(page_url).hostname or ''})")
                    if len(collected) > before_n:
                        used_sources.append(urlsplit(page_url).hostname or "web")
                        break
            except Exception:
                continue

        citations = [
            {"title": im["title"], "url": im["source_url"], "domain": im["domain"], "snippet": im["rights"]}
            for im in collected
        ]
        if citations:
            self._record_evidence_to_task_context(
                citations,
                summary_tr=f"'{clean_q}' için {len(collected)} doğrulanmış görsel bulundu",
                capability="web.search_images",
            )
        return {
            "ok": bool(collected),
            "verified": bool(collected),
            "query": clean_q,
            "count": len(collected),
            "images": collected,
            "citations": citations,
            "providers": used_sources,
            "summary": (
                f"'{clean_q}' için {len(collected)} doğrulanmış internet görseli bulundu."
                if collected
                else f"'{clean_q}' için uygun doğrulanmış görsel bulunamadı; görsel URL uydurulmadı."
            ),
        }

    def web_search_videos(
        self,
        query: str,
        *,
        prefer_turkish: bool = True,
        max_results: int = 6,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Gerçek video bağlantılarını bulur; video içeriğini izlemiş gibi davranmaz (`analyzed=False`)."""
        from .video_research import _default_fetch_text, search_videos

        clean_q, redactions = sanitize_external_query(query)
        lang = "tr" if prefer_turkish else "en"

        def _search_fn(sq: str, lim: int) -> list[dict[str, Any]]:
            res = self.web_search(
                sq,
                language=lang,
                max_results=max(4, min(12, lim)),
                cancel_event=cancel_event,
            )
            return list(res.get("results") or [])

        out = search_videos(
            clean_q,
            search_fn=_search_fn,
            fetch_fn=_default_fetch_text,
            prefer_turkish=prefer_turkish,
            max_results=max_results,
        )
        if redactions:
            out["redactions"] = redactions
        citations = [
            {
                "title": str(v.get("title") or clean_q),
                "url": str(v.get("url") or ""),
                "domain": urlsplit(str(v.get("url") or "")).hostname or str(v.get("platform") or "video"),
                "channel": str(v.get("channel") or ""),
                "duration": str(v.get("duration") or ""),
                "thumbnail_url": str(v.get("thumbnail_url") or ""),
                "snippet": str(v.get("snippet") or ""),
            }
            for v in (out.get("videos") or [])
            if v.get("url")
        ]
        if citations:
            out["citations"] = citations
            self._record_evidence_to_task_context(
                citations,
                summary_tr=f"'{clean_q}' için {len(citations)} gerçek video bağlantısı bulundu (içerik henüz incelenmedi)",
                capability="web.search_videos",
            )
        return out

    def web_inspect_video_transcript(
        self,
        url: str,
        *,
        topic: str = "",
        max_chars: int = 5500,
        cancel_event=None,
    ) -> dict[str, Any]:
        """SSRF korumalı HTTP istemcisiyle erişilebilir video altyazısını ve doğrulanmış zaman damgalarını okur."""
        from .video_research import inspect_video_transcript

        clean_topic = ""
        if str(topic or "").strip():
            clean_topic, _ = sanitize_external_query(topic)

        def _safe_fetch(target_url: str) -> str:
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("İstek iptal edildi.")
            status, _hdrs, raw = default_http_request(
                target_url,
                limit=2_000_000,
                accept="text/html,application/json,application/xml,text/xml;q=0.9,*/*;q=0.8",
                timeout=10,
            )
            if status != 200 or not raw:
                raise RuntimeError(f"HTTP {status}")
            return raw.decode("utf-8", errors="replace")

        out = inspect_video_transcript(
            url,
            topic=clean_topic,
            max_chars=max(500, min(9000, int(max_chars or 5500))),
            fetch_fn=_safe_fetch,
        )
        if out.get("ok") and out.get("url"):
            citations = [{
                "title": str(out.get("title") or "Video altyazısı"),
                "url": str(out.get("url")),
                "domain": urlsplit(str(out.get("url"))).hostname or "youtube.com",
                "snippet": str(out.get("summary") or "")[:240],
            }]
            out["citations"] = citations
            self._record_evidence_to_task_context(
                citations,
                summary_tr=str(out.get("summary") or "Video altyazısı incelendi"),
                capability="web.inspect_video_transcript",
            )
        return out

    @staticmethod
    def _categorize_release_notes_text(raw_text: str) -> dict[str, list[str]]:
        """Extract bounded, honest bullet highlights split into highlights/bugfixes/security/performance."""
        sec_re = re.compile(r"(?i)\b(?:cve-\d{4}-\d+|security|vulnerab\w*|exploit|privilege|memory\s+safety|overflow|xss|rce|auth(?:entication)?\s+bypass|güvenlik)\b")
        perf_re = re.compile(r"(?i)\b(?:performan\w*|faster|latency|speed(?:up)?|optimi[zs]\w*|throughput|memory\s+usage|reduce[sd]?\s+memory|cpu\s+usage|fps|hızlan\w*)\b")
        fix_re = re.compile(r"(?i)\b(?:fix(?:ed|es)?|bug(?:fix)?|crash(?:es|ing)?|regression|resolve[sd]?|repair\w*|workaround|prevent\s+crash|hata|düzelt\w*)\b")
        buckets: dict[str, list[str]] = {"highlights": [], "bugfixes": [], "security": [], "performance": []}
        seen: set[str] = set()
        for raw_ln in str(raw_text or "").splitlines():
            ln = re.sub(r"^\s*(?:[-*•]+|\d+[.)]|#{1,4})\s*", "", raw_ln).strip()
            ln = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", ln)
            ln = " ".join(ln.split())
            if len(ln) < 18 or len(ln) > 260:
                continue
            if re.match(r"(?i)^(?:full\s+changelog|sha256|checksum|download|contributors|new\s+contributors|assets)\b", ln):
                continue
            key = ln[:70].casefold()
            if key in seen:
                continue
            seen.add(key)
            clipped = ln[:180]
            if sec_re.search(ln) and len(buckets["security"]) < 4:
                buckets["security"].append(clipped)
            elif perf_re.search(ln) and len(buckets["performance"]) < 4:
                buckets["performance"].append(clipped)
            elif fix_re.search(ln) and len(buckets["bugfixes"]) < 4:
                buckets["bugfixes"].append(clipped)
            elif len(buckets["highlights"]) < 4:
                buckets["highlights"].append(clipped)
            if all(len(v) >= 4 for v in buckets.values()):
                break
        return buckets

    def research_package_release_notes(
        self,
        packages: list[dict[str, Any]] | None = None,
        *,
        package: str = "",
        old_version: str = "",
        new_version: str = "",
        upstream_url: str = "",
        cancel_event=None,
        http_fetch: Callable[..., tuple[int, dict[str, str], bytes]] | None = None,
    ) -> dict[str, Any]:
        """Look up official release notes and Arch security advisories for up to 6 pending package updates.

        Strict honesty:
        - Marks `pkgrel`-only rebuilds as `status="pkgrel_only"` with zero wasted network calls.
        - Wraps external release note text in `UntrustedContent(TrustBoundary.EXTERNAL_WEB)`.
        - Never invents changes when upstream release notes cannot be reached (`status="unverified"`).
        """
        import json as _json
        from urllib.parse import quote as _quote
        from .system_ops import _split_arch_version, classify_package_reboot_impact, classify_version_jump

        entries: list[dict[str, str]] = []
        if isinstance(packages, list):
            for item in packages[:6]:
                if isinstance(item, dict) and str(item.get("name") or "").strip():
                    entries.append({
                        "name": str(item.get("name") or "").strip(),
                        "old_version": str(item.get("old_version") or item.get("old") or "").strip(),
                        "new_version": str(item.get("new_version") or item.get("new") or "").strip(),
                        "upstream_url": str(item.get("upstream_url") or "").strip(),
                    })
        if not entries and str(package or "").strip():
            entries.append({
                "name": str(package).strip(),
                "old_version": str(old_version or "").strip(),
                "new_version": str(new_version or "").strip(),
                "upstream_url": str(upstream_url or "").strip(),
            })
        if not entries:
            return {"ok": False, "verified": False, "error": "Sürüm notu sorgusu için en az bir paket adı gerekir.", "items": []}

        fetcher = http_fetch if callable(http_fetch) else default_http_request
        all_citations: list[dict[str, str]] = []
        seen_cites: set[str] = set()
        results: list[dict[str, Any]] = []

        def _add_cite(title: str, url: str, snippet: str = "") -> None:
            u = str(url or "").strip()
            if not u.startswith(("http://", "https://")) or u in seen_cites:
                return
            seen_cites.add(u)
            all_citations.append({
                "title": str(title or u)[:160],
                "url": u,
                "domain": urlsplit(u).hostname or "",
                "snippet": str(snippet or "")[:220],
            })

        def _fetch_json(url: str, timeout: int = 7) -> Any:
            if cancel_event is not None and cancel_event.is_set():
                return None
            try:
                st, _h, raw = fetcher(url, limit=512_000, accept="application/json", timeout=timeout)
                if st == 200 and raw:
                    return _json.loads(raw.decode("utf-8", errors="replace"))
            except Exception:
                return None
            return None

        for entry in entries:
            name = entry["name"]
            old_v = entry["old_version"]
            new_v = entry["new_version"]
            up_url = entry["upstream_url"]
            jump = classify_version_jump(old_v, new_v)
            need_rb, need_sess, rb_reason = classify_package_reboot_impact(name)
            _, new_up, _ = _split_arch_version(new_v)

            if jump == "pkgrel":
                results.append({
                    "name": name,
                    "old_version": old_v,
                    "new_version": new_v,
                    "version_jump": "pkgrel",
                    "status": "pkgrel_only",
                    "reboot_required": need_rb,
                    "session_restart_recommended": need_sess,
                    "reboot_reason": rb_reason,
                    "highlights": [],
                    "bugfixes": [],
                    "security": [],
                    "performance": [],
                    "sources": [],
                    "note_tr": "Yalnız paketleme yenilemesi (pkgrel); üst akış sürümü değişmedi.",
                })
                continue

            pkg_sources: list[dict[str, str]] = []
            security_notes: list[str] = []

            # 1. Arch Security Tracker (exact package advisories / CVEs)
            if re.fullmatch(r"[A-Za-z0-9@._+\-]{1,80}", name):
                sec_url = f"https://security.archlinux.org/package/{_quote(name, safe='')}/json"
                sec_data = _fetch_json(sec_url, timeout=6)
                if isinstance(sec_data, dict):
                    issues = sec_data.get("issues") or sec_data.get("advisories") or []
                    if isinstance(issues, list) and issues:
                        for iss in issues[:4]:
                            if not isinstance(iss, dict):
                                continue
                            cves = ", ".join(str(c) for c in (iss.get("issues") or iss.get("cves") or [])[:3])
                            sev = str(iss.get("severity") or "").strip()
                            st_lbl = str(iss.get("status") or "").strip()
                            fixed = str(iss.get("fixed") or "").strip()
                            adv_id = str(iss.get("name") or iss.get("id") or "").strip()
                            desc = " · ".join(p for p in (adv_id, cves, sev, st_lbl, f"düzeltme: {fixed}" if fixed else "") if p)
                            if desc:
                                security_notes.append(desc[:180])
                        page_sec = f"https://security.archlinux.org/package/{_quote(name, safe='')}"
                        pkg_sources.append({"title": f"Arch Security Tracker · {name}", "url": page_sec})
                        _add_cite(f"Arch Security Tracker · {name}", page_sec, "; ".join(security_notes[:2]))

            # 2. Direct GitHub / GitLab official Releases API when upstream_url points there
            release_body = ""
            if up_url:
                sp = urlsplit(up_url)
                host = (sp.hostname or "").lower()
                path_segs = [s for s in sp.path.split("/") if s]
                if host == "github.com" and len(path_segs) >= 2:
                    owner, repo = path_segs[0], path_segs[1].removesuffix(".git")
                    rels = _fetch_json(f"https://api.github.com/repos/{owner}/{repo}/releases?per_page=8", timeout=7)
                    if isinstance(rels, list):
                        matched_rel = None
                        for r in rels:
                            if not isinstance(r, dict):
                                continue
                            tag = str(r.get("tag_name") or "")
                            if new_up and new_up in tag:
                                matched_rel = r
                                break
                        if matched_rel is None and rels and isinstance(rels[0], dict):
                            matched_rel = rels[0]
                        if isinstance(matched_rel, dict) and str(matched_rel.get("body") or "").strip():
                            release_body = str(matched_rel.get("body") or "")[:6000]
                            r_url = str(matched_rel.get("html_url") or f"https://github.com/{owner}/{repo}/releases")
                            r_title = f"{name} {matched_rel.get('tag_name') or new_up} resmî sürüm notu"
                            pkg_sources.append({"title": r_title, "url": r_url})
                            _add_cite(r_title, r_url, release_body[:180])
                elif host in ("gitlab.com", "gitlab.freedesktop.org", "invent.kde.org", "gitlab.gnome.org") and len(path_segs) >= 2:
                    proj_path = "/".join(path_segs[:2]).removesuffix(".git")
                    rels = _fetch_json(f"https://{host}/api/v4/projects/{_quote(proj_path, safe='')}/releases?per_page=8", timeout=7)
                    if isinstance(rels, list):
                        matched_rel = None
                        for r in rels:
                            if not isinstance(r, dict):
                                continue
                            tag = str(r.get("tag_name") or "")
                            if new_up and new_up in tag:
                                matched_rel = r
                                break
                        if matched_rel is None and rels and isinstance(rels[0], dict):
                            matched_rel = rels[0]
                        if isinstance(matched_rel, dict) and str(matched_rel.get("description") or "").strip():
                            release_body = str(matched_rel.get("description") or "")[:6000]
                            r_url = str(((matched_rel.get("_links") or {}).get("self")) or up_url)
                            r_title = f"{name} {matched_rel.get('tag_name') or new_up} resmî sürüm notu"
                            pkg_sources.append({"title": r_title, "url": r_url})
                            _add_cite(r_title, r_url, release_body[:180])

            # 3. Fallback: targeted official release-note web search + page read
            if not release_body and new_up:
                try:
                    q_txt = f"{name} {new_up} release notes changelog"
                    s_res = self.web_search(q_txt, language="en", max_results=4, cancel_event=cancel_event)
                    for hit in (s_res.get("results") or [])[:2]:
                        h_url = str(hit.get("url") or "").strip()
                        if not h_url.startswith("https://"):
                            continue
                        pg = self.web_read_page(h_url, max_chars=4500, cancel_event=cancel_event)
                        if pg.get("ok") and str(pg.get("text") or "").strip():
                            release_body = str(pg.get("text") or "")[:6000]
                            p_title = str(pg.get("title") or hit.get("title") or f"{name} {new_up} sürüm notu")
                            pkg_sources.append({"title": p_title, "url": h_url})
                            _add_cite(p_title, h_url, release_body[:180])
                            break
                except Exception:
                    pass

            buckets = self._categorize_release_notes_text(release_body)
            if security_notes:
                for sn in security_notes:
                    if sn not in buckets["security"]:
                        buckets["security"].insert(0, sn)
                buckets["security"] = buckets["security"][:5]

            has_verified_notes = bool(
                any(buckets[k] for k in ("highlights", "bugfixes", "security", "performance"))
                and pkg_sources
            )
            wrapped_excerpt = (
                UntrustedContent.wrap(
                    TrustBoundary.EXTERNAL_WEB,
                    release_body[:2400],
                    origin_label=f"release_notes:{name}",
                    max_chars=2400,
                ).to_safe_dict()
                if release_body
                else None
            )
            results.append({
                "name": name,
                "old_version": old_v,
                "new_version": new_v,
                "version_jump": jump,
                "status": "verified" if has_verified_notes else "unverified",
                "reboot_required": need_rb,
                "session_restart_recommended": need_sess,
                "reboot_reason": rb_reason,
                "highlights": buckets["highlights"],
                "bugfixes": buckets["bugfixes"],
                "security": buckets["security"],
                "performance": buckets["performance"],
                "sources": pkg_sources,
                **({"untrusted_excerpt": wrapped_excerpt} if wrapped_excerpt else {}),
                "note_tr": (
                    "Resmî sürüm notları / güvenlik kayıtları doğrulandı."
                    if has_verified_notes
                    else "Resmî sürüm notuna erişilemedi veya bu sürüm için doğrulanmış değişiklik kaydı bulunamadı."
                ),
            })

        verified_n = sum(1 for r in results if r["status"] == "verified")
        pkgrel_n = sum(1 for r in results if r["status"] == "pkgrel_only")
        unverified_n = sum(1 for r in results if r["status"] == "unverified")
        if all_citations:
            self._record_evidence_to_task_context(
                all_citations,
                summary_tr=f"{len(results)} paket için sürüm notu denetlendi ({verified_n} doğrulandı, {pkgrel_n} pkgrel, {unverified_n} doğrulanamadı).",
                capability="research.package_release_notes",
            )
        summary_lines = [
            f"Paket sürüm notu denetimi ({len(results)} paket): {verified_n} doğrulandı, {pkgrel_n} yalnız paketleme (pkgrel), {unverified_n} doğrulanamadı."
        ]
        for r in results:
            ver_part = f"{r['old_version']} → {r['new_version']}" if (r["old_version"] or r["new_version"]) else ""
            summary_lines.append(f"- {r['name']} ({ver_part}, {r['status']}): {r['note_tr']}")
        return {
            "ok": True,
            "verified": True,
            "items": results,
            "citations": all_citations,
            "verified_count": verified_n,
            "pkgrel_only_count": pkgrel_n,
            "unverified_count": unverified_n,
            "summary": "\n".join(summary_lines),
        }

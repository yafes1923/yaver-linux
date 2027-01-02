"""Replaceable search broker with bounded RAM cache and a configured free fallback."""
from copy import deepcopy
import re
import sqlite3
import threading
import time
from urllib.parse import urlsplit
from .brave import BraveSearch
from .serper import SerperSearch, serper_locale
from .serper_budget import SerperBudget
from .exa import ExaSearch
from .exa_budget import ExaBudget
from .tavily import TavilySearch
from .tavily_budget import TavilyBudget
from .web import api_results, listing_url
from ..memory_store import credential
from .budget import SearchBudget

from typing import Protocol, runtime_checkable
from ..time_format import TURKEY_TZ

_FRESH_QUERY_RE = re.compile(
    r'(?<!\w)(?:hava(?:\s+durumu)?|fiyat\w*|haber\w*|bug[uü]n|son\s+dakika|'
    r'son\s+geli[sş]me\w*|son\s+s[uü]r[uü]m\w*|en\s+son|son|g[uü]ncel|'
    r'canl[ıi]|[sş]u\s+an|anl[ıi]k(?!\s+g[oö]r[uü]nt)|dolar|euro|alt[ıi]n|kur(?:u|lar[ıi]?)?|borsa|kripto|'
    r'bitcoin|deprem\s+(?:mi|oldu)|yeni\s+(?:s[uü]r[uü]m|sezon|versiyon)\w*|en\s+yeni|[sş]imdi|'
    r'(?:[cç][ıi]kt[ıi]|a[cç][ıi]kland[ıi]|yay[ıi]nland[ıi]|yay[ıi]mland[ıi])\s+m[ıi]|'
    r'weather|price\w*|news|today|latest)(?!\w)',
    re.IGNORECASE,
)


def is_fresh_query(query, *, recent=False, kind='web'):
    """Return True when a query asks for time-sensitive information."""
    if recent or kind == 'news':
        return True
    return bool(_FRESH_QUERY_RE.search(str(query or '')))


@runtime_checkable
class SearchProvider(Protocol):
    """Minimal provider-agnostic contract for search backends (Brave, SearXNG, future opt-in adapters)."""
    def search(self, query, *args, **kwargs): ...


def normalize_search_hit(hit, *, provider_label='', search_engine='', rank=1, default_kind='web'):
    """Ensure every provider hit conforms to the shared Yaver search result contract."""
    if not isinstance(hit, dict):
        return hit
    url = str(hit.get('url') or '')
    published = str(hit.get('published') or '')
    from_ctx = bool(hit.get('from_llm_context'))
    is_page_read = bool(hit.get('is_page_read', False)) and not from_ctx
    provider = str(hit.get('provider') or provider_label or '')
    engine = str(hit.get('search_engine') or search_engine or (
        'serper' if 'serper' in provider.casefold() else
        'brave' if 'brave' in provider.casefold() else
        provider.casefold() if provider.casefold() in ('exa','tavily') else
        'searxng' if 'searx' in provider.casefold() else ''
    ))
    kind = str(hit.get('content_kind') or hit.get('result_kind') or default_kind or 'web')
    if kind == 'organic':
        kind = default_kind or 'web'
    out = dict(hit)
    out.setdefault('title', 'Kaynak')
    out.setdefault('url', url)
    out.setdefault('target_url', url)
    out.setdefault('snippet', '')
    out['provider'] = provider
    out['search_engine'] = engine
    out['rank'] = hit.get('rank') if isinstance(hit.get('rank'), int) and hit.get('rank') > 0 else rank
    out['published'] = published
    out['published_source'] = str(hit.get('published_source') or ('provider_metadata' if published else ''))
    out['content_kind'] = kind
    out.setdefault('is_official', False)
    out['is_page_read'] = is_page_read
    out.setdefault(
        'verification_status',
        'verified_page_read' if is_page_read else 'provider_extract' if from_ctx else 'unverified_lead',
    )
    out.setdefault('selection_reason', '')
    return out


class SearXNGSearch:
    name = 'searxng'
    supports_context = False

    def search(self,query,endpoint,recent=False,kind='web',language='tr-TR'):
        if kind=='images': raise ValueError('SearXNG görsel yedeği bu sürümde desteklenmiyor.')
        try:
            hits=api_results(query,endpoint,recent,language=language)
        except TypeError:
            hits=api_results(query,endpoint,recent)
        return {'hits':hits,'images':[],'provider':'SearXNG'}

class SearchBroker:
    def __init__(self,brave=None,searx=None,clock=None,budget=None,serper=None,serper_budget=None,exa=None,exa_budget=None,tavily=None,tavily_budget=None):
        self.brave=brave or BraveSearch();self.searx=searx or SearXNGSearch()
        self.serper=serper or SerperSearch()
        self.exa=exa or ExaSearch()
        self.tavily=tavily or TavilySearch()
        self.clock=clock or time.monotonic;self.cache={};self.page_cache={}
        self.brave_retry_after=0;self.last_brave_error=''
        self.serper_retry_after=0;self.last_serper_error=''
        self.index_retry_after={}
        self.searx_retry_after={};self.last_searx_error=''
        self._inflight={};self._inflight_lock=threading.Lock()
        self.budget=budget or SearchBudget();self.serper_budget=serper_budget or SerperBudget()
        self.exa_budget=exa_budget or ExaBudget()
        self.tavily_budget=tavily_budget or TavilyBudget()
        self.request_limit=None;self.request_calls=0
        self.last_routing={}
        self._custom_providers={}
        self.register_provider('serper', self.serper)
        self.register_provider('exa', self.exa)
        self.register_provider('tavily', self.tavily)

    def register_provider(self, name, adapter):
        """Register an additional read-only search adapter without altering default Brave/SearXNG behavior."""
        key = str(name or '').strip().lower()
        if not re.fullmatch(r'[a-z][a-z0-9_-]{1,31}', key) or key in ('brave', 'searxng', 'auto'):
            raise ValueError('Geçersiz arama sağlayıcı kimliği.')
        if not isinstance(adapter, SearchProvider):
            raise TypeError('Arama sağlayıcısı search() metodunu uygulamalıdır.')
        self._custom_providers[key] = adapter

    def available_providers(self):
        return ('auto', 'brave', 'searxng', *sorted(self._custom_providers))

    def begin_request(self,limit=3):
        self.request_limit=limit;self.request_calls=0;self.last_routing={}
        if isinstance(self.brave,BraveSearch):self.brave.trace=[]
        if isinstance(self.serper,SerperSearch):self.serper.trace=[]
        if isinstance(self.exa,ExaSearch):self.exa.trace=[]
        if isinstance(self.tavily,TavilySearch):self.tavily.trace=[]

    def _check_request_limit(self):
        if self.request_limit is not None and self.request_calls>=self.request_limit:
            from .errors import ResearchError
            raise ResearchError('request_budget','Arama başına istek sınırına ulaşıldı; kör tekrar yapılmadı.')

    def _reserve(self):
        self._check_request_limit()
        self.budget.reserve();self.request_calls+=1

    def _call_index(self, provider, query, kind, mode, locale, plan, configured):
        from .errors import ResearchError
        label = 'Exa' if provider == 'exa' else 'Tavily'
        adapter, budget = (self.exa, self.exa_budget) if provider == 'exa' else (self.tavily, self.tavily_budget)
        if not configured:
            raise ResearchError('auth', f'{label} API anahtarı eklenmedi. Ayarlardan güvenli biçimde kaydet.')
        if self.clock() < self.index_retry_after.get(provider, 0):
            raise ResearchError('rate_limit', f'{label} geçici istek sınırında. Biraz sonra tekrar dene.')

        def reserve():
            self._check_request_limit()
            budget.reserve(mode)
            self.request_calls += 1

        try:
            out = adapter.search(query, kind=kind, mode=mode, locale=locale, plan=plan, reserve=reserve)
            self.index_retry_after.pop(provider, None)
            return out
        except ResearchError as exc:
            if exc.code == 'rate_limit':
                self.index_retry_after[provider] = self.clock() + max(1, min(300, exc.retry_after or 60))
            elif exc.code == 'quota':
                self.index_retry_after[provider] = self.clock() + 300
            elif (
                exc.code in ('timeout', 'network', 'server', 'dns', 'tls', 'auth', 'forbidden', 'provider')
                or (exc.code == 'http' and (exc.status or 0) >= 500)
            ):
                self.index_retry_after[provider] = self.clock() + max(1, min(300, exc.retry_after or 60))
            raise

    def _call_searx(self, outbound, endpoint, recent, kind, searx_lang):
        from .errors import ResearchError
        if self.clock() < self.searx_retry_after.get(endpoint, 0):
            raise ResearchError('timeout', (self.last_searx_error + ' ' if self.last_searx_error else '') + 'SearXNG geçici olarak beklemede; otomatik tekrar yapılmadı.')
        try:
            try:
                res = self.searx.search(outbound, endpoint, recent, kind, language=searx_lang)
            except TypeError:
                res = self.searx.search(outbound, endpoint, recent, kind)
        except (ValueError, OSError) as exc:
            msg = str(exc) if isinstance(exc, ValueError) else 'Yedek arama sunucusuna ağ bağlantısı kurulamadı.'
            if 'okunabilir genel web sonucu döndürmedi' not in msg and 'görsel yedeği bu sürümde desteklenmiyor' not in msg:
                self.last_searx_error = msg
                # A server that refuses the request is left alone longer than one that was only slow.
                self.searx_retry_after[endpoint] = self.clock() + (900 if 'kullanım sınırına ulaşıldı' in msg else 60)
            raise
        self.searx_retry_after.pop(endpoint, None)
        return res

    def _serper_ready(self, serper_configured):
        if not serper_configured:
            return False, 'unconfigured'
        if self.clock() < self.serper_retry_after:
            return False, 'cooldown'
        try:
            self.serper_budget.preflight()
        except Exception:
            return False, 'quota'
        return True, 'ready'

    def _brave_ready(self, brave_configured):
        if not brave_configured:
            return False, 'unconfigured'
        if self.clock() < self.brave_retry_after:
            return False, 'cooldown'
        try:
            self.budget.preflight()
        except Exception:
            return False, 'quota'
        return True, 'ready'

    @staticmethod
    def choose_auto_order(query, kind, recent, plan, serper_ok, brave_ok):
        """Pick primary (and optional fallback) order in Auto mode without wasteful double search."""
        if kind in ('images', 'videos'):
            return (['brave'], 'media_requires_brave') if brave_ok else ([], 'media_brave_unavailable')
        if serper_ok and not brave_ok:
            return ['serper'], 'only_serper_available'
        if brave_ok and not serper_ok:
            return ['brave'], 'only_brave_available'
        if not serper_ok and not brave_ok:
            return [], 'neither_provider_available'
        is_comparison = bool((plan or {}).get('comparison'))
        is_fresh_news = kind == 'news' or (recent and (plan or {}).get('risk') in ('news', 'disaster', 'economy'))
        if is_fresh_news or is_comparison:
            return ['brave', 'serper'], 'fresh_or_comparison_prefers_brave_context_serper_fallback'
        return ['serper', 'brave'], 'general_or_technical_prefers_serper_brave_fallback'

    def _call_serper(self, query, outbound, kind, recent, language, *, serper_configured, plan=None):
        from .errors import ResearchError, category
        if not serper_configured:
            raise ResearchError('auth', 'Serper API anahtarı eklenmedi; kredi tüketen istek yapılmadı.')
        if self.clock() < self.serper_retry_after:
            raise ResearchError('rate_limit', self.last_serper_error + ' Google (Serper) geçici olarak beklemede; otomatik tekrar yapılmadı.')
        self._check_request_limit()
        self.serper_budget.reserve_attempt()
        self.request_calls += 1
        sloc = serper_locale(query, outbound, kind, recent, language=language, plan=plan)
        self.search_locale = {'country': sloc['gl'].upper(), 'search_lang': sloc['hl'], 'freshness': sloc['tbs']}
        try:
            res = self.serper.search(
                outbound,
                kind=kind,
                recent=recent,
                gl=sloc['gl'],
                hl=sloc['hl'],
                num=10,
                tbs=sloc['tbs'],
                language=language,
            )
            if not isinstance(res, dict) or not isinstance(res.get('hits'), list):
                self.serper_budget.finalize('uncertain', error='Google (Serper) geçersiz yanıt biçimi döndürdü.')
                raise ResearchError('invalid_response', 'Google (Serper) geçersiz yanıt biçimi döndürdü.')
            self.serper_budget.finalize('confirmed', credits=res.get('credits_used', 1))
            return res
        except (ValueError, OSError) as exc:
            code = category(exc)
            msg = str(exc)
            if code == 'empty':
                # HTTP 200 completed with 0 usable hits: server likely charged 1 credit.
                self.serper_budget.finalize('confirmed', credits=1)
            elif code == 'quota':
                self.serper_budget.finalize('exhausted', error=msg)
                self.last_serper_error = msg
                self.serper_retry_after = self.clock() + 300
            elif code in ('auth', 'forbidden', 'dns', 'tls', 'invalid_request'):
                self.serper_budget.finalize('not_charged', error=msg)
                self.last_serper_error = msg
                if code in ('auth', 'forbidden'):
                    self.serper_retry_after = self.clock() + 60
            else:
                # Timeout, 5xx, rate_limit, unexpected network drop -> credit spend uncertain!
                self.serper_budget.finalize('uncertain', error=msg)
                self.last_serper_error = msg
                if code in ('rate_limit', 'server', 'timeout', 'network'):
                    self.serper_retry_after = self.clock() + max(1, min(300, getattr(exc, 'retry_after', 60) or 60))
            raise

    def _run_brave(self, outbound, kind, recent, loc, want_context, configured, language):
        warning = ''
        result = None
        if not configured:
            warning = 'Brave Search anahtarı eklenmedi; Brave isteği yapılmadı.'
        elif self.clock() < self.brave_retry_after:
            warning = self.last_brave_error + ' Brave Search geçici olarak beklemede; otomatik tekrar yapılmadı.'
        elif want_context:
            try:
                self._reserve()
                result = self.brave.llm_context(outbound, kind=kind, recent=recent and bool(loc.get('freshness')), **loc)
                if kind == 'news' and isinstance(result, dict) and isinstance(result.get('hits'), list):
                    non_listing = [h for h in result['hits'] if not listing_url(h.get('url', ''))]
                    distinct_hosts = {(urlsplit(h.get('url', '')).hostname or '').casefold().removeprefix('www.') for h in non_listing}
                    if len(distinct_hosts) < 2:
                        try:
                            extra = self._call_brave_web(outbound, 'news', recent, loc)
                        except (ValueError, OSError):
                            extra = None
                        if isinstance(extra, dict) and isinstance(extra.get('hits'), list):
                            seen_urls = {h.get('url') for h in result['hits']}
                            added = 0
                            for h in extra['hits']:
                                u = h.get('url', '')
                                if u and u not in seen_urls and not listing_url(u):
                                    seen_urls.add(u)
                                    result['hits'].append(h)
                                    added += 1
                            if added:
                                result['provider'] = 'Brave LLM Context + Brave News'
            except (ValueError, OSError) as exc:
                ctx_warning = str(exc) if isinstance(exc, ValueError) and str(exc).startswith(('Brave Search ', 'Brave ')) else 'Brave LLM Context erişilemedi, anahtar/kota veya ağ sorunu olabilir.'
                if self._stop_on_limit(exc):
                    raise
                if self._is_fatal_brave_outage(exc, ctx_warning):
                    warning = ctx_warning
                    self.last_brave_error = warning
                    self.brave_retry_after = self.clock() + max(1, min(300, getattr(exc, 'retry_after', 60) or 60))
                else:
                    try:
                        result = self._call_brave_web(outbound, kind, recent, loc if not isinstance(exc, ValueError) or 'HTTP 422' not in ctx_warning else None)
                        warning = 'Brave LLM Context yanıt vermedi; Brave Web Search yedeği kullanıldı.'
                    except (ValueError, OSError) as fb_exc:
                        if self._stop_on_limit(fb_exc):
                            raise
                        fb_warning = str(fb_exc) if isinstance(fb_exc, ValueError) and str(fb_exc).startswith(('Brave Search ', 'Brave ')) else 'Brave Search erişilemedi, anahtar/kota veya ağ sorunu olabilir.'
                        warning = ctx_warning + ' Brave Web Search yedeği başarısız: ' + fb_warning
                        self.last_brave_error = fb_warning
                        if not any(r in fb_warning for r in ('okunabilir sonuç döndürmedi', 'HTTP 422')):
                            self.brave_retry_after = self.clock() + 60
        else:
            try:
                result = self._call_brave_web(outbound, kind, recent, loc if language != 'auto' else None)
            except (ValueError, OSError) as exc:
                if self._stop_on_limit(exc):
                    raise
                warning = str(exc) if isinstance(exc, ValueError) and str(exc).startswith(('Brave Search ', 'Brave ')) else 'Brave Search erişilemedi, anahtar/kota veya ağ sorunu olabilir.'
                self.last_brave_error = warning
                if not any(reason in warning for reason in ('okunabilir sonuç döndürmedi', 'HTTP 422')):
                    self.brave_retry_after = self.clock() + 60
        return result, warning

    def supplemental_block(self):
        """Report an exhausted limit without reserving another HTTP attempt."""
        from .errors import ResearchError, category
        try:
            self.budget.preflight()
            self._check_request_limit()
        except ResearchError as error:
            return category(error)
        except (ValueError,OSError,sqlite3.Error):
            return 'quota_record'
        if self.clock()<self.brave_retry_after:
            return 'provider_cooldown'
        return ''

    @staticmethod
    def _supports_llm_context(client):
        from unittest.mock import NonCallableMock
        if isinstance(client,NonCallableMock):
            return getattr(client,'_spec_class',None) is not None and callable(getattr(client._spec_class,'llm_context',None))
        return callable(getattr(client,'llm_context',None))

    @staticmethod
    def _is_fatal_brave_outage(exc,warning):
        from .errors import category
        if isinstance(exc,OSError) or category(exc) in ('auth','dns','tls','timeout','quota','rate_limit','request_budget'): return True
        return any(token in warning for token in (
            'HTTP 401','HTTP 429','kota','hız','zaman aşımı','ağ bağlantısı',
            'kimlik deposu','anahtarı eklenmedi','bütçe','uygulama istek sınırına',
        ))

    def _call_brave_web(self,outbound,kind,recent,loc=None):
        self._reserve()
        if isinstance(self.brave,BraveSearch) and loc is not None:
            return self.brave.search(
                outbound,kind,recent,
                country=loc.get('country'),
                search_lang=loc.get('search_lang'),
                ui_lang=loc.get('ui_lang'),
                freshness=loc.get('freshness',''),
            )
        return self.brave.search(outbound,kind,recent)

    def search(self,query,kind='web',recent=False,provider='brave',endpoint='',configured=False,force=False,use_context=None,
               planned=False,max_age=None,language='auto',serper_configured=False,plan=None,exa_configured=False,exa_mode='lite',
               tavily_configured=False,tavily_mode='basic'):
        from .errors import ResearchError
        query=' '.join(query.split())
        if not 2<=len(query)<=300 or credential(query) or re.search(r'(?i)(?:^|\s)(?:/home/\S+|~/\S+|file://\S+|data:image/)',query): raise ValueError('Arama sorgusu geçersiz veya gizli bilgi biçimi içeriyor; gönderilmedi.')
        if provider not in ('auto','brave','searxng') and provider not in self._custom_providers or kind not in ('web','news','images','videos'): raise ValueError('Arama sağlayıcısı veya türü geçersiz.')
        from .relevance import localization_params, search_query
        outbound=search_query(query) if kind in ('web','news') and not planned else query
        loc=localization_params(query,outbound,kind,recent,plan=plan)
        if language=='en':
            loc.update(country='US',search_lang='en',ui_lang='en-US')
        elif language=='tr':
            loc.update(country='TR',search_lang='tr',ui_lang='tr-TR')
        self.search_locale={k:v for k,v in loc.items() if k in ('country','search_lang','freshness')}
        want_context=kind in ('web','news') and provider in ('brave','auto') and (
            callable(getattr(self.brave,'llm_context',None)) if use_context is True else
            False if use_context is False else
            self._supports_llm_context(self.brave)
        )
        plan_time_key=(plan or {}).get('time','') if isinstance(plan,dict) else ''
        key=(query.casefold(),kind,recent,provider,endpoint,bool(configured),bool(serper_configured),bool(want_context),bool(planned),language,plan_time_key)
        indexed = provider in ('exa','tavily')
        index_configured, index_mode = (exa_configured, exa_mode) if provider=='exa' else (tavily_configured, tavily_mode)
        if indexed:
            from datetime import datetime
            key=(provider,outbound.casefold(),kind,index_configured,index_mode,loc.get('country'),loc.get('search_lang'),
                 plan_time_key,bool((plan or {}).get('calendar_week') or (plan or {}).get('news_calendar_week')),
                 datetime.now(TURKEY_TZ).date() if plan_time_key else None)
        fresh_intent = is_fresh_query(query, recent=recent, kind=kind)
        ttl=60 if fresh_intent or kind=='images' else 300
        if max_age is not None:ttl=min(ttl,max(0,int(max_age)))
        with self._inflight_lock:
            old=self.cache.get(key)
        if (not force or indexed) and old and self.clock()-old[0]<ttl:
            result=deepcopy(old[1]);result['cached']=True;result['cache_age_seconds']=round(self.clock()-old[0],3)
            self.last_routing=dict(result.get('routing',{}),cached=True)
            return result

        # Singleflight coalescing for concurrent identical requests (never coalesce force=True)
        leader = False
        inflight_entry = None
        if not force:
            with self._inflight_lock:
                existing = self._inflight.get(key)
                if existing is not None:
                    inflight_entry = existing
                else:
                    inflight_entry = {'event': threading.Event(), 'result': None, 'error': None}
                    self._inflight[key] = inflight_entry
                    leader = True
            if not leader and inflight_entry is not None:
                inflight_entry['event'].wait(timeout=15.0)
                if inflight_entry['result'] is not None:
                    result = deepcopy(inflight_entry['result'])
                    result['cached'] = True
                    result['cache_age_seconds'] = 0.0
                    self.last_routing = dict(result.get('routing', {}), cached=True)
                    return result
                if inflight_entry['error'] is not None:
                    raise inflight_entry['error']

        try:
            result = self._execute_search(
                query=query, outbound=outbound, kind=kind, recent=recent, provider=provider,
                endpoint=endpoint, configured=configured, serper_configured=serper_configured,
                exa_configured=exa_configured, exa_mode=exa_mode,
                tavily_configured=tavily_configured, tavily_mode=tavily_mode,
                want_context=want_context, loc=loc, language=language, plan=plan,
                indexed=indexed, index_configured=index_configured, index_mode=index_mode, key=key,
            )
            if leader and inflight_entry is not None:
                inflight_entry['result'] = deepcopy(result)
            return result
        except BaseException as exc:
            if leader and inflight_entry is not None:
                inflight_entry['error'] = exc
            raise
        finally:
            if leader and inflight_entry is not None:
                with self._inflight_lock:
                    if self._inflight.get(key) is inflight_entry:
                        self._inflight.pop(key, None)
                inflight_entry['event'].set()

    def _execute_search(self, *, query, outbound, kind, recent, provider, endpoint, configured,
                        serper_configured, exa_configured, exa_mode, tavily_configured, tavily_mode,
                        want_context, loc, language, plan, indexed, index_configured, index_mode, key):
        from .errors import ResearchError
        warning='';result=None
        routing={'mode':'auto' if provider=='auto' else 'manual','requested':provider,'selected':'','fallback_used':False,'reason':'','attempted':[]}

        # 1. Explicit Serper mode — NEVER silently falls back to Brave/SearXNG
        if indexed:
            routing.update(attempted=[provider], selected=provider, reason='manual_'+provider)
            self.last_routing=dict(routing)
            result=self._call_index(provider, outbound, kind, index_mode, loc, plan or {}, index_configured)
        elif provider=='serper':
            routing['attempted'].append('serper')
            try:
                result=self._call_serper(query,outbound,kind,recent,language,serper_configured=serper_configured,plan=plan)
                routing.update(selected='serper',reason='manual_serper')
            except (ValueError,OSError) as exc:
                alt=' Alternatif olarak Ayarlar\'dan Brave veya Otomatik sağlayıcıyı seçebilirsin.' if configured else ''
                code=getattr(exc,'code',None)
                if code:
                    raise ResearchError(code, str(exc)+alt, getattr(exc,'status',None), getattr(exc,'retry_after',0)) from None
                raise ValueError(str(exc)+alt) from None

        # 2. Auto mode — smart single-provider pick + safe fallback on error/exhaustion
        elif provider=='auto':
            serper_ok, serper_state = self._serper_ready(serper_configured)
            brave_ok, brave_state = self._brave_ready(configured)
            order, reason = self.choose_auto_order(query, kind, recent, plan, serper_ok, brave_ok)
            routing['reason'] = reason
            errors = []
            for idx, cand in enumerate(order):
                routing['attempted'].append(cand)
                if cand == 'serper':
                    try:
                        result = self._call_serper(query, outbound, kind, recent, language, serper_configured=serper_configured, plan=plan)
                        routing['selected'] = 'serper'
                        if idx > 0:
                            routing['fallback_used'] = True
                            warning = (errors[-1] + ' Otomatik modda Google (Serper) yedeği kullanıldı.') if errors else 'Otomatik modda Google (Serper) kullanıldı.'
                        break
                    except (ValueError, OSError) as exc:
                        errors.append(str(exc))
                        if self._stop_on_limit(exc) and idx + 1 >= len(order):
                            raise
                        continue
                elif cand == 'brave':
                    try:
                        if self.budget.task is not None or configured:
                            self._check_request_limit()
                            self.budget.preflight()
                        res_b, warn_b = self._run_brave(outbound, kind, recent, loc, want_context, configured, language)
                        if res_b is not None:
                            result = res_b
                            routing['selected'] = 'brave'
                            if idx > 0:
                                routing['fallback_used'] = True
                                warning = ((errors[-1] + ' ') if errors else '') + 'Otomatik modda Brave Search yedeği kullanıldı.' + ((' ' + warn_b) if warn_b else '')
                            else:
                                warning = warn_b
                            break
                        if warn_b:
                            errors.append(warn_b)
                    except (ValueError, OSError) as exc:
                        errors.append(str(exc))
                        if self._stop_on_limit(exc) and idx + 1 >= len(order):
                            raise
                        continue
            if result is None:
                # Auto mode also respects configured Exa / Tavily before falling back to SearXNG
                for idx_prov, idx_cfg, idx_mode in (
                    ('exa', exa_configured, exa_mode),
                    ('tavily', tavily_configured, tavily_mode),
                ):
                    if not idx_cfg:
                        continue
                    routing['attempted'].append(idx_prov)
                    try:
                        result = self._call_index(idx_prov, outbound, kind, idx_mode, loc, plan or {}, True)
                        routing.update(selected=idx_prov, fallback_used=bool(order))
                        if order and errors:
                            warning = (errors[-1] + f' Otomatik modda {idx_prov.title()} yedeği kullanıldı.')
                        break
                    except (ValueError, OSError) as exc:
                        errors.append(str(exc))
                        continue
            if result is None:
                if endpoint:
                    routing['attempted'].append('searxng')
                    try:
                        searx_lang = 'en-US' if (language == 'en' or loc.get('search_lang') == 'en') else 'tr-TR'
                        result = self._call_searx(outbound, endpoint, recent, kind, searx_lang)
                        routing.update(selected='searxng', fallback_used=bool(order))
                        warning = ((errors[-1] + ' ') if errors else '') + 'Yapılandırılmış SearXNG yedeği kullanıldı.'
                    except (ValueError, OSError) as exc:
                        detail = str(exc) if isinstance(exc, ValueError) else 'Yedek arama sunucusuna ağ bağlantısı kurulamadı.'
                        raise ValueError(((' '.join(errors) + ' ') if errors else '') + 'SearXNG yedeği başarısız: ' + detail) from None
                else:
                    if errors:
                        raise ResearchError('provider', ' '.join(errors))
                    if serper_state == 'quota' or brave_state == 'quota':
                        raise ResearchError('quota', 'Etkin arama sağlayıcılarının kotası doldu (Serper / Brave); yeni arama yapılamadı.')
                    raise ResearchError('auth', 'Arama sağlayıcısı anahtarı eklenmedi (Serper veya Brave). Ayarlar bölümünden güvenli kaydet; arama yapılmadı.')

        # 3. Other custom registered providers (excluding built-in serper handled above)
        elif provider in self._custom_providers:
            routing['attempted'].append(provider)
            adapter = self._custom_providers[provider]
            result = adapter.search(outbound, kind=kind, recent=recent, language=language)
            if not isinstance(result, dict) or not isinstance(result.get('hits'), list):
                raise ValueError('Özel arama sağlayıcısı geçersiz yanıt biçimi döndürdü.')
            routing.update(selected=provider, reason='manual_custom')

        # 4. Manual Brave or SearXNG mode — preserves 100% of existing Brave/SearXNG behavior, NEVER falls back to Serper
        else:
            if self.budget.task is not None or (provider=='brave' and configured):
                self._check_request_limit()
                self.budget.preflight()
            if provider=='brave':
                routing['attempted'].append('brave')
                try:
                    result, warning = self._run_brave(outbound, kind, recent, loc, want_context, configured, language)
                except ResearchError as exc:
                    if serper_configured:
                        raise ResearchError(exc.code, str(exc)+' Alternatif olarak Ayarlar\'dan Google (Serper) veya Otomatik sağlayıcıyı seçebilirsin.', exc.status, exc.retry_after) from None
                    raise
                if result is not None:
                    routing.update(selected='brave', reason='manual_brave')
            if result is None:
                if not endpoint:
                    empty_only=('okunabilir sonuç döndürmedi' in warning and not any(tok in warning for tok in (
                        'HTTP 401','HTTP 403','HTTP 429','zaman aşımı','ağ bağlantısı','kimlik deposu','anahtarı eklenmedi','kota','hız')))
                    alt=(' Alternatif olarak Ayarlar\'dan Google (Serper) veya Otomatik sağlayıcıyı seçebilirsin.' if (provider=='brave' and serper_configured and not empty_only) else '')
                    tail=('Arama tamamlandı ancak sorguyla eşleşen doğrulanabilir sonuç bulunamadı (API hatası değil); SearXNG yedeği de eklenmediği için bilgi uydurulmadı.'
                          if empty_only else 'Çalışan bir SearXNG JSON sunucusu eklenmedi; arama yapılmış gibi gösterilmedi.'+alt)
                    raise ValueError((warning+' ' if warning else '')+tail)
                if self.budget.task is not None or (provider=='brave' and configured):
                    self._check_request_limit()
                    self.budget.preflight()
                routing['attempted'].append('searxng')
                try:
                    searx_lang = 'en-US' if (language == 'en' or loc.get('search_lang') == 'en') else 'tr-TR'
                    result = self._call_searx(outbound, endpoint, recent, kind, searx_lang)
                except (ValueError,OSError) as exc:
                    detail=str(exc) if isinstance(exc,ValueError) else 'Yedek arama sunucusuna ağ bağlantısı kurulamadı.'
                    raise ValueError((warning+' ' if warning else '')+'SearXNG yedeği başarısız: '+detail) from None
                routing.update(selected='searxng', fallback_used=(provider=='brave'), reason='manual_searxng' if provider=='searxng' else 'brave_searxng_fallback')
                if warning: warning+=' Yapılandırılmış SearXNG yedeği kullanıldı.'

        self.last_routing=dict(routing)
        prov_label=str(result.get('provider','') or '')
        selected_engine=str(routing.get('selected') or '')
        norm_hits=[
            normalize_search_hit(h, provider_label=prov_label, search_engine=selected_engine, rank=idx, default_kind=kind)
            for idx, h in enumerate(result.get('hits') or [], 1)
        ]
        result=dict(result,hits=norm_hits,warning=warning,cached=False,routing=dict(routing))
        with self._inflight_lock:
            self.cache[key]=(self.clock(),deepcopy(result))
            while len(self.cache)>64:self.cache.pop(next(iter(self.cache)))
        return result

    @staticmethod
    def _stop_on_limit(exc):
        from .errors import ResearchError
        return isinstance(exc,ResearchError) and (
            exc.code in ('request_budget','task_budget','quota_daily','quota_monthly')
        )

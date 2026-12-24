import re
import uuid
import sys
import time
from PySide6.QtCore import QObject, Property, Signal, Slot
from ..jobs import JsonWorker
from .location import LocationService
from .web import safe_url
from .providers import DEFAULT_SEARCH_ENDPOINT
from .search_order import PROVIDER_LABELS, RECOMMENDED, active_order, available_order, effective_provider, ordered_providers, uses_order, valid_order
from ..time_format import TURKEY_TZ


class NetworkTools(QObject):
    changed = Signal()
    answer = Signal(dict)
    failed = Signal(str)
    question = Signal(str)
    diagnostic = Signal(dict)

    def __init__(self, parent=None, worker=None, preferences=None, location_service=None):
        super().__init__(parent)
        command=([sys.executable,'-m','yaver_linux.network.worker','--budget',
                  str((preferences.path.parent/'search-budget.sqlite3').absolute()),
                  '--research-cache',str((preferences.path.parent/'research-cache.sqlite3').absolute()),
                  '--serper-budget',
                  str((preferences.path.parent/'serper-budget.sqlite3').absolute())] if preferences else None)
        self.worker = worker or JsonWorker('yaver_linux.network.worker', self, limit=1_100_000,
                                           command=command, idle_ms=120_000)
        self.worker.result.connect(self._result)
        self.worker.failed.connect(self._error)
        if hasattr(self.worker,'errorResult'):self.worker.errorResult.connect(self._diagnostic_result)
        self._status = 'İnternet denetlenmedi'
        self.error_code=''
        self._places = []
        self.preferences = preferences
        from .budget_status import BudgetStatus
        from .serper_budget import SerperBudgetStatus
        from .exa_budget import ExaBudget
        from .tavily_budget import TavilyBudget
        from pathlib import Path
        runtime_dir = preferences.path.parent if preferences else Path('/nonexistent')
        self._budget=BudgetStatus(runtime_dir/'search-budget.sqlite3',self)
        self._serper_budget=SerperBudgetStatus(runtime_dir/'serper-budget.sqlite3',self)
        self._exa_budget=ExaBudget(runtime_dir/'exa-budget.sqlite3') if preferences else ExaBudget()
        self._tavily_budget=TavilyBudget(runtime_dir/'tavily-budget.sqlite3') if preferences else TavilyBudget()
        self._tavily_server={}
        self._research_turn=None
        self._research_engines=[]
        self._last_research_route=''
        self._plain_fallback=[]
        self._plain_deadline=0
        saved = preferences.values.get('weatherPlace', {}) if preferences else {}
        self.place = self._valid_place(saved)
        if preferences and not preferences.values.get('locationUseAllowed',True):self.place=None
        self._saved_lookup=False
        self._places = [self.place] if self.place else []
        self._pending_weather = None
        self._pending_weather_options = {}
        self._busy = False
        self.operation = ''
        self.awaiting_reply = False
        self.choice_reply = False
        self.last_results = []
        self.context={'conversation_id':'','turn_id':''}
        self._request_context={}
        self.locator = location_service or LocationService(self)
        self.locator.located.connect(self._located)
        self.locator.failed.connect(self._location_failed)

    @staticmethod
    def _valid_place(place):
        try:
            lat, lon = float(place['latitude']), float(place['longitude'])
            if not -90 <= lat <= 90 or not -180 <= lon <= 180 or not isinstance(place['name'], str): return None
            return {'id': str(place.get('id', '')), 'name': place['name'][:200], 'latitude': lat, 'longitude': lon}
        except (KeyError, ValueError, TypeError): return None

    @Property(str, notify=changed)
    def status(self): return self._status

    @Property(QObject,constant=True)
    def budget(self):return self._budget

    @Property(QObject,constant=True)
    def serperBudget(self):return self._serper_budget

    @Property('QVariantMap',notify=changed)
    def exaUsage(self):return self._exa_budget.status()

    @Property('QVariantMap',notify=changed)
    def tavilyUsage(self):return self._tavily_budget.status()

    @Property('QVariantMap',notify=changed)
    def tavilyServerUsage(self):return self._tavily_server

    @Property(str,notify=changed)
    def lastResearchRoute(self):return self._last_research_route

    @Property(str,notify=changed)
    def mainSearchProviderLabel(self):
        if self.searchProvider=='searxng':
            return 'SearXNG'
        values=self.preferences.values if self.preferences else {}
        if self.searchOrderActive or self.searchProvider=='auto':
            return PROVIDER_LABELS.get(next(iter(available_order(values)),''),'')
        return PROVIDER_LABELS.get(self.searchProvider,'')

    @Property(str,notify=changed)
    def errorCategory(self):return self.error_code if self.operation in ('search','check_provider','tavily_usage') else ''

    @Property(bool,notify=changed)
    def searchBusy(self):return self._busy and self.operation == 'search'
    @Property(bool, notify=changed)
    def busy(self): return self._busy
    @Property('QVariantList', notify=changed)
    def places(self): return self._places
    @Property(int, notify=changed)
    def selectedIndex(self):
        return next((i for i, item in enumerate(self._places) if self._valid_place(item) == self.place and self.place), -1)

    @Property(str, notify=changed)
    def location(self): return self.place['name'] if self.place else 'Konum seçilmedi'

    @Property(str,notify=changed)
    def savedLocation(self):
        if not self.preferences:return ''
        return self.preferences.values.get('savedLocation','') or self.preferences.values.get('weatherPlace',{}).get('name','')

    @Property(bool,notify=changed)
    def savedPlaceChosen(self):
        """The saved name was matched to a place, perhaps the wrong one of several: saving it again asks anew."""
        return bool(self.preferences and self.preferences.values.get('savedLocation') and self.preferences.values.get('weatherPlace'))

    @Property(bool,notify=changed)
    def locationUseAllowed(self):return not self.preferences or self.preferences.values.get('locationUseAllowed',True)

    @Slot(str)
    def saveLocation(self,name):
        from ..memory_store import credential
        name=name.strip()
        if not 1<=len(name)<=120 or any(ord(c)<32 for c in name) or credential(name):
            self._error('Geçerli bir şehir veya ilçe adı gerekli.');return
        self.cancel()
        if self.preferences:self.preferences.set(savedLocation=name,weatherPlace={})
        self.place=None;self._places=[]
        self._status='Konumun kaydedildi: '+name
        self.changed.emit()

    @Slot()
    def clearLocation(self):
        self.cancel()
        if self.preferences:self.preferences.set(savedLocation='',weatherPlace={},autoLocation=False)
        self.place=None;self._places=[];self._status='Kayıtlı konum silindi.';self.changed.emit()

    @Slot(bool)
    def setLocationUseAllowed(self,enabled):
        self.cancel()
        if self.preferences:self.preferences.set(locationUseAllowed=bool(enabled))
        self.place=self._valid_place(self.preferences.values.get('weatherPlace',{})) if enabled and self.preferences else None
        self.changed.emit()

    @Property(bool, notify=changed)
    def autoLocation(self): return bool(self.preferences and self.preferences.values.get('autoLocation',False))

    @Slot(bool)
    def setAutoLocation(self, enabled):
        self.locator.cancel()
        if self.preferences: self.preferences.set(autoLocation=enabled)
        if not enabled and self.place and self.place['id'] == 'geoclue':
            self.place = self._valid_place(self.preferences.values.get('weatherPlace',{})) if self.preferences else None
        if not enabled and self.operation == 'location' and self._busy:
            self._ask('Otomatik konum kapatıldı. Hangi şehir veya ilçe için hava durumu istersin?')
        self.changed.emit()

    def _ask(self, message, choices=False):
        self._busy = False
        self.awaiting_reply = True
        self.choice_reply = choices
        self._status = message
        self.changed.emit()
        self.question.emit(message)

    def location_reply(self, text):
        self.awaiting_reply = False
        if text.strip().casefold() in ('vazgeç','iptal'):
            self._pending_weather = None
            self._pending_weather_options = {}
            self.question.emit('Konum isteği iptal edildi.'); return
        if self.choice_reply and text.strip().isdigit():
            index = int(text.strip())-1
            if 0 <= index < len(self._places): self.choose(index); return
        self.choice_reply = False
        self._submit({'op':'locate','query':text.strip()[:120]})

    def _located(self, place):
        if not self._busy or self.operation != 'location': return
        self._busy = False
        self.place = self._valid_place(place)
        pending, self._pending_weather = self._pending_weather or 1, None
        opts, self._pending_weather_options = dict(self._pending_weather_options or {}), {}
        if self.place:
            req = {'op': 'weather', 'place': self.place, 'days': pending.get('days', 1) if isinstance(pending, dict) else pending}
            if opts.get('calendar_week'):
                req['calendar_week'] = True
            if opts.get('weekend_only'):
                req['weekend_only'] = True
            if opts.get('question'):
                req['question'] = str(opts['question'])[:200]
            self._submit(req)
        else: self._ask('Konum geçersiz. Hangi şehir veya ilçe için hava durumu istersin?')

    def _location_failed(self, message):
        if self.operation != 'location' or not self._busy: return
        self._ask(message + ' Hangi şehir veya ilçe için hava durumunu öğrenmek istersin?')

    @Property(str, notify=changed)
    def searchEndpoint(self): return self.preferences.values.get('searchEndpoint',DEFAULT_SEARCH_ENDPOINT) if self.preferences else DEFAULT_SEARCH_ENDPOINT

    @Property(str,notify=changed)
    def searchProvider(self): return effective_provider(self.preferences.values) if self.preferences else 'auto'

    @Property(bool,notify=changed)
    def searchOrderActive(self):
        return bool(self.preferences and uses_order(self.preferences.values))

    @Property('QVariantList',notify=changed)
    def searchOrder(self):
        return list(active_order(self.preferences.values if self.preferences else {}))

    @Property(str,notify=changed)
    def searchRoutingMode(self):
        return 'auto' if self.searchProvider=='auto' else 'manual'

    @Property(bool,notify=changed)
    def savedSearchOrder(self):
        return bool(self.preferences and valid_order(self.preferences.values.get('searchProviderOrder')))

    @Slot(str)
    def setSearchRoutingMode(self,mode):
        if not self.preferences or self._busy or mode not in ('auto','manual'):
            return
        if mode=='manual':
            if not self.savedSearchOrder and self.preferences.values.get('searchProvider')=='searxng':
                self.setSearchProvider('searxng')
                return
            order=list(ordered_providers(self.preferences.values))
            self._save_search_order(order)
            return
        try:self.preferences.set(searchRoutingMode='auto')
        except OSError:self._error('Otomatik arama modu kaydedilemedi.');return
        self._status='Otomatik araştırma etkin.'
        self.changed.emit()

    @Property('QVariantList',notify=changed)
    def disabledSearchProviders(self):
        return self.preferences.values.get('searchDisabledProviders', []) if self.preferences else []

    @Slot(int,str)
    def setSearchRank(self, rank, provider):
        if not self.preferences or self._busy or rank not in range(4) or provider not in PROVIDER_LABELS:
            return
        order=list(ordered_providers(self.preferences.values)) if self.searchRoutingMode=='manual' else self.searchOrder
        old=order.index(provider)
        order[rank],order[old]=order[old],order[rank]
        self._save_search_order(order)

    @Slot(str,bool)
    def setSearchEnabled(self, provider, enabled):
        if not self.preferences or self._busy or provider not in PROVIDER_LABELS:
            return
        disabled=set(self.disabledSearchProviders)
        if enabled:
            disabled.discard(provider)
        else:
            disabled.add(provider)
        try:self.preferences.set(searchDisabledProviders=list(disabled))
        except OSError:self._error('Sağlayıcı tercihi kaydedilemedi.');return
        self.changed.emit()

    @Slot()
    def applyRecommendedSearchOrder(self):
        if self.preferences and not self._busy:
            self._save_search_order(list(RECOMMENDED))

    def _save_search_order(self, order, **prefs):
        try:self.preferences.set(searchProviderOrder=order,searchRoutingMode='manual', **prefs)
        except OSError:self._error('Arama sırası kaydedilemedi.');return
        self._status='Arama sırası kaydedildi.'
        self.changed.emit()

    @Property(str,notify=changed)
    def tavilyMode(self):
        return self.preferences.values.get('tavilySearchMode','basic') if self.preferences else 'basic'

    @Slot(str)
    def setTavilyMode(self,mode):
        if self.preferences and mode in ('basic','advanced'):
            try:self.preferences.set(tavilySearchMode=mode)
            except OSError:self._error('Tavily arama modu kaydedilemedi.');return
            self.changed.emit()

    @Property(str,notify=changed)
    def exaMode(self):return self.preferences.values.get('exaSearchMode','lite') if self.preferences else 'lite'

    @Property(str,notify=changed)
    def exaCheckStatus(self):return self._status if self.operation=='check_provider' else ''

    @Slot(str)
    def setExaMode(self,mode):
        if self.preferences and mode in ('lite','auto'):
            try: self.preferences.set(exaSearchMode=mode)
            except OSError: self._error('Exa arama modu kaydedilemedi.');return
            self.changed.emit()

    @Slot(str)
    def setSearchProvider(self,provider):
        if provider not in ('auto','serper','brave','searxng','exa','tavily'): return
        try:
            if self.preferences:
                updates=dict(searchRoutingMode='auto' if provider=='auto' else 'manual')
                if provider!='auto':
                    updates.update(searchProvider=provider,searchProviderOrder=[])
                self.preferences.set(**updates)
        except OSError: self._error('Arama sağlayıcısı tercihi kaydedilemedi.');return
        labels={'auto':'Otomatik (Google / Brave)','serper':'Google (Serper)','brave':'Brave Search','searxng':'SearXNG','exa':'Exa','tavily':'Tavily'}
        self._status=f'Arama sağlayıcısı tercihi kaydedildi: {labels[provider]}. Bağlantı test edilmeden doğrulanmış sayılmaz.'
        self.changed.emit()

    @Slot(str)
    def setSearchEndpoint(self, endpoint):
        try: endpoint=safe_url(endpoint.strip(),endpoint=True) if endpoint.strip() else ''
        except ValueError as exc: self._error(str(exc)); return
        try:
            if self.preferences: self.preferences.set(searchEndpoint=endpoint)
        except OSError: self._error('Arama sağlayıcısı kaydedilemedi. Dosya erişimini kontrol et.'); return
        self._status='Arama sağlayıcısı kaydedildi; erişim henüz sınanmadı.' if endpoint else 'Genel web arama sağlayıcısı seçilmedi.'
        self.changed.emit()

    def _submit(self, data):
        if self._busy:
            return False
        self._busy = True
        self.error_code=''
        self._request_context=dict(self.context,request_id=uuid.uuid4().hex,operation=data['op'])
        data=dict(data,**self._request_context)
        if data['op'] in ('summary','search','check'):
            self.awaiting_reply = False; self._pending_weather = None; self._pending_weather_options = {}
        self.operation = data['op']
        if self.operation=='search' and self._research_turn!=data.get('turn_id'):
            self._research_turn=data.get('turn_id')
            self._research_engines=[]
            self._last_research_route=''
        self._status = 'Ağ isteği sürüyor…'
        self.changed.emit()
        timeout=90_000 if data['op'] in ('search','summary','news') else 25_000
        if self._plain_deadline and data['op']=='search':
            timeout=min(timeout,max(1,round((self._plain_deadline-time.monotonic())*1000)))
        if self.worker.submit(data, timeout=timeout) is False:
            self._error('Ağ işçisi meşgul; istek gönderilmedi.');return False
        return True

    @Slot()
    def check(self): self._submit({'op': 'check'})

    @Slot(str)
    def locate(self, query):
        self._pending_weather = None
        self._pending_weather_options = {}
        self._submit({'op': 'locate', 'query': query})

    @Slot(int)
    def choose(self, index):
        if 0 <= index < len(self._places):
            selected = self._valid_place(self._places[index])
            if not selected:
                self._error('Seçilen konumun koordinatları geçersiz.'); return
            self.awaiting_reply = False
            self.choice_reply = False
            self.setAutoLocation(False)
            self.place = selected
            if self.preferences and self._saved_lookup:self.preferences.set(weatherPlace=selected)
            self._saved_lookup=False
            self._status = 'Konum seçildi: ' + self.place['name']
            self.changed.emit()
            if self._pending_weather:
                pending = self._pending_weather
                opts = dict(self._pending_weather_options or {})
                self._pending_weather = None
                self._pending_weather_options = {}
                self.weather(
                    pending.get('days', 1) if isinstance(pending, dict) else pending,
                    calendar_week=bool(opts.get('calendar_week', False)),
                    weekend_only=bool(opts.get('weekend_only', False)),
                    question=str(opts.get('question', '')),
                )

    def _names_saved_place(self, query):
        """True when the asked place is the saved one ("Çankaya" ↔ "Çankaya, Ankara"): no geocoding, no choice list."""
        if not query or not (self.place or self.savedLocation):
            return False
        from .relevance import fold
        words = lambda t: {w for w in re.findall(r'[a-z0-9]+', fold(str(t))) if len(w) >= 3}
        asked = words(query)
        saved_names = [self.savedLocation, (self.place or {}).get('name', '')]
        for name in saved_names:
            parts = [words(part) for part in str(name or '').split(',') if part.strip()]
            if asked and parts and parts[0] and parts[0] <= asked and asked <= set().union(*parts[:3]):
                return True
        return False

    def _saved_name_match(self, places):
        from .relevance import fold
        parts = [fold(p).strip() for p in str(self.savedLocation or '').split(',') if p.strip()]
        if not parts:
            return None
        hits = [i for i, p in enumerate(places or []) if all(part in fold(str(p.get('name', ''))) for part in parts)]
        return hits[0] if hits else None

    def weather_query(self, query, days, *, calendar_week=False, weekend_only=False, question=''):
        opts = {'calendar_week': bool(calendar_week), 'weekend_only': bool(weekend_only), 'question': str(question or '')}
        if query and self.locationUseAllowed and self._names_saved_place(query):
            query = ''  # 2026-12-13 live: "Çankaya" with saved "Çankaya, Ankara" listed 7 Çankaya options
        if not self.locationUseAllowed:
            self.weather(days, calendar_week=calendar_week, weekend_only=weekend_only, question=question)
            return
        if query:
            self._saved_lookup = False
            self.awaiting_reply = False
            self._pending_weather = days
            self._pending_weather_options = opts
            self._submit({'op': 'locate', 'query': query})
        else:
            self.weather(days, calendar_week=calendar_week, weekend_only=weekend_only, question=question)

    @Slot(int)
    def weather(self, days=1, *, calendar_week=False, weekend_only=False, question=''):
        opts = {'calendar_week': bool(calendar_week), 'weekend_only': bool(weekend_only), 'question': str(question or '')}
        if not self.locationUseAllowed:
            self._ask('Konum kullanımı kapalı. Hava durumu için Gizlilik ve Güvenlik bölümünden açabilirsin.');return
        if not self.place:
            self._pending_weather = days
            self._pending_weather_options = opts
            if self.savedLocation:
                self._saved_lookup = True
                self._submit({'op': 'locate', 'query': self.savedLocation})
                return
            if self.autoLocation:
                self._busy = True; self.operation = 'location'
                self._status = 'İzinli yaklaşık konum isteniyor…'; self.changed.emit()
                self.locator.request()
            else:
                self._ask('Hangi şehir veya ilçe için hava durumunu öğrenmek istersin?')
            return
        req = {'op': 'weather', 'place': self.place, 'days': days}
        if calendar_week:
            req['calendar_week'] = True
        if weekend_only:
            req['weekend_only'] = True
        if question:
            req['question'] = str(question)[:200]
        self._submit(req)

    def news(self, plan):
        self.last_results = []
        request = {'op': 'news', 'research_plan': plan}
        if self.locationUseAllowed:
            request.update(weather_place=self.place, weather_location=self.savedLocation)
        return self._submit(request)

    @Slot(str)
    def search(self, query, kind=None, force=False, plan=None):
        if self._busy:
            return
        from .relevance import fold, is_release_query, is_hardware_linux_query,news_requested
        self.last_results=[]
        user_q=str((plan or {}).get('user_query') or query or '')
        folded_q=fold(query)
        folded_user=fold(user_q)
        plan_time=str((plan or {}).get('time') or '')
        plan_risk=str((plan or {}).get('risk') or '')
        is_release=(plan_risk=='release') or is_release_query(query) or is_release_query(user_q)
        is_news=(
            plan_risk=='news'
            or bool((plan or {}).get('news_scope'))
            or news_requested(query)
            or news_requested(user_q)
        )
        recent=(not is_release) and (
            is_news
            or plan_time in ('today','24h','yesterday','week')
            or bool(re.search(r'\bson\s+\d+\s+(?:saat|gun)\w*\b',folded_q+' '+folded_user))
            or (not is_hardware_linux_query(query) and any(word in (folded_q+' '+folded_user) for word in ('bugun','guncel','canli','su an')))
        )
        if plan_time=='historical':recent=False
        if kind is None:
            kind=('images' if re.search(r'görsel|gorsel|resim.{0,20}(?:ara|göster)|/resim',user_q.casefold()) else
                  'news' if is_news else 'web')
        managed=self.searchOrderActive
        allowed=available_order(self.preferences.values) if managed else ()
        plan=dict(plan or {})
        requested=plan.get('_managed_provider',plan.get('_news_paid_provider'))
        provider=self.searchProvider
        self._plain_fallback=[]
        self._plain_deadline=0
        if managed:
            if kind in ('images','videos'):
                if 'brave' not in allowed:
                    self._error('Görsel ve video araması için etkin bir Brave anahtarı gerekir.');return
                provider='brave'
            elif requested is not None:
                provider=requested if requested in allowed else ''
                if plan.get('_news_paid_provider') and not provider:
                    plan['_remaining_calls']=0
            elif plan.get('_news_quality_fallback'):
                provider=''
            else:
                provider=allowed[0] if allowed else ''
            plan.setdefault('_remaining_calls',1)
        elif kind=='images' and provider in ('exa','tavily'):
            provider='brave'
        if batch:=plan.get('_news_provider_batch'):
            if (not managed or self.searchProvider!='auto' or kind!='news' or not provider
                    or not isinstance(batch,dict) or len(batch)!=2 or provider not in batch
                    or not all(name in allowed for name in batch)):
                plan.pop('_news_provider_batch',None)
                plan['_remaining_calls']=int(bool(provider))
        flags=self._provider_flags()
        if self.searchProvider=='auto':
            flags.update(exa_mode='lite',tavily_mode='basic')
        data=dict(op='search',query=query,endpoint='' if managed else self.searchEndpoint,recent=recent,kind=kind,
                  provider=provider,managed=managed,force=force,**flags)
        if plan:data['research_plan']=plan
        if plan.get('news_scope') and self.locationUseAllowed and plan['news_scope']=='digest':
            data['weather_place']=self.place
            data['weather_location']=self.savedLocation
        if managed and requested is None and not plan.get('route') and not plan.get('news_scope') and kind not in ('images','videos'):
            self._plain_deadline=time.monotonic()+54
            self._plain_fallback=[dict(data,provider=p) for p in allowed[1:]]
        self._submit(data)

    @Slot()
    def checkSearch(self):
        brave_cfg=bool(self.preferences and self.preferences.values.get('braveConfigured',False))
        serper_cfg=bool(self.preferences and self.preferences.values.get('serperConfigured',False))
        prov=self.searchProvider
        if self.searchOrderActive and prov=='auto':
            chosen=next(iter(available_order(self.preferences.values)),'')
            if not chosen:
                self._error('Arama sağlayıcısı anahtarı eklenmedi veya tüm sağlayıcılar devre dışı.');return
            self.checkProvider(chosen);return
        if self.searchOrderActive or prov in ('exa','tavily'):
            self.checkProvider(prov);return
        if prov=='serper' and not serper_cfg:
            self._error('Serper API anahtarı eklenmedi. Ayarlar bölümünden güvenli kaydet; Serper bağlantı testi yapılmadı.');return
        if prov=='brave' and not brave_cfg:
            self._error('Brave Search anahtarı eklenmedi. Ayarlar bölümünden güvenli kaydet; Brave bağlantı testi yapılmadı.');return
        if prov=='auto' and not brave_cfg and not serper_cfg:
            self._error('Arama sağlayıcısı anahtarı eklenmedi (Serper veya Brave). Ayarlar bölümünden güvenli kaydet; bağlantı testi yapılmadı.');return
        self.search('Linux kernel documentation','web',True)

    def tool_search_broker(self):
        from .budget import SearchBudget
        from .search import SearchBroker
        from .serper_budget import SerperBudget

        return SearchBroker(
            budget=SearchBudget(self._budget.path),
            serper_budget=SerperBudget(self._serper_budget.path),
            exa_budget=self._exa_budget,
            tavily_budget=self._tavily_budget,
        )

    def _provider_flags(self):
        prefs=self.preferences.values if self.preferences else {}
        return dict(configured=bool(prefs.get('braveConfigured')),serper_configured=bool(prefs.get('serperConfigured')),
                    exa_configured=bool(prefs.get('exaConfigured')),exa_mode=self.exaMode,
                    tavily_configured=bool(prefs.get('tavilyConfigured')),tavily_mode=self.tavilyMode)

    @Slot(str)
    def checkProvider(self,provider):
        if provider not in PROVIDER_LABELS or provider in self.disabledSearchProviders:
            self._error('Sağlayıcı devre dışı veya geçersiz. Bağlantı isteği gönderilmedi.');return
        if not (self.preferences and self.preferences.values.get(provider+'Configured')):
            self._error(f'{PROVIDER_LABELS[provider]} API anahtarı eklenmedi.');return
        self._submit(dict(op='check_provider',provider=provider,**self._provider_flags()))

    @Slot()
    def checkExa(self):self.checkProvider('exa')

    @Slot()
    def checkBrave(self):self.checkProvider('brave')

    @Slot()
    def checkSerper(self):self.checkProvider('serper')

    @Slot()
    def checkTavilyUsage(self):
        if 'tavily' in self.disabledSearchProviders or not self._provider_flags()['tavily_configured']:
            self._error('Tavily devre dışı veya anahtarı eklenmedi.');return
        self._submit(dict(op='tavily_usage',**self._provider_flags()))

    @Slot(str)
    def searchImages(self,query): self.search(query,'images')

    def market(self,product): self._submit({'op':'market','product':product})
    def exchange(self,pair): self._submit({'op':'exchange','pair':pair})

    def summary(self, selection):
        if selection.isdigit():
            index=int(selection)-1
            if not 0 <= index < len(self.last_results):
                self._error('Bu numarada kaynak yok. Önce web araması yap veya /özet https://… ile açık bağlantı ver.'); return
            selection=self.last_results[index]['url']
        self._submit({'op':'summary','url':selection})

    def _note_research(self,diag,provider='',cached=False):
        if self.operation!='search':
            return
        for entry in diag.get('http',()):
            name=entry.get('provider')
            if name in PROVIDER_LABELS and name not in self._research_engines:
                self._research_engines.append(name)
        if self._research_engines:
            self._last_research_route='Harici istek · '+' → '.join(PROVIDER_LABELS[p] for p in self._research_engines)
        elif cached:
            self._last_research_route=provider+' · Önbellek, yeni harici istek yok'
        elif provider.startswith(('Yayıncı RSS','Doğrudan kaynak','BPT','Artificial Analysis')):
            self._last_research_route=provider+' · Arama API isteği yok'
        else:
            self._last_research_route='Arama API isteği yok'

    def _next_plain_search(self, reason):
        while self._plain_fallback and time.monotonic()<self._plain_deadline-8:
            candidate=self._plain_fallback.pop(0)
            if candidate['provider'] in available_order(self.preferences.values):
                self.diagnostic.emit(dict(stage='provider_dispatch',provider=candidate['provider'],reason=reason))
                return self._submit(candidate)
        return False

    def _diagnostic_result(self,result):
        if result.get('request_id')==self._request_context.get('request_id'):
            code=result.get('error_code','unknown')
            self.error_code=code if code in ('quota','quota_daily','quota_monthly','quota_record','rate_limit','auth','forbidden','timeout','dns','tls','network','server','http','empty','invalid_request','invalid_response','request_budget','task_budget','provider') else 'unknown'
            diag=result.get('diagnostics',dict(stage='network_error',reason=result.get('error_code','provider')))
            self._note_research(diag)
            self.diagnostic.emit(diag)

    def _result(self, result):
        if not self._busy: return
        if any(result.get(key)!=value for key,value in self._request_context.items()):return
        self._busy = False
        if result.get('diagnostics'):
            diag=result['diagnostics']
            if 'candidate_decisions' in diag:
                from urllib.parse import urlsplit
                decisions=[{k:v for k,v in record.items() if k!='url'} |
                           {'host':urlsplit(record['url']).hostname or ''}
                           for record in diag['candidate_decisions']]
                diag={k:v for k,v in diag.items() if k!='candidate_decisions'}
                diag['candidate_decisions']=decisions
            self.diagnostic.emit(diag)
        self._note_research(result.get('diagnostics',{}),result.get('provider',''),bool(result.get('cached')))
        if self.operation=='search' and not result.get('evidence') and self._next_plain_search('no_readable_evidence'):
            return
        self._plain_fallback=[]
        self._plain_deadline=0
        if result.get('provider_check'):
            provider=result['provider']
            self._status=(f'{provider} · Önceki bağlantı testi önbellekten gösterildi.' if result.get('cached') else
                          f"{provider} · Bağlantı doğrulandı. {result['hits']} arama adayı döndü.")
        elif result.get('tavily_usage'):
            from datetime import datetime
            self._tavily_server=dict(result['tavily_usage'],observed=datetime.now(TURKEY_TZ).strftime('%H:%M'))
            self._status='Tavily plan bakiyesi sunucudan alındı.'
        elif 'places' in result:
            self._places = result['places']
            if len(self._places) == 1 and self._pending_weather:
                self.choose(0)
                return
            # The saved name ("Çankaya, Ankara") is itself the user's choice: pick the candidate carrying every part
            # of it instead of listing all Çankaya districts again (2026-12-13 live).
            if self._pending_weather and self._saved_lookup:
                idx = self._saved_name_match(self._places)
                if idx is not None:
                    self.choose(idx)
                    return
            self._status = ('Konum bulunamadı. İlçe adını tek başına veya şehir adını deneyebilirsin.' if not self._places else
                            'Ayarlar → İnternet bölümünden konumu doğrula. Tahmin henüz sorgulanmadı.')
            if self._pending_weather:
                if not self._places:
                    self._ask('Konum bulunamadı. Başka bir şehir veya ilçe adı yazar mısın?')
                else:
                    choices = '\n'.join(f"{i+1}. {p['name']}" for i,p in enumerate(self._places))
                    self._ask('Birden fazla yer bulundu. Numarasını yazarak seç:\n' + choices, choices=True)
        else:
            if 'results' in result or self.operation == 'news': self.last_results=result['sources']
            if result.get('diagnostics', {}).get('news_provider'):
                state = 'Aday makaleler doğrulanıyor' if result.get('evidence') else 'Uygun haber makalesi bulunamadı'
            else:
                state = 'Önbellek sonucu' if result.get('cached') else 'Son istek başarılı'
            self._status = (result.get('provider','Sağlayıcı')+' · '+state+
                            (' · '+result['warning'] if result.get('warning') else ''))
            self.answer.emit(result)
        self.changed.emit()

    def _error(self, message):
        self._busy = False
        if self.operation=='search' and self._next_plain_search(self.error_code or 'retrieval_failed'):
            return
        self._plain_fallback=[]
        self._plain_deadline=0
        self._status = message
        self._pending_weather = None
        self._pending_weather_options = {}
        self.changed.emit()
        self.failed.emit(message)

    @Slot()
    def cancel(self):
        self.locator.cancel()
        self.awaiting_reply = False
        self.choice_reply = False
        self.worker.cancel()
        self._plain_fallback=[]
        self._plain_deadline=0
        self._busy = False
        self._request_context={}
        self._pending_weather = None
        self._pending_weather_options = {}
        self._status = 'Ağ isteği durduruldu'
        self.changed.emit()

    def reset_conversation_state(self):
        """Reset conversation-scoped state; preserve the idle worker's public RAM cache."""
        self.locator.cancel()
        self.awaiting_reply = False
        self.choice_reply = False
        self._pending_weather = None
        self._pending_weather_options = {}
        self.last_results = []
        self._plain_fallback=[]
        self._plain_deadline=0
        self._request_context = {}
        if self._busy or getattr(self.worker, 'busy', False):
            self.worker.cancel()
            self._busy = False
            self._status = 'Ağ isteği durduruldu'
            self.changed.emit()

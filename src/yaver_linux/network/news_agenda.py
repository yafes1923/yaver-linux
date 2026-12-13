"""Bounded public BPT discovery; posts are leads, never independent verification.

No cookies, login, mirrors, trend scraping or publisher-controlled instructions.
All transport goes through the ordinary robots/redirect/SSRF-limited reader.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta
from html.parser import HTMLParser
from http.client import HTTPException
import re
import time
from urllib.parse import parse_qsl, urlsplit
from zoneinfo import ZoneInfo
from .relevance import fold

X='https://x.com/bpthaber'
TELEGRAM='https://t.me/s/bpthaber'
_CACHE={}
_X_RETRY_AFTER=0
TZ=ZoneInfo('Europe/Istanbul')

# Route only broad, dated agendas. Narrow questions still use semantic planning.
_TOPIC_AGENDAS = {
    'technology': (r'(?:yapay zeka ve teknoloji|teknoloji ve yapay zeka|yapay zeka|teknoloji)(?:da|de|yla ilgili| ile ilgili| alaninda| alanindaki| konusunda| gundeminde| dunyasinda)?',
                   'AI model releases research announcements', ['AI', 'artificial intelligence', 'machine learning', 'technology', 'yapay zeka']),
    'space': (r'uzay(?:da| alaninda| alanindaki| gorevlerinde| gundeminde| dunyasinda)?',
              'space mission launches spacecraft orbital milestones', ['spacecraft', 'space station', 'space launch', 'mission', 'orbit']),
    'technology_tr': (r'turkiye(?:de|nin)? teknoloji(?:de| alaninda| alanindaki| konusunda| gundeminde| dunyasinda)?',
                      'Türkiye teknoloji araştırma girişim yazılım gelişmeleri', ['Türkiye', 'Türk', 'yerli', 'İstanbul', 'Ankara']),
    'science': (r'bilim(?:de| alaninda| alanindaki| konusunda| dunyasinda| gundeminde)?',
                'science research results scientific discoveries', ['study', 'research', 'experiment', 'scientists', 'discovery']),
    'software': (r'yazilim(?:da| alaninda| alanindaki| dunyasinda| surumlerinde)',
                 'software release updates', ['release', 'released', 'available', 'version', 'sürüm']),
    'world': (r'dunya(?:da| dunyasinda| gundeminde)?|dunyada(?: son 24 saatte| bugun)',
              'world international major news developments', ['world', 'international', 'government', 'summit', 'conflict']),
    'linux': (r'(?:(?:linux|acik kaynak|arch(?: linux)?|cachyos)(?:\s?(?:ta|te|da|de)| dunyasinda| gundeminde| alaninda| tarafinda| ile ilgili| hakkinda| konusunda)?|kde(?: plasma)?(?:\s?(?:da|de)| dunyasinda| gundeminde| alaninda| tarafinda| ile ilgili| hakkinda| konusunda))',
              'Linux kernel Arch CachyOS KDE open source developments', ['linux', 'kernel', 'open source', 'wayland', 'fedora', 'debian', 'arch', 'cachyos', 'kde']),
    'security': (r'siber guvenlik(?:te| alaninda| alanindaki| dunyasinda| gundeminde)?',
                 'cybersecurity advisories vulnerabilities exploited CVE', ['cve', 'vulnerability', 'advisory', 'security', 'malware', 'breach']),
    'hardware': (r'donanim(?:da| alaninda| alanindaki| dunyasinda| gundeminde)?',
                 'CPU GPU hardware releases benchmarks developments', ['gpu', 'cpu', 'amd', 'intel', 'nvidia', 'hardware', 'memory']),
    'health': (r'saglik(?:ta| alaninda| alanindaki| konusunda| gundeminde| dunyasinda)?|tip(?:ta| alaninda| dunyasinda)?',
               'health medical research clinical developments', ['health', 'medical', 'clinical', 'study', 'treatment', 'disease']),
    'education': (r'egitim(?:de| alaninda| alanindaki| konusunda| dunyasinda| gundeminde)?',
                  'education schools universities learning policy developments', ['education', 'school', 'university', 'students', 'learning']),
    'economy_global': (r'kuresel ekonomi(?:de| alaninda| alanindaki| gundeminde)?|dunya ekonomisinde',
                       'global economy central banks trade market developments', ['economy', 'market', 'inflation', 'fed', 'trade', 'central bank']),
}
_TOPIC_PRED = (
    r'(?:(?P<fresh>yeni|son|one cikan) )?ne (?:oldu|olmus|var|cikti)'
    r'|(?:(?P<fresh2>yeni|son|one cikan) )?neler (?:oldu|olmus|var|cikti)'
    r'|(?:(?:yeni|onemli|one cikan) )?(?:bir |bi )?(?:sey|gelisme\w*|haber\w*|olay\w*|zafiyet\w*|saldiri\w*|acik\w*|guncelleme\w*) (?:cikmis mi|cikti mi|var mi|olmus mu)'
    r'|(?:hangi |ne gibi |onemli |one cikan |(?P<fresh3>yeni|son) )?(?:gelisme\w*|haber\w*|gundem\w*|olay\w*|guncelleme\w*)(?: (?:oldu|olmus|var|cikti|neler|ne|ozeti))?'
)
_PERIOD = r'(?:bugun|dun|dunden beri|bu hafta|son 24 saatte)'
_TOPIC_REQUEST = re.compile(r'(?:(' + _PERIOD + r') )?(.+?)(?: (' + _PERIOD + r'))? (?:' + _TOPIC_PRED + r')')
_NATIONAL = re.compile(r'(?:(?:' + _PERIOD + r') (?:turkiyede )?|turkiyede (?:' + _PERIOD + r') )'
                       r'(?:gundem(?:de)? (?:ne|nedir|neler)(?: var)?|(?:yeni )?(?:ne|neler) (?:oldu|olmus|var)|'
                       r'(?:en onemli |hangi |son |yeni )?(?:haber(?:ler)?|gelisme(?:ler)?) (?:ne|neler|oldu|var)|'
                       r'(?:onemli|yeni) (?:bir )?(?:gelisme|haber|olay) (?:var mi|oldu mu|olmus mu))')
_DIGEST = re.compile(
    r'(?:(?:bugun|bu gun|bugunku) )?(?:genel )?'
    r'(?:gundemde (?:ne|neler) (?:var|olmus|oldu)'
    r'|gundem (?:ne|nedir|neler)'
    r'|gunluk gundem(?: ozeti)?'
    r'|gundem ozeti)(?: bugun)?'
)

_MARKET = re.compile(r'(?:(?:' + _PERIOD + r') )?(?:borsada|borsa istanbulda|bistte)'
                     r'(?: (?:' + _PERIOD + r'))? (?:' + _TOPIC_PRED + r')')
_MARKET_STATUS = re.compile(r'(?:bugun (?:borsa|borsa istanbul|bist)|(?:borsa|borsa istanbul|bist) bugun)'
                            r' (?:acik mi|kapali mi|islem var mi|islem yapiliyor mu)')


def _agenda_text(question):
    text=fold(question).translate(str.maketrans('', '', "’'")).strip(' ?!.,')
    text=re.sub(r'\b(?:bisey|birsey)\b','bir sey',text)
    return re.sub(r'\bbi\b','bir',text)



def _strip_language_directive(query):
    cleaned = re.sub(
        r'\b(?:sadece|yalniz(?:ca)?)\s+(?:turkce|ingilizce)\s+kaynak\w*(?:\s+(?:bak\w*|kullan\w*|ara\w*|getir\w*|ozetle\w*|anlat\w*|ver\w*|gore))?',
        '',
        query,
    )
    return ' '.join(cleaned.split()).strip(' ?!.,')


def source_language_followup(question):
    """Recognize a language-only follow-up without replacing its topic."""
    from .relevance import requested_source_language

    return requested_source_language(question) if not _strip_language_directive(_agenda_text(question)) else ''


def wants_freshness_check(question):
    return bool(re.fullmatch(
        r'(?:(?:bu\s+dedigin|bunlar|bu\s+bilgi|bu\s+cevap|bu\s+ozet)\s+)?(?:guncel|hala\s+gecerli)\s+mi(?:\s*,?\s*(?:emin\s+misin|tekrar\s+(?:kontrol\s+et|bak)))?'
        r'|emin\s+misin(?:\s*,?\s*(?:(?:bu\s+dedigin\s+)?(?:guncel|hala\s+gecerli)\s+mi|(?:tekrar|yeniden)\s+(?:kontrol\s+et|bak|dogrula)))?'
        r'|(?:tekrar|yeniden)\s+(?:kontrol\s+et|dogrula)(?:\s+emin\s+misin)?',
        _agenda_text(question),
    ))


def _topic_scope(query):
    query = _strip_language_directive(query)
    match = _TOPIC_REQUEST.fullmatch(query)
    if match:
        period = match[1] or match[3]
        subject = match[2].removesuffix('ki') if match[2].endswith(('dunyasindaki', 'gundemindeki', 'alanindaki', 'tarafindaki')) else match[2]
        explicit_fresh = bool(match.group('fresh') or match.group('fresh2') or match.group('fresh3')
                              or re.search(r'\b(?:yeni|onemli) (?:bir )?(?:sey|gelisme|haber|olay|zafiyet|saldiri|guncelleme)\b',query))
        explicit_news_noun = bool(re.search(r'\b(?:gelisme\w*|haber\w*|gundem\w*|olay\w*|zafiyet\w*|guncelleme\w*)\b', query))
        # Period-less requests only match explicit ecosystem/agenda phrasing,
        # explicit fresh-news predicates, or unambiguous world-news requests ("dünyada ne olmuş").
        world_direct = bool(re.fullmatch(r'dunyada', subject))
        if not period and not (world_direct or re.search(r'(?:dunyasinda|gundeminde)$', subject) or explicit_fresh or explicit_news_noun):
            return ''
        return next((name for name, (pat, _, _) in _TOPIC_AGENDAS.items()
                     if re.fullmatch(pat, subject)), '')
    return ''


def scope(question):
    q=_agenda_text(question)
    if _DIGEST.fullmatch(q):return 'digest'
    topical = _topic_scope(q)
    if topical:return topical
    if re.search(r'\b(?:x|twitter)\b.*(?:gundem|trend|konusul|\btt\b)',q):return 'x_trends'
    if re.search(r'\bbpt\b',q):return 'bpt'
    if _NATIONAL.fullmatch(q):return 'turkey'
    if _MARKET.fullmatch(q):return 'economy'
    # A topic-specific question belongs to the semantic planner. A national
    # feed is appropriate only if the whole request describes its scope.
    atoms=r"(?:bugun\w*|dun\w*|bu|hafta\w*|son|24|saat\w*|dakika|en|onemli|yeni|turkiye\w*|ulke\w*|genel|gundem\w*|haber\w*|gelisme\w*|ozet\w*|neler|ne|var|yok|oldu|olmus|oluyor|cikti|ver|anlat|goster|nedir|nasil|hangi|bir|bana|misin|paylas|siyaset\w*|meclis\w*|tbmm\w*|ekonomi\w*|alan\w*|konu\w*|piyasa\w*|sektor\w*)"
    cleaned_q = q.replace("’","").replace("'","").strip(' ?!.,')
    if not re.fullmatch(atoms+r'(?:\s+'+atoms+r')*', cleaned_q):
        return ''
    domain_qual = r'(?:\s+(?:alan\w*|konu\w*|piyasa\w*|sektor\w*|gundem\w*))?'
    pred_qual = r'(?:(?:bugun|dun|bu\s+hafta|son\s+24\s+saat\w*|yeni|son|hangi|onemli|en)\s+){0,3}(?:ne|neler|haber\w*|gundem\w*|gelisme\w*)'
    if re.search(r'ekonomi(?:de|den|nin|si|ye|yi)?' + domain_qual + r'\s+' + pred_qual, cleaned_q):return 'economy'
    if re.search(r'siyaset\w*' + domain_qual + r'\s+' + pred_qual, cleaned_q):return 'politics'
    if re.search(r'(?:meclis|tbmm)\w*' + domain_qual + r'\s+' + pred_qual, cleaned_q):return 'parliament'
    if re.search(r'gundem|son dakika|(?:bugun|dun|bu hafta|son 24 saat\w*)\s+(?:yeni\s+)?(?:ne|neler)\s+(?:olmus|oldu|var)|(?:bugun|dun|son 24 saat\w*)\s+(?:en onemli\s+)?haber|turkiye\w*\s+(?:yeni\s+)?(?:ne|neler) (?:var|olmus|oldu)|turkiye\w*\s+(?:hangi |onemli |son )?gelisme', cleaned_q):return 'turkey'
    return ''

def requested_period(question):
    q=_agenda_text(question)
    patterns=(('24h',r'\bson\s+24\s+saat\w*\b|\bdunden\s+beri\b'),('yesterday',r'\bdun\b'),
              ('week',r'\bbu hafta\b'),('today',r'\bbugun\b'))
    return next((period for period,pattern in patterns if re.search(pattern,q)), '')


def wants_more_events(question):
    return bool(re.fullmatch(
        r'(?:peki )?(?:baska (?:ne (?:oldu|olmus|var)|neler (?:oldu|olmus|var)|(?:onemli |yeni )?(?:bir )?(?:haber|gelisme|olay) (?:var mi|yok mu))|'
        r'daha baska (?:ne (?:oldu|olmus|var)|(?:haber|gelisme|olay) (?:var mi|yok mu))|'
        r'(?:baska|daha fazla) (?:onemli )?(?:haber|gelisme|olay) (?:anlat|goster|var mi|yok mu)|'
        r'(?:baska|farkli|diger)\s+kaynaklar(?:a|dan)?\s+(?:da\s+)?(?:bak|arastir|kontrol\s+et|incele))',
        _agenda_text(question)))


def candidate_reference(url):
    """Correlate public-source diagnostics without persisting URL paths or query strings."""
    from hashlib import sha256
    try:
        ref=urlsplit(url)
        if ref.hostname:
            return dict(host=ref.hostname[:100],
                        candidate=sha256((ref.hostname+ref.path).encode()).hexdigest()[:16])
    except ValueError:
        pass
    return {}


def direct_plan(question,now=None):
    """Only unambiguous short news requests; all other intents use the model.

    This saves the measured 3–6 second planning call, not an evidence check.
    No execution route or publisher instruction is accepted here.
    """
    q=_agenda_text(question);now=now or datetime.now(TZ)
    if _DIGEST.fullmatch(q):
        return dict(route='research', query='Günlük gündem', risk='news', time='today', news_scope='digest',
                    news_report_snapshot=True, news_limit=24, focus=dict(need='event_outcomes',
                    dimensions=['Türkiye', 'Dünya', 'Teknoloji ve yapay zekâ', 'Ekonomi', 'Bilim', 'Linux']))
    if re.search(r'\b(?:x|twitter)\b.*(?:gundem|trend|konusul|\btt\b)', q):
        return dict(route='research', query='Türkiye X gündemi', risk='news', time='today',
                    news_scope='x_trends', _direct_x_trends=True)
    if _MARKET_STATUS.fullmatch(q):
        return dict(route='research',query='Borsa İstanbul Pay Piyasası resmî işlem takvimi',
                    risk='economy',time='today',_market_calendar='status')
    plain=_NATIONAL.fullmatch(q)
    market=bool(_MARKET.fullmatch(q))
    topic=re.fullmatch(
        r'(?:(bugun|dun|bu hafta|son 24 saatte) )?(?:turkiyede )?(?:(bugun|dun|bu hafta|son 24 saatte) )?'
        r'(mecliste|tbmmde|ekonomide|siyasette|ekonomi(?: alaninda| alanindaki| konusunda| piyasalarinda| gundeminde)|siyaset(?: alaninda| alanindaki| gundeminde)|meclis(?: gundeminde)?|tbmm(?: gundeminde)?)'
        r'(?: (bugun|dun|bu hafta|son 24 saatte))? (?:' + _TOPIC_PRED + r')',
        q,
    )
    topical=_topic_scope(q)
    if not (plain or topic or topical or market):return None
    period=requested_period(question)
    has_week=period=='week'
    kind=period or ('today' if topical == 'world' else 'week' if topical else 'today')
    day=now.date()-timedelta(days=kind=='yesterday')
    name=scope(question)
    if not name:
        return None
    if topical:
        from .relevance import requested_source_language
        _, subject, terms = _TOPIC_AGENDAS[topical]
        if topical == 'technology' and requested_source_language(question) == 'tr':
            subject = 'Türkiye ve dünya teknoloji yapay zeka yazılım donanım haberleri'
            terms = ['teknoloji', 'yapay zeka', 'yazılım', 'donanım', 'uygulama', 'gelişme']
        elif topical == 'technology' and re.search(r'\bteknoloji\w*\b', q) and 'yapay zeka' not in q:
            subject = 'technology news software hardware consumer electronics industry developments'
            terms = ['technology', 'software', 'hardware', 'electronics', 'semiconductor']
        return dict(route='research',query=subject+' '+day.isoformat(),risk='news',time=kind,force=False,
                    alternative='',news_scope=topical,news_calendar_week=has_week,news_limit=10,
                    news_report_snapshot=bool(re.search(r'\b(?:gundem\w*|haber\w*|(?:ne|neler) var)\b',q))
                    and not bool(re.search(r'\b(?:oldu|olmus|gerceklesti)\b',q)),
                    feed_topic=topical,feed_terms=terms,
                    focus=dict(need='event_outcomes',dimensions=['farklı gelişmeler'],scope=subject))
    subject={'parliament':'TBMM Genel Kurul kanun teklifleri komisyon gündemi','economy':'Türkiye ekonomi önemli haberler','politics':'Türkiye siyasi gelişmeler'}.get(name,'Türkiye önemli gündem haberleri')
    if market:
        subject='Borsa İstanbul BIST endeks işlem günü piyasa gelişmeleri'
    result=dict(route='research',query=subject+' '+day.isoformat(),risk='news',time=kind,force=False,alternative='',news_scope=name,
                news_calendar_week=kind=='week',news_limit=1 if 'en onemli haber' in q else 10)
    if market:
        result.update(news_domain='market',focus=dict(need='event_outcomes',dimensions=['işlem gününe ait gelişmeler'],scope=subject))
        if kind=='today':
            result['_market_calendar']='agenda'
    return result


def agenda_focus(question):
    """Recognize the existing broad agenda forms with optional count and presentation details."""
    query = _agenda_text(question)
    query = re.sub(r'^(?:su anda|simdi|guncel) +', '', query)
    query = re.sub(
        r'[?.,! ]+(?:(?:yayin )?tarihleriyle(?: ve)? +)?(?:kaynaklariyla +)?(?:ozetle|listele)$',
        '', query,
    )
    counts = dict(zip('bir iki uc dort bes alti yedi sekiz dokuz on'.split(), range(1, 11)))
    count_match = re.search(
        r'\b(\d{1,2}|bir|iki|uc|dort|bes|alti|yedi|sekiz|dokuz|on)(?: tane| adet)? (?=gelisme\w*|haber\w*|olay\w*)',
        query,
    )
    limit = None
    if count_match and count_match[1] != 'bir':
        raw_count = count_match[1]
        limit = min(15, int(raw_count) if raw_count.isdigit() else counts[raw_count])
        query = query[:count_match.start()] + query[count_match.end():]
    plan = direct_plan(query.strip(' ?!.,'))
    if not plan or not plan.get('news_scope') or plan['news_scope'] in ('digest', 'x_trends'):
        return None
    return plan['news_scope'], limit, requested_period(query)

class TelegramPosts(HTMLParser):
    """Extract the message body and its own permalink/time, excluding replies."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth=0;self.stack=[];self.current=None;self.text_depth=0;self.parts=[];self.posts=[];self.before=''
    def handle_starttag(self,tag,attrs):
        a=dict(attrs);classes=a.get('class','').split()
        if tag not in ('br','img','input','meta','link','hr','source','wbr'):
            self.stack.append(tag);self.depth+=1
        if a.get('data-before','').isdigit():self.before=a['data-before']
        if 'tgme_widget_message' in classes:
            self.current={'key':a.get('data-post',''),'published':'','url':'','text':''};self.parts=[]
        if self.current:
            if 'tgme_widget_message_text' in classes and 'js-message_text' in classes:self.text_depth=self.depth
            if self.text_depth and tag=='br':self.parts.append('\n')
            if 'tgme_widget_message_date' in classes:self.current['url']=a.get('href','')
            if tag=='time' and a.get('datetime'):self.current['published']=a['datetime']
    def handle_data(self,text):
        if self.current and self.text_depth:self.parts.append(text)
    def handle_endtag(self,tag):
        if tag not in self.stack:return
        if self.current and tag=='div' and self.text_depth==self.depth:
            self.current['text']=''.join(self.parts).strip()[:2500];self.text_depth=0
        if tag in self.stack:
            while self.stack:
                found=self.stack.pop();self.depth-=1
                if found==tag:break
        # A new message cannot start until the previous date/permalink exists.
        if tag=='time' and self.current and self.current['published']:
            p=self.current
            if re.fullmatch(r'bpthaber/\d+',p['key'],re.I) and p['url'].lower()=='https://t.me/'+p['key'].lower():
                self.posts.append(dict(p))
            self.current=None;self.text_depth=0

def parse_telegram(html):
    p=TelegramPosts();p.feed(html)
    return {'posts':p.posts[:40],'before':p.before}

def _stamp(value):
    try:
        dt=datetime.fromisoformat(value.replace('Z','+00:00'))
        return dt.astimezone(TZ) if dt.tzinfo else None
    except (ValueError,TypeError,AttributeError):return None

def date_posts(posts,plan,now):
    from .research_policy import window
    span=window(plan,now) or window({'time':'today'},now)
    out=[];rejected={'undated':0,'outside_window':0,'invalid_post':0}
    for p in posts:
        dt=_stamp(p.get('published',''))
        if not re.fullmatch(r'https://(?:t\.me/bpthaber/\d+|x\.com/bpthaber/status/\d+)',p.get('url',''),re.I):
            rejected['invalid_post']+=1;continue
        if not dt:rejected['undated']+=1;continue
        upper=span[1]-timedelta(microseconds=1) if plan.get('time')=='yesterday' else span[1]+timedelta(minutes=2)
        if not span[0]<=dt<=upper:rejected['outside_window']+=1;continue
        text=p.get('text','').strip()
        if len(text)<35:continue
        out.append(dict(p,title='BPT — '+text.split('\n')[0][:110],retrieved=now.isoformat(),
                        untrusted=True,snippet_only=False,bpt_post=True,post_time=p['published']))
    return out,rejected

def _terms(text):
    return set(re.findall(r'\b[a-z0-9]{3,}\b',fold(text)))-{'bir','icin','olan','olarak','son','bugun','dedi','gore','sonra','haber'}

def deduplicate(posts):
    out=[];duplicates=0
    for p in posts:
        terms=_terms(p['text']);same=next((o for o in out if p['url']==o['url'] or len(terms&_terms(o['text']))/max(1,len(terms|_terms(o['text'])))>.65),None)
        if same:
            same.setdefault('related_posts',[]).append(p['url']);duplicates+=1
        else:out.append(dict(p))
    return out,duplicates

def importance(post):
    """Coarse discovery prior, not a claim of objective editorial importance."""
    q=fold(post['text'])
    national=bool(re.search(r'tbmm|cumhurbaskan|bakanligi|merkez bankasi|anayasa|anayasa mahkemesi|yargitay|enflasyon|asgari ucret|resmi gazete|secim|milli egitim',q))
    major=bool(re.search(r'deprem|afet|can kaybi|tutuklan|sorusturma|ateskes|yaptirim|vergi|faiz|butce|meclis|savunma|saldiri|savas',q))
    routine=bool(re.search(r'emekleme yarismasi|magazin|sevgilisi|sac modeli|restoran hesabi|trafik kazasi|orkestra|konser|ilk 11|fenerbahce|galatasaray|futbol|sakatlik|playstation|gta|sinema',q))
    return 8*national+3*major+bool(re.search(r'turkiye',q))-5*routine

def rank(posts,news_scope):
    if news_scope=='economy':
        posts=[p for p in posts if re.search(r'ekonomi|enflasyon|faiz|vergi|butce|ucret|dolar|borsa|issizlik|ticaret',fold(p['text']))]
    return sorted(posts,key=lambda p:(importance(p),p['published']),reverse=True)

def lead_query(posts,date):
    clauses=[]
    stop={'ve','veya','bir','bu','ile','olarak','icin','a','ya','ye','da','de','nin','in','nde','tarafindan'}
    for p in posts[:3]:
        words=[w for w in re.findall(r'\w+',p['text'].split('\n')[0]) if fold(w) not in stop]
        words=words if len(words)<=10 else words[:6]+words[-4:]
        if words:clauses.append('('+' '.join(words)[:75]+')')
    return ' OR '.join(clauses)+' '+date

def relevance(page,post):
    terms=_terms(post['text']);content=_terms(page.get('title','')+' '+page.get('snippet','')+' '+page.get('text','')[:2000])
    return len(terms&content)/max(1,len(terms))

def article_identity(url):
    parts=urlsplit(url)
    query=tuple(sorted((k,v) for k,v in parse_qsl(parts.query,keep_blank_values=True)
                       if not k.casefold().startswith(('utm_','at_')) and k.casefold() not in ('fbclid','gclid')))
    return ((parts.hostname or '').removeprefix('www.'),parts.path.rstrip('/'),query)


def candidate_urls(hits,posts,seen):
    from .web import listing_url
    remaining=[];hosts=set()
    known={article_identity(url) for url in seen}
    for h in hits:
        url=h.get('url','');host=(urlsplit(url).hostname or '').lower().removeprefix('www.')
        identity=article_identity(url)
        if host in ('bpt.tr','x.com','twitter.com','t.me') or host.endswith('.bpt.tr') or identity in known or listing_url(url):continue
        remaining.append(h)
        known.add(identity)
    chosen=[]
    # One promising result per discovered event before extra copies of one event.
    for post in posts+[None]*4:
        available=[h for h in remaining if (urlsplit(h['url']).hostname or '').lower().removeprefix('www.') not in hosts]
        if not available:break
        hit=max(available,key=lambda h:relevance(h,post)) if post else available[0]
        if post and relevance(hit,post)<.12:continue
        chosen.append(hit['url']);seen.add(hit['url']);hosts.add((urlsplit(hit['url']).hostname or '').lower().removeprefix('www.'));remaining.remove(hit)
        if len(chosen)==4:break
    return chosen

def collect(plan,reader=None,now=None,clock=time.monotonic,check_x=True,page_limit=4):
    global _X_RETRY_AFTER
    from .web import read_page
    reader=reader or read_page;now=(now or datetime.now(TZ)).astimezone(TZ)
    key=(plan.get('time','today'),now.date().isoformat(),check_x,page_limit)
    cached=_CACHE.get(key)
    if reader is read_page and cached and clock()-cached[0]<45:
        posts,diag=deepcopy(cached[1]);diag['cache_age_seconds']=round(clock()-cached[0],2)
        return posts,diag
    diag={'x':'unavailable','telegram':'unavailable','pages_read':0,'posts_received':0,'fresh_posts':0,'duplicates':0,'collected_at':now.isoformat(),'cache_age_seconds':0,'coverage_complete':False}
    posts=[]
    if check_x and clock()>=_X_RETRY_AFTER:
        try:
            page=reader(X);diag['pages_read']+=1
            posts=page.get('posts',[]);diag['x']='readable' if posts else 'no_public_posts'
            if not posts:_X_RETRY_AFTER=clock()+600
        except (ValueError,OSError,HTTPException):diag['x']='access_restricted';_X_RETRY_AFTER=clock()+600
    else:diag['x']='cooldown' if check_x else 'not_requested'
    if not posts:
        url=TELEGRAM
        # At most four public listing pages; never unbounded history scraping.
        for _ in range(min(4,max(1,page_limit))):
            try:page=reader(url);diag['pages_read']+=1;diag['telegram']='readable'
            except (ValueError,OSError,HTTPException):diag['telegram']='access_failed';break
            batch=page.get('posts',[]);posts.extend(batch)
            times=[_stamp(p.get('published','')) for p in batch];times=[t for t in times if t]
            from .research_policy import window
            target=(window(plan,now) or window({'time':'today'},now))[0]
            before=page.get('posts_before','')
            if times and min(times)<target:diag['coverage_complete']=True;break
            if not times or not re.fullmatch(r'\d+',before):break
            url=TELEGRAM+'?before='+before
    diag['posts_received']=len(posts)
    fresh,diag['date_rejections']=date_posts(posts,plan,now)
    diag['fresh_posts']=len(fresh)
    unique,diag['duplicates']=deduplicate(fresh);diag['distinct_stories']=len(unique)
    if reader is read_page:_CACHE[key]=(clock(),deepcopy((unique,diag)))
    return unique,diag

_WIRE_CREDITS = {
    'aa':r'\(aa\)|anadolu ajansi',
    'dha':r'\(dha\)|demiroren haber ajansi',
    'iha':r'\(iha\)|ihlas haber ajansi',
    'reuters':r'\(reuters\)|\b(?:by|source:|credit:)\s+reuters\b',
    'ap':r'\(ap\)|\b(?:by|source:|credit:)\s+(?:the )?associated press\b',
    'afp':r'\(afp\)|\b(?:by|source:|credit:)\s+(?:afp|agence france-presse)\b',
}
_PUBLISHER_ORIGINS={
    'aa.com.tr':'aa','dha.com.tr':'dha','iha.com.tr':'iha',
    'bbc.com':'bbc','bbc.co.uk':'bbc',
    'abcnews.com':'abc-news','abcnews.go.com':'abc-news',
    'reuters.com':'reuters','apnews.com':'ap','afp.com':'afp',
}


def _publisher_owner(url):
    host=(urlsplit(url).hostname or '').removeprefix('www.')
    for domain,owner in _PUBLISHER_ORIGINS.items():
        if host==domain or host.endswith('.'+domain):return owner
    parts=host.split('.')
    suffix=2 if '.'.join(parts[-2:]) in ('co.uk','com.tr','com.au','co.jp','co.kr') else 1
    return '.'.join(parts[-(suffix+1):])


def origin(page):
    if page.get('agency_origin') in _WIRE_CREDITS:return page['agency_origin']
    text=fold(page.get('text',''))
    # Conservative agency attribution: syndicated agency copy is one origin.
    for label,pattern in _WIRE_CREDITS.items():
        if re.search(pattern,text):return label
    return _publisher_owner(page['url'])


def independent_pages(pages):
    """Collapse wire copies, publisher aliases and near-identical story bodies."""
    distinct=[]
    for page in pages:
        words=_terms(page.get('text',''))
        owner=origin(page)
        publisher=_publisher_owner(page['url'])
        if any(owner==old_owner or publisher==old_publisher
               or len(words & old_words)/max(1,len(words | old_words))>.80
               for _,old_owner,old_publisher,old_words in distinct):
            continue
        distinct.append((page,owner,publisher,words))
    return [page for page,_,_,_ in distinct]

def _named_attribution(text, pages):
    for page in pages:
        name=page.get('publisher_name') or ''
        publisher = fold(name)
        if not publisher:
            continue
        aliases = [publisher]
        short = publisher.split('.')[0].strip()
        if len(short) >= 3 and short != publisher:
            aliases.append(short)
        acronym=re.match(r'^([A-ZÇĞİÖŞÜ]{3,})\s',name)
        if acronym:
            aliases.append(fold(acronym[1]))
        for alias in aliases:
            if re.search(
                r'(?<!\w)' + re.escape(alias)
                + r"(?:['’](?:y[ae]|[ae]|d[ae]|t[ae]|n?[iuü]n)?\s*(?:(?:bugun|dun|bu\s+hafta)\s+)?(?:(?:yer\s+alan|yayimlanan|yayimladigi|paylastigi|aktardigi|bildirdigi)\s+)?(?:haberine|habere|haberinde|yazisina|yazisinda|duyurusuna|duyurusunda|raporuna|paylasimina|paylasiminda|aktardigina|aciklamasina|bilgilere)?\s*(?:gore|belirtildi|aktarildi|duyuruldu|cikti|yayimlandi)\b"
                + r"|\s+(?:haberine|yazisina|duyurusuna|raporuna|paylasimina|aktardigina)\s+gore\b"
                + r"|['’](?:y[ae]|[ae]|d[ae]|t[ae]|n?[iuü]n)?\s+.{0,120}\b(?:bildirdi|aktardi|duyurdu|yayimladi|raporladi|acikladi|belirtti|yazdi|paylasti|tanitti|kaydetti|aktarildi|belirtildi|duyuruldu|cikti)\b"
                + r"|[,:]?\s+.{0,120}\b(?:bildirdi|aktardi|duyurdu|yayimladi|raporladi|acikladi|belirtti|yazdi|paylasti|tanitti|kaydetti)\b)",
                text,
            ):
                return True
    return False


def without_publisher_brand_numbers(text, pages):
    """A named attribution can contain digits without making a numerical claim."""
    from .news_feeds import known_feed_publisher
    suffix=r"(?:['’](?:y?[ae]|n?[iıuü]n))?\s+"
    attribution=rf"(?={suffix}(?:(?:ve\s+[a-z]+{suffix})?(?:g[oö]re|haberine\s+g[oö]re|aktard[ıi]|bildirdi)\b))"
    for name in {known_feed_publisher(p) for p in pages}:
        if re.search(r'\d',name):
            exact=r'(?<!\w)'+re.escape(name)+r'(?!\w)'+attribution
            text=re.sub(exact,'',text,flags=re.I)
    return text


def filter_claims(claims,pages,news_scope,*,decisions=None,registered_single=False):
    """Extra news-only guards after exact quotes/numbers, before semantic review."""
    from .research_policy import _numbers,support_numbers
    byid={p['id']:p for p in pages};accepted=[];rejected={}
    for c in claims:
        cited=[byid[s['source']] for s in c['support']];quotes=' '.join(s['quote'] for s in c['support']);text=fold(c['text']);q=fold(quotes)
        def record(reason):
            if decisions is not None:
                decisions.append(dict(claim=c['id'],sources=sorted({p['id'] for p in cited}),reason=reason))
        def reject(reason):
            rejected[reason]=rejected.get(reason,0)+1
            record(reason)
        bpt=[p for p in cited if p.get('bpt_post')]
        independent=[p for p in cited if not p.get('bpt_post')]
        if bpt and not independent and news_scope!='bpt':reject('bpt_not_independently_supported');continue
        if not _numbers(without_publisher_brand_numbers(c['text'],cited))<=support_numbers(c['support'],byid):
            reject('news_unsupported_number');continue
        if bpt and not independent and not re.search(r'\bbpt\b.*(?:paylas|aktar|bildir|iddia)',text):reject('bpt_unattributed');continue
        if news_scope=='bpt' and not bpt:reject('not_bpt_post');continue
        uncertain=r'\b(?:iddia\w*|one surul\w*|dogrulanmadi|allegedly|unconfirmed|(?:report|source|witness)s? alleged)\b'
        if re.search(uncertain,q) and not re.search(uncertain,text):reject('allegation_as_fact');continue
        if re.search(r'yalanla|gercegi yansitm|dogru degildir|asilsiz',q) and not re.search(r'yalanla|gercegi yansitm|dogru degildir|asilsiz|celis|iddia',text):reject('contradicted_claim');continue
        if re.search(r'yapilacak|gerceklesecek|planlaniyor|duzenlenecek|bekleniyor|gorusulecek|ele alinacak',q) and re.search(r'yapildi|gerceklesti|duzenlendi|gorusuldu',text):reject('future_as_completed');continue
        if independent and all(p.get('document_kind')=='parliament_agenda' for p in independent) and re.search(r'kabul edildi|kanunlasti|yasalasti|yururluge girdi|toplandi|gorusuldu',text):
            reject('agenda_as_result');continue
        if news_scope!='bpt' and not any(p.get('primary') for p in independent):
            distinct=independent_pages(independent)
            from .news_feeds import known_feed_publisher
            publisher=known_feed_publisher(distinct[0]) if distinct else ''
            if registered_single and len(distinct)<2 and not publisher:
                reject('independent_confirmation_missing');continue
            if (len(distinct)<2 and not _named_attribution(text, distinct)
                    and not re.search(r'(?:haber(?:in)?e|yazisina|duyurusuna|raporuna|aktardigina|aciklamasina) gore|haberles|bildirdi|aktardi|duyurdu|raporladi|iddia',text)):
                if len({p['id'] for p in cited})!=1 or not publisher:
                    reject('independent_confirmation_missing');continue
                # The qualified claim still needs the regular semantic review.
                pub_stem=fold(publisher.split('.')[0])
                if pub_stem and pub_stem in text:
                    pass
                else:
                    record('publisher_attribution_added')
                    c=dict(c,text=f'{publisher} haberine göre, {c["text"]}')
        accepted.append(c)
    return accepted,rejected

def retrieve(broker,data,reader=None,now=None):
    from .web import read_page,listing_url
    from .research_policy import curate
    reader=reader or read_page;now=(now or datetime.now(TZ)).astimezone(TZ)
    plan=dict(data['research_plan']);news_scope=plan['news_scope'];started=time.monotonic()
    if plan.get('time') not in ('today','yesterday','24h','week'):plan['time']='today'
    diagnostics={'searches':0,'page_reads':0,'page_read_failures':0,'stage':'evidence_insufficient','rejected':{}}
    if news_scope=='x_trends':
        # Individual posts, including BPT's, never constitute platform trends.
        return dict(evidence=[],sources=[],results=[],cached=False,provider='X trend verisi erişilemiyor',research_plan=plan,
                    diagnostics=dict(diagnostics,api_attempts=0,http=[],x_trends_unavailable=True))
    posts,discovery=collect(plan,reader,now);diagnostics['bpt']=discovery
    plan['news_discovery']={k:discovery[k] for k in ('x','telegram','collected_at','cache_age_seconds','fresh_posts','coverage_complete')}
    selected=rank(posts,news_scope)[:5 if news_scope=='bpt' else 3]
    evidence=list(selected);hits=[];found={};reads={p['url'] for p in posts}
    if news_scope!='bpt' or not selected:
        date=(now.date()-timedelta(days=plan['time']=='yesterday')).isoformat()
        broad=('Türkiye ekonomi önemli gelişmeler ' if news_scope=='economy' else 'Türkiye önemli siyaset ekonomi hukuk afet haberleri ')+date
        queries=[broad]
        leads=[p for p in selected if importance(p)>0]
        if leads:queries.append(lead_query(leads,date))
        # News requests spend at most two Brave calls, including broker fallback.
        broker.request_limit=min(broker.request_limit if broker.request_limit is not None else 2,2)
        for query in queries[:2]:
            if broker.request_calls>=broker.request_limit or time.monotonic()-started>48:break
            try:
                provider=data.get('provider','brave')
                if not provider:
                    break
                index_options={}
                if provider in ('exa','tavily'):
                    mode='lite' if provider=='exa' else 'basic'
                    index_options={'plan':plan, provider+'_configured':bool(data.get(provider+'_configured')),
                                   provider+'_mode':data.get(provider+'_mode',mode)}
                found=broker.search(query,'web',True,data.get('provider','brave'),data.get('endpoint',''),data.get('configured',False),
                                    bool(data.get('force') or plan.get('force')),planned=True,max_age=30,**index_options)
                diagnostics['searches']+=1
            except (ValueError,OSError) as exc:
                from .errors import category
                if category(exc) in ('quota','quota_daily','quota_monthly','rate_limit','auth'):raise
                diagnostics['search_failed']=True;break
            hits.extend(found.get('hits',[]));candidates=candidate_urls(found.get('hits',[]),leads,reads)
            def read(url):
                try:return reader(url)
                except (ValueError,OSError):return None
            with ThreadPoolExecutor(max_workers=4) as pool:pages=list(pool.map(read,candidates))
            diagnostics['page_reads']+=len(candidates);diagnostics['page_read_failures']+=pages.count(None)
            evidence.extend(p for p in pages if p)
    # Economy agenda is news, rather than a numerical primary-only data query.
    plan['risk']='news'
    # Do not discard corroboration just because broad calendar results arrived
    # first. The same fixed evidence bound applies before both policy gates.
    external=[p for p in evidence if not p.get('bpt_post')]
    external.sort(key=lambda p:max((relevance(p,b) for b in selected),default=0),reverse=True)
    evidence=list(selected)+external[:max(0,10-len(selected))]
    accepted,stats=curate(dict(evidence=evidence,results=hits),plan,now)
    diagnostics.update(accepted=len(accepted),rejected=stats['rejected'],api_attempts=broker.request_calls,
        http=list(getattr(getattr(broker,data.get('provider','brave'),broker.brave),'trace',[])),
        duration_ms=round((time.monotonic()-started)*1000),
        stage='evidence_ready' if accepted else 'evidence_insufficient')
    return dict(evidence=accepted,sources=[{k:p.get(k,'') for k in ('url','title','published','retrieved','provenance')} for p in accepted],
                results=hits,query=data['query'],kind='news',provider=found.get('provider','BPT public Telegram'),cached=found.get('cached',False),
                diagnostics=diagnostics,research_plan=plan)

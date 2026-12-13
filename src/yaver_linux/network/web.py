"""General, operator-authorized SearXNG search and read-only public-page extraction."""
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import importlib.util
import json
import ipaddress
import http.client
import re
import ssl
import time
import zlib
from urllib import robotparser
from urllib.parse import urlsplit, urlunsplit, urlencode, urljoin, parse_qsl
from .services import PinnedHTTPS
from ..time_format import TURKEY_TZ

MAX_BYTES=2_000_000
from threading import Lock
from weakref import WeakValueDictionary

_LAST_ACCESS={}
_HOST_LOCKS=WeakValueDictionary()
_HOST_LOCKS_GUARD=Lock()
_ROBOTS_CACHE={}
_ROBOTS_CACHE_LOCK=Lock()
_HIDDEN_TAGS=('script','style','noscript','iframe','form','nav','footer','button','svg')
_HIDDEN_DATE_TAGS=('nav','aside','footer')


_EN_MONTHS = {
    'jan': 1, 'january': 1,
    'feb': 2, 'february': 2,
    'mar': 3, 'march': 3,
    'apr': 4, 'april': 4,
    'may': 5,
    'jun': 6, 'june': 6,
    'jul': 7, 'july': 7,
    'aug': 8, 'august': 8,
    'sep': 9, 'sept': 9, 'september': 9,
    'oct': 10, 'october': 10,
    'nov': 11, 'november': 11,
    'dec': 12, 'december': 12,
}


def _parse_date(value):
    text = str(value or '').strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
        return parsed.date()
    except (ValueError, TypeError):
        pass
    try:
        parsed = parsedate_to_datetime(text)
        if parsed is not None:
            return parsed.date()
    except (ValueError, TypeError, IndexError):
        pass
    cleaned = re.sub(r'\s*\([^)]*\)\s*$', '', text).strip()
    cleaned = re.sub(r'\bGMT\s*([+-]\d{4})\b', r'\1', cleaned)
    # Locale-independent English date parsing (Qt/Linux sets LC_TIME=tr_TR.UTF-8 where strptime %B/%b fails on English months!)
    m_dmy = re.fullmatch(r'(\d{1,2})\s+([A-Za-z]+)\.?\s+(20\d\d)', cleaned)
    if m_dmy and m_dmy.group(2).lower() in _EN_MONTHS:
        try:
            return datetime(int(m_dmy.group(3)), _EN_MONTHS[m_dmy.group(2).lower()], int(m_dmy.group(1))).date()
        except ValueError:
            pass
    m_mdy = re.fullmatch(r'([A-Za-z]+)\.?\s+(\d{1,2}),?\s+(20\d\d)', cleaned)
    if m_mdy and m_mdy.group(1).lower() in _EN_MONTHS:
        try:
            return datetime(int(m_mdy.group(3)), _EN_MONTHS[m_mdy.group(1).lower()], int(m_mdy.group(2))).date()
        except ValueError:
            pass
    for fmt in ('%a %b %d %Y %H:%M:%S %z', '%a %b %d %Y %H:%M:%S GMT', '%a %b %d %Y %H:%M:%S',
                '%a %b %d %Y', '%Y-%m-%d', '%B %d, %Y', '%b %d, %Y', '%d %B %Y', '%d %b %Y'):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def publication_date(value):
    """Accept explicit ISO/RFC/JS publication dates; never substitute an access date."""
    text = str(value or '').strip()
    parsed = _parse_date(text)
    if parsed is None or parsed > datetime.now(TURKEY_TZ).date():
        return ''
    try:
        datetime.fromisoformat(text.replace('Z', '+00:00'))
        return text[:80]
    except (ValueError, TypeError):
        return parsed.isoformat()


def page_publication(page, hit):
    """Preserve an explicit lead date after an article has been read."""
    page_date = publication_date(page.get('published'))
    if page_date:
        return page_date, 'page_read'
    if page.get('published') or page.get('modified'):
        return '', ''
    hit_date = publication_date(hit.get('published'))
    source = hit.get('published_source') or 'provider_metadata'
    if not hit_date or source not in ('provider_metadata', 'provider_relative'):
        return '', ''
    if source == 'provider_relative' and not any(
        hit_date[:10] in str(field) for field in (page.get('url'), page.get('title'), str(page.get('text') or '')[:1200])
    ):
        return '', ''
    return hit_date, source


def listing_url(url):
    parts = [part.casefold() for part in urlsplit(url).path.split('/') if part]
    sections = {'tr','en','news','newsroom','haber','haberler','gundem','gündem','dunya','dünya',
                'teknoloji','ekonomi','son-dakika','son-dakika-haberleri','guncel-haberler',
                'tum-haberler','flash-haberler','category','kategori','tag','etiket','index.html'}
    return not parts or all(part in sections or part.isdigit() for part in parts) or parts[-1] in sections


def safe_url(url, endpoint=False):
    try:
        if not isinstance(url,str): raise ValueError
        p=urlsplit(url.strip())
        if p.scheme!='https' or not p.hostname or p.username or p.password or p.port not in (None,443): raise ValueError
        host=p.hostname.encode('idna').decode()
        try: ipaddress.ip_address(host)
        except ValueError: pass
        else: raise ValueError
        if host in ('localhost',) or '.' not in host or any(ord(c)<33 for c in url): raise ValueError
        if any(re.search(r'(?i)token|api[_-]?key|password|authorization|signature|secret',key) for key,_ in parse_qsl(p.query)): raise ValueError
        if endpoint and (p.query or p.fragment): raise ValueError
        return urlunsplit(('https',host,p.path or '/',p.query,''))
    except (ValueError,UnicodeError):
        raise ValueError('Yalnızca kimlik bilgisi içermeyen, genel HTTPS sayfaları destekleniyor.') from None


def _valid_validator(value):
    return isinstance(value,str) and 0<len(value)<=512 and all(32<=ord(c)<127 for c in value)


def request(url, limit=MAX_BYTES, accept='text/html,application/json,text/plain', timeout=6, *, allow_partial=False,
            validators=None):
    p=urlsplit(safe_url(url))
    connection=PinnedHTTPS(p.hostname,timeout=timeout,context=ssl.create_default_context())
    try:
        headers = {
            'User-Agent':'YaverLinux/0.3 (user initiated read-only research)',
            'Accept':accept, 'Accept-Encoding':'identity'}
        for key in ('If-None-Match', 'If-Modified-Since'):
            value = (validators or {}).get(key, '')
            if _valid_validator(value):
                headers[key] = value
        from urllib.parse import quote as _url_quote
        req_path = _url_quote(p.path or '/', safe="/:@!$&'()*+,;=-._~%")
        req_query = _url_quote(p.query, safe="=/:@!$&'()*+,;-._~%?") if p.query else ''
        connection.request('GET', req_path + ('?' + req_query if req_query else ''), headers=headers)
        response=connection.getresponse()
        headers=dict((k.lower(),v) for k,v in response.getheaders())
        content_type=headers.get('content-type','').lower()
        can_partial=bool(allow_partial and 'text/html' in content_type)
        data=response.read(limit+1)
        truncated=False
        if len(data)>limit:
            if not can_partial:
                raise ValueError('Web sayfası boyut sınırını aştı.')
            data=data[:limit]
            truncated=True
        encoding=str(response.getheader('Content-Encoding','identity') or 'identity').strip().lower()
        if encoding=='gzip':
            try:
                decompressor=zlib.decompressobj(16+zlib.MAX_WBITS)
                data=decompressor.decompress(data,limit+1)
                if decompressor.unconsumed_tail or not decompressor.eof:
                    if not can_partial:
                        raise ValueError('Web sayfası boyut sınırını aştı.')
                    data=data[:limit]
                    truncated=True
            except zlib.error:
                raise ValueError('Sıkıştırılmış web yanıtı çözümlenemedi.') from None
            if len(data)>limit:
                if not can_partial:
                    raise ValueError('Web sayfası boyut sınırını aştı.')
                data=data[:limit]
                truncated=True
        elif encoding not in ('identity',''):
            raise ValueError('Sıkıştırılmış web yanıtı bu sürümde okunmuyor.')
        if truncated:
            headers['x-jarvis-partial-read']='1'
        return response.status,headers,data
    finally: connection.close()


def api_results(query, endpoint, recent=False, fetch=None, language='tr-TR'):
    if not endpoint:
        raise ValueError('Genel web araması için Ayarlar → İnternet ve konum bölümüne kullanımına izin verilen bir SearXNG JSON API adresi ekle. Ücretli sağlayıcı otomatik açılmaz.')
    endpoint=safe_url(endpoint,endpoint=True)
    query=query.strip()
    if not 2 <= len(query) <= 300: raise ValueError('Web arama sorgusu 2–300 karakter olmalı.')
    from ..memory_store import credential
    if credential(query): raise ValueError('Kimlik bilgisi biçimi içeren sorgu arama sağlayıcısına gönderilmedi.')
    searx_lang = 'en-US' if str(language or '').lower() in ('en', 'en-us', 'en_us') else ('tr-TR' if str(language or '').lower() in ('tr', 'tr-tr', 'tr_tr', '') else str(language))
    params={'q':query,'format':'json','language':searx_lang,'safesearch':1}
    if recent: params['time_range']='day'
    fetch=fetch or (lambda url: request(url,accept='application/json',timeout=20))
    status,headers,raw=fetch(endpoint+'?'+urlencode(params))
    if status in (403,429): raise ValueError('Arama sunucusu JSON erişimine izin vermedi veya kullanım sınırına ulaşıldı. Kısıt aşılmadı; izinli başka bir sağlayıcı seç.')
    if status!=200: raise ValueError(f'Arama sağlayıcısı yanıt vermedi (HTTP {status}).')
    mime=headers.get('content-type','').split(';')[0].strip().lower()
    if mime!='application/json' and not (mime.startswith('application/') and mime.endswith('+json')):
        raise ValueError('Arama sunucusu JSON yerine HTML veya desteklenmeyen içerik döndürdü. Bot denetimi/giriş sayfası aşılmadı.')
    try: data=json.loads(raw)
    except (ValueError,TypeError): raise ValueError('Sağlayıcı geçerli SearXNG JSON yanıtı döndürmedi.') from None
    if not isinstance(data,dict) or not isinstance(data.get('results'),list):
        raise ValueError('Sağlayıcı beklenen arama sonucu listesini döndürmedi.')
    results=[]; seen=set()
    for item in data.get('results',[])[:30]:
        if not isinstance(item,dict): continue
        try: url=safe_url(item['url'])
        except (ValueError,KeyError,TypeError): continue
        if url in seen: continue
        seen.add(url)
        results.append({'url':url,'title':str(item.get('title','Kaynak'))[:200],
                        'snippet':re.sub('<[^>]+>',' ',str(item.get('content','')))[:800],
                        'published':str(item.get('publishedDate') or item.get('published_date') or '')[:80]})
        if len(results)==8: break
    if not results: raise ValueError('Arama sağlayıcısı okunabilir genel web sonucu döndürmedi.')
    return results


class PageParser(HTMLParser):
    def __init__(self,structured_tables=False):
        super().__init__(convert_charrefs=True); self.hidden=0; self.in_title=False; self.parts=[]; self.title=''; self.published=''; self.restricted=False
        self.modified=''; self.article=False; self.reading_jsonld=False; self.jsonld=[]
        self.image_urls=[]
        self.time_dates=[]
        self.nav_depth=0; self.article_depth=0; self.site_header_depth=0; self.header_hidden=[]
        self.widget_stack=[]
        self.article_tag_seen=False; self.article_parts=[]
        self.in_time=False; self.time_has_attr=False; self.time_text=[]
        self.meta_title=''; self.meta_description=''
        self.table_row_cells=[]
        self.table_cell_depth=0
        self.structured_tables=structured_tables
        self.reference_links=[]
        self.reference_anchor=None
        self.heading_level=0
        self.heading_buf=[]
        self.current_heading=''
        self.section_parts=[]
        self.sections=[]
        self._sections_flushed=False
    def _flush_section(self):
        body=re.sub(r'\n\s*\n','\n',re.sub(r'[ \t]+',' ',''.join(self.section_parts))).strip()
        if body or self.current_heading:
            self.sections.append((self.current_heading,body))
        self.section_parts=[]
    def close(self):
        super().close()
        if not self._sections_flushed:
            self._flush_section()
            self._sections_flushed=True
    def handle_starttag(self, tag, attrs):
        # HTMLParser uses None for legal valueless attributes such as <div id>.
        metadata={name:value or '' for name,value in attrs}
        # News pages often place live market tickers or standalone ad/promo
        # widgets in divs beside the article. Never match layout wrappers on
        # html/body/main/article, and never swallow <article> content.
        if tag=='article':
            self.widget_stack.clear()
            self.article=True;self.article_tag_seen=True;self.article_depth+=1
        classes=(metadata.get('class','')+' '+metadata.get('id','')).casefold()
        market_widget=(
            self.article_depth==0 and tag not in ('html','body','main','article')
            and re.search(r'(^|[\s_-])(market|ticker|stock|quote|exchange|currency|borsa|piyasa|adslot|advertorial|newsletter-signup)([\s_-]|$)',classes)
        )
        article_widget = self.article_depth > 0 and tag not in ('html', 'body', 'main', 'article') and (
            tag == 'aside' or metadata.get('role', '') in ('complementary', 'navigation')
            or re.search(r'(?:^|[\s_-])(?:related[-_ ](?:articles|posts|stories|content)|'
                         r'recommended[-_ ](?:articles|posts|stories)|share[-_ ]buttons|advertisement|adslot)(?:[\s_-]|$)', classes)
        )
        if self.widget_stack or market_widget or article_widget:
            self.widget_stack.append(tag)
        if tag in _HIDDEN_DATE_TAGS:self.nav_depth+=1
        if tag=='header':
            is_site_header = (self.article_depth == 0)
            self.header_hidden.append(is_site_header)
            if is_site_header:
                self.site_header_depth += 1
        if tag=='time' and metadata.get('itemprop','') in ('','datePublished'):
            raw_dt=metadata.get('datetime','')
            date=publication_date(raw_dt)
            if self.nav_depth==0 and self.site_header_depth==0:
                if date:
                    self.time_dates.append(date)
                else:
                    self.in_time=True;self.time_has_attr=bool(raw_dt.strip());self.time_text=[]
        if tag=='img' and metadata.get('src'):self.image_urls.append(metadata['src'])
        if tag=='meta' and metadata.get('property') in ('og:image','og:image:url') and metadata.get('content'):
            self.image_urls.append(metadata['content'])
        if tag=='script' and metadata.get('type','').lower()=='application/ld+json':
            self.reading_jsonld=True; self.jsonld=[]
        if tag in _HIDDEN_TAGS: self.hidden+=1
        if (tag=='a' and self.structured_tables and not (self.hidden or self.nav_depth or self.site_header_depth)
                and metadata.get('href') and len(self.reference_links)<180):
            self.reference_anchor=(metadata['href'], len(self.parts))
        if tag=='title': self.in_title=not bool(self.title)
        if tag=='meta':
            meta=metadata
            if meta.get('name','').lower() in ('robots','jarvislinux') and any(x in meta.get('content','').lower() for x in ('noai','noarchive','nosnippet')):
                self.restricted=True
            key=meta.get('property') or meta.get('name') or meta.get('itemprop')
            if key=='og:title' and meta.get('content') and not self.meta_title:
                self.meta_title=meta.get('content','')[:200]
            if key in ('description','og:description') and meta.get('content') and not self.meta_description:
                self.meta_description=meta.get('content','')[:500]
            if key=='og:type' and meta.get('content','').lower()=='article': self.article=True
            if key in ('article:published_time','date','datePublished','pubdate','dc.date.issued'):
                value=publication_date(meta.get('content',''))
                if value and not self.published: self.published=value
                if key=='article:published_time': self.article=True
            if key in ('article:modified_time','dateModified'):
                self.modified=publication_date(meta.get('content',''))
        if tag=='time' and metadata.get('itemprop')=='datePublished' and not self.published:
            self.published=publication_date(metadata.get('datetime',''))
        if tag=='time' and metadata.get('itemprop')=='dateModified' and not self.modified:
            self.modified=publication_date(metadata.get('datetime',''))
        if tag=='tr' and self.structured_tables:
            self.table_row_cells.append(0)
            self.table_cell_depth=0
        if tag in ('th','td') and self.table_row_cells:
            self.table_cell_depth+=1
            marker=' | ' if self.table_row_cells[-1] else ''
            self.table_row_cells[-1]+=1
            self.parts.append(marker)
            self.section_parts.append(marker)
            if self.article_depth:self.article_parts.append(marker)
        if tag in ('h1','h2','h3','h4','h5','h6') and not (self.hidden or self.site_header_depth or self.widget_stack):
            self._flush_section()
            self.heading_level=int(tag[1])
            self.heading_buf=[]
        if tag in ('p','div','h1','h2','h3','h4','li','br','tr'):
            sep=' ' if (self.structured_tables and self.table_cell_depth>0 and tag!='tr') else '\n'
            self.parts.append(sep)
            if not self.heading_level:self.section_parts.append(sep)
            if self.article_depth:self.article_parts.append(sep)
    def handle_endtag(self,tag):
        if tag=='a' and self.reference_anchor:
            href,start=self.reference_anchor
            label=' '.join(''.join(self.parts[start:]).split())[:160]
            nearby=' '.join(''.join(self.parts[max(0,start-4):start]).split())[-150:]
            if label:
                self.reference_links.append((href,label,nearby))
            self.reference_anchor=None
        if tag in ('th','td') and self.table_cell_depth>0:
            self.table_cell_depth-=1
        if tag=='tr' and self.table_row_cells:
            self.table_row_cells.pop()
            self.table_cell_depth=0
            self.parts.append('\n')
            self.section_parts.append('\n')
            if self.article_depth:self.article_parts.append('\n')
        if tag in ('h1','h2','h3','h4','h5','h6') and self.heading_level==int(tag[1]):
            heading=' '.join(''.join(self.heading_buf).split())[:160]
            self.current_heading=heading
            self.heading_level=0
            self.heading_buf=[]
        if self.widget_stack:
            for index in range(len(self.widget_stack)-1,-1,-1):
                if self.widget_stack[index]==tag:
                    del self.widget_stack[index:]
                    break
        if tag=='time' and self.in_time:
            self.in_time=False
            if not self.time_has_attr and self.nav_depth==0 and self.site_header_depth==0:
                date=publication_date(''.join(self.time_text))
                if date:self.time_dates.append(date)
            self.time_text=[]
        if tag=='article':self.article_depth=max(0,self.article_depth-1)
        if tag in _HIDDEN_DATE_TAGS:self.nav_depth=max(0,self.nav_depth-1)
        if tag=='header' and self.header_hidden:
            if self.header_hidden.pop():
                self.site_header_depth = max(0, self.site_header_depth - 1)
        if tag=='script' and self.reading_jsonld:
            self.reading_jsonld=False
            try: self._article_metadata(json.loads(''.join(self.jsonld)))
            except (ValueError, TypeError, RecursionError): pass
            self.jsonld=[]
        if tag in _HIDDEN_TAGS: self.hidden=max(0,self.hidden-1)
        if tag=='title': self.in_title=False
    def handle_data(self,data):
        if self.reading_jsonld: self.jsonld.append(data)
        if self.hidden or self.site_header_depth or self.widget_stack: return
        if self.in_time: self.time_text.append(data)
        if self.in_title: self.title+=data
        else:
            self.parts.append(data+' ')
            if self.heading_level:
                self.heading_buf.append(data+' ')
            else:
                self.section_parts.append(data+' ')
            if self.article_depth:self.article_parts.append(data+' ')

    def _article_metadata(self, value, depth=0):
        if depth>5: return
        if isinstance(value,list):
            for item in value[:50]: self._article_metadata(item,depth+1)
        elif isinstance(value,dict):
            types=value.get('@type',[])
            if isinstance(types,str): types=[types]
            if any(kind in ('NewsArticle','Article','BlogPosting','Report') for kind in types):
                self.article=True
                if not self.published: self.published=publication_date(value.get('datePublished',''))
                if not self.modified: self.modified=publication_date(value.get('dateModified',''))
            if '@graph' in value: self._article_metadata(value['@graph'],depth+1)


def _clean_extracted(value, limit=200):
    text = re.sub(r'[\u200e\u200f\u202a-\u202e\u2066-\u2069\x00-\x1f<>]+', ' ', str(value or '')).replace('\xa0', ' ')
    return re.sub(r'\s+', ' ', text).strip()[:limit]


def _decode_json_str(raw):
    try:
        return json.loads('"' + raw + '"')
    except (ValueError, TypeError):
        return raw


def _youtube_channel_summary(raw_html, meta_title='', meta_description=''):
    lines = []
    if meta_title:
        lines.append('Kanal: ' + _clean_extracted(meta_title, 120))
    else:
        m = re.search(r'"channelMetadataRenderer"\s*:\s*\{[^{}]{0,400}?"title"\s*:\s*"((?:\\.|[^"\\]){1,120})"', raw_html)
        if m:
            lines.append('Kanal: ' + _clean_extracted(_decode_json_str(m[1]), 120))
    subs = []
    for pattern in (
        r'"subscriberCountText"\s*:\s*\{[^{}]{0,220}?"(?:simpleText|content)"\s*:\s*"((?:\\.|[^"\\]){1,80})"',
        r'"(?:content|simpleText|label)"\s*:\s*"((?:\\.|[^"\\]){0,30}\d[\d.,]*\s*(?:[KMBkmb]|bin|milyon|mn|thousand|million)?\s*(?:subscribers?|abone)(?:\\.|[^"\\]){0,30})"',
    ):
        for match in re.finditer(pattern, raw_html, re.I):
            cleaned = _clean_extracted(_decode_json_str(match[1]), 80)
            if cleaned and re.search(r'\d', cleaned) and cleaned not in subs:
                subs.append(cleaned)
            if len(subs) >= 2:
                break
        if subs:
            break
    if subs:
        lines.append('Abone bilgisi: ' + ' / '.join(subs))
    if meta_description:
        lines.append('Açıklama: ' + _clean_extracted(meta_description, 320))
    return '\n'.join(lines)


def trafilatura_available():
    try:
        return importlib.util.find_spec('trafilatura') is not None
    except (ValueError, ImportError):
        return False


def _extract_with_trafilatura(raw_html, url):
    if not trafilatura_available():
        return ''
    try:
        import trafilatura
        extracted = trafilatura.extract(
            raw_html,
            url=url,
            include_comments=False,
            include_tables=True,
            favor_recall=True,
        )
    except Exception:
        return ''
    if not isinstance(extracted, str) or not extracted.strip():
        return ''
    cleaned = re.sub(r'[\u200e\u200f\u202a-\u202e\u2066-\u2069\x00-\x08\x0b\x0c\x0e-\x1f]+', ' ', extracted).replace('\xa0', ' ')
    cleaned = re.sub(r'[ \t]+', ' ', cleaned)
    return re.sub(r'\n\s*\n', '\n', cleaned).strip()[:14000]


def _robots_policy(origin, fetch):
    use_cache = (fetch is request)
    if use_cache:
        with _ROBOTS_CACHE_LOCK:
            cached = _ROBOTS_CACHE.get(origin)
            if cached and time.monotonic() - cached[0] < 300:
                return cached[1], cached[2]
    robots_url = origin + '/robots.txt'
    status, headers, raw = 0, {}, b''
    for _ in range(4):
        status, headers, raw = fetch(robots_url)
        if status in (301, 302, 303, 307, 308):
            location = headers.get('location', '') if isinstance(headers, dict) else ''
            robots_url = safe_url(urljoin(robots_url, location))
            continue
        break
    else:
        raise ValueError('Kaynağın otomatik erişim koşulları doğrulanamadı; sayfa okunmadı.')
    robots = None
    delay = 1
    if status == 200:
        robots = robotparser.RobotFileParser()
        robots.parse(raw.decode('utf-8', errors='replace').splitlines())
        delay = max(delay, robots.crawl_delay('YaverLinux') or robots.crawl_delay('*') or 0)
        rate = robots.request_rate('YaverLinux') or robots.request_rate('*')
        if rate:
            delay = max(delay, rate.seconds / max(1, rate.requests))
    elif status not in (404, 410):
        raise ValueError('Kaynağın otomatik erişim koşulları doğrulanamadı; sayfa okunmadı.')
    if use_cache:
        with _ROBOTS_CACHE_LOCK:
            _ROBOTS_CACHE[origin] = (time.monotonic(), robots, delay)
            while len(_ROBOTS_CACHE) > 64:
                _ROBOTS_CACHE.pop(next(iter(_ROBOTS_CACHE)))
    return robots, delay


def read_document(url, fetch=request, types=('text/html','text/plain'), *, revalidate=None, allowed_host=None):
    url=safe_url(url)
    for _ in range(4):
        p=urlsplit(url); origin='https://'+p.netloc
        if allowed_host and p.hostname != allowed_host:
            raise ValueError('Kaynak farklı bir yayıncıya yönlendirdi.')
        robots,delay=_robots_policy(origin,fetch)
        if robots is not None and not robots.can_fetch('YaverLinux',url):
            raise ValueError('Kaynağın robots.txt kuralları bu sayfanın otomatik okunmasına izin vermiyor.')
        if delay>10: raise ValueError('Kaynak daha uzun erişim aralığı gerektiriyor; bu istek yapılmadı.')
        with _HOST_LOCKS_GUARD:
            host_lock=_HOST_LOCKS.setdefault(p.hostname,Lock())
        with host_lock:
            wait=delay-(time.monotonic()-_LAST_ACCESS.get(p.hostname,0))
            if wait>0: time.sleep(wait)
            _LAST_ACCESS[p.hostname]=time.monotonic()
            while len(_LAST_ACCESS)>256:
                _LAST_ACCESS.pop(next(iter(_LAST_ACCESS)))
            conditional = revalidate and url == revalidate[0]
            status,headers,raw=(revalidate[1] if conditional else fetch)(url)
        if status in (301,302,303,307,308):
            url=safe_url(urljoin(url,headers.get('location',''))); continue
        if 'x-robots-tag' in headers and any(x in headers['x-robots-tag'].lower() for x in ('noai','noarchive')):
            raise ValueError('Kaynağın içerik kullanım kısıtı nedeniyle özet çıkarılmadı.')
        validators={target:headers[source] for source,target in
                    (('etag','If-None-Match'),('last-modified','If-Modified-Since'))
                    if _valid_validator(headers.get(source))}
        if status==304 and conditional:
            return dict(url=url,not_modified=True,validators=validators)
        if status!=200: raise ValueError(f'Kaynak sayfa okunamadı (HTTP {status}); giriş veya kısıt aşma denenmedi.')
        content_type=headers.get('content-type','').lower()
        if content_type.split(';',1)[0].strip() not in types: raise ValueError('Yalnızca HTML veya düz metin sayfalar özetlenebilir; dosya indirilmedi.')
        charset_match=re.search(r'charset=([a-zA-Z0-9_-]+)',content_type,re.I) or re.search(br'charset=["\']?([a-zA-Z0-9_-]+)',raw[:4096],re.I)
        encoding=(charset_match[1].decode('ascii','ignore') if isinstance(charset_match[1],bytes) else charset_match[1]) if charset_match else ''
        if encoding and encoding.lower() not in ('utf-8','utf8'):
            try: raw_text=raw.decode(encoding,errors='replace')
            except LookupError: raw_text=raw.decode('utf-8',errors='replace')
        else:
            try: raw_text=raw.decode('utf-8')
            except UnicodeDecodeError: raw_text=raw.decode('windows-1254',errors='replace')
        return dict(url=url,content_type=content_type,text=raw_text,validators=validators,
                    partial_read=headers.get('x-jarvis-partial-read')=='1',
                    retrieved=datetime.now(TURKEY_TZ).isoformat(timespec='seconds'))
    raise ValueError('Sayfa çok fazla yönlendirme yaptı; okunmadı.')


_SECTION_STOP=frozenset({
    'the','and','for','with','from','that','this','are','was','were','have','has','not','but','into','about','their','your','more','most','best','which','what','how','why','can','all','any','one','two',
    'ile','icin','veya','daha','iyi','hangisi','nedir','nasil','olan','olarak','gibi','kadar','gore','olan','bunu','bunun','sadece','olan','yeni','son','hafta','oldu','var',
})


def select_relevant_sections(full_text, sections, focus_query, *, limit=14000, structured_tables=False):
    """Select query-relevant heading sections from long HTML/technical documents within `limit`.

    Uses cross-lingual Turkish->English technical expansion and IDF-like specificity weighting
    so generic page-title words (e.g. 'pacman', 'pipewire') never drown out specific
    troubleshooting/diagnostic headings (e.g. 'Unable to lock database', 'No sound', 'Debugging').
    """
    from .relevance import fold, cross_lingual_technical_terms
    folded_q = fold(focus_query or '')
    tokens = []
    for tok in re.findall(r'[a-z0-9][a-z0-9._+-]{2,}', folded_q):
        if tok not in _SECTION_STOP and tok not in tokens:
            tokens.append(tok)
    for en_tok in cross_lingual_technical_terms(focus_query or ''):
        fl = fold(en_tok)
        if len(fl) >= 2 and fl not in _SECTION_STOP and fl not in tokens:
            tokens.append(fl)
    if not tokens or len(sections) < 2:
        return full_text[:limit], [], ''
    # Build deduplicated, non-TOC candidate sections
    raw_candidates = []
    seen_sig = set()
    for idx, (heading, body) in enumerate(sections):
        h_clean = _clean_extracted(heading, 160)
        b_clean = re.sub(r'\n\s*\n', '\n', re.sub(r'[ \t]+', ' ', str(body or ''))).strip()
        if len(b_clean) < 40:
            continue
        h_fold = fold(h_clean)
        if re.fullmatch(r'(?:table of contents|contents|icindekiler|index|navigation)', h_fold):
            continue
        lines = [ln.strip() for ln in b_clean.splitlines() if ln.strip()]
        short_nav = sum(1 for ln in lines if len(ln) <= 36 and not re.search(r'[.!?]| \| ', ln))
        has_version_or_date_rows = len(re.findall(r'\b(?:20\d\d-\d\d-\d\d|\d+\.\d+\.\d+)\b', b_clean)) >= 2
        is_toc = (len(lines) >= 8 and short_nav / len(lines) >= 0.80 and not has_version_or_date_rows)
        sig = fold(b_clean[:220])
        if sig in seen_sig:
            continue
        seen_sig.add(sig)
        raw_candidates.append((idx, h_clean, b_clean, h_fold, fold(b_clean), is_toc))
    if not raw_candidates:
        return full_text[:limit], [], 'no_matching_section'
    # Compute document-section frequency per token for IDF specificity weighting.
    # A generic subject word occurring in >55% of sections gets 0.25x weight so
    # distinctive diagnostic/topic tokens decide section ranking.
    n_docs = max(1, len(raw_candidates))
    tok_weights = {}
    for t in tokens:
        pat = re.compile(r'(?<![a-z0-9])' + re.escape(t) + r'(?![a-z0-9])')
        df = sum(1 for _, _, _, hf, bf, toc in raw_candidates if not toc and (pat.search(hf) or pat.search(bf)))
        ratio = df / n_docs
        tok_weights[t] = (pat, 0.25 if (n_docs >= 4 and ratio > 0.55) else (1.5 if df <= 3 else 1.0))

    candidates = []
    for idx, h_clean, b_clean, h_fold, b_fold, is_toc in raw_candidates:
        h_score = 0.0
        b_distinct_score = 0.0
        b_freq_score = 0.0
        for t, (pat, w) in tok_weights.items():
            if pat.search(h_fold):
                h_score += 5.0 * w
            cnt = len(pat.findall(b_fold))
            if cnt:
                b_distinct_score += 2.0 * w
                b_freq_score += min(3, cnt) * w
        query_score = h_score + b_distinct_score + b_freq_score
        has_table = structured_tables and (' | ' in b_clean and bool(re.search(r'\d', b_clean)))
        total_score = query_score + (4.0 if has_table else 0.0) - (12.0 if is_toc else 0.0)
        candidates.append((idx, h_clean, b_clean, query_score, total_score, is_toc, has_table))
    if not candidates or max(c[3] for c in candidates) <= 0:
        return full_text[:limit], [], 'no_matching_section'
    # Keep a concise non-TOC lead for document identity, then place the HIGHEST-SCORING
    # matched sections FIRST so downstream prompt budgets never truncate bottom-of-page
    # troubleshooting sections (e.g. ArchWiki "Unable to lock database").
    chosen = []
    chosen_idxs = set()
    budget = limit
    lead = next((c for c in candidates if not c[5]), None)
    if lead is not None:
        lead_body = lead[2][:700]
        entry = (lead[0], lead[1], lead_body)
        chunk = (f'## {entry[1]}\n{entry[2]}' if entry[1] else entry[2])
        if len(chunk) + 2 <= budget:
            chosen.append(entry)
            chosen_idxs.add(lead[0])
            budget -= len(chunk) + 2
    ranked = sorted((c for c in candidates if c[0] not in chosen_idxs and (c[3] > 0 or c[6]) and not c[5]),
                    key=lambda c: (c[4], c[3], -c[0]), reverse=True)
    for idx, heading, body, q_score, _, _, _ in ranked:
        if budget < 180:
            break
        slice_limit = min(len(body), max(1200, min(4200, budget - len(heading) - 10)))
        snippet = body[:slice_limit].rstrip()
        chunk = (f'## {heading}\n{snippet}' if heading else snippet)
        if len(chunk) + 2 <= budget:
            chosen.append((idx, heading, snippet))
            chosen_idxs.add(idx)
            budget -= len(chunk) + 2
    rendered = '\n\n'.join((f'## {h}\n{b}' if h else b) for _, h, b in chosen)[:limit]
    matched_headings = [h for _, h, _ in chosen if h]
    return rendered, matched_headings, 'query_sections'


_BOT_CHALLENGE_TITLE_RE = re.compile(
    r'(?i)\b(?:client challenge|just a moment|attention required|verify you are human|security check|access denied|ddos-guard|checking your browser)\b'
)
_BOT_CHALLENGE_BODY_RE = re.compile(
    r'(?i)(?:a required part of this site couldn[\'’]t load|enable javascript and cookies|please verify you are a human|checking your browser before accessing|performing security verification|cf-browser-verification|why have i been blocked)'
)


def _is_bot_challenge(title, text):
    t = str(title or '').strip()
    b = str(text or '').strip()
    if len(b) >= 1200:
        return False
    if _BOT_CHALLENGE_TITLE_RE.search(t) and len(b) < 800:
        return True
    if _BOT_CHALLENGE_BODY_RE.search(b):
        return True
    return False


def _is_unreadable_redirect(url):
    p = urlsplit(str(url or ''))
    host = (p.hostname or '').lower().removeprefix('www.')
    path = (p.path or '').lower()
    if host == 'google.com' and path in ('/goto', '/url'):
        return True
    if host == 'news.google.com' and path.startswith('/rss/articles'):
        return True
    return False


def _is_low_quality_social(url):
    p = urlsplit(str(url or ''))
    host = (p.hostname or '').lower().removeprefix('www.').removeprefix('m.')
    path = (p.path or '').lower()
    if host in ('instagram.com', 'facebook.com', 'tiktok.com'):
        return True
    if host in ('youtube.com', 'youtu.be') and path.startswith('/shorts/'):
        return True
    return False


def _extract_feed_page(raw_text, url):
    """Safely parse public RSS/Atom XML feeds into a readable page dict (strictly XXE-blocked)."""
    import xml.etree.ElementTree as ET
    raw_head = raw_text[:4096].upper()
    if '<!DOCTYPE' in raw_head or '<!ENTITY' in raw_head:
        raise ValueError('XML/RSS akışında güvenli olmayan DTD/ENTITY bildirimi engellendi.')
    try:
        root = ET.fromstring(raw_text)
    except ET.ParseError as exc:
        raise ValueError(f'XML/RSS akışı ayrıştırılamadı: {exc}') from None

    def _local(tag):
        return tag.rsplit('}', 1)[-1].lower() if isinstance(tag, str) else ''

    feed_title = ''
    items = []
    root_name = _local(root.tag)
    if root_name == 'feed':
        for child in root:
            cname = _local(child.tag)
            if cname == 'title' and not feed_title:
                feed_title = _clean_extracted(''.join(child.itertext()), 180)
            elif cname == 'entry':
                title = link = pub = desc = ''
                for el in child:
                    en = _local(el.tag)
                    if en == 'title' and not title:
                        title = _clean_extracted(''.join(el.itertext()), 180)
                    elif en == 'link' and not link:
                        href = (el.get('href') or '').strip()
                        rel = (el.get('rel') or 'alternate').strip().lower()
                        if href and rel in ('', 'alternate'):
                            link = href
                    elif en in ('published', 'updated') and not pub:
                        pub = publication_date(''.join(el.itertext()))
                    elif en in ('summary', 'content') and not desc:
                        desc = _clean_extracted(re.sub(r'<[^>]+>', ' ', ''.join(el.itertext())), 320)
                if title or link:
                    items.append((title, link, pub, desc))
    else:
        channel = next((c for c in root if _local(c.tag) == 'channel'), root)
        for child in channel:
            cname = _local(child.tag)
            if cname == 'title' and not feed_title:
                feed_title = _clean_extracted(''.join(child.itertext()), 180)
            elif cname == 'item':
                title = link = pub = desc = ''
                for el in child:
                    en = _local(el.tag)
                    if en == 'title' and not title:
                        title = _clean_extracted(''.join(el.itertext()), 180)
                    elif en == 'link' and not link:
                        link = ''.join(el.itertext()).strip()
                    elif en in ('pubdate', 'date', 'published', 'updated') and not pub:
                        pub = publication_date(''.join(el.itertext()))
                    elif en in ('description', 'encoded', 'summary') and not desc:
                        desc = _clean_extracted(re.sub(r'<[^>]+>', ' ', ''.join(el.itertext())), 320)
                if title or link:
                    items.append((title, link, pub, desc))
        if not items:
            # RSS 1.0 / RDF puts <item> as direct children of root
            for child in root:
                if _local(child.tag) == 'item':
                    title = link = pub = desc = ''
                    for el in child:
                        en = _local(el.tag)
                        if en == 'title' and not title:
                            title = _clean_extracted(''.join(el.itertext()), 180)
                        elif en == 'link' and not link:
                            link = ''.join(el.itertext()).strip()
                        elif en in ('date', 'pubdate') and not pub:
                            pub = publication_date(''.join(el.itertext()))
                        elif en in ('description', 'summary') and not desc:
                            desc = _clean_extracted(re.sub(r'<[^>]+>', ' ', ''.join(el.itertext())), 320)
                    if title or link:
                        items.append((title, link, pub, desc))

    if not items:
        raise ValueError('XML/RSS akışında okunabilir öğe bulunamadı.')
    lines = [f'Akış: {feed_title}' if feed_title else 'RSS/Atom Akışı']
    ref_links = []
    dates = []
    for title, link, pub, desc in items[:30]:
        date_tag = f' ({pub})' if pub else ''
        row = f'- {title}{date_tag}'
        if desc and desc.casefold() != title.casefold():
            row += f': {desc}'
        lines.append(row)
        if pub:
            dates.append(pub)
        if link:
            try:
                safe_target = safe_url(urljoin(url, link))
                ref_links.append({'url': safe_target, 'label': title[:160] or safe_target, 'context': pub})
            except ValueError:
                pass
    newest_pub = max(dates) if dates else ''
    return {
        'url': url,
        'title': feed_title or (urlsplit(url).hostname or 'RSS Akışı'),
        'text': '\n'.join(lines)[:14000],
        'image_urls': [],
        'published': newest_pub,
        'modified': '',
        'article': False,
        'is_feed': True,
        'partial_read': False,
        'reference_links': ref_links,
        'retrieved': datetime.now(TURKEY_TZ).isoformat(timespec='seconds'),
        'untrusted': True,
        'snippet_only': False,
    }


_BYLINE_DATE_RE = re.compile(
    r'(?i)(?:\bon\s+|\bpublished(?:\s+on)?\s*:\s*|\bupdated(?:\s+on)?\s*:\s*)'
    r'(\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December|'
    r'Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+20\d\d'
    r'|(?:January|February|March|April|May|June|July|August|September|October|November|December|'
    r'Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2},?\s+20\d\d'
    r'|20\d\d-\d{2}-\d{2})\b'
)


def _extract_byline_date(text):
    """Extract an explicit publication date from an article header/byline (never future, never access date)."""
    head = str(text or '')[:700]
    m = _BYLINE_DATE_RE.search(head)
    if not m:
        return ''
    return publication_date(m.group(1))


def read_page(url, fetch=request, *, structured_tables=False, focus_query='', full_article=False,
              revalidate=None, keep_validators=False):
    actual_fetch=(lambda u: request(u, allow_partial=True)) if fetch is request else fetch
    doc=read_document(
        url,
        actual_fetch,
        types=(
            'text/html', 'text/plain', 'text/markdown',
            'application/rss+xml', 'application/atom+xml', 'application/xml', 'text/xml',
        ),
        **({'revalidate':revalidate} if revalidate else {}),
    )
    if doc.get('not_modified'):
        return doc
    url=doc['url'];p=urlsplit(url);content_type=doc['content_type'];raw_text=doc['text']
    mime_base = content_type.split(';', 1)[0].strip().lower()
    if mime_base in ('application/rss+xml', 'application/atom+xml', 'application/xml', 'text/xml') or (
        mime_base == 'text/plain' and raw_text.lstrip().startswith(('<?xml', '<rss', '<feed', '<rdf:RDF'))
    ):
        feed_page = _extract_feed_page(raw_text, url)
        if keep_validators and not doc.get('partial_read'):
            feed_page['_http_validators'] = doc.get('validators', {})
        return feed_page
    partial_read=bool(doc.get('partial_read'))
    parser=PageParser(structured_tables=structured_tables)
    text=raw_text
    if 'text/html' in content_type:
        parser.feed(raw_text)
        parser.close()
        if parser.restricted: raise ValueError('Sayfa içerik kullanım kısıtı bildiriyor; özet çıkarılmadı.')
        text=''.join(parser.parts)
        article_text=''.join(parser.article_parts).strip()
        # Site-wide tickers, navigation and widgets can contain matching
        # numbers unrelated to the linked story. For semantic article markup,
        # keep evidence inside the article element only.
        if parser.article_tag_seen and len(article_text)>=80:
            text=article_text
        if (p.hostname or '') in ('youtube.com','www.youtube.com','m.youtube.com'):
            yt_summary=_youtube_channel_summary(raw_text,parser.meta_title,parser.meta_description)
            if yt_summary:
                text=yt_summary+'\n'+text
    text=re.sub(r'[ \t]+',' ',text)
    text=re.sub(r'\n\s*\n','\n',text).strip()
    section_selection=''
    selected_headings=[]
    if full_article:
        text=text[:24000]
    elif focus_query and len(text)>14000 and len(parser.sections)>=2:
        picked,selected_headings,section_selection=select_relevant_sections(
            text,parser.sections,focus_query,limit=14000,structured_tables=structured_tables)
        if section_selection=='query_sections' and len(picked)>=80:
            text=picked
        elif structured_tables and ' | ' in text[14000:]:
            lines=text.splitlines()
            head=[]; head_len=0; table_lines=[]; table_len=0
            for idx_l, line in enumerate(lines):
                if head_len+len(line)+1<=5000:
                    head.append(line); head_len+=len(line)+1
                elif ' | ' in line or (idx_l+1<len(lines) and ' | ' in lines[idx_l+1]):
                    if table_len+len(line)+1<=8800:
                        table_lines.append(line); table_len+=len(line)+1
            text=('\n'.join(head)+('\n\n'+'\n'.join(table_lines) if table_lines else ''))[:14000]
        else:
            text=picked
    elif structured_tables and len(text)>14000 and ' | ' in text[14000:]:
        # Keep the article lead AND structured benchmark table sections within the 14000-char cap.
        lines=text.splitlines()
        head=[]; head_len=0; table_lines=[]; table_len=0
        for idx_l, line in enumerate(lines):
            if head_len+len(line)+1<=5000:
                head.append(line); head_len+=len(line)+1
            elif ' | ' in line or (idx_l+1<len(lines) and ' | ' in lines[idx_l+1]):
                if table_len+len(line)+1<=8800:
                    table_lines.append(line); table_len+=len(line)+1
        text=('\n'.join(head)+('\n\n'+'\n'.join(table_lines) if table_lines else ''))[:14000]
    else:
        text=text[:14000]
    if _is_bot_challenge(parser.title, text):
        raise ValueError('Sayfa otomatik erişim doğrulaması (bot koruması) nedeniyle okunamadı.')
    if 'text/html' in content_type and len(text)<200:
        tf_text=_extract_with_trafilatura(raw_text,url)
        if tf_text and len(tf_text)>len(text):
            text=tf_text
    if len(text)<80:
        if 'text/html' in content_type and re.search(r'(?i)<noscript[^>]*>.*javascript|enable\s+javascript|__NEXT_DATA__|id=["\'](?:root|app|__next)["\']',raw_text[:25000]):
            raise ValueError('Sayfanın tablo veya ana içeriği JavaScript gerektirdiği için okunamadı.')
        raise ValueError('Sayfanın okunabilir içeriği yetersiz; JavaScript, giriş veya abonelik gerekebilir.')
    if _is_bot_challenge(parser.title, text):
        raise ValueError('Sayfa otomatik erişim doğrulaması (bot koruması) nedeniyle okunamadı.')
    # Many static blog publishers use one semantic <time datetime> rather
    # than OpenGraph/JSON-LD. Never infer a date from URL or search snippet.
    canonical_dates={}
    for d in parser.time_dates:
        canonical_dates.setdefault(_parse_date(d) or d, d)
    if not parser.published and len(canonical_dates)==1 and not listing_url(url) and (parser.article or '/blog/' in p.path):
        parser.published=next(iter(canonical_dates.values()))
    if not parser.published and not listing_url(url):
        byline_dt = _extract_byline_date(text)
        if byline_dt:
            parser.published = byline_dt
    image_urls=[]
    for candidate in parser.image_urls[:30]:
        try:image_urls.append(safe_url(urljoin(url,candidate)))
        except ValueError:pass
    extra={}
    if keep_validators and not partial_read:
        extra['_http_validators']=doc.get('validators',{})
    if parser.reference_links:
        links=[]
        for href,label,nearby in parser.reference_links:
            try: target=safe_url(urljoin(url,href))
            except ValueError: continue
            if target!=url:
                links.append(dict(url=target,label=label,context=nearby))
        extra['reference_links']=links
    if p.hostname=='t.me' and p.path.lower()=='/s/bpthaber':
        from .news_agenda import parse_telegram
        posts=parse_telegram(raw_text)
        extra.update(posts=posts['posts'],posts_before=posts['before'])
    if section_selection:
        extra['section_selection']=section_selection
        if selected_headings:
            extra['selected_headings']=selected_headings[:12]
    return {**extra,'url':url,'title':parser.title.strip()[:200] or p.hostname,'text':text,'image_urls':image_urls,
            'published':parser.published,'modified':parser.modified,'article':parser.article,
            'partial_read':partial_read,
            'retrieved':datetime.now(TURKEY_TZ).isoformat(timespec='seconds'),
            'untrusted':True,'snippet_only':False}


def _parse_datetime(value):
    text = str(value or '').strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
        return (parsed.astimezone(TURKEY_TZ).replace(tzinfo=None) if parsed.tzinfo is not None else parsed)
    except (ValueError, TypeError):
        pass
    try:
        parsed = parsedate_to_datetime(text)
        if parsed is not None:
            return (parsed.astimezone(TURKEY_TZ).replace(tzinfo=None) if parsed.tzinfo is not None else parsed)
    except (ValueError, TypeError, IndexError):
        pass
    d = _parse_date(text)
    if d is not None:
        return datetime(d.year, d.month, d.day)
    return None


def _host_key(url):
    return (urlsplit(url).hostname or '').casefold().removeprefix('www.')


def _is_feed_url(url):
    return urlsplit(url).path.casefold().endswith(('.xml', '.rss', '.atom'))


_PRE_RELEASE_MARK = re.compile(
    r'\b(?:alpha|beta|rc|dev|preview)\d*\b|\b(?:nightly|canary|snapshot|pre-release)\b'
    r'|\d+(?:\.\d+)+(?:a|b|rc|dev)\d+\b', re.I
)


def _is_prerelease(query, url, title=''):
    from .relevance import fold
    if _PRE_RELEASE_MARK.search(fold(query)) or re.search(r'\baday\b', fold(query)):
        return False
    return bool(_PRE_RELEASE_MARK.search(urlsplit(url).path + ' ' + str(title or '')))


def _release_semver(url, is_tracker=False, index_flag=False):
    if is_tracker or index_flag:
        return None
    path = urlsplit(url).path
    m = re.search(r'(?:^|[/\-_]|(?<![a-z0-9.])v)(\d{1,2})[._](\d{1,3})(?:[._](\d{1,3}))?(?![.\d])(?=$|[/\-_])', path)
    if not m:
        return None
    return tuple(int(p) for p in (m[1], m[2], m[3] if m[3] is not None else 0))


def _is_video_host(url):
    return _host_key(url) in ('youtube.com', 'm.youtube.com', 'youtu.be', 'vimeo.com')


def _requested_item_count(query):
    m = re.search(r'\b([1-9])\s*(?:tane\s+|adet\s+)?(?:haber\w*|geli[sş]me\w*|madde\w*|ba[sş]l[ıi]k\w*)\b', query.casefold())
    if m:
        return max(3, min(5, int(m[1])))
    return 3


def _primary_release_signals(url, text, published, is_primary_host, release, now, from_context=False):
    if not (release and is_primary_host and text):
        return published, False, _parse_date(published)
    parts = [part.casefold() for part in urlsplit(url).path.split('/') if part]
    rel_match = re.search(r'(?i)\*{0,2}Release Date:\*{0,2}\s*(\d{4}-\d{2}-\d{2})\b', text)
    if rel_match:
        explicit = publication_date(rel_match[1])
        if explicit and (not published or (_parse_date(explicit) or now) > (_parse_date(published) or datetime.min.date())):
            published = explicit
    curr_match = re.search(r'(?i)\*{0,2}Current Release:\*{0,2}\s*(20\d{2})\.(0[1-9]|1[0-2])\.(0[1-9]|[12]\d|3[01])\b', text)
    curr_date = None
    if curr_match:
        curr_iso = f'{curr_match[1]}-{curr_match[2]}-{curr_match[3]}'
        curr_date = _parse_date(curr_iso)
        if curr_date and curr_date <= now and 'download' in parts:
            pub_d = _parse_date(published)
            if pub_d and pub_d < curr_date:
                # Evergreen download page template dates must not impersonate the latest ISO date.
                published = ''
    iso_dates = [d for tok in re.findall(r'\b(20\d{2}-\d{2}-\d{2})\b', text[:3000]) if (d := _parse_date(tok)) and d <= now]
    is_tracker = (
        (from_context and parts == [] and bool(iso_dates))
        or ('download' in parts and curr_date is not None and curr_date <= now)
    )
    sort_date = _parse_date(published) or curr_date or (max(iso_dates) if parts == [] and iso_dates else None)
    return published, is_tracker, sort_date


def research(query,endpoint,recent=False,api=api_results,reader=read_page,news_kind=False,*,read_batch=None,timings=None,
             comparison_plan=None,discovery=None,research_plan=None):
    from .relevance import fold, is_release_query, relevant,news_requested,relevance_score
    relevance_ms=0
    phase_started=time.monotonic()
    incoming=[hit for hit in api(query,endpoint,recent) if not _is_unreadable_redirect(hit.get('url',''))]
    hits=[hit for hit in incoming if relevant(query,hit)]
    # Preserve non-social articles ahead of low-quality social/short links when available
    explicit_social=bool(re.search(r'\b(?:instagram|facebook|tiktok|youtube|shorts)\b',fold(query)))
    if not explicit_social:
        non_social=[h for h in hits if not _is_low_quality_social(h.get('url',''))]
        if non_social:
            hits=non_social
    trace={}
    if discovery is not None:
        for rank,hit in enumerate(incoming[:20],1):
            try:url=safe_url(hit.get('url'))
            except ValueError:continue
            trace[url]=dict(url=url,provider_rank=rank,stage='not_selected' if hit in hits else 'not_relevant')
        discovery['candidates']=list(trace.values())
    reference_url=('https://artificialanalysis.ai/leaderboards/models' if re.search(r'\bartificial\s+analysis\b',fold(query)) else '')
    if reference_url and not any(h['url'].rstrip('/')==reference_url for h in hits):
        # Fixed, explicitly requested publisher URL; no URL invented by a model.
        hits.append({'url':reference_url,'title':'Artificial Analysis — LLM Leaderboard','snippet':''})
    if not hits:
        return {'text':'Arama yapıldı ancak sorunun konusuyla ilgili doğrulanabilir kaynak bulunamadı. İlgisiz sonuçlar gösterilmedi; bilgi uydurulmadı.',
                'sources':[],'evidence':[],'query':query,'recent':recent,'results':[],'news':news_kind}
    # Prefer only known primary publishers; arbitrary GitHub/user pages are not
    # labelled official just because they share a popular hosting domain.
    from .research_policy import primary, official_for_plan, requires_primary_evidence
    active_plan=research_plan or comparison_plan
    plan_time=str((active_plan or {}).get('time') or '')
    now_date=datetime.now(TURKEY_TZ).date()
    folded_q=fold(query)
    hour_24_query=(news_kind or news_requested(query) or bool((active_plan or {}).get('risk')=='news')) and recent and (
        plan_time=='24h' or bool(re.search(r'\b(?:son\s+)?24\s+saat\w*\b',folded_q))
    )
    today_query=(news_kind or news_requested(query) or bool((active_plan or {}).get('risk')=='news')) and recent and (
        plan_time in ('today','24h','yesterday') or bool(re.search(r'\bbugun\w*\b',folded_q)) or hour_24_query
    )
    def _is_primary(host, path=''):
        url='https://'+(host or '')+path
        return not path.casefold().endswith(('.xml','.rss','.atom')) and (primary(url) or official_for_plan(url,active_plan))
    yt_sub=('youtube' in query.casefold() and bool(re.search(r'abone|takipçi',query,re.I)))
    news=news_kind or news_requested(query) or bool((active_plan or {}).get('risk')=='news') or bool(re.search(r'basın duyur|basin duyur',query.casefold()))
    primary_priority=bool(active_plan and requires_primary_evidence(active_plan) and not comparison_plan)
    provider_rank_by_url={h.get('url',''):(h.get('rank') if isinstance(h.get('rank'),int) and h.get('rank')>0 else idx)
                          for idx,h in enumerate(incoming,1) if h.get('url')}
    from .ranking import score_and_rank_hits as _bm25_rank
    from .relevance import cross_lingual_technical_terms as _cl_terms
    _ranked_map = {
        h['url']: (-float(h.get('_rank_score', 0.0)), h.get('_authority_tier') == 'redirect_unfetchable')
        for h in _bm25_rank(
            query,
            hits,
            recent=bool(recent),
            official_domains=tuple(str(s) for s in ((active_plan or {}).get('comparison') or {}).get('official_sites', ()) if s),
            allow_social=bool(explicit_social),
            query_expansion_terms=tuple(_cl_terms(query)),
        )
        if h.get('url')
    }
    def hit_priority(hit):
        p=urlsplit(hit['url'])
        host=p.hostname or ''
        is_feed=_is_feed_url(hit['url'])
        is_primary=_is_primary(host,p.path)
        is_secondary_box=hit.get('result_kind') in ('answer_box','knowledge_graph')
        is_social=(not explicit_social) and _is_low_quality_social(hit['url'])
        is_yt_channel=not yt_sub or any(p.path.startswith(prefix) for prefix in ('/@','/channel/','/c/','/user/'))
        is_listing=listing_url(hit['url']) and not (is_primary and p.path in ('','/'))
        relevance=relevance_score(query,hit)
        prov_rank=provider_rank_by_url.get(hit['url'],99)
        bm25_neg, is_unfetchable = _ranked_map.get(hit['url'], (0.0, False))
        if comparison_plan:
            from .comparison import discovery_key
            comparison_fit,_=discovery_key(comparison_plan,hit,query)
            return (is_unfetchable,is_feed,is_secondary_box,is_social,tuple(-v for v in comparison_fit),is_listing,bm25_neg,tuple(-v for v in relevance))
        if news and recent:
            pub_dt=_parse_datetime(hit.get('published',''))
            pub_d=_parse_date(hit.get('published',''))
            if today_query:
                stale_out_of_window=bool(pub_d is not None and pub_d < now_date - timedelta(days=2))
                not_today=bool(pub_d is not None and pub_d < now_date)
                return (is_unfetchable,is_secondary_box,is_social,is_feed,is_listing,stale_out_of_window,not_today,
                        bm25_neg,pub_dt is None,
                        -(pub_dt.timestamp()) if pub_dt is not None else 0.0,not is_primary,prov_rank)
            stale_out_of_window=bool(pub_d is not None and pub_d < now_date - timedelta(days=7))
            return (is_unfetchable,is_secondary_box,is_social,is_feed,is_listing,stale_out_of_window,
                    bm25_neg,pub_dt is None,
                    -(pub_dt.timestamp()) if pub_dt is not None else 0.0,not is_primary,prov_rank)
        if primary_priority:
            return (is_unfetchable,is_feed,not is_primary,is_secondary_box,is_social,bool(reference_url and hit['url'].rstrip('/')!=reference_url),
                    is_listing,bm25_neg,not is_yt_channel)
        primary_top = is_primary and (relevance[0] > 0 or prov_rank <= 5 or bm25_neg < -1.5)
        return (is_unfetchable,is_feed,is_secondary_box,is_social,bool(reference_url and hit['url'].rstrip('/')!=reference_url),
                is_listing,not primary_top,bm25_neg,not is_primary,prov_rank,not is_yt_channel)
    hits=sorted(hits,key=hit_priority)
    if comparison_plan:
        from .comparison import discovery_key
        # A source covering both alternatives often ranks highly even when
        # each project documents only itself. Give each document lane a slot.
        first=[]
        covered=set()
        operators=re.findall(r'\bsite:([a-z0-9.-]+)',query,re.I)
        for hit in hits:
            _,options=discovery_key(comparison_plan,hit,query)
            host=urlsplit(hit['url']).hostname or ''
            if operators and any(host==s or host.endswith('.'+s) for s in operators) and set(options)-covered:
                first.append(hit)
                covered.update(options)
        hits=first+[hit for hit in hits if hit not in first]
    for rank,hit in enumerate(hits,1):
        if hit['url'] in trace:trace[hit['url']]['selected_rank']=rank
    relevance_ms+=(time.monotonic()-phase_started)*1000
    release=is_release_query(query) or bool(active_plan and active_plan.get('risk') == 'release')
    same_host=len({urlsplit(h['url']).hostname for h in hits})==1
    allow_same_domain=release or same_host
    event_outcomes = (active_plan or {}).get('focus', {}).get('need') == 'event_outcomes'
    has_ctx_hits = any(h.get('from_llm_context') for h in hits)
    target = (
        6 if comparison_plan or event_outcomes
        else 4 if release
        else (max(5, _requested_item_count(query)) if (news and has_ctx_hits and active_plan) else (_requested_item_count(query) if news else 3))
    )
    now=now_date
    sub_pattern=r'\d[\d.,]*\s*(?:[kmb]|bin|milyon|mn|thousand|million)?\s*(?:subscribers?|abone)'

    candidates=[]; seen_urls=set(); domains=set(); live_reads=0
    today_evidence=[]; recent_48h_evidence=[]; direct_evidence=[]
    sort_dates={}; primary_flags={}; index_flags={}; tracker_flags={}; semvers={}; prerelease_flags={}

    def _can_use_extract(hit):
        url=hit['url']
        live_reference=bool(reference_url and url.rstrip('/')==reference_url)
        has_pre_text=(
            bool(hit.get('from_llm_context'))
            and (reader is read_page or read_batch is not None)
            and isinstance(hit.get('text'),str)
            and bool(hit['text'].strip())
            and not live_reference
        )
        need_live_news_date=news and not publication_date(hit.get('published',''))
        return (
            has_pre_text
            and not need_live_news_date
            and (not yt_sub or bool(re.search(sub_pattern,hit['text'],re.I)))
        )
    def _evaluate_hit(hit):
        nonlocal live_reads,relevance_ms
        url=hit['url']
        record=trace.get(url)
        live_reference=bool(reference_url and url.rstrip('/')==reference_url)
        if _can_use_extract(hit):
            pub_val=publication_date(hit.get('published',''))
            page={
                'url':url,
                'target_url':str(hit.get('target_url') or url),
                'title':hit.get('title','Kaynak'),
                'text':hit['text'],
                'snippet':hit.get('snippet',''),
                'published':pub_val,
                'published_source':str(hit.get('published_source') or ('provider_metadata' if pub_val else '')),
                'modified':publication_date(hit.get('modified','')),
                'crawled':str(hit.get('crawled','')),
                'retrieved':str(hit.get('retrieved') or datetime.now(TURKEY_TZ).isoformat(timespec='seconds')),
                'rank':hit.get('rank',0),
                'provider':hit.get('provider',''),
                'search_engine':hit.get('search_engine',''),
                'content_kind':hit.get('content_kind','news' if news else 'release' if release else 'web'),
                'is_page_read':False,
                'verification_status':'provider_extract',
                'snippet_only':bool(hit.get('snippet_only',False)),
                'untrusted':True,
                'from_llm_context':True,
            }
        else:
            live_reads+=1
            try:
                page=reader(url)
                if live_reference:
                    page['live_reference_read']=bool(re.search(r'Intelligence\s+Index|LLM\s+Leaderboard',page.get('text',''),re.I))
                # Prefer the publisher page's own date; preserve explicit provider_metadata
                # (e.g. Exa/Tavily ISO publishedDate) when the page itself exposes no date.
                page['published'],page['published_source']=page_publication(page,hit)
                page['target_url']=str(page.get('url') or url)
                page['rank']=hit.get('rank',0)
                page['provider']=hit.get('provider','')
                page['search_engine']=hit.get('search_engine','')
                page['content_kind']=hit.get('content_kind','news' if news else 'release' if release else 'web')
                page['is_page_read']=True
                page['verification_status']='verified_page_read'
                if hit.get('crawled') and not page.get('crawled'): page['crawled']=hit['crawled']
            except (ValueError,OSError,http.client.HTTPException) as exc:
                if record is not None:
                    from .errors import category
                    record['read_failure']=category(exc)
                if hit.get('from_llm_context') and hit.get('text'):
                    pub_val=publication_date(hit.get('published',''))
                    page={
                        'url':url,'target_url':str(hit.get('target_url') or url),'title':hit.get('title','Kaynak'),'text':hit['text'],
                        'snippet':hit.get('snippet',''),'published':pub_val,
                        'published_source':str(hit.get('published_source') or ('provider_metadata' if pub_val else '')),
                        'modified':publication_date(hit.get('modified','')),'crawled':str(hit.get('crawled','')),
                        'retrieved':str(hit.get('retrieved') or datetime.now(TURKEY_TZ).isoformat(timespec='seconds')),
                        'rank':hit.get('rank',0),'provider':hit.get('provider',''),'search_engine':hit.get('search_engine',''),
                        'content_kind':hit.get('content_kind','news' if news else 'release' if release else 'web'),
                        'is_page_read':False,'verification_status':'provider_extract',
                        'snippet_only':bool(hit.get('snippet_only',False)),'untrusted':True,'from_llm_context':True,
                        **({'read_error':str(exc)[:250] if isinstance(exc,ValueError) else 'Resmî sayfaya ağ erişimi tamamlanamadı.'} if live_reference else {}),
                    }
                else:
                    page=dict(hit,target_url=str(hit.get('target_url') or url),text=hit['snippet'],published='',
                              published_source='',snippet_only=True,untrusted=True,is_page_read=False,
                              verification_status='read_failed',
                              read_error=str(exc)[:250] if isinstance(exc,ValueError) else 'Sayfa sunucusuyla ağ bağlantısı tamamlanamadı.',
                              retrieved=datetime.now(TURKEY_TZ).isoformat(timespec='seconds'))
        page['search_published']=hit.get('published','')
        phase_started=time.monotonic()
        is_relevant=relevant(query,page)
        relevance_ms+=(time.monotonic()-phase_started)*1000
        if not is_relevant:
            if record is not None:record['stage']='body_not_relevant'
            return None
        if record is not None:
            record['stage']=('snippet_only' if page.get('snippet_only') else
                             'provider_extract' if page.get('from_llm_context') else 'page_read')
        page_path=urlsplit(page['url']).path
        page_path_parts=[part.casefold() for part in page_path.split('/') if part]
        page_host=urlsplit(page['url']).hostname or ''
        is_primary_host=_is_primary(page_host,page_path)
        page['is_official']=is_primary_host
        page['selection_reason']='official_primary' if is_primary_host else 'ranked_candidate'
        pub_fixed,is_tracker,sort_date=_primary_release_signals(
            page['url'],page.get('text',''),page.get('published',''),
            is_primary_host and not page.get('snippet_only'),
            release,now,from_context=bool(page.get('from_llm_context')),
        )
        page['published']=pub_fixed
        idx_flag=page_path_parts in ([],['blog'],['download'])
        sort_dates[page['url']]=sort_date
        primary_flags[page['url']]=is_primary_host
        index_flags[page['url']]=idx_flag
        tracker_flags[page['url']]=is_tracker
        semvers[page['url']]=_release_semver(page['url'],is_tracker,idx_flag) if release else None
        prerelease_flags[page['url']]=_is_prerelease(query,page['url'],page.get('title','')) if release else False
        verified=not page.get('snippet_only') and (bool(page.get('published')) or is_tracker or page.get('live_reference_read')) and (not listing_url(page['url']) or is_tracker or live_reference)
        recency_tier=''
        if verified and news and recent:
            date=_parse_date(page['published'])
            if not date:
                verified=False
            elif today_query:
                within_24h=False
                if hour_24_query and re.search(r'T\d{2}:\d{2}|:\d{2}',str(page['published'])):
                    pub_dt=_parse_datetime(page['published'])
                    now_dt=datetime.now(TURKEY_TZ).replace(tzinfo=None)
                    within_24h=pub_dt is not None and (now_dt-timedelta(hours=24)<=pub_dt<=now_dt+timedelta(minutes=5))
                if hour_24_query and within_24h:
                    recency_tier='24h'
                elif not hour_24_query and date==now:
                    recency_tier='today'
                elif now-timedelta(days=2)<=date<now:
                    recency_tier='48h'
                    verified=False
                else:
                    verified=False
            else:
                verified=now-timedelta(days=7)<=date<=now
        page['verification']=(
            ('Resmî indirme/sürüm izleme sayfası Brave LLM Context üzerinden alındı; sürüm numarası sayfa içeriğinde yer alır, tarama zamanı ayrıca gösterilir.'
             if is_tracker and not page.get('published') else
             'Sayfa içeriği ve tarih bilgisi Brave LLM Context üzerinden alındı.' if page.get('from_llm_context') else 'Yayın tarihi ve sayfa içeriği okundu.')
            if verified else
            'Bugün yerine son 24–48 saat içindeki doğrulanmış haber; gerçek yayın tarihi ayrıca belirtildi.'
            if recency_tier=='48h' else
            ('Yayın tarihi doğrulanamadı; güncel haber olarak doğrulanmadı.' + (' (Yalnız tarama zamanı biliniyor.)' if page.get('crawled') else ''))
            if not page.get('published') else
            'Bu tarih istenen güncelliği doğrulamıyor; güncel haber olarak kullanılmadı.'
        )
        if page.get('read_error'):page['verification']='Sayfa okunamadı: '+page['read_error']+' Yalnız arama özeti var.'
        if page.get('live_reference_read'):
            page['verification']='Resmî canlı sıralama tablosu doğrudan okundu. Yayın tarihi yok; erişim anındaki tablo kullanıldı, erişim zamanı yayın tarihi sayılmadı.'
        candidates.append(page)
        if not news and (not comparison_plan or not page.get('snippet_only')):
            direct_evidence.append(page)
            domains.add(_host_key(url))
        elif verified:
            domains.add(_host_key(url))
            if today_query and recency_tier in ('today','24h'): today_evidence.append(page)
            else: direct_evidence.append(page)
        elif recency_tier=='48h':
            recent_48h_evidence.append(page)
        return page

    live_cap=4 if release else (max(5,target+2) if news else target)
    if comparison_plan and not (news or release):
        from .comparison import discovery_key
        # Keep non-official hosts diverse and balance per-option coverage so one
        # brand cannot crowd out the other option in the shortlist.
        primary_hits=[]; overflow_hits=[]; host_counts={}
        options_list = (comparison_plan.get('comparison') or {}).get('options', ())
        option_buckets = {i: [] for i in range(len(options_list))}
        other_hits = []
        for hit in hits:
            host=_host_key(hit['url'])
            _,pubs=discovery_key(comparison_plan,hit,query)
            cap=2 if pubs else 1
            if host_counts.get(host,0)<cap:
                host_counts[host]=host_counts.get(host,0)+1
                if pubs and pubs[0] in option_buckets:
                    option_buckets[pubs[0]].append(hit)
                else:
                    other_hits.append(hit)
            else:
                overflow_hits.append(hit)
        # Round-robin across official option buckets first, then interleave independent hits.
        max_len = max((len(v) for v in option_buckets.values()), default=0)
        for pos in range(max_len):
            for idx_b in range(len(options_list)):
                if pos < len(option_buckets[idx_b]):
                    primary_hits.append(option_buckets[idx_b][pos])
        primary_hits.extend(other_hits)
        shortlist=(primary_hits+overflow_hits)[:8]
        batch=[hit['url'] for hit in shortlist if not _can_use_extract(hit)][:live_cap]
        if read_batch is not None:read_batch(batch)
        for hit in shortlist:
            if _can_use_extract(hit) or hit['url'] in batch:
                _evaluate_hit(hit)
            if len(direct_evidence)>=target:break
        hits_to_read=[]
    elif read_batch is not None and not (news or release):
        # Read at most the remaining candidate slots per wave. Relevance and
        # final ordering still run on the caller thread, in provider rank order.
        while len(direct_evidence)<target:
            batch=[]; batch_domains=set(domains)
            for hit in hits:
                url=hit['url'];domain=_host_key(url)
                if url in seen_urls or (not allow_same_domain and domain in domains):continue
                if not allow_same_domain and domain in batch_domains:break
                batch.append(hit);batch_domains.add(domain);seen_urls.add(url)
                if len(batch)>=target-len(direct_evidence):break
            if not batch:break
            batch_urls=[hit['url'] for hit in batch if not _can_use_extract(hit)]
            remaining=max(0,live_cap-live_reads)
            selected_reads=set(batch_urls[:remaining])
            read_batch(batch_urls[:remaining])
            for hit in batch:
                if _can_use_extract(hit) or hit['url'] in selected_reads:_evaluate_hit(hit)
            if live_reads>=live_cap:break
        hits_to_read=[]
    else:
        hits_to_read=hits
    for hit in hits_to_read:
        if hit['url'] in seen_urls: continue
        if news and listing_url(hit['url']): continue
        domain=_host_key(hit['url'])
        if not allow_same_domain and domain in domains: continue
        seen_urls.add(hit['url'])
        _evaluate_hit(hit)
        if not (news or release) and len(direct_evidence)>=target: break
        if release:
            verified_primary_reads=[
                p for p in direct_evidence
                if primary_flags.get(p['url']) and p.get('is_page_read') and not p.get('snippet_only') and not prerelease_flags.get(p['url'])
            ]
            has_release_index=any(
                index_flags.get(p['url']) or tracker_flags.get(p['url'])
                or urlsplit(p['url']).path.rstrip('/').casefold().endswith(('/releases','/releases.html','/downloads','/download'))
                for p in verified_primary_reads
            )
            if len(verified_primary_reads)>=3 or (len(verified_primary_reads)>=2 and has_release_index):
                break
        if news and not today_query and len(direct_evidence)>=target: break
        if today_query and len(today_evidence)>=target: break
        if not hit.get('from_llm_context') and live_reads>=live_cap: break

    if news and (len(today_evidence) if today_query else len(direct_evidence))<target:
        for hit in hits:
            if hit['url'] in seen_urls or listing_url(hit['url']): continue
            if not hit.get('from_llm_context') and live_reads>=live_cap: break
            seen_urls.add(hit['url'])
            _evaluate_hit(hit)
            if today_query and len(today_evidence)>=target: break
            if not today_query and len(direct_evidence)>=target: break
    if timings is not None:
        timings['relevance_ms']=timings.get('relevance_ms',0)+round(relevance_ms)

    news_recency_fallback=False
    news_recency_mixed=False
    if today_query:
        evidence=sorted(today_evidence,key=lambda p:(_parse_datetime(p.get('published','')) or datetime.min),reverse=True)[:target]
        if len(evidence)<target and recent_48h_evidence:
            need=target-len(evidence)
            seen_ev={p['url'] for p in evidence}
            seen_ev_domains={_host_key(p['url']) for p in evidence}
            ranked_48h=sorted(recent_48h_evidence,key=lambda p:(_parse_datetime(p.get('published','')) or datetime.min),reverse=True)
            distinct_48h=[]; secondary_48h=[]
            for p in ranked_48h:
                if p['url'] in seen_ev: continue
                host=_host_key(p['url'])
                if host not in seen_ev_domains:
                    seen_ev_domains.add(host)
                    distinct_48h.append(p)
                else:
                    secondary_48h.append(p)
            evidence.extend((distinct_48h+secondary_48h)[:need])
            if not today_evidence and evidence:
                news_recency_fallback=True
            elif len(evidence)>len(today_evidence):
                news_recency_mixed=True
    else:
        evidence=direct_evidence

    if release and evidence:
        primary_max=max(
            (sort_dates[p['url']] for p in evidence if primary_flags.get(p['url']) and sort_dates.get(p['url']) is not None),
            default=None,
        )
        def _release_sort_key(p):
            url=p['url']
            sd=sort_dates.get(url)
            is_primary=bool(primary_flags.get(url))
            is_feed=_is_feed_url(url)
            is_pre=bool(prerelease_flags.get(url))
            sv=semvers.get(url)
            eff_date=sd
            if not is_primary and primary_max is not None and sd is not None and sd<=primary_max+timedelta(days=21):
                eff_date=min(sd,primary_max)
            if primary_priority:
                return (
                    not is_feed,
                    is_primary,
                    not is_pre,
                    eff_date is not None,
                    eff_date or datetime.min.date(),
                    sv or (0,),
                    not index_flags.get(url,False),
                    bool(p.get('published')),
                    not _is_video_host(url),
                    not p.get('snippet_only'),
                )
            return (
                not is_feed,
                not is_pre,
                eff_date is not None,
                eff_date or datetime.min.date(),
                is_primary,
                sv or (0,),
                not index_flags.get(url,False),
                bool(p.get('published')),
                not _is_video_host(url),
                not p.get('snippet_only'),
            )
        evidence.sort(key=_release_sort_key,reverse=True)
        evidence=evidence[:target]
        remaining=sorted([p for p in candidates if p not in evidence],key=_release_sort_key,reverse=True)
        ordered=evidence+remaining
    elif news:
        evidence=evidence[:target]
        ordered=evidence+[p for p in candidates if p not in evidence]
    else:
        evidence=evidence[:target]
        ordered=evidence+[p for p in candidates if p not in evidence]
    source_limit=max(5,len(evidence))
    if reference_url:
        live=next((p for p in candidates if p.get('live_reference_read')),None)
        evidence=[live] if live else []
        if live:ordered=[live]+[p for p in ordered if p is not live]
    sources=[dict({'url':p['url'],'title':p['title'],'published':p.get('published',''),'retrieved':p['retrieved']},
                  **{k:p[k] for k in ('modified','crawled','verification') if p.get(k)}) for p in ordered[:source_limit]]
    if not evidence and not news:
        if reference_url:
            reasons=list(dict.fromkeys(p.get('read_error','') for p in candidates if p.get('read_error')))
            return {'text':'Brave araması çalıştı ancak istenen resmî canlı sıralama sayfası doğrudan doğrulanamadı. Üçüncü taraf sıralaması güncel resmî sonuç gibi sunulmadı.'+(' Erişim nedeni: '+' '.join(reasons) if reasons else ''),
                    'sources':sources,'evidence':[],'query':query,'recent':recent,'results':hits,'news':False}
        return {'text':'Arama sonuçları alındı ancak ilgili sayfa içeriği doğrulanamadı. Yanıt veya ilgisiz kaynak üretilmedi.',
                'sources':[],'evidence':[],'query':query,'recent':recent,'results':[],'news':False}
    def _ungrounded_release_page(p):
        if tracker_flags.get(p['url']):
            return False
        if primary_priority and primary_flags.get(p['url']) and not listing_url(p['url']) and not p.get('snippet_only'):
            return False
        return listing_url(p['url']) or not p.get('published')
    if release and evidence and all(_ungrounded_release_page(p) for p in evidence):
        return {'text':'Konuyla ilgili yayınlar bulundu ancak en son sürümün numarası ve yayın tarihi doğrulanamadı. Kategori sayfası veya tarihsiz içerik kesin son sürüm kanıtı sayılmadı.',
                'sources':sources,'evidence':[],'query':query,'recent':recent,'results':hits,'news':news}
    if yt_sub and not any(
            not p.get('snippet_only') and (urlsplit(p['url']).hostname or '') in ('youtube.com','www.youtube.com','m.youtube.com')
            and re.search(sub_pattern,p.get('text',''),re.I) for p in evidence):
        reasons=list(dict.fromkeys(p['read_error'] for p in evidence if p.get('read_error')))
        return {'text':'Web araması yapıldı ancak YouTube kanalından güncel abone/takipçi sayısı doğrulanamadı. Üçüncü taraf sayılarının ve arama özetlerinin güncel olduğu varsayılmadı; sayı uydurulmadı.'+(' Okuma nedeni: '+' '.join(reasons) if reasons else ''),
                'sources':sources,'evidence':[],'query':query,'recent':recent,'results':hits,'news':news}
    if news and not evidence:
        return {'text':'Güncel haber doğrulanamadı. Haber ana sayfası veya arama özeti tek başına haber kanıtı sayılmadı. '
                       'Doğrudan haberin yayın tarihi ve içeriği doğrulanamadı ya da son 48 saat aralığına uymadı; bilgi uydurulmadı.',
                'sources':sources,'evidence':[],'query':query,'recent':recent,'results':hits,'news':True}
    from ..time_format import format_source_datetime
    from .news_outcome import news_item_markdown
    heading = ('Son 24 saatte yayımlanmış haberler' if hour_24_query else
               'Son 24–48 saatin haberleri' if news_recency_fallback else
               'Bugünün ve önceki 48 saatin haberleri' if news_recency_mixed else
               'Dönemin haberleri' if news else 'Bulunan kaynaklar')
    entries = []
    for index, page in enumerate(evidence, 1):
        # Provider extracts remain evidence for verification. A raw Brave Context
        # response is neither a publisher excerpt nor a user-facing summary.
        excerpt = '' if page.get('from_llm_context') else re.sub(r'\s+', ' ', page['text']).strip()[:(260 if news else 500)]
        stamps = []
        for key, label in (('published', 'Yayın'), ('modified', 'Güncelleme'), ('crawled', 'Tarama')):
            if page.get(key):
                stamps.append(f'{label} {format_source_datetime(page[key])}')
        if excerpt and page.get('snippet_only'):
            excerpt = 'Arama özeti (sayfa okunamadı): ' + excerpt
        if not page.get('published'):
            stamps.insert(0, 'Yayın tarihi · Doğrulanamadı')
        body = '\n\n'.join(part for part in (excerpt, ' · '.join(stamps), f'[Kaynak {index}]') if part)
        entries.append(news_item_markdown(index, page['title'], body))
    if len(entries) > 1:
        entries.append('Birden fazla bağlantı, her iddianın bağımsız doğrulandığı anlamına gelmez.')
    text = '\n\n'.join((heading, *entries))
    return {'text':text,'sources':sources,'evidence':evidence,'query':query,'recent':recent,'results':hits,'news':news}


def summarize(url,reader=read_page):
    page=reader(url)
    return {'text':f"{page['title']}\nYayın/güncelleme: {page.get('published') or 'Doğrulanamadı'}\nAlınma: {page['retrieved']}\n\n"+page['text'][:1200],
            'sources':[{k:page.get(k,'') for k in ('title','url','published','retrieved')}], 'evidence':[page], 'query':'Bu sayfayı Türkçe kısaca özetle.', 'recent':False}

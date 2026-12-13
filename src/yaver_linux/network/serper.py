"""Official Serper.dev Google Search REST adapter.

No retries, no query credentials, bounded JSON, strict separation of search
snippets/answerBox/knowledgeGraph from verified direct page reads.
"""
from datetime import datetime
import http.client
import json
import re
import socket
import ssl
import time
import zlib

from ..credentials import SecretStore
from .errors import ResearchError
from .relevance import localization_params
from .services import PinnedHTTPS
from .web import publication_date, safe_url
from ..time_format import TURKEY_TZ

SERPER_HOST = 'google.serper.dev'
SERPER_PATH = '/search'
SERPER_NEWS_PATH = '/news'


def _is_unreadable_redirect(url):
    from urllib.parse import urlsplit
    p = urlsplit(str(url or ''))
    host = (p.hostname or '').lower().removeprefix('www.')
    path = (p.path or '').lower()
    if host == 'google.com' and path in ('/goto', '/url'):
        return True
    if host == 'news.google.com' and path.startswith('/rss/articles'):
        return True
    return False


def _is_social_noise(url):
    from urllib.parse import urlsplit
    p = urlsplit(str(url or ''))
    host = (p.hostname or '').lower().removeprefix('www.').removeprefix('m.')
    path = (p.path or '').lower()
    return host in ('instagram.com', 'facebook.com', 'tiktok.com') or (
        host in ('youtube.com', 'youtu.be') and path.startswith('/shorts/')
    )


def _clean_text(value, limit=800):
    text = re.sub(r'<[^>]*>', ' ', str(value or ''))
    text = re.sub(r'\s+', ' ', text).strip()
    return text[:limit]


def serper_locale(query, outbound='', kind='web', recent=False, language='auto', plan=None):
    """Choose general gl/hl/tbs parameters from query intent and plan without hardcoding software names."""
    loc = localization_params(query, outbound, kind, recent, plan=plan)
    if language == 'en':
        gl, hl = 'us', 'en'
    elif language == 'tr':
        gl, hl = 'tr', 'tr'
    elif loc.get('country') == 'TR' or loc.get('search_lang') == 'tr':
        gl, hl = 'tr', 'tr'
    else:
        gl, hl = 'us', 'en'
    tbs = ''
    freshness = loc.get('freshness', '')
    if freshness == 'pd':
        tbs = 'qdr:d'
    elif freshness == 'pw':
        tbs = 'qdr:w'
    return {'gl': gl, 'hl': hl, 'tbs': tbs}


_TR_MONTHS = {
    'oca': 1, 'ocak': 1, 'sub': 2, 'subat': 2, 'mar': 3, 'mart': 3,
    'nis': 4, 'nisan': 4, 'may': 5, 'mayis': 5, 'haz': 6, 'haziran': 6,
    'tem': 7, 'temmuz': 7, 'agu': 8, 'agustos': 8, 'eyl': 9, 'eylul': 9,
    'eki': 10, 'ekim': 10, 'kas': 11, 'kasim': 11, 'ara': 12, 'aralik': 12,
}


def _extract_date(raw_date, now=None):
    """Parse an explicit or explicit-relative date from Serper metadata; NEVER fabricate a missing date."""
    from datetime import timedelta
    from .relevance import fold
    if not isinstance(raw_date, str) or not raw_date.strip():
        return '', ''
    cleaned = raw_date.strip()
    iso = publication_date(cleaned)
    if iso:
        return iso, 'provider_metadata'
    ref = now or datetime.now(TURKEY_TZ)
    folded = fold(cleaned)
    m_rel = re.fullmatch(
        r'(\d{1,3})\s+(dakika|dk|saat|gun|hafta|minute|minutes|min|mins|hour|hours|hr|hrs|day|days|week|weeks)\s+(?:once|ago)',
        folded,
    )
    if m_rel:
        amount = int(m_rel[1])
        unit = m_rel[2]
        if unit in ('dakika', 'dk', 'minute', 'minutes', 'min', 'mins'):
            dt = ref - timedelta(minutes=amount)
        elif unit in ('saat', 'hour', 'hours', 'hr', 'hrs'):
            dt = ref - timedelta(hours=amount)
        elif unit in ('gun', 'day', 'days'):
            dt = ref - timedelta(days=amount)
        else:
            dt = ref - timedelta(weeks=amount)
        return dt.isoformat(timespec='seconds'), 'provider_relative'
    if folded in ('dun', 'yesterday'):
        return (ref - timedelta(days=1)).date().isoformat(), 'provider_relative'
    if folded in ('bugun', 'today'):
        return ref.date().isoformat(), 'provider_relative'
    m_tr = re.fullmatch(r'(\d{1,2})\s+([a-z]{3,8})\s+(20\d{2})', folded)
    if m_tr and m_tr[2] in _TR_MONTHS:
        try:
            dt = datetime(int(m_tr[3]), _TR_MONTHS[m_tr[2]], int(m_tr[1])).date()
            if dt <= ref.date():
                return dt.isoformat(), 'provider_metadata'
        except ValueError:
            pass
    return '', ''


def parse_serper_results(data, retrieved=None):
    """Normalize Serper JSON into Yaver discovery hits while preserving provenance & trust boundaries."""
    if not isinstance(data, dict):
        raise ResearchError('invalid_response', 'Google (Serper) yanıt biçimi geçersiz.')
    organic = data.get('organic')
    news_rows = data.get('news')
    answer_box = data.get('answerBox')
    knowledge_graph = data.get('knowledgeGraph')

    if organic is not None and not isinstance(organic, list):
        raise ResearchError('invalid_response', 'Google (Serper) sonuç listesi geçersiz.')
    if news_rows is not None and not isinstance(news_rows, list):
        raise ResearchError('invalid_response', 'Google (Serper) haber listesi geçersiz.')
    if answer_box is not None and not isinstance(answer_box, dict):
        answer_box = None
    if knowledge_graph is not None and not isinstance(knowledge_graph, dict):
        knowledge_graph = None

    retrieved_stamp = retrieved or datetime.now(TURKEY_TZ).isoformat(timespec='seconds')
    hits = []
    seen = set()

    def _append_hit(raw_url, title, snippet, *, rank, published, published_source, result_kind, extra=None):
        try:
            url = safe_url(raw_url)
        except ValueError:
            return
        if _is_unreadable_redirect(url):
            return
        if url in seen:
            return
        seen.add(url)
        hit = {
            'url': url,
            'target_url': url,
            'title': _clean_text(title or 'Kaynak', 200) or 'Kaynak',
            'snippet': _clean_text(snippet or '', 800),
            'published': published,
            'published_source': published_source if published else '',
            'retrieved': retrieved_stamp,
            'rank': rank,
            'result_kind': result_kind,
            'content_kind': 'web' if result_kind == 'organic' else result_kind,
            'is_official': False,
            'is_page_read': False,
            'verification_status': 'unverified_lead',
            'selection_reason': '',
            'low_quality_social': _is_social_noise(url),
            'snippet_only': True,
            'untrusted': True,
            'provider': 'Google (Serper)',
            'search_engine': 'serper',
        }
        if extra:
            hit.update(extra)
        hits.append(hit)

    # 1. Primary organic results (ordered by Serper position)
    for idx, item in enumerate((organic or [])[:20], 1):
        if not isinstance(item, dict):
            continue
        pos = item.get('position')
        rank = pos if isinstance(pos, int) and pos > 0 else idx
        pub, pub_src = _extract_date(item.get('date'))
        sitelinks = item.get('sitelinks')
        extra = {'sitelinks_count': len(sitelinks)} if isinstance(sitelinks, list) and sitelinks else None
        _append_hit(
            item.get('link'),
            item.get('title'),
            item.get('snippet') or item.get('description'),
            rank=rank,
            published=pub,
            published_source=pub_src,
            result_kind='organic',
            extra=extra,
        )
        if len(hits) >= 10:
            break

    # 2. News entries (if returned alongside or instead of organic)
    for idx, item in enumerate((news_rows or [])[:12], 1):
        if not isinstance(item, dict):
            continue
        pub, pub_src = _extract_date(item.get('date'))
        extra = {'source_name': _clean_text(item.get('source', ''), 120)} if item.get('source') else None
        _append_hit(
            item.get('link'),
            item.get('title'),
            item.get('snippet') or item.get('description'),
            rank=len(hits) + 1,
            published=pub,
            published_source=pub_src,
            result_kind='news',
            extra=extra,
        )
        if len(hits) >= 12:
            break

    # 3. Separate non-authoritative metadata blocks (answerBox / knowledgeGraph)
    # These are NEVER treated as verified page evidence; their links are secondary discovery leads only.
    serper_meta = {}
    if answer_box:
        ab_summary = _clean_text(
            answer_box.get('answer') or answer_box.get('snippet') or '', 500
        )
        ab_link = answer_box.get('link') or ''
        serper_meta['answer_box'] = {
            'title': _clean_text(answer_box.get('title', ''), 200),
            'snippet': ab_summary,
            'verified': False,
            'note': 'Arama motoru yanıt kutusu; doğrudan sayfa doğrulaması değildir.',
        }
        if ab_link and len(hits) < 12:
            ab_pub, ab_pub_src = _extract_date(answer_box.get('date'))
            _append_hit(
                ab_link,
                answer_box.get('title') or 'Kaynak',
                ab_summary,
                rank=len(hits) + 1,
                published=ab_pub,
                published_source=ab_pub_src,
                result_kind='answer_box',
                extra={'requires_page_verification': True},
            )

    if knowledge_graph:
        kg_link = knowledge_graph.get('website') or knowledge_graph.get('descriptionLink') or ''
        serper_meta['knowledge_graph'] = {
            'title': _clean_text(knowledge_graph.get('title', ''), 200),
            'type': _clean_text(knowledge_graph.get('type', ''), 120),
            'description': _clean_text(knowledge_graph.get('description', ''), 500),
            'verified': False,
            'note': 'Arama motoru bilgi kartı; birincil sayfa doğrulaması değildir.',
        }
        if kg_link and len(hits) < 12:
            _append_hit(
                kg_link,
                knowledge_graph.get('title') or 'Kaynak',
                knowledge_graph.get('description') or '',
                rank=len(hits) + 1,
                published='',
                published_source='',
                result_kind='knowledge_graph',
                extra={'requires_page_verification': True},
            )

    paa = data.get('peopleAlsoAsk')
    if isinstance(paa, list) and paa:
        paa_rows = []
        for item in paa[:5]:
            if not isinstance(item, dict):
                continue
            q_txt = _clean_text(item.get('question', ''), 180)
            s_txt = _clean_text(item.get('snippet', ''), 300)
            lnk = item.get('link') or ''
            if q_txt:
                paa_rows.append({'question': q_txt, 'snippet': s_txt, 'verified': False})
            if lnk and len(hits) < 12:
                _append_hit(
                    lnk,
                    item.get('title') or q_txt or 'Kaynak',
                    s_txt,
                    rank=len(hits) + 1,
                    published='',
                    published_source='',
                    result_kind='people_also_ask',
                    extra={'requires_page_verification': True},
                )
        if paa_rows:
            serper_meta['people_also_ask'] = paa_rows

    if not hits:
        raise ResearchError('empty', 'Google (Serper) bu sorgu için okunabilir sonuç döndürmedi.')

    credits_used = data.get('credits')
    if type(credits_used) is not int or credits_used < 0:
        credits_used = 1

    return {
        'hits': hits,
        'images': [],
        'provider': 'Google (Serper)',
        'search_engine': 'serper',
        'credits_used': credits_used,
        'metadata': serper_meta,
    }


class SerperSearch:
    """Official Serper.dev Google Search client adhering to SearchProvider protocol."""

    name = 'serper'
    supports_context = False

    def __init__(self, store=None, connection_factory=None):
        self.store = store or SecretStore()
        self.connection_factory = connection_factory or PinnedHTTPS
        self.trace = []

    def _authorized_key(self, query):
        from ..memory_store import credential
        if not isinstance(query, str) or not 2 <= len(query) <= 300 or credential(query):
            raise ResearchError('invalid_request', 'Arama sorgusu geçersiz veya gizli bilgi içeriyor.')
        try:
            key = self.store.get('serper-search')
        except ValueError:
            raise ResearchError(
                'auth',
                'Serper güvenli kimlik deposu okunamadı; anahtarı yeniden girmek yerine depo kilidini kontrol et.',
            ) from None
        if not key:
            raise ResearchError('auth', 'Serper API anahtarı eklenmedi; kredi tüketen istek yapılmadı.')
        return key

    @staticmethod
    def _error_message_from_body(raw):
        try:
            obj = json.loads(raw)
        except (ValueError, TypeError):
            return ''
        if isinstance(obj, dict):
            return str(obj.get('message') or obj.get('error') or '').casefold()
        return ''

    def _post_json(self, payload, *, path=SERPER_PATH, limit=1_000_000, timeout=10):
        key = self._authorized_key(payload.get('q', ''))
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        connection = None
        started = time.monotonic()
        event = {'provider': 'serper', 'host': SERPER_HOST, 'endpoint': path.lstrip('/') or 'search', 'status': None}
        self.trace.append(event)
        self.trace = self.trace[-8:]
        try:
            connection = self.connection_factory(
                SERPER_HOST, timeout=timeout, context=ssl.create_default_context()
            )
            connection.request(
                'POST',
                path,
                body=body,
                headers={
                    'X-API-KEY': key,
                    'Content-Type': 'application/json',
                    'Accept': 'application/json',
                    'Accept-Encoding': 'identity',
                    'User-Agent': 'YaverLinux/0.3',
                },
            )
            response = connection.getresponse()
            event['status'] = response.status
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise ResearchError('invalid_response', 'Google (Serper) yanıt boyutu sınırını aştı.')
            if str(response.getheader('Content-Encoding', '') or '').strip().lower() == 'gzip':
                try:
                    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
                    raw = decompressor.decompress(raw, limit + 1)
                    if decompressor.unconsumed_tail or not decompressor.eof or len(raw) > limit:
                        raise ResearchError('invalid_response', 'Google (Serper) sıkıştırılmış yanıtı geçersiz.')
                except zlib.error:
                    raise ResearchError('invalid_response', 'Google (Serper) sıkıştırılmış yanıtı çözümlenemedi.') from None

            if response.status in (400, 401, 402, 403):
                msg = self._error_message_from_body(raw)
                if any(tok in msg for tok in ('credit', 'quota', 'balance', 'limit exceeded')):
                    raise ResearchError(
                        'quota',
                        f'Serper kredi kotası doldu (HTTP {response.status}); yeni Google araması yapılamadı.',
                        response.status,
                    )
                if response.status in (401, 403) or any(tok in msg for tok in ('unauthorized', 'api key', 'invalid key', 'forbidden')):
                    raise ResearchError(
                        'auth',
                        f'Serper API anahtarı geçersiz veya reddedildi (HTTP {response.status}).',
                        response.status,
                    )
                raise ResearchError(
                    'http',
                    f'Google (Serper) arama isteğini kabul etmedi (HTTP {response.status}).',
                    response.status,
                )
            if response.status == 429:
                try:
                    retry_after = max(1, min(300, int(response.getheader('Retry-After', '60'))))
                except (TypeError, ValueError):
                    retry_after = 60
                msg = self._error_message_from_body(raw)
                if any(tok in msg for tok in ('credit', 'quota')):
                    raise ResearchError(
                        'quota',
                        'Serper kredi kotası doldu (HTTP 429); otomatik tekrar yapılmadı.',
                        429,
                        retry_after,
                    )
                raise ResearchError(
                    'rate_limit',
                    'Google (Serper) istek hız sınırına ulaşıldı (HTTP 429); otomatik tekrar yapılmadı.',
                    429,
                    retry_after,
                )
            if response.status >= 500:
                raise ResearchError(
                    'server',
                    f'Google (Serper) sunucusu geçici olarak erişilemiyor (HTTP {response.status}).',
                    response.status,
                )
            if response.status != 200:
                raise ResearchError(
                    'http',
                    f'Google (Serper) isteği tamamlanamadı (HTTP {response.status}).',
                    response.status,
                )
            mime = response.getheader('Content-Type', '').split(';')[0].strip().lower()
            if mime and mime != 'application/json':
                raise ResearchError('invalid_response', 'Google (Serper) yanıt biçimi JSON değil.')
            try:
                return json.loads(raw)
            except ValueError:
                raise ResearchError('invalid_response', 'Google (Serper) JSON yanıtı çözümlenemedi.') from None
        except ResearchError:
            raise
        except TimeoutError:
            raise ResearchError(
                'timeout',
                'Google (Serper) zaman aşımına uğradı; kredi tüketimi belirsiz olarak işlendi, otomatik tekrar yapılmadı.',
            ) from None
        except socket.gaierror:
            raise ResearchError(
                'dns',
                'Google (Serper) alan adı çözümlenemedi (DNS); internet ve DNS bağlantını kontrol et.',
            ) from None
        except ssl.SSLError:
            raise ResearchError(
                'tls',
                'Google (Serper) TLS sertifikası doğrulanamadı; güvenlik denetimi kapatılmadı.',
            ) from None
        except (OSError, http.client.HTTPException):
            raise ResearchError(
                'network',
                'Google (Serper) ağ bağlantısı kurulamadı; internet bağlantını kontrol et.',
            ) from None
        finally:
            event['duration_ms'] = round((time.monotonic() - started) * 1000)
            if connection is not None:
                connection.close()

    def search(self, query, kind='web', recent=False, *, gl='us', hl='en', num=10, tbs='', language='auto'):
        if kind not in ('web', 'news'):
            raise ResearchError('http', 'Google (Serper) bu sürümde yalnızca web ve haber aramalarını destekler.')
        count = max(1, min(20, int(num)))
        payload = {
            'q': query,
            'gl': str(gl or 'us').strip().lower()[:4] or 'us',
            'hl': str(hl or 'en').strip().lower()[:5] or 'en',
            'num': count,
        }
        if tbs:
            payload['tbs'] = str(tbs).strip()[:20]
        endpoint_path = SERPER_NEWS_PATH if kind == 'news' else SERPER_PATH
        data = self._post_json(payload, path=endpoint_path)
        return parse_serper_results(data)

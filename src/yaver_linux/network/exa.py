"""Exa Search leads. Indexed content is never a substitute for a direct read."""
from datetime import datetime, timezone
from http.client import HTTPException
import json
import re
import socket
import ssl
import time
from urllib.parse import urlsplit

from ..credentials import SecretStore
from .errors import ResearchError
from .services import PinnedHTTPS
from .web import publication_date, safe_url

HOST = 'api.exa.ai'
PATH = '/search'
RATES_MILLS = {'lite': 4, 'auto': 7}  # Thousandths of a US dollar per request.
MAX_RESPONSE = 1_000_000
_SITE = re.compile(r'\bsite:((?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[a-z0-9._~/%-]*)?)', re.I)


def payload(query, kind, mode, locale, plan, now=None):
    from .research_policy import window
    if kind not in ('web', 'news') or mode not in RATES_MILLS:
        raise ResearchError('invalid_request', 'Exa bu arama türünü veya modunu desteklemiyor.')
    domains = list(dict.fromkeys(_SITE.findall(query)))[:12]
    query = ' '.join(_SITE.sub('', query).split())
    query = re.sub(r'\(\s*(?:OR\s*)+\)', '', query, flags=re.I).strip()
    query = query.strip(' ()') or ' '.join(domains)
    if not query:
        raise ResearchError('invalid_request', 'Exa araması için bir konu belirt.')
    language = locale.get('search_lang')
    body = {
        'query': query,
        'type': mode,
        'numResults': 8,
        'contents': {'highlights': True},
    }
    if domains:
        body['includeDomains'] = domains
    if locale.get('country') in ('TR', 'US'):
        body['userLocation'] = locale['country']
    if language in ('tr', 'en'):
        body['objective'] = ('Türkçe yayımlanmış, konuyla doğrudan ilgili kaynaklara öncelik ver.'
                             if language == 'tr' else 'Prefer relevant English-language sources.')
    if kind == 'news':
        body['category'] = 'news'
    span = window(plan, now=now)
    if span:
        def iso(dt):
            return dt.astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
        body['startPublishedDate'], body['endPublishedDate'] = map(iso, span)
    return body


def _clean(value, limit):
    if not isinstance(value, str):
        return ''
    return ' '.join(re.sub(r'<[^>]*>', ' ', value[:16000]).split())[:limit]


def parse(data, kind):
    if not isinstance(data, dict) or not isinstance(data.get('results'), list):
        raise ResearchError('invalid_response', 'Exa geçerli bir arama yanıtı göndermedi.')
    hits = []
    seen = set()
    for row in data['results'][:10]:
        if not isinstance(row, dict):
            continue
        raw_url = row.get('url') or row.get('id')
        try:
            url = safe_url(raw_url)
        except ValueError:
            continue
        if url in seen:
            continue
        seen.add(url)
        highlights = row.get('highlights')
        excerpt = ' '.join(_clean(p, 800) for p in highlights[:3]) if isinstance(highlights, list) else ''
        raw_pub = row.get('publishedDate') or row.get('published_date') or row.get('published')
        published = publication_date(raw_pub)
        hits.append({
            'url': url,
            'title': _clean(row.get('title'), 300) or 'Kaynak',
            'snippet': excerpt[:1200] or _clean(row.get('text'), 1200),
            'published': published,
            'published_source': 'provider_metadata' if published else '',
            'author': _clean(row.get('author'), 160),
            'source_host': urlsplit(url).hostname or '',
            'provider': 'Exa',
            'search_engine': 'exa',
            'content_kind': kind,
            'verification_status': 'unverified_lead',
        })
    return {'provider': 'Exa', 'hits': hits, 'images': []}


class ExaSearch:
    def __init__(self, secrets=None, connection=None):
        self.secrets = secrets or SecretStore()
        self.connection = connection or PinnedHTTPS
        self.trace = []

    def search(self, query, *, kind, mode, locale, plan, reserve):
        body = payload(query, kind, mode, locale, plan)
        try:
            key = self.secrets.get('exa-search')
        except (ValueError, OSError):
            raise ResearchError('auth', 'Exa anahtarı güvenli kimlik deposundan okunamadı.') from None
        if not key:
            raise ResearchError('auth', 'Exa API anahtarı bulunamadı. Ayarlardan güvenli kimlik deposuna kaydet.')
        conn = self.connection(HOST, timeout=8, context=ssl.create_default_context())
        status = None
        try:
            reserve()
            started = time.monotonic()
            try:
                conn.request('POST', PATH, body=json.dumps(body, ensure_ascii=False).encode(),
                             headers={'x-api-key': key, 'Content-Type': 'application/json',
                                      'Accept': 'application/json', 'Accept-Encoding': 'identity'})
                response = conn.getresponse()
                status = response.status
                if status != 200:
                    retry = response.getheader('Retry-After', '')
                    retry = min(300, int(retry)) if isinstance(retry, str) and re.fullmatch(r'[0-9]{1,5}', retry) else 60
                    code, message = {
                        400: ('invalid_request', 'Exa arama parametrelerini kabul etmedi.'),
                        401: ('auth', 'Exa API anahtarı doğrulanamadı.'),
                        402: ('quota', 'Exa arama kredisi yetersiz. Exa panelindeki bakiyeyi kontrol et.'),
                        403: ('forbidden', 'Exa bu anahtara arama izni vermedi.'),
                        429: ('rate_limit', 'Exa geçici istek sınırına ulaştı. Biraz sonra tekrar dene.'),
                    }.get(status, ('http', 'Exa aramayı tamamlayamadı.'))
                    raise ResearchError(code, message, status, retry)
                wire = response.read(MAX_RESPONSE + 1)
                if len(wire) > MAX_RESPONSE:
                    raise ResearchError('invalid_response', 'Exa yanıtı boyut sınırını aştı.')
                try:
                    data = json.loads(wire)
                except (ValueError, UnicodeError):
                    raise ResearchError('invalid_response', 'Exa geçerli bir arama yanıtı göndermedi.') from None
                return parse(data, kind)
            except TimeoutError:
                raise ResearchError('timeout', 'Exa zamanında yanıt vermedi.') from None
            except socket.gaierror:
                raise ResearchError('dns', 'Exa sunucusunun alan adı çözümlenemedi.') from None
            except ssl.SSLError:
                raise ResearchError('tls', 'Exa ile güvenli TLS bağlantısı kurulamadı.') from None
            except (OSError, HTTPException):
                raise ResearchError('network', 'Exa sunucusuna bağlanılamadı.') from None
            finally:
                self.trace.append({'provider': 'exa', 'host': HOST, 'endpoint': 'search', 'status': status,
                                   'duration_ms': round((time.monotonic() - started) * 1000)})
        finally:
            conn.close()

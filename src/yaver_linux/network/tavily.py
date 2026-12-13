"""Tavily Search REST adapter. Returned text and timestamps are discovery leads."""
from datetime import timedelta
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

HOST = 'api.tavily.com'
CREDITS = {'basic': 1, 'advanced': 2}
MAX_RESPONSE = 1_000_000


def payload(query, kind, mode, locale, plan, now=None):
    from .research_policy import window
    if kind not in ('web', 'news') or mode not in CREDITS:
        raise ResearchError('invalid_request', 'Tavily bu arama türünü veya modunu desteklemiyor.')
    body = dict(query=query, topic='news' if kind == 'news' else 'general',
                search_depth=mode, max_results=8, include_answer=False, include_raw_content=False,
                include_usage=True, safe_search=True)
    if locale.get('search_lang') in ('tr', 'en'):
        body['language'] = locale['search_lang']
    country = {'TR': 'turkey', 'US': 'united states'}.get(locale.get('country'))
    if kind == 'web' and country:
        body['country'] = country
    span = window(plan, now)
    if span:
        # The API accepts only dates. Widen the date hints; the publisher
        # timestamp is then checked against the exact local window in Yaver.
        body.update(start_date=(span[0].date()-timedelta(days=1)).isoformat(),
                    end_date=(span[1].date()+timedelta(days=1)).isoformat(),
                    include_published_date=True, filter_by_published_date=True)
    return body


def parse(data, kind):
    if not isinstance(data, dict) or not isinstance(data.get('results'), list):
        raise ResearchError('invalid_response', 'Tavily geçerli bir arama yanıtı göndermedi.')
    hits = []
    seen = set()
    for row in data['results'][:8]:
        if not isinstance(row, dict):
            continue
        try:
            url = safe_url(row.get('url'))
        except ValueError:
            continue
        if url in seen:
            continue
        seen.add(url)
        title = row.get('title')
        content = row.get('content')
        published = publication_date(row.get('published_date'))
        hits.append(dict(url=url, title=' '.join(title[:1000].split())[:300] if isinstance(title, str) else 'Kaynak',
                         snippet=' '.join(content[:8000].split())[:1200] if isinstance(content, str) else '',
                         published=published, published_source='provider_metadata' if published else '',
                         source_host=urlsplit(url).hostname or '', content_kind=kind,
                         verification_status='unverified_lead'))
    return dict(provider='Tavily', hits=hits, images=[])


class TavilySearch:
    def __init__(self, secrets=None, connection=None):
        self.secrets = secrets or SecretStore()
        self.connection = connection or PinnedHTTPS
        self.trace = []

    def _request(self, method, path, body, reserve):
        try:
            key = self.secrets.get('tavily-search')
        except (ValueError, OSError):
            raise ResearchError('auth', 'Tavily anahtarı güvenli kimlik deposundan okunamadı.') from None
        if not key:
            raise ResearchError('auth', 'Tavily API anahtarı bulunamadı. Ayarlardan güvenli biçimde kaydet.')
        conn = self.connection(HOST, timeout=8, context=ssl.create_default_context())
        status = None
        try:
            reserve()
            started = time.monotonic()
            try:
                conn.request(method, path, body=json.dumps(body, ensure_ascii=False).encode() if body is not None else None,
                             headers={'Authorization': 'Bearer '+key, 'Content-Type': 'application/json',
                                      'Accept': 'application/json', 'Accept-Encoding': 'identity'})
                response = conn.getresponse()
                status = response.status
                if status != 200:
                    retry = response.getheader('Retry-After', '')
                    retry = min(300, int(retry)) if isinstance(retry, str) and re.fullmatch(r'[0-9]{1,5}', retry) else 60
                    code, message = {
                        400: ('invalid_request', 'Tavily arama parametrelerini kabul etmedi.'),
                        401: ('auth', 'Tavily API anahtarı doğrulanamadı.'),
                        403: ('forbidden', 'Tavily bu anahtara erişim izni vermedi.'),
                        422: ('invalid_request', 'Tavily arama isteğini işleyemedi.'),
                        429: ('rate_limit', 'Tavily geçici istek sınırına ulaştı. Biraz sonra tekrar dene.'),
                        432: ('quota', 'Tavily planının kredi sınırı doldu.'),
                        433: ('quota', 'Tavily kullandıkça öde sınırına ulaştı.'),
                        434: ('provider', 'Tavily canlı içerik okuması geçici olarak kullanılamıyor.'),
                    }.get(status, ('http', 'Tavily isteği tamamlanamadı.'))
                    raise ResearchError(code, message, status, retry)
                wire = response.read(MAX_RESPONSE + 1)
                if len(wire) > MAX_RESPONSE:
                    raise ResearchError('invalid_response', 'Tavily yanıtı boyut sınırını aştı.')
                try:
                    return json.loads(wire)
                except (ValueError, UnicodeError):
                    raise ResearchError('invalid_response', 'Tavily geçerli bir yanıt göndermedi.') from None
            except TimeoutError:
                raise ResearchError('timeout', 'Tavily zamanında yanıt vermedi.') from None
            except socket.gaierror:
                raise ResearchError('dns', 'Tavily sunucusunun alan adı çözümlenemedi.') from None
            except ssl.SSLError:
                raise ResearchError('tls', 'Tavily ile güvenli TLS bağlantısı kurulamadı.') from None
            except (OSError, HTTPException):
                raise ResearchError('network', 'Tavily sunucusuna bağlanılamadı.') from None
            finally:
                self.trace.append(dict(provider='tavily', host=HOST, endpoint=path, status=status,
                                       duration_ms=round((time.monotonic()-started)*1000)))
        finally:
            conn.close()

    def search(self, query, *, kind, mode, locale, plan, reserve):
        return parse(self._request('POST', '/search', payload(query, kind, mode, locale, plan), reserve), kind)

    def usage(self):
        data = self._request('GET', '/usage', None, lambda: None)
        account = data.get('account') if isinstance(data, dict) else None
        if isinstance(account, dict):
            used, limit = account.get('plan_usage'), account.get('plan_limit')
            if all(type(v) is int and v >= 0 for v in (used, limit)):
                return dict(used=used, limit=limit, remaining=max(0, limit-used))
        raise ResearchError('invalid_response', 'Tavily plan bakiyesini doğrulayan yanıt alınamadı.')

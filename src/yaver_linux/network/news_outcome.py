"""User-facing reasons and formatting shared by live and cached news."""

import re
from urllib.parse import urlsplit


NEWS_REASONS = {
    'complete': 'Haber araştırması tamamlandı.',
    'limited_coverage': 'Sınırlı sayıda farklı gelişme doğrulanabildi.',
    'no_evidence': 'Okunan kaynaklarda istenen dönem için doğrulanabilir haber bulunamadı.',
    'page_unreadable': 'Bazı haber sayfaları okunamadı.',
    'publication_date': 'Bazı haberlerin yayın tarihi doğrulanamadı.',
    'outside_publication_window': 'Bazı haberler istenen dönem dışında yayımlandı.',
    'event_date': 'Bazı olayların istenen dönemde gerçekleştiği doğrulanamadı.',
    'independent_sources': 'Bazı iddialar için yeterli bağımsız teyit bulunamadı.',
    'provider_connection': 'Arama sağlayıcısıyla bağlantı kurulamadı.',
    'provider_quota': 'Arama sağlayıcısının kullanım sınırına ulaşıldı.',
    'provider_access': 'Arama sağlayıcısına erişim doğrulanamadı.',
    'model_timeout': 'Yapay zekâ modeli zamanında yanıt vermedi.',
    'research_timeout': 'Araştırmanın toplam süresi doldu.',
    'verification_budget': 'Ek araştırma ve doğrulama için yeterli süre kalmadı.',
}


def message(reason):
    return NEWS_REASONS.get(reason, NEWS_REASONS['no_evidence'])


def news_item_markdown(index, headline, body):
    title = ' '.join(str(headline or '').split())
    return f'### {index}. {title}\n\n{body.strip()}'


def format_news_headings(text):
    def heading(match):
        title = match['title'].strip()
        if title.startswith('**') and title.endswith('**'):
            title = title[2:-2]
        return f"### {match['number']}. {title}"

    return re.sub(r'^[ \t]*(?:#{1,5}[ \t]+)?(?P<number>\d{1,2})[.)][ \t]+(?P<title>[^\n]+)$',
                  heading, text, flags=re.M)


def resolve_news_sources(text, sources):
    """Use canonical URLs from dated article evidence in the final answer."""

    from .news_agenda import article_identity
    from .web import listing_url

    def key(url):
        try:
            parsed = urlsplit(url)
            if parsed.scheme not in ('http', 'https'):
                return None
            if listing_url(url) and not re.fullmatch(r'p=\d+', parsed.query):
                return None
            if parsed.path.rstrip('/').rsplit('/', 1)[-1].casefold() in ('blog', 'releases', 'updates', 'press', 'articles'):
                return None
            host, path, query = article_identity(url)
            return host, path.removesuffix('/amp'), query
        except ValueError:
            return None

    known = {}
    for source in sources:
        identity = key(source.get('url', ''))
        if not (identity and identity[0] and source.get('published')):
            continue
        prov = str(source.get('provenance') or '')
        pub_src = str(source.get('published_source') or '')
        if prov != 'search_lead' or pub_src in ('provider_metadata', 'publisher_feed'):
            known[identity] = source
    matched = {}

    def canonical_link(match):
        raw = match[0]
        stripped = raw.rstrip('.,;')
        identity = key(stripped)
        source = known.get(identity)
        if not source and identity:
            host, path, query = identity
            # Some model links omit a short final clause of an otherwise exact
            # article slug. Require a unique same-publisher evidence match.
            if len(path.rsplit('/', 1)[-1].split('-')) >= 4:
                variants = [
                    entry for (known_host, known_path, known_query), entry in known.items()
                    if known_host == host and known_query == query
                    and known_path.startswith(path + '-')
                    and 0 < len(known_path) - len(path) <= 20
                    and '/' not in known_path[len(path):]
                ]
                if len(variants) == 1:
                    source = variants[0]
        if not source:
            return raw
        matched[source['url']] = source
        return source['url'] + raw[len(stripped):]

    canonical = re.sub(r'https?://[^\s<>)\]]+', canonical_link, text)

    def _source_ref(match):
        idx = int(match.group(1)) - 1
        if 0 <= idx < len(sources):
            cand = sources[idx]
            ident = key(cand.get('url', ''))
            verified = known.get(ident)
            if verified:
                matched[verified['url']] = verified
        return match.group(0)

    re.sub(r'\[Kaynak\s+([1-9][0-9]?)\]', _source_ref, canonical)
    return canonical, list(matched.values())


def cited_news_sources(text, sources):
    return resolve_news_sources(text, sources)[1]


_SECTION_STOPWORDS = frozenset({
    've', 'ile', 'icin', 'bir', 'bu', 'da', 'de', 'ki', 'mi', 'mu', 'olan', 'olarak', 'gibi', 'daha',
    'yeni', 'son', 'bugun', 'dun', 'aralik', 'kasim', 'ekim', 'eylul', 'agustos', 'temmuz', 'haziran',
    'mayis', 'nisan', 'mart', 'subat', 'ocak', 'tsi', 'yayin', 'tarihi', 'haber', 'haberleri', 'duyurdu',
    'acikladi', 'yayinlandi', 'yayimlandi', 'cikti', 'guncelleme', 'guncellemesi', 'surumu', 'surum',
    'the', 'and', 'for', 'with', 'from', 'into', 'that', 'this', 'its', 'new', 'out', 'now', 'all',
    'are', 'was', 'has', 'have', 'will', 'can', 'their', 'about', 'after', 'first', 'more', 'over',
    'www', 'com', 'org', 'net', 'news', 'tech', 'html', 'article', 'articles', 'blog', 'post',
})


def _news_tokens(text):
    from ..memory_store import fold

    folded = fold(str(text or ''))
    raw = re.findall(r'[a-z0-9]{3,}', folded)
    out = set()
    for tok in raw:
        if tok in _SECTION_STOPWORDS:
            continue
        if tok.isdigit() and len(tok) <= 2:
            continue
        out.add(tok)
    return out


def match_news_section_sources(section_text, sources):
    """Match a single news section against verified dated direct articles from tool evidence.

    Always prefers explicit inline URL / [Kaynak N] citations first; falls back to high-confidence
    title/slug token matching strictly against verified dated direct articles (never listing pages,
    undated items, or unverified search leads).
    """
    direct = cited_news_sources(section_text, sources)
    if direct:
        return direct

    from .news_agenda import article_identity
    from .web import listing_url

    sec_tokens = _news_tokens(section_text)
    if not sec_tokens:
        return []
    first_line = str(section_text or '').strip().splitlines()[0] if str(section_text or '').strip() else ''
    head_tokens = _news_tokens(first_line)

    scored = []
    for source in sources or ():
        url = str(source.get('url') or '').strip()
        if not (url and source.get('published')):
            continue
        prov = str(source.get('provenance') or '')
        pub_src = str(source.get('published_source') or '')
        if prov == 'search_lead' and pub_src not in ('provider_metadata', 'publisher_feed'):
            continue
        try:
            parsed = urlsplit(url)
            if parsed.scheme not in ('http', 'https'):
                continue
            if listing_url(url) and not re.fullmatch(r'p=\d+', parsed.query):
                continue
            if parsed.path.rstrip('/').rsplit('/', 1)[-1].casefold() in ('blog', 'releases', 'updates', 'press', 'articles'):
                continue
            host, path, _ = article_identity(url)
            if not host:
                continue
        except ValueError:
            continue

        title_slug_tokens = _news_tokens(f"{source.get('title', '')} {path.replace('/', ' ').replace('-', ' ')}")
        if not title_slug_tokens:
            continue
        overlap_all = sec_tokens & title_slug_tokens
        overlap_head = head_tokens & title_slug_tokens
        # Filter out pure year tokens (e.g. 2026) when counting distinctive matches
        distinctive_all = {t for t in overlap_all if not re.fullmatch(r'20\d{2}', t)}
        distinctive_head = {t for t in overlap_head if not re.fullmatch(r'20\d{2}', t)}
        # Require either >=2 distinctive shared tokens OR >=1 long distinctive token (>=5 chars) in the headline
        long_head = {t for t in distinctive_head if len(t) >= 5}
        if len(distinctive_all) >= 2 or len(long_head) >= 1:
            score = len(distinctive_head) * 3 + len(distinctive_all) * 2 + (1 if host.split('.')[0] in sec_tokens else 0)
            scored.append((score, source))

    if not scored:
        return []
    scored.sort(key=lambda item: item[0], reverse=True)
    return [scored[0][1]]

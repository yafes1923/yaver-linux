"""Free, robots-compliant public X (Twitter) Turkey trends collector and formatter.

Never bypasses authentication or bot walls, never fabricates trends, and never
invents reasons for a trend without verified news-cache support.
"""
from datetime import datetime, timedelta, timezone
import html as html_mod
from http.client import HTTPException
import re

from .relevance import fold
from .research_cache import AGENDA_MAX_AGE, FEED_MAX_AGE, SCHEMA_VERSIONS, X_TRENDS_MAX_AGE
from .web import read_document, request
from ..time_format import TURKEY_TZ

X_TRENDS_SCHEMA_VERSION = SCHEMA_VERSIONS['x_trends']
TRENDS_URL = 'https://getdaytrends.com/turkey/'
TRENDS_SOURCE_LABEL = 'GetDayTrends (Türkiye X trend takipçisi)'

_TREND_STOP = frozenset({
    'turkiye', 'bugun', 'gundem', 'haber', 'son', 'dakika', 'yeni', 'bir', 'icin',
    'ile', 've', 'ama', 'gibi', 'olan', 'olarak', 'daha', 'cok', 'kadar', 'gunu',
    'gun', 'yil', 'ay', 'saat', 'hafta', 'kadin', 'erkek', 'turk', 'istanbul', 'ankara',
    'parti', 'meclis', 'meclisi', 'bakan', 'bakanlik', 'bakanligi', 'baskan', 'baskani',
})


def parse_getdaytrends_html(raw_html):
    """Extract ordered, deduplicated Turkey X trending topics from getdaytrends.com."""
    text = str(raw_html or '')
    matches = re.findall(
        r'<td\s+class="main"[^>]*>.*?<a[^>]*>(.*?)</a>.*?'
        r'(?:<span\s+class="small\s+text-muted"[^>]*>(.*?)</span>)?',
        text,
        re.S | re.I,
    )
    items = []
    seen = set()
    for rank, (raw_name, raw_vol) in enumerate(matches, start=1):
        name = html_mod.unescape(re.sub(r'<[^>]+>', '', raw_name or '')).strip()
        vol = html_mod.unescape(re.sub(r'<[^>]+>', '', raw_vol or '')).strip()
        if not name or len(name) > 90:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        items.append({'rank': rank, 'topic': name, 'volume': vol})
        if len(items) >= 25:
            break
    return items


def _topic_tokens(topic):
    """Split hashtags, CamelCase, and acronym boundaries into normalized search tokens."""
    clean = str(topic or '').lstrip('#').strip()
    # Split CamelCase & acronyms: "OgretmenlerGunu" -> "Ogretmenler Gunu", "FONlarSoyuldu" -> "FON lar Soyuldu"
    spaced = re.sub(r'([a-zçğıöşü])([A-ZÇĞİÖŞÜ])', r'\1 \2', clean)
    spaced = re.sub(r'([A-ZÇĞİÖŞÜ]{2,})([a-zçğıöşü]{2,})', r'\1 \2', spaced)
    spaced = re.sub(r'([A-ZÇĞİÖŞÜ]+)([A-ZÇĞİÖŞÜ][a-zçğıöşü])', r'\1 \2', spaced)
    spaced = re.sub(r'[_-]+', ' ', spaced)
    folded = fold(spaced)
    phrase = ' '.join(folded.split())
    tokens = [t for t in re.findall(r'[a-z0-9]{3,}', phrase) if t not in _TREND_STOP]
    return phrase, tokens


def _token_matches_word(tok, words):
    """Match exact word or Turkish inflected form (e.g. 'yazici' matches 'yazicinin', 'cetin' matches 'cetini')."""
    if tok in words:
        return True
    if len(tok) >= 5:
        for w in words:
            if w.startswith(tok) and len(w) <= len(tok) + 6:
                return True
    return False


def enrich_trends_with_news(data, news_items, *, now=None, previous_data=None):
    """Attach verified news-cache context to X trends; explicitly mark unverified ones."""
    if not data or not data.get('trends'):
        return data
    prev_seen = {}
    for old in ((previous_data or {}).get('trends') or ()):
        k = str(old.get('topic') or '').casefold()
        if k:
            prev_seen[k] = old.get('first_seen') or (previous_data or {}).get('retrieved', '')

    from .news_agenda import _stamp
    stamp = now or _stamp(data.get('retrieved')) or datetime.now(timezone.utc)
    now_iso = stamp.isoformat(timespec='seconds')
    indexed = []
    for item in (news_items or ()):
        hl = str(item.get('headline') or item.get('title') or '').strip()
        body = str(item.get('body') or item.get('text') or '')[:500].strip()
        hl_fold = fold(hl)
        srcs = item.get('sources') or ()
        src0 = srcs[0] if srcs else {}
        published = item.get('published') or src0.get('published') or ''
        published_at = _stamp(published)
        url = src0.get('url') or item.get('id') or ''
        if not url.startswith('https://') or not published_at or not stamp - timedelta(hours=48) <= published_at <= stamp:
            continue
        indexed.append({
            'headline': hl,
            'body': body,
            'hl_fold': hl_fold,
            'hl_tokens': set(re.findall(r'[a-z0-9]{3,}', hl_fold)),
            'publisher': item.get('publisher') or src0.get('publisher') or '',
            'url': url,
            'published': published,
        })

    enriched = []
    for t in data['trends']:
        topic = str(t.get('topic') or '').strip()
        if not topic:
            continue
        phrase, tokens = _topic_tokens(topic)
        best = None
        best_score = 0
        for art in indexed:
            score = 0
            if len(tokens) >= 2 and re.search(r'(?<!\w)' + re.escape(phrase) + r'(?!\w)', art['hl_fold']):
                score += 8
            elif len(tokens) >= 3 and all(_token_matches_word(tok, art['hl_tokens']) for tok in tokens):
                score += 5
            if score > best_score:
                best_score = score
                best = art

        key = topic.casefold()
        first_seen = prev_seen.get(key) or t.get('first_seen') or now_iso
        freshness = 'continuing' if key in prev_seen else 'new'
        entry = dict(t, first_seen=first_seen, freshness=freshness)
        if best and best_score >= 4:
            # Prefer clean, complete first sentence from verified news body, else clean headline
            reason = best['headline']
            if best['body'] and len(best['body']) >= 25:
                first_sent = re.split(r'(?<=[.!?])\s+', best['body'].strip(), maxsplit=1)[0]
                if (25 <= len(first_sent) <= 220
                        and not first_sent.endswith(('...', '…'))
                        and '©' not in first_sent
                        and not re.search(r'\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}', first_sent)):
                    reason = first_sent
            entry.update(
                verified=True,
                reason=reason,
                matched_publisher=best['publisher'],
                matched_url=best['url'],
                matched_published=best['published'],
            )
        else:
            entry.update(
                verified=False,
                reason='',
                matched_publisher='',
                matched_url='',
                matched_published='',
            )
        enriched.append(entry)

    return dict(data, schema_version=X_TRENDS_SCHEMA_VERSION, trends=enriched)


def _load_cached_news_items(cache):
    if not cache or not cache.usable:
        return []
    items = []
    seen = set()
    for key in ('turkey:today', 'turkey:24h', 'world:24h', 'economy:today', 'technology:today'):
        stored, _ = cache.get('agenda', key, AGENDA_MAX_AGE)
        if stored and stored.get('items'):
            for it in stored['items']:
                u = it.get('id') or ''
                if u not in seen:
                    seen.add(u)
                    items.append(it)
    # Also scan fresh cached RSS feeds across Turkish/world/economy/tech categories for broader verified coverage
    try:
        from .background_worker import category_sources
        from .ready_agenda import clean_headline, clean_summary
        for cat in ('turkey', 'world', 'economy', 'technology'):
            for src in category_sources(cat):
                fd, _ = cache.get('feed', src[2], FEED_MAX_AGE)
                for row in ((fd or {}).get('rows') or ())[:30]:
                    u = row.get('url') or ''
                    if not u or u in seen:
                        continue
                    seen.add(u)
                    hl = clean_headline(row.get('title', ''), row.get('text', ''))
                    body = clean_summary(hl, row)
                    items.append({
                        'id': u,
                        'headline': hl,
                        'body': body or hl,
                        'publisher': row.get('publisher_name') or row.get('publisher_id') or '',
                        'published': row.get('published', ''),
                        'sources': [{'url': u, 'publisher': row.get('publisher_name') or row.get('publisher_id') or ''}],
                    })
    except Exception:
        pass
    return items


def fetch_turkey_trends(*, cache=None, force=False, doc_reader=None):
    """Fetch or return cached Turkey X trends from a public, robots-allowed tracker."""
    previous = None
    if cache:
        stored, age = cache.get('x_trends', 'turkey', X_TRENDS_MAX_AGE)
        previous = stored
        if not force and stored and stored.get('trends'):
            # Re-enrich cleanly if cached trends predate schema v2 or news agenda build
            if stored.get('schema_version') != X_TRENDS_SCHEMA_VERSION or not any('verified' in t for t in stored['trends']):
                news_items = _load_cached_news_items(cache)
                if news_items:
                    stored = enrich_trends_with_news(stored, news_items, previous_data=stored)
                    cache.put('x_trends', 'turkey', stored)
            return dict(stored, cached=True, cache_age_seconds=round(age, 1))
    reader = doc_reader or (lambda url: read_document(url, fetch=lambda u: request(u, limit=250_000, timeout=7)))
    retrieved = datetime.now(timezone.utc).astimezone(TURKEY_TZ).isoformat(timespec='seconds')
    try:
        doc = reader(TRENDS_URL)
        trends = parse_getdaytrends_html(doc.get('text', ''))
        if not trends:
            return {'status': 'empty', 'trends': [], 'url': TRENDS_URL, 'retrieved': retrieved, 'cached': False}
        data = {
            'status': 'ok',
            'trends': trends,
            'url': doc.get('url') or TRENDS_URL,
            'title': TRENDS_SOURCE_LABEL,
            'retrieved': doc.get('retrieved') or retrieved,
            'cached': False,
            'cache_age_seconds': 0.0,
        }
        news_items = _load_cached_news_items(cache) if cache else []
        data = enrich_trends_with_news(data, news_items, previous_data=previous)
        if cache:
            cache.put('x_trends', 'turkey', data)
        return data
    except (ValueError, OSError, HTTPException):
        return {'status': 'unavailable', 'trends': [], 'url': TRENDS_URL, 'retrieved': retrieved, 'cached': False}


_ACCUSATION_RE = re.compile(
    r'(?:hirsiz|soygun|ihanet|vatanaihanet|hapse|tutuklan|yolsuzluk|orgut|cetesi|dolandirici|istifa|skandal)',
    re.I,
)
_CAMPAIGN_RE = re.compile(
    r'(?:karsilansin|geriode|geriodeme|dengeyisaglar|hakkimiz|magdur|atama|kademe|eyt|staj|tasarruf|stopaj|anapara|talebi|istiyoruz|bekliyor|destek|bir\s*olsun)',
    re.I,
)


def _classify_unverified_trend(topic, phrase):
    """Honest, non-fabricating classification for trends lacking verified news corroboration."""
    blob = fold(str(topic or '') + ' ' + str(phrase or '')).replace(' ', '')
    if _ACCUSATION_RE.search(blob):
        return (
            'allegation',
            'Sosyal medyada dolaşan iddia/suçlama etiketi; doğrulanmış güncel haber kaynağıyla teyit edilmedi (kesin olgu olarak değerlendirilmez).',
        )
    if _CAMPAIGN_RE.search(blob):
        return (
            'campaign',
            'Sosyal medyada yürütülen talep/kampanya etiketi; ilgili konuda bağımsız güncel haber eşleşmesi henüz doğrulanmadı.',
        )
    return (
        'unexplained',
        'Bağlamı güncel ücretsiz haber kaynaklarından henüz doğrulanamadı.',
    )


# Domain campaign roots so closely related campaign hashtags (e.g. multiple fund-investor
# hashtags using different spellings/abbreviations like PPF + Fon + Stopaj + Anapara)
# group into ONE single campaign cluster instead of monopolizing multiple agenda slots,
# while avoiding overly broad keywords that would merge unrelated news/events.
_CAMPAIGN_DOMAINS: tuple[tuple[str, frozenset[str]], ...] = (
    ('fon_yatirimci', frozenset({'fon', 'fonlar', 'fonlara', 'ppf', 'stopaj', 'anapara', 'tamodeme', 'fonmagduru', 'spk'})),
    ('emeklilik_eyt', frozenset({'eyt', 'kademe', 'staj', 'ciraklik', 'emekli', 'emekliye', 'intibak'})),
    ('atama_egitim', frozenset({'atama', 'ogretmen', 'meb', 'mulakat', 'kontenjan'})),
    ('asgari_ucret', frozenset({'asgari', 'asgariucret'})),
)

# Generic Turkish nouns that can appear across completely unrelated events and must NOT
# cause false-positive single-token or prefix-stem merging.
_GENERIC_EVENT_TOKENS = frozenset({
    'belediye', 'belediyesi', 'universite', 'universitesi', 'hastane', 'hastanesi',
    'ekonomi', 'ekonomisi', 'guvenlik', 'egitim', 'saglik', 'adalet', 'hukumet',
    'aciklama', 'duyuru', 'karar', 'sonuc', 'durum', 'destek', 'yardim', 'kampanya',
    'sampiyon', 'taraftar', 'haberler', 'gundem', 'turkiye', 'istanbul', 'ankara', 'izmir',
    'ucret', 'maas', 'fiyat', 'vergi', 'indirim', 'deprem', 'secim', 'yangin',
})


def _trend_stem(word):
    w = str(word or '').strip().lower()
    if len(w) >= 7 and w.isalpha() and w not in _GENERIC_EVENT_TOKENS:
        return w[:6]
    return w


def _campaign_domain(topic, tokens):
    blob = fold(str(topic or '')).replace(' ', '')
    tok_set = set(tokens)
    for domain, cues in _CAMPAIGN_DOMAINS:
        if domain == 'asgari_ucret':
            if 'asgari' in tok_set or 'asgariucret' in blob:
                return domain
            continue
        hits = sum(1 for c in cues if c in tok_set or (len(c) >= 4 and c in blob))
        if hits >= 2 or (domain == 'fon_yatirimci' and any(c in blob for c in ('fonlara', 'fonmagdur', 'ppf', 'stopaj'))):
            return domain
    return ''


def _group_related_trends(trends):
    """Group hashtags referring to the same underlying verified news story, campaign domain, or overlapping non-generic stems.

    Strictly avoids merging unrelated events that share only a generic Turkish institution/category word.
    """
    groups = []
    for item in (trends or ()):
        topic = str(item.get('topic') or '').strip()
        if not topic:
            continue
        _, toks = _topic_tokens(topic)
        tok_set = set(toks)
        specific_toks = {t for t in tok_set if t not in _GENERIC_EVENT_TOKENS}
        stem_set = {_trend_stem(t) for t in specific_toks if len(t) >= 5}
        dom = _campaign_domain(topic, toks)
        url = str(item.get('matched_url') or '').strip()
        placed = False
        for g in groups:
            g_url = g['primary'].get('matched_url') or ''
            same_url = bool(url and g_url and url == g_url)
            # Never merge two trends that have DIFFERENT verified news article URLs!
            if url and g_url and url != g_url:
                continue
            shared_spec = specific_toks & g['specific_tokens']
            stem_shared = stem_set & g['stems']
            same_domain = bool(dom and g['domain'] and dom == g['domain'])
            same_tokens = (
                len(shared_spec) >= 2
                or (len(shared_spec) == 1 and any(len(w) >= 8 for w in shared_spec))
                or len(stem_shared) >= 2
            )
            if same_url or same_domain or same_tokens:
                g['topics'].append(topic)
                g['tokens'] |= tok_set
                g['specific_tokens'] |= specific_toks
                g['stems'] |= stem_set
                if dom and not g['domain']:
                    g['domain'] = dom
                if item.get('verified') and not g['primary'].get('verified'):
                    g['primary'] = item
                placed = True
                break
        if not placed:
            groups.append({
                'primary': item,
                'topics': [topic],
                'tokens': set(tok_set),
                'specific_tokens': set(specific_toks),
                'stems': set(stem_set),
                'domain': dom,
            })
    return groups


def format_x_trends_answer(data, *, limit=8, digest_section=False, exclude_terms=(), offset=0):
    """Render truthful Turkish X trends answer with grouped campaign clusters, optional exclusion filter, and honest evidence classification."""
    trends = (data or {}).get('trends') or []
    if not trends:
        if digest_section:
            return 'Güncel Türkiye X trend verisine şu anda erişilemedi; sahte gündem oluşturulmadı.'
        return (
            'Güncel Türkiye X (Twitter) trend verisine şu anda doğrulanabilir ücretsiz bir kaynaktan '
            'erişilemediği için gündem listesi oluşturulamadı.'
        )
    ranked_trends = sorted(
        trends[:25],
        key=lambda t: (not bool(t.get('verified')), int(t.get('rank') or 99)),
    ) if digest_section else trends[:25]
    all_grouped = _group_related_trends(ranked_trends)
    excluded_note = ''
    excl_folded = [fold(x).strip() for x in (exclude_terms or ()) if str(x or '').strip()]
    if excl_folded:
        filtered = []
        skipped_n = 0
        for grp in all_grouped:
            grp_blob = fold(' '.join(grp['topics']) + ' ' + str(grp.get('domain') or '') + ' ' + str(grp['primary'].get('reason') or ''))
            if any(term in grp_blob for term in excl_folded):
                skipped_n += 1
                continue
            filtered.append(grp)
        all_grouped = filtered
        if skipped_n:
            excluded_note = f" ({', '.join(excl_folded)} konulu {skipped_n} başlık hariç tutuldu)"
    start_idx = max(0, int(offset or 0))
    span = 5 if digest_section else limit
    grouped = all_grouped[start_idx : start_idx + span]
    if not grouped:
        if start_idx > 0:
            return ''
        return (
            f"Belirttiğin filtre ({', '.join(excl_folded)}) dışarıda bırakıldığında güncel Türkiye X trend listesinde "
            "başka doğrulanabilir başlık kalmadı; uydurma gündem eklenmedi."
        )

    lines = []
    if not digest_section:
        stamp = str((data or {}).get('retrieved') or '')[:16].replace('T', ' ')
        hdr = f'## 𝕏 Türkiye X gündemi ({stamp})' if stamp else '## 𝕏 Türkiye X gündemi'
        if start_idx > 0:
            hdr += ' — Diğer başlıklar'
        lines.append(hdr + excluded_note)
        lines.append('')

    verified_count = 0
    clustered_campaigns = 0
    for idx, grp in enumerate(grouped, start=1):
        item = grp['primary']
        shown_topics = grp['topics'][:4]
        extra_n = len(grp['topics']) - len(shown_topics)
        topics_str = ', '.join(f'**{t}**' for t in shown_topics) + (f' (+{extra_n} ilgili etiket)' if extra_n > 0 else '')
        vol = item.get('volume', '').strip()
        tags = []
        if vol:
            tags.append(vol)
        if len(grp['topics']) >= 2:
            tags.append(f"{len(grp['topics'])} ilgili etiket tek kümede")
        if item.get('freshness') == 'continuing':
            tags.append('süregelen gündem')
        meta = f" ({' · '.join(tags)})" if tags else ''
        if item.get('verified') and item.get('reason'):
            verified_count += 1
            pub = item.get('matched_publisher')
            pub_note = f' ({pub})' if pub else ''
            desc = f"[Doğrulanmış haber eşleşmesi] {item['reason']}{pub_note}"
        else:
            phrase, _ = _topic_tokens(item.get('topic', ''))
            kind_lbl, desc = _classify_unverified_trend(item.get('topic', ''), phrase)
            if len(grp['topics']) >= 2 or grp.get('domain'):
                clustered_campaigns += 1
                desc = f"[Kampanya/talep kümesi · bağımsız haber teyidi yok] {desc}"
            elif kind_lbl == 'allegation':
                desc = f"[Doğrulanmamış sosyal medya iddiası] {desc}"
            else:
                desc = f"[Doğrulanmamış trend] {desc}"
        lines.append(f'{idx}. {topics_str}{meta} — {desc}')

    if not digest_section:
        lines.append('')
        unverified_n = len(grouped) - verified_count
        cluster_note = f'; {clustered_campaigns} tekrarlı kampanya kümesi tek başlıkta birleştirildi' if clustered_campaigns else ''
        coverage_note = (
            f'Bağlam durumu: Listelenen {len(grouped)} özgün konudan {verified_count} tanesi doğrulanmış güncel haberle eşleşti'
            + (f', {unverified_n} konu için bağımsız haber teyidi henüz yok' if unverified_n > 0 else '')
            + cluster_note + '.'
        )
        lines.append(
            f'Not: Trend başlıkları herkese açık Türkiye X trend takipçisinden (GetDayTrends) alınır; '
            f'aynı kampanya/olaya ait etiketler ayrı gelişme gibi şişirilmez ve etiketlerdeki iddialar doğrulanmış olgu sayılmaz. {coverage_note}'
        )
    return '\n'.join(lines)

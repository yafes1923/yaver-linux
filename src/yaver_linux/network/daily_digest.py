"""Balanced free-first discovery for a broad daily agenda."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
import time

from . import news_feeds as feeds
from .background_worker import category_sources
from .research_cache import ARTICLE_MAX_AGE, cached_forecast

LABELS = {
    'turkey': '🇹🇷 Türkiye gündemi',
    'world': '🌍 Dünya gündemi',
    'x_trends': '𝕏 X gündemi',
    'technology': '💻 Teknoloji ve yapay zekâ',
    'economy': '📈 Ekonomi',
    'science': '🔬 Bilim',
    'linux': '🐧 Linux ve açık kaynak',
}
TARGET = dict(turkey=6, world=6, technology=4, economy=4, science=2, linux=2)
MAX_EVIDENCE = sum(TARGET.values())


def weather_for_digest(data, cache, *, cached_only=False):
    from .services import forecast, locate
    place = data.get('weather_place')
    try:
        if not place and data.get('weather_location') and not cached_only:
            places = locate(data['weather_location'])
            if len(places) == 1:
                place = places[0]
        if place:
            result = cached_forecast(cache, place)
            if not result and not cached_only:
                result = forecast(place)
            if result:
                return {k: result[k] for k in ('text', 'sources')}
    except (ValueError, OSError, HTTPException):
        return {'status': 'Kayıtlı yer için hava verisine ulaşılamadı.'}
    if cached_only and (place or data.get('weather_location')):
        return {'status': 'Kayıtlı konum için güncel hava tahmini önbellekte yok.'}
    return {'status': 'Hava tahmini için kayıtlı ve izinli bir konum gerekli.'}


def retrieve_digest(broker, data, plan, now, feed_reader, article_reader, cache):
    from .news_agenda import article_identity
    from .research_policy import clean_evidence_text, curate

    started = time.monotonic()
    sections = {}
    scoped = dict(plan)
    excluded = {article_identity(url) for url in plan.get('_agenda_previous_urls', ())}
    def collect(category):
        # Use the same publisher catalog as the prefetch path. Concurrency is
        # bound across categories; each collection has a separate feed limit.
        target_plan = dict(scoped, news_scope=category, feed_topic=category if category in feeds.TOPIC_SOURCES else '',
                           feed_terms=('technology',) if category == 'technology' else ())
        rows, diag = feeds.collect(target_plan, feed_reader, now, cache=cache)
        if category == 'technology' and cache and not feed_reader:
            # Add already fetched specialist AI feeds to the mixed tech section.
            from .research_cache import FEED_MAX_AGE
            for source in category_sources(category):
                stored, _ = cache.get('feed', source[2], FEED_MAX_AGE)
                if stored:
                    rows += feeds.in_window(stored['rows'], target_plan, now)[0]
        rows = [dict(p, agenda_category=category) for p in rows if article_identity(p['url']) not in excluded]
        groups, _ = feeds.cluster(rows)
        selected = feeds.select_events(groups, category, TARGET[category])
        return selected, diag

    with ThreadPoolExecutor(max_workers=3) as pool:
        weather = pool.submit(weather_for_digest, data, cache)
        from .x_trends import fetch_turkey_trends
        xt_future = pool.submit(fetch_turkey_trends, cache=cache, force=bool(plan.get('force')))
        for category, (groups, info) in zip(TARGET, pool.map(collect, TARGET)):
            sections[category] = (groups, info)
        meteo = weather.result()
        x_trends_data = xt_future.result()

    feed_ms = round((time.monotonic() - started)*1000)
    # Give each section its place before second/third items from the same topic.
    leads = []
    consumed = set()
    for i in range(max(TARGET.values())):
        for category,(groups,_) in sections.items():
            if i >= len(groups):
                continue
            lead = groups[i][0]
            ident = article_identity(lead['url'])
            if ident in consumed:
                continue
            consumed.add(ident)
            leads.append((category, lead))

    def article(entry):
        category, row = entry
        url = row['url']
        page, age = cache.get('article', url, ARTICLE_MAX_AGE) if cache and not plan.get('force') else (None, None)
        state = 'local_store' if page and page.get('_feed_modified','')==row.get('modified','') else 'not_read'
        if state != 'local_store':
            page, state, age = feeds.cached_article(url, article_reader)
        if page and not feeds.listing_url(page['url']):
            body, failure = feeds.article_body(page, row, data['query'], {}, clean_evidence_text)
            publication = page.get('published') or row.get('published')
            candidate = dict(row,published=publication,modified=page.get('modified',''),text=body)
            if not failure and feeds.in_window([candidate],dict(plan,news_scope=category),now)[0]:
                row = {**row,**page,**candidate,'url':page['url'],'from_publisher_feed':False,
                       'published_source':'page_read' if page.get('published') else 'publisher_feed',
                       'content_scope':'article'}
            elif page.get('published') and not feeds.in_window([candidate],dict(plan,news_scope=category),now)[0]:
                return None, 'outside_time_window'
        return row, state

    def decorate(row):
        return dict(row, news_event_group=row['url'], primary=(row.get('primary',False) or
                    row['publisher_id'] in feeds._PRIMARY_TOPIC_FEEDS))

    article_started = time.monotonic()
    with ThreadPoolExecutor(max_workers=6) as pool:
        first = list(pool.map(article, leads[:10]))
    article_states = Counter(state for _,state in first)
    pages = [decorate(row) for row,_ in first if row]+[decorate(row) for _,row in leads[10:]]
    pages, stats = curate({'evidence':pages},plan,now)
    return dict(evidence=feeds.without_links(pages), sources=[], results=[], query=data['query'], kind='news',
                provider='Yayıncı RSS/Atom + yerel araştırma deposu', cached=bool(article_states['local_store']),
                research_plan=plan, digest_weather=meteo, digest_x_trends=x_trends_data,
                diagnostics=dict(stage='evidence_ready' if pages else 'evidence_insufficient',searches=0,api_attempts=0,
                    local_store_articles=article_states['local_store'],page_reads=sum(article_states[s] for s in ('live','failed','revalidated')),
                    page_read_failures=article_states['failed'],feed_ms=feed_ms,page_read_ms=round((time.monotonic()-article_started)*1000),
                    local_store_feeds=sum(row['state']=='local_store' for _,diag in sections.values() for row in diag['sources']),
                    digest_x_trends=len((x_trends_data or {}).get('trends') or ()),
                    digest_sections={key:{'groups':len(groups),'eligible':diag['eligible'],'received':diag['received']}
                                     for key,(groups,diag) in sections.items()},accepted=len(pages),rejected=stats['rejected']))


def render_agenda(items, pages, plan, uncertainty=''):
    """Place only reviewed Turkish claim text under headings with stable evidence markers."""
    from ..presentation import headline_and_body
    sections = {}
    by_number = {p['id']: p for p in pages}
    broad = plan.get('news_scope') == 'digest'
    for text, cite, supports in items:
        category = next((by_number[s].get('agenda_category') for s in supports
                         if by_number[s].get('agenda_category') in TARGET), '')
        headline, body = headline_and_body(text)
        publishers = list(dict.fromkeys(publisher for s in supports
                          if (publisher := by_number.get(s, {}).get('publisher_name'))))
        credit = 'Aktaran ' + ', '.join(publishers) + '.' if publishers else ''
        sections.setdefault(category if broad else '', []).append(
            '### ' + headline + '\n\n' + ' '.join(part for part in (body, credit, cite) if part))
    parts = []
    if broad:
        parts = ['# 📰 Günlük gündem']
        meteo = plan.get('_digest_weather', {})
        parts += ['## 🌤️ Hava durumu\n\n' +
                  (meteo.get('text') or meteo.get('status') or 'Hava tahmini alınamadı.')]
        missing = []
        for category, label in LABELS.items():
            if category == 'x_trends':
                from .x_trends import format_x_trends_answer
                xt = plan.get('_digest_x_trends') or {}
                parts.append('## ' + label + '\n\n' + format_x_trends_answer(xt, limit=5, digest_section=True))
            elif items_in_section := sections.get(category):
                parts.append('## ' + label + '\n\n' + '\n\n'.join(items_in_section))
            elif category in ('turkey', 'world', 'technology', 'economy'):
                missing.append(label.split(' ', 1)[1])
        if sections.get(''):
            parts.append('## Diğer gelişmeler\n\n' + '\n\n'.join(sections['']))
        if missing:
            parts.append('Doğrulanabilen haber bulunmayan başlıklar: ' + ', '.join(missing) + '.')
    else:
        parts = sections.get('', [])
    if uncertainty:
        parts.append(uncertainty)
    return '\n\n'.join(parts)

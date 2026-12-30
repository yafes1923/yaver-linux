"""Publisher and weather prefetch. This worker has no model or search broker."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import fcntl
from http.client import HTTPException
import json
import os
from pathlib import Path
import resource
import sys
import time
from xml.etree import ElementTree

from . import news_feeds as feeds
from .news_agenda import TZ, origin
from .research_cache import CATEGORIES, INTERVALS, SCHEMA_VERSIONS, ResearchCache, weather_key

REFRESH_STATE_SCHEMA_VERSION = SCHEMA_VERSIONS['state']
SOURCE_BUDGET = 20
ARTICLE_BUDGET = 36
PARALLEL = min(6, max(2, (os.cpu_count() or 2) * 2))
REFRESH_DEADLINE_S = 50.0

# Verified, live-tested RSS/Atom catalogs per category (no paid APIs; 100% unique URLs across categories).
_CATEGORY_PREFERENCE = {
    'turkey': (
        'aa', 'trt', 'bbc', 'dw', 'ntv-tr', 'cumhuriyet', 'birgun', 'sozcu',
        'haberturk', 'cnn', 'diken', 'evrensel', 'hurriyet', 'milliyet',
        'sabah', 'karar', 'euronews-tr', 'independent-tr', 'yenisafak',
    ),
    'economy': (
        'dunya', 'bloomberg', 'ekonomim', 'aa-ekonomi', 'trt-ekonomi',
        'haberturk-ekonomi', 'bbc-business', 'dw-business', 'euronews-bus',
        'nyt-bus', 'ft-home', 'fed-press',
    ),
    'world': (
        'aa-world', 'trt-dunya', 'ntv-dunya', 'haberturk-dunya', 'cumhuriyet-dunya',
        'france24', 'euronews-world', 'bbc-world', 'dw-world', 'aljazeera',
        'cbs-world', 'npr-world', 'sky-world', 'nyt-world', 'cbc-world',
        'politico-eu', 'rte-world', 'smh-world', 'globalnews-world',
    ),
    'technology': (
        'webrazzi', 'shiftdelete', 'donanimhaber', 'webtekno', 'chip-tr', 'aa-tech',
        'openai', 'google-research', 'deepmind', 'techcrunch-ai', 'mit-ai',
        'verge-ai', 'zdnet-ai', 'arstechnica', 'nvidia-blog', 'simonw',
    ),
    'science': (
        'evrimagaci', 'sarkac', 'nasa', 'mit-research', 'science-news', 'sciencedaily',
        'physorg', 'esa', 'quanta', 'arstechnica-sci',
    ),
    'linux': (
        'phoronix', 'lwn', 'linuxiac', 'omgubuntu', 'gamingonlinux',
        'kde-news', 'kde-blog', 'fedora-mag', 'archlinux', 'opensuse',
        'linuxtoday', 'ubuntu-blog',
    ),
}


def category_sources(category):
    if category in ('turkey', 'economy'):
        by_id = {source[0]: source for source in feeds.SOURCES}
        return [by_id[name] for name in _CATEGORY_PREFERENCE[category] if name in by_id][:SOURCE_BUDGET]
    if category in _CATEGORY_PREFERENCE and category in feeds.TOPIC_SOURCES:
        by_id = {source[0]: source for source in feeds.TOPIC_SOURCES[category]}
        for s in feeds.TECHNOLOGY_SOURCES:
            by_id.setdefault(s[0], s)
        return [by_id[name] for name in _CATEGORY_PREFERENCE[category] if name in by_id][:SOURCE_BUDGET]
    if category in feeds.TOPIC_SOURCES:
        return list(feeds.TOPIC_SOURCES[category])[:SOURCE_BUDGET]
    return []


def _feed(cache, source, fresh, force, reader, backoff=None):
    now_ts = time.time()
    url = source[2]
    old, age = cache.get('feed', url)
    if old and age < fresh and not force:
        return old['rows'], 'cached', ''
    if not force and backoff is not None:
        entry = backoff.get(url)
        if entry and entry.get('until', 0) > now_ts:
            return (old['rows'] if old else []), 'backoff', entry.get('reason', 'cooldown')
    try:
        rows, validators = reader(source, previous=old['validators'] if old else None, include_validators=True)
        state = 'unchanged' if rows is None else 'read'
        if rows is None:
            rows = old['rows'] if old else []
        if rows:
            # Entries are from publisher-bound parsed feeds. Full HTML is never persisted.
            rows = [dict(row, text=row['text'][:2000]) for row in rows[:100]]
            cache.put('feed', url, dict(rows=rows, validators=validators))
        if backoff is not None:
            backoff.pop(url, None)
        return rows, (state if rows else 'empty'), ('' if rows else 'empty_feed')
    except (ValueError, OSError, HTTPException, ElementTree.ParseError) as exc:
        reason = str(exc)[:80] or type(exc).__name__
        if backoff is not None:
            fails = int((backoff.get(url) or {}).get('fails', 0)) + 1
            delay = min(3600, 300 * (2 ** min(fails - 1, 3)))
            backoff[url] = {'fails': fails, 'until': now_ts + delay, 'reason': reason}
        return (old['rows'] if old else []), 'failed', reason


def _article(cache, row, fresh, reader):
    url = row['url']
    old, age = cache.get('article', url)
    if old and age < fresh and row.get('modified', '') == old.get('_feed_modified', ''):
        return 'cached'
    try:
        page = reader(url, previous=old)
        if page.get('not_modified') and old:
            page = dict(old, _http_validators={**old.get('_http_validators', {}), **page['validators']})
            state = 'unchanged'
        else:
            state = 'read'
        if feeds.listing_url(page['url']) or len(page['text']) < 80:
            return 'failed'
        # Match the foreground cache format and keep original publication and update times.
        cache.put('article', url, dict(page, _feed_modified=row.get('modified', '')))
        return state
    except (ValueError, OSError, HTTPException):
        return 'failed'


def _weather(cache, payload):
    from .research_cache import store_weather_forecast
    from .services import forecast, locate
    place = payload.get('place')
    if not place and payload.get('saved_location'):
        matches = locate(payload['saved_location'])
        if len(matches) == 1:
            place = matches[0]
    if not place:
        return 'location_missing'
    # Fetch 7-day forecast + current conditions so today, tomorrow, calendar week, and 7-day queries hit cache!
    result = forecast(dict(place, name=''), 7, cache=cache)
    store_weather_forecast(cache, place, result)
    return 'read'


def refresh(cache, payload, *, feed_reader=feeds.read_feed, article_reader=feeds.read_news_article, weather_reader=_weather):
    from .ready_agenda import build_and_store_ready_agendas, build_category_entries

    started = time.monotonic()
    deadline = started + REFRESH_DEADLINE_S
    previous_usage = resource.getrusage(resource.RUSAGE_SELF)
    interval = payload.get('interval', 60)
    interval = interval if interval in INTERVALS else 60
    categories = tuple(category for category in CATEGORIES if category in payload.get('categories', ()))
    if not payload.get('force') and feed_reader is feeds.read_feed:
        try:
            from ..workload_state import detect_workload
            wl = detect_workload()
            if wl.get('gaming') or wl.get('cooldown_active') or wl.get('high_gpu_load') or (
                wl.get('psi_mem_some_avg10') is not None and float(wl['psi_mem_some_avg10']) >= 8.0
            ):
                return dict(
                    schema_version=REFRESH_STATE_SCHEMA_VERSION,
                    enabled=list(categories),
                    status='deferred_workload',
                    cached=False,
                    duration_ms=0,
                    refresh_in_ms=120_000,
                )
        except Exception:
            pass
    previous, age = cache.get('state', 'refresh')
    # Allow a 5-second jitter tolerance on scheduled hourly timers (e.g. 3599s vs 3600s) so planned refreshes do not return cached=True
    ttl_effective = max(1, interval * 60 - 5)
    if (previous and previous.get('status') == 'updated' and previous.get('last_success')
            and not payload.get('force') and age < ttl_effective
            and previous.get('schema_version') == REFRESH_STATE_SCHEMA_VERSION
            and previous.get('enabled') == list(categories)
            and previous.get('weather_location') == bool(payload.get('place') or payload.get('saved_location'))):
        return dict(previous, cached=True, duration_ms=0, refresh_in_ms=round((interval * 60 - age) * 1000))
    now = datetime.now(TZ)
    catalog = {category: category_sources(category) for category in categories}
    all_sources = {source[2]: source for sources in catalog.values() for source in sources}
    stored_backoff, _ = cache.get('source_backoff', 'feeds')
    backoff = dict(stored_backoff) if isinstance(stored_backoff, dict) else {}

    def read_source(source):
        if time.monotonic() >= deadline:
            old, _ = cache.get('feed', source[2])
            return (old['rows'] if old else []), 'deadline', 'deadline'
        return _feed(cache, source, interval * 60, payload.get('force', False), feed_reader, backoff)

    with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
        entries = dict(zip(all_sources, pool.map(read_source, all_sources.values())))
    cache.put('source_backoff', 'feeds', backoff)
    feed_ms = round((time.monotonic() - started) * 1000)

    summary, candidates, pool_rows = {}, {}, []
    category_rows = {}
    x_trends_data = None
    source_audit = []

    for category, sources in catalog.items():
        if category == 'x_trends':
            from .x_trends import fetch_turkey_trends
            xt = fetch_turkey_trends(cache=cache, force=payload.get('force', False))
            x_trends_data = xt
            summary[category] = dict(
                status='read' if xt.get('status') == 'ok' and not xt.get('cached') else ('cached' if xt.get('cached') else xt.get('status', 'unavailable')),
                trends=len(xt.get('trends') or ()),
                retrieved=xt.get('retrieved', ''),
            )
            continue
        if category == 'ai_models':
            from .artificial_analysis import ArtificialAnalysisAdapter
            try:
                snap = ArtificialAnalysisAdapter().fetch_snapshot(disk_cache=cache, force=payload.get('force', False))
                summary[category] = dict(
                    status='cached' if snap.get('cached') else 'read',
                    mode=snap.get('mode', ''),
                    api_status=snap.get('api_status', ''),
                    models=len(snap.get('models') or ()),
                    agents=len(snap.get('coding_agents') or ()),
                    server_quota=snap.get('server_quota') or {},
                    local_requests=snap.get('local_requests', 0),
                    retrieved=snap.get('retrieved', ''),
                )
            except (ValueError, OSError, HTTPException):
                summary[category] = dict(status='failed')
            continue
        if category == 'weather':
            try:
                summary[category] = dict(status=weather_reader(cache, payload))
            except (ValueError, OSError, HTTPException):
                summary[category] = dict(status='failed')
            continue

        rows = []
        for source in sources:
            s_rows, s_state, s_reason = entries[source[2]]
            rows.extend(s_rows)
            latest_pub = max((r.get('published', '') for r in s_rows), default='')[:19]
            fd_stored, _ = cache.get('feed', source[2])
            vals = (fd_stored or {}).get('validators')
            hdrs = vals[1] if isinstance(vals, (list, tuple)) and len(vals) == 2 and isinstance(vals[1], dict) else {}
            source_audit.append({
                'id': source[0],
                'name': source[1],
                'url': source[2],
                'category': category,
                'method': 'RSS/Atom',
                'status': s_state,
                'ok': bool(s_rows),
                'collected': len(s_rows),
                'latest': latest_pub,
                'etag': bool(hdrs.get('If-None-Match')),
                'last_modified': bool(hdrs.get('If-Modified-Since')),
                'reason': s_reason,
            })

        category_rows[category] = rows
        window_period = 'week' if category in ('science', 'linux') else '24h'
        eligible, _ = feeds.in_window(rows, dict(news_scope=category, time=window_period), now)
        groups, _ = feeds.cluster(eligible)
        selected_groups = feeds.select_events(groups, category, 6)
        pool_rows.extend(eligible)
        group_by_url = {row['url']: (row, group) for group in groups for row in group}
        # Pre-read the same high-priority headlines the ready agenda will show.
        # Publisher feed candidates that need a full page can fill unused slots.
        ready_leads = build_category_entries(category, eligible, None, now, period=window_period, max_pool=6)
        urls = dict.fromkeys([item['id'] for item in ready_leads] + [group[0]['url'] for group in selected_groups])
        for url in list(urls)[:6]:
            lead, group = group_by_url[url]
            alternates = [p for p in group if p is not lead and origin(p) != origin(lead)]
            candidates.setdefault(category, []).append([lead, *alternates[:1]])
        summary[category] = dict(
            sources=len(sources),
            available=sum(bool(entries[s[2]][0]) for s in sources),
            received=len(rows),
            eligible=len(eligible),
            events=len(groups),
            selected=len(selected_groups),
        )

    article_started = time.monotonic()
    queue = {}
    for rank in range(6):
        for groups in candidates.values():
            if rank < len(groups) and len(queue) < ARTICLE_BUDGET:
                lead, *alternates = groups[rank]
                queue.setdefault(lead['url'], (lead, alternates))

    def read_article(pair):
        lead, _ = pair
        if time.monotonic() >= deadline:
            return 'deadline'
        return _article(cache, lead, interval * 60, article_reader)

    article_states = {}
    with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
        article_states.update(zip(queue, pool.map(read_article, queue.values())))
        alternates = {p['url']: (p, []) for url, state in article_states.items() if state == 'failed'
                      for p in queue[url][1] if p['url'] not in queue}
        alternates = dict(list(alternates.items())[:max(0, ARTICLE_BUDGET - len(queue))])
        if alternates:
            article_states.update(zip(alternates, pool.map(read_article, alternates.values())))

    # Build and persist pre-built ready-to-serve agendas in SQLite (0 model/search calls)!
    agenda_stats = build_and_store_ready_agendas(
        cache, category_rows, now, x_trends_data=x_trends_data,
    )

    duration = round((time.monotonic() - started) * 1000)
    usage = resource.getrusage(resource.RUSAGE_SELF)
    successful = (
        any(rows and state in ('read', 'unchanged', 'cached') for rows, state, _ in entries.values())
        or summary.get('weather', {}).get('status') == 'read'
        or summary.get('ai_models', {}).get('status') in ('read', 'cached')
        or summary.get('x_trends', {}).get('status') in ('read', 'cached')
    )
    unique_reachable = sum(bool(rows) for rows, _, _ in entries.values())
    unique_failed = len(all_sources) - unique_reachable
    category_slots = sum(len(sources) for cat, sources in catalog.items() if cat not in ('weather', 'x_trends', 'ai_models'))
    result = dict(
        schema_version=REFRESH_STATE_SCHEMA_VERSION,
        enabled=list(categories),
        categories=summary,
        sources=len(all_sources),
        rss_sources=len(all_sources),
        unique_rss_sources=len(all_sources),
        category_source_slots=category_slots,
        reachable=unique_reachable,
        reachable_unique=unique_reachable,
        failed_unique=unique_failed,
        articles=len(article_states),
        article_states={state: sum(s == state for s in article_states.values()) for state in set(article_states.values())},
        feed_states={state: sum(s == state for _, s, _ in entries.values()) for state in {s for _, s, _ in entries.values()}},
        events=len(feeds.cluster(pool_rows)[0]),
        ready_agendas=agenda_stats,
        source_audit=source_audit,
        feed_ms=feed_ms,
        article_ms=round((time.monotonic() - article_started) * 1000),
        duration_ms=duration,
        cpu_ms=round((usage.ru_utime + usage.ru_stime - previous_usage.ru_utime - previous_usage.ru_stime) * 1000),
        peak_rss_kib=usage.ru_maxrss,
        cached=False,
        weather_location=bool(payload.get('place') or payload.get('saved_location')),
        last_success=now.isoformat(timespec='seconds') if successful else (previous or {}).get('last_success', ''),
        status=('updated' if successful else 'unavailable') if categories else 'no_categories',
    )
    cache.put('state', 'refresh', result)
    return result


def main():
    # Nice only this side process. The GUI and its foreground workers retain priority.
    try:
        os.nice(8)
    except OSError:
        pass
    path = Path(sys.argv[1])
    cache = ResearchCache(path)
    if not cache.usable:
        print(json.dumps({'error': 'Yerel araştırma deposu açılamadı.'}), flush=True)
        return
    fd = os.open(path.with_suffix('.lock'), os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w'):
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps({'status': 'already_running'}), flush=True)
            return
        payload = json.loads(sys.stdin.readline(16000))
        if payload.get('status_only'):
            result = dict(cache.get('state', 'refresh')[0] or {}, status_only=True)
        else:
            result = refresh(cache, payload)
        print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()

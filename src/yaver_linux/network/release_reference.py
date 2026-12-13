"""Strict adapters for publisher-maintained stable release records."""
from datetime import date, datetime, timedelta
import json
import re
from urllib.parse import urlsplit

from .relevance import fold
from ..time_format import TURKEY_TZ

SQLITE_HOME = 'https://sqlite.org/'
SQLITE_HISTORY = 'https://sqlite.org/chronology.html'
PYTHON_DOWNLOADS = 'https://www.python.org/downloads/'
RUST_HOME = 'https://releases.rs/'
RUST_DOC_PREFIX = 'https://releases.rs/docs/'
FIREFOX_INDEX = 'https://product-details.mozilla.org/1.0/firefox_versions.json'
FIREFOX_NOTES = 'https://www.firefox.com/en-US/firefox/'
PLASMA_INDEX = 'https://download.kde.org/stable/plasma/'
PLASMA_ANNOUNCEMENTS = 'https://kde.org/announcements/'
CACHYOS_INDEX = 'https://cachyos.org/category/release/'
KERNEL_INDEX = 'https://www.kernel.org/releases.json'
INDEXED_RELEASES = ('firefox', 'firefox_channels', 'kde plasma', 'linux kernel')
VERSION = r'\d+\.\d+\.\d+'
DAY = r'\d{4}-\d{2}-\d{2}'

_RELEASE_TARGETS = {
    'sqlite': ('SQLite', 'SQLite latest stable release official release history'),
    'python': ('Python', 'Python latest stable release official downloads'),
    'rust': ('Rust', 'Rust latest stable release official releases'),
    'firefox': ('Firefox', 'Firefox latest stable release official Mozilla release notes'),
    'kde plasma': ('KDE Plasma', 'KDE Plasma latest stable release site:kde.org/announcements/'),
    'linux kernel': ('Linux çekirdeği', 'Linux kernel latest stable release site:kernel.org'),
}
_RELEASE_RE = re.compile(
    r'^(sqlite|python|rust)(?: ?(?:in|un|nin|nun))? '
    r'(?:(?:guncel|son|en son|en yeni) )?(?:kararli |stabil )?'
    r'(?:surum\w*|versiyon\w*)(?: (?:kac|nedir|ne|kacinci))?$'
)
_INDEXED_RELEASE_RE = re.compile(
    r'^(firefox|kde plasma|linux kernel|linux cekirdegi)(?: ?(?:in|un|nin|nun))? '
    r'(?:(?:guncel|en guncel|son|en son|en yeni) )?(?:kararli |stabil )?'
    r'(?:surum\w*|versiyon\w*)(?: (?:kac|nedir|ne|kacinci|hangisi))?$'
)


def plan(question):
    query = fold(question).replace("'", ' ').replace('’', ' ').strip(' ?!.')
    query = ' '.join(query.split())
    if re.fullmatch(r'firefox beta (?:ile|ve) (?:normal|kararli)(?: surum)? (?:ayni mi|arasinda ne fark var)', query):
        return dict(route='research', query='Mozilla Firefox Beta and Release channel official versions',
                    risk='release', time='now', _release_reference='firefox_channels')
    if re.fullmatch(r'cachyos (?:bu hafta (?:ne|neler) (?:guncellemis|degismis|guncellenmis)|'
                    r'son guncellemede (?:ne|neler) (?:degismis|degisti|guncellendi))', query):
        return dict(route='research', query='CachyOS latest official release notes site:cachyos.org/blog/',
                    risk='release', time='week' if 'bu hafta' in query else 'now',
                    calendar_week='bu hafta' in query, _official_release_notes=True,
                    focus=dict(need='overview', scope='CachyOS resmi sürüm duyurusu',
                               dimensions=['öne çıkan değişiklikler']))
    m = _RELEASE_RE.fullmatch(query) or _INDEXED_RELEASE_RE.fullmatch(query)
    if not m:
        return None
    target = 'linux kernel' if m[1]=='linux cekirdegi' else m[1]
    if not re.search(r'\b(?:guncel|son|en son|en yeni|kararli|stabil)\b', query):
        return None
    label, outbound = _RELEASE_TARGETS[target]
    return dict(route='research', query=outbound,
                risk='release', time='now', force=False, alternative='',
                focus=dict(need='current_fact', dimensions=['stable version', 'release date'], scope=label),
                _release_reference=target)


def _valid_live_records(pages):
    return {
        p['url']: p for p in pages
        if not p.get('live_read_failed') and not p.get('snippet_only')
        and not p.get('from_llm_context') and not p.get('from_publisher_feed')
        and not p.get('partial_read') and not p.get('read_error')
    }


def sqlite_claims(pages, today=None):
    """Join the publisher's current release marker to its dated history."""
    today = today or datetime.now(TURKEY_TZ).date()
    records = _valid_live_records(pages)
    if not {SQLITE_HOME, SQLITE_HISTORY} <= records.keys():
        return []
    home, history = records[SQLITE_HOME], records[SQLITE_HISTORY]
    current = re.findall(rf'Latest Release\s+Version ({VERSION}) \(({DAY})\)\.', home['text'])
    if len(current) != 1 or 'History Of SQLite Releases' not in history['text']:
        return []
    version, published = current[0]
    pattern = rf'(?m)^({DAY})[ \t]*(?:\n[ \t]*)?\|[ \t]*({VERSION})[ \t]*$'
    rows = re.findall(pattern, history['text'])
    if not rows or rows.count((published, version)) != 1:
        return []
    try:
        dates = [date.fromisoformat(day) for day, _ in rows]
    except ValueError:
        return []
    if max(dates) > today:
        return []
    key = lambda value: tuple(map(int, value.split('.')))
    if key(version) != max(key(value) for _, value in rows):
        return []
    claims = [dict(id='C1', text=f'SQLite’ın güncel kararlı sürümü **{version}**. Yayın tarihi {published}.',
                   support=[dict(source=home.get('id', 'S1'), quote=f'Version {version} ({published}).')])]
    newer = [(day, value) for day, value in rows if day > published]
    # A newer date on an older branch must never replace the current line.
    branch = key(version)[:2]
    if any(key(value)[:2] >= branch for _, value in newer):
        return []
    if newer:
        latest_day = max(day for day, _ in newer)
        latest = [(day, value) for day, value in newer if day == latest_day]
        if len(latest) > 4:
            return []
        claims.append(dict(id='C2',
                           text=f'{latest_day} tarihinde yayımlanan eski dal sürümleri: '
                                + ', '.join(value for _, value in latest) + '.',
                           support=[dict(source=history.get('id', 'S2'),
                                         quote=f'{day} | {value}') for day, value in latest]))
    return claims


_PY_MONTHS = {
    'jan': 1, 'january': 1, 'feb': 2, 'february': 2, 'mar': 3, 'march': 3,
    'apr': 4, 'april': 4, 'may': 5, 'jun': 6, 'june': 6, 'jul': 7, 'july': 7,
    'aug': 8, 'august': 8, 'sep': 9, 'sept': 9, 'september': 9,
    'oct': 10, 'october': 10, 'nov': 11, 'november': 11, 'dec': 12, 'december': 12,
}


def _parse_en_date(raw):
    text = ' '.join(str(raw or '').replace('.', '').replace(',', '').split())
    parts = text.split()
    if len(parts) != 3:
        return None
    try:
        if parts[0].isdigit():
            day, month, year = int(parts[0]), _PY_MONTHS.get(parts[1].lower()), int(parts[2])
        else:
            month, day, year = _PY_MONTHS.get(parts[0].lower()), int(parts[1]), int(parts[2])
        if not month:
            return None
        return date(year, month, day)
    except ValueError:
        return None


def python_claims(pages, today=None):
    """Verify current stable Python release from official python.org/downloads/."""
    today = today or datetime.now(TURKEY_TZ).date()
    records = _valid_live_records(pages)
    page = records.get(PYTHON_DOWNLOADS)
    if not page:
        return []
    text = page.get('text', '')
    if 'Active Python releases' not in text:
        return []
    # Active stable branches exclude pre-release / end-of-life.
    active_branches = re.findall(r'\b(3\.\d+)\s*(?:\||\n)\s*(bugfix|security)\b', text)
    if not active_branches:
        return []
    key = lambda value: tuple(map(int, value.split('.')))
    latest_branch = max((b for b, status in active_branches if status == 'bugfix'), key=key, default='')
    if not latest_branch:
        latest_branch = max((b for b, _ in active_branches), key=key)
    rows = []
    for ver, raw_date in re.findall(r'Python\s+(3\.\d+\.\d+)\s*(?:\||\n)\s*([A-Za-z]+\.?\s+\d{1,2},\s+\d{4})', text):
        parsed = _parse_en_date(raw_date)
        if parsed is None or parsed > today:
            continue
        rows.append((ver, parsed, raw_date.strip()))
    branch_rows = [r for r in rows if r[0].startswith(latest_branch + '.')]
    if not branch_rows:
        return []
    best = max(branch_rows, key=lambda r: key(r[0]))
    version, pub_date, raw_quote_date = best
    src_id = page.get('id', 'S1')
    claims = [dict(
        id='C1',
        text=f'Python’un güncel kararlı sürümü **{version}**. Yayın tarihi {pub_date.isoformat()}.',
        support=[dict(source=src_id, quote=f'Python {version}\n{raw_quote_date}')],
    )]
    maint = [r for r in rows if not r[0].startswith(latest_branch + '.') and r[1] >= pub_date]
    if maint:
        latest_day = max(r[1] for r in maint)
        same_day = [r for r in maint if r[1] == latest_day][:3]
        claims.append(dict(
            id='C2',
            text=f'{latest_day.isoformat()} tarihinde yayımlanan bakım dalı sürümleri: '
                 + ', '.join(r[0] for r in same_day) + '.',
            support=[dict(source=src_id, quote=f'Python {r[0]}\n{r[2]}') for r in same_day],
        ))
    return claims


def rust_stable_version(home_page):
    """Extract only the explicit Stable version from releases.rs (never Beta/Nightly)."""
    if not home_page:
        return ''
    matches = re.findall(rf'(?m)^\s*Stable:\s*({VERSION})\b', home_page.get('text', ''))
    return matches[0] if len(matches) == 1 else ''


def rust_claims(pages, today=None):
    """Verify current stable Rust release and its date from official releases.rs."""
    today = today or datetime.now(TURKEY_TZ).date()
    records = _valid_live_records(pages)
    home = records.get(RUST_HOME)
    version = rust_stable_version(home)
    if not version:
        return []
    doc_url = f'{RUST_DOC_PREFIX}{version}/'
    doc = records.get(doc_url)
    if not doc:
        return []
    m = re.search(r'Released on:\s*([0-9]{1,2}\s+[A-Za-z]+,?\s+\d{4})', doc.get('text', ''))
    if not m:
        return []
    pub_date = _parse_en_date(m[1])
    if pub_date is None or pub_date > today:
        return []
    return [dict(
        id='C1',
        text=f'Rust’ın güncel kararlı sürümü **{version}**. Yayın tarihi {pub_date.isoformat()}.',
        support=[
            dict(source=home.get('id', 'S1'), quote=f'Stable: {version}'),
            dict(source=doc.get('id', 'S2'), quote=f'Released on: {m[1].strip()}'),
        ],
    )]


def firefox_versions(index):
    try:
        versions = json.loads(index.get('text', ''))
    except ValueError:
        return {}
    if not isinstance(versions, dict):
        return {}
    channels = {
        'stable': ('LATEST_FIREFOX_VERSION', r'\d+\.\d+(?:\.\d+)?'),
        'beta': ('LATEST_FIREFOX_RELEASED_DEVEL_VERSION', r'\d+\.\d+(?:\.\d+)?b\d+'),
    }
    return {
        name: versions[field] for name, (field, pattern) in channels.items()
        if isinstance(versions.get(field), str) and re.fullmatch(pattern, versions[field])
    }


def plasma_stable_version(index):
    rows = re.findall(rf'(?m)^\s*\|\s*({VERSION})/\s*\|\s*{DAY} ', index.get('text', ''))
    return max(rows, key=lambda version: tuple(map(int, version.split('.'))), default='')


def indexed_release_pages(kind, read, read_json):
    """Choose a channel in the publisher index, then open its own dated notes."""
    if kind == 'linux kernel':
        index = read_json(KERNEL_INDEX)
        if index.get('url') != KERNEL_INDEX or not _valid_live_records([index]):
            return []
        stable = _kernel_stable_record(index, datetime.now(TURKEY_TZ).date())
        if stable is None:
            return []
        version, day, moniker = stable
        # Preserve the stable pointer and its corroborating row through the
        # session's evidence length limit, even as older branches accumulate.
        compact_row = dict(version=version, moniker=moniker, iseol=False, released={'isodate': day})
        compact = dict(latest_stable={'version': version}, releases=[compact_row])
        return [dict(index, title='kernel.org · Linux çekirdeği sürüm kanalları', text=json.dumps(compact))]
    if kind.startswith('firefox'):
        index = read_json(FIREFOX_INDEX)
        if index.get('url') != FIREFOX_INDEX or index.get('partial_read'):
            return []
        version = firefox_versions(index).get('stable')
        if not version:
            return []
        detail = read(f'{FIREFOX_NOTES}{version}/releasenotes/')
        _, published = _firefox_release_day(detail, version)
        if published:
            detail = dict(detail, published=published.isoformat())
        return [dict(index, title='Mozilla Product Details · Firefox kanalları'), detail]
    index = read(PLASMA_INDEX)
    version = plasma_stable_version(index)
    if not version:
        return []
    announcements = read(PLASMA_ANNOUNCEMENTS)
    url = plasma_detail_url(announcements, version)
    return [index, dict(announcements, reference_links=[link for link in announcements['reference_links']
                                                       if link['url']==url][:1]), read(url)] if url else []


def plasma_detail_url(announcements, version):
    url = f'https://kde.org/announcements/plasma/{version.split(".")[0]}/{version}/'
    return next((link['url'] for link in announcements.get('reference_links', ())
                 if link.get('url') == url and not re.search(r'\b(?:alpha|beta|preview|rc)\b', link.get('label', ''), re.I)), '')


def _firefox_release_day(detail, version):
    pattern = rf'Version {re.escape(version)}, first offered to Release channel users on ([A-Za-z]+ \d{{1,2}}, \d{{4}})'
    match = re.search(pattern, detail.get('text', ''))
    return match, _parse_en_date(match[1]) if match else None


def indexed_release_claims(kind, pages, today):
    records = _valid_live_records(pages)
    if kind == 'linux kernel':
        return kernel_claims(records.get(KERNEL_INDEX,{}), today)
    stable = kind.startswith('firefox')
    index = records.get(FIREFOX_INDEX if stable else PLASMA_INDEX, {})
    if not index:
        return []
    versions = firefox_versions(index) if stable else {}
    version = versions.get('stable') if stable else plasma_stable_version(index)
    if not version:
        return []
    if stable:
        detail = records.get(f'{FIREFOX_NOTES}{version}/releasenotes/', {})
        match, published = _firefox_release_day(detail, version)
    else:
        announcements = records.get(PLASMA_ANNOUNCEMENTS, {})
        detail = records.get(plasma_detail_url(announcements, version), {})
        if not re.match(rf'(?:KDE )?Plasma {re.escape(version)}(?![.\d])', detail.get('title', '')):
            return []
        if re.search(r'\b(?:alpha|beta|preview|rc)\b', detail['title'], re.I):
            return []
        match = re.search(r'(?m)^\s*(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), (\d{1,2} [A-Za-z]+ \d{4})\s*$',
                          detail.get('text', ''))
        published = _parse_en_date(match[1]) if match else None
    if not published or published > today:
        return []
    if not stable and detail.get('published', '') and detail['published'][:10] != published.isoformat():
        return []
    supports = [
        dict(source=index.get('id', 'S1'), quote=version),
        dict(source=detail.get('id', 'S2' if stable else 'S3'), quote=match[0].strip()),
    ]
    if not stable:
        supports.insert(1,dict(source=announcements.get('id', 'S2'), quote=version))
    product = 'Firefox’un' if stable else 'KDE Plasma’nın'
    release = f'{product} güncel kararlı sürümü **{version}**. Yayın tarihi {published.isoformat()}.'
    if kind == 'firefox_channels':
        beta = versions.get('beta')
        if not beta:
            return []
        release = f'Hayır. Firefox Beta ayrı bir ön sürüm kanalıdır. Beta kanalı **{beta}**, normal kararlı kanal **{version}**. Kararlı sürümün yayın tarihi {published.isoformat()}.'
        supports.append(dict(source=index.get('id', 'S1'), quote=beta))
    return [dict(id='C1', text=release, support=supports)]


def _kernel_stable_record(index, today):
    """Find the publisher's stable pointer and its unique matching active row."""
    try:
        payload=json.loads(index.get('text',''))
        version=payload['latest_stable']['version']
        releases=payload['releases']
        if not isinstance(version,str) or not re.fullmatch(r'\d+\.\d+(?:\.\d+)?',version) or not isinstance(releases,list):
            return None
        matches=[row for row in releases if isinstance(row,dict) and row.get('version')==version
                 and row.get('moniker') in ('stable','mainline') and row.get('iseol') is False]
        if len(matches)!=1:
            return None
        day=matches[0]['released']['isodate']
        if not re.fullmatch(DAY,day) or date.fromisoformat(day)>today:
            return None
    except (ValueError,KeyError,TypeError):
        return None
    return version, day, matches[0]['moniker']


def kernel_claims(index, today):
    result = _kernel_stable_record(index, today)
    if result is None:
        return []
    version, day, _ = result
    return [dict(id='C1',
                 text=f'Linux çekirdeğinin güncel kararlı sürümü **{version}**. Yayın tarihi {day} (kernel.org).',
                 support=[dict(source=index.get('id','S1'),quote=version),
                          dict(source=index.get('id','S1'),quote=day)])]


def cachyos_notes(read, today, weekly=False):
    index = read(CACHYOS_INDEX)
    if index.get('url') != CACHYOS_INDEX or index.get('partial_read'):
        return []
    releases = {}
    for link in index.get('reference_links', ()):
        url = urlsplit(link.get('url', ''))
        if url.netloc != 'cachyos.org' or not re.fullmatch(r'/blog/[a-z0-9-]+/?', url.path) or url.query:
            continue
        matched = re.search(r'([A-Za-z]+ \d{1,2}, \d{4})\s*·\s*release\b', link.get('context', ''), re.I)
        day = _parse_en_date(matched[1]) if matched else None
        if day and day <= today:
            releases.setdefault(link['url'].rstrip('/'), day)
    start = today - timedelta(days=today.weekday())
    ordered = sorted(releases, key=releases.get, reverse=True)
    selected = [url for url in ordered if releases[url] >= start][:3] if weekly else ordered[:1]
    notes = []
    for url in selected:
        page = read(url)
        if (page.get('url', '').rstrip('/') != url or page.get('partial_read')
                or page.get('published', '')[:10] != releases[url].isoformat()):
            continue
        notes.append(dict(page, text=release_notes_excerpt(page['text'])))
    return notes


_NOTE_BOUNDARY = re.compile(r'(?im)^\s*(features|fixes|bug fixes|known issues|limitations|manual changes for existing users|download|support us):')
_NOTE_LEAD_END = re.compile(r'(?im)^hello\b')
_NOTE_LIMITATION = re.compile(r'\b(?:do not work|not supported|currently unsupported|experimental(?: support)?)\b', re.I)


def release_notes_excerpt(text):
    """Reserve evidence space for each editorial section in a long changelog."""
    parts = _NOTE_BOUNDARY.split(text)
    limits = {'features': 2600, 'fixes': 1900, 'bug fixes': 1900, 'known issues': 1400,
              'limitations': 1200, 'manual changes for existing users': 1200}
    excerpt = [parts[0][:5100]]
    for heading, body in zip(parts[1::2], parts[2::2]):
        limit = limits.get(heading.casefold(), 0)
        if limit:
            lines = body.strip().splitlines()
            selected = '\n'.join(lines)
            if len(selected) > limit:
                selected = selected[:limit].rsplit('\n', 1)[0]
            excerpt.append(f'{heading}:\n{selected}')
    return '\n'.join(excerpt)


def missing_notes_highlights(pages, claims):
    missing = []
    for page in pages:
        lead = _NOTE_LEAD_END.split(page['text'], maxsplit=1)
        if len(lead) != 2:
            continue
        header = lead[0].strip().splitlines()[-1]
        topics = [part.strip() for part in header.split(',')]
        if not 2 <= len(topics) <= 5 or any(not 8 <= len(topic) <= 80 for topic in topics):
            continue
        quotes = [fold(s['quote']) for claim in claims for s in claim['support']
                  if s['source'] == page['id'] and fold(header) not in fold(s['quote'])]
        for topic in topics:
            terms = set(re.findall(r'\b[a-z]{3,}\b', fold(topic))) - {
                'new', 'support', 'release', 'revamp', 'improvements', 'updated', 'updates'}
            if terms and not any(sum(bool(re.search(r'\b'+word+r'\b', quote)) for word in terms)
                                 >= max(1,len(terms)-1) for quote in quotes):
                missing.append(topic)
        if _NOTE_LIMITATION.search(page['text']) and not any(_NOTE_LIMITATION.search(quote) for quote in quotes):
            missing.append('belgelenmiş sınırlamalar')
    return missing


def notes_dimensions(pages):
    headings = {m.casefold() for page in pages for m in _NOTE_BOUNDARY.findall(page['text'])}
    return ['öne çıkan değişiklikler'] + [
        label for keys, label in (({'fixes','bug fixes'},'önemli hata düzeltmelerinden örnekler'),
                                 ({'known issues','limitations'},'belgelenmiş bilinen sorunlar'))
        if headings & keys
    ]


def claims(kind, pages, today=None):
    if kind == 'sqlite':
        return sqlite_claims(pages, today=today)
    if kind == 'python':
        return python_claims(pages, today=today)
    if kind == 'rust':
        return rust_claims(pages, today=today)
    if kind in INDEXED_RELEASES:
        return indexed_release_claims(kind, pages, today or datetime.now(TURKEY_TZ).date())
    return []

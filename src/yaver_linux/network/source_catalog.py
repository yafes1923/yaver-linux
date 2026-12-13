"""Unified, extensible source catalog and source-type-aware RAM cache.

Covers RSS/Atom feeds, direct data APIs, official reference pages, independent
benchmarks, research publications and technical reviews under one validated
schema. Permanent catalog sources are strictly separated from ephemeral
discovered leads.
"""
from copy import deepcopy
from dataclasses import dataclass, field
import re
import time
from urllib.parse import urlsplit

from .web import safe_url

SOURCE_KINDS = (
    'rss_atom',
    'data_api',
    'official_web',
    'benchmark',
    'research_pub',
    'review',
)

AUTHORITY_LEVELS = (
    'official',
    'independent_benchmark',
    'research_institution',
    'publisher',
    'open_data',
)

ACCESS_MODES = (
    'public_free',
    'optional_api_key',
    'paid_disabled',
)

# Source-type-aware cache TTLs (seconds). Live prices never share weekly news TTL.
CACHE_TTL = {
    'live_price': 30,
    'breaking_news': 90,
    'weekly_news': 300,
    'release_ref': 600,
    'benchmark_table': 900,
    'evergreen_doc': 1800,
}


@dataclass(frozen=True)
class SourceEntry:
    """Validated descriptor for a single permanent or candidate source."""
    id: str
    name: str
    kind: str
    domains: tuple[str, ...]
    url: str
    hosts: tuple[str, ...]
    language: str = 'en'
    authority: str = 'publisher'
    access: str = 'public_free'
    cache_tier: str = 'weekly_news'
    tags: tuple[str, ...] = ()
    terms_note: str = ''
    verified_date: str = ''
    permanent: bool = True
    feed_topic: str = ''

    def __post_init__(self):
        if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{1,48}', self.id):
            raise ValueError('invalid_source_id')
        if not self.name or len(self.name) > 120:
            raise ValueError('invalid_source_name')
        if self.kind not in SOURCE_KINDS:
            raise ValueError('invalid_source_kind')
        if self.authority not in AUTHORITY_LEVELS:
            raise ValueError('invalid_source_authority')
        if self.access not in ACCESS_MODES:
            raise ValueError('invalid_source_access')
        if self.cache_tier not in CACHE_TTL:
            raise ValueError('invalid_cache_tier')
        if self.language not in ('tr', 'en', 'multi'):
            raise ValueError('invalid_source_language')
        if not self.domains or any(not isinstance(d, str) or not d for d in self.domains):
            raise ValueError('invalid_source_domains')
        safe_url(self.url)
        if not self.hosts:
            raise ValueError('invalid_source_hosts')

    def to_feed_tuple(self):
        """Compatibility tuple for news_feeds.py."""
        topic = self.feed_topic or self.domains[0]
        if self.tags:
            return (self.id, self.name, self.url, self.hosts, topic, self.tags)
        return (self.id, self.name, self.url, self.hosts, topic)


class TTLCache:
    """Bounded in-memory cache honoring distinct TTLs per cache tier."""

    def __init__(self, max_entries=96, clock=time.monotonic):
        self.max_entries = max(8, int(max_entries))
        self.clock = clock
        self._items = {}

    def get(self, key, tier, *, force=False):
        if force:
            return None, 0.0
        ttl = CACHE_TTL.get(tier, 90)
        entry = self._items.get(key)
        if not entry:
            return None, 0.0
        age = self.clock() - entry[0]
        if 0 <= age < ttl:
            return deepcopy(entry[1]), round(age, 2)
        self._items.pop(key, None)
        return None, 0.0

    def set(self, key, value):
        self._items[key] = (self.clock(), deepcopy(value))
        while len(self._items) > self.max_entries:
            self._items.pop(next(iter(self._items)))

    def clear(self):
        self._items.clear()

    def stats(self):
        return {'entries': len(self._items), 'max_entries': self.max_entries}


def _rss(sid, name, url, hosts, domains, *, lang='en', authority='publisher',
         cache_tier='weekly_news', tags=(), feed_topic='', verified='2026-11-21'):
    return SourceEntry(
        id=sid, name=name, kind='rss_atom', domains=tuple(domains), url=url,
        hosts=tuple(hosts), language=lang, authority=authority,
        access='public_free', cache_tier=cache_tier, tags=tuple(tags),
        terms_note='Public RSS/Atom feed; robots.txt respected; summary is publisher lead.',
        verified_date=verified, permanent=True, feed_topic=feed_topic or domains[0],
    )


def builtin_sources():
    """All live-verified permanent catalog sources across domains."""
    return (
        # --- Turkey general & economy RSS/Atom (13 preserved) ---
        _rss('aa', 'Anadolu Ajansı', 'https://www.aa.com.tr/tr/rss/default?cat=guncel', ('aa.com.tr',), ('turkey', 'general'), lang='tr', cache_tier='breaking_news', feed_topic='general', verified='2026-11-17'),
        _rss('bbc', 'BBC Türkçe', 'https://feeds.bbci.co.uk/turkce/rss.xml', ('bbc.com', 'bbc.co.uk'), ('turkey', 'world'), lang='tr', cache_tier='breaking_news', feed_topic='general', verified='2026-11-17'),
        _rss('cumhuriyet', 'Cumhuriyet', 'https://www.cumhuriyet.com.tr/rss', ('cumhuriyet.com.tr',), ('turkey', 'general'), lang='tr', cache_tier='breaking_news', feed_topic='general', verified='2026-11-17'),
        _rss('ntv', 'NTV', 'https://www.ntv.com.tr/son-dakika.rss', ('ntv.com.tr',), ('turkey', 'general'), lang='tr', cache_tier='breaking_news', feed_topic='general', verified='2026-11-17'),
        _rss('trt', 'TRT Haber', 'https://www.trthaber.com/sondakika_articles.rss', ('trthaber.com',), ('turkey', 'general'), lang='tr', cache_tier='breaking_news', feed_topic='general', verified='2026-11-17'),
        _rss('birgun', 'BirGün', 'https://www.birgun.net/rss/home', ('birgun.net',), ('turkey', 'general'), lang='tr', cache_tier='breaking_news', feed_topic='general', verified='2026-11-17'),
        _rss('dw', 'DW Türkçe', 'https://rss.dw.com/rdf/rss-tur-all', ('dw.com',), ('turkey', 'world'), lang='tr', cache_tier='breaking_news', feed_topic='general', verified='2026-11-17'),
        _rss('sozcu', 'Sözcü', 'https://www.sozcu.com.tr/feeds-rss-category-sozcu', ('sozcu.com.tr',), ('turkey', 'general'), lang='tr', cache_tier='breaking_news', feed_topic='general', verified='2026-11-17'),
        _rss('haberturk', 'Habertürk', 'https://www.haberturk.com/rss', ('haberturk.com',), ('turkey', 'general'), lang='tr', cache_tier='breaking_news', feed_topic='general', verified='2026-11-17'),
        _rss('cnn', 'CNN Türk', 'https://www.cnnturk.com/feed/rss/all/news', ('cnnturk.com',), ('turkey', 'general'), lang='tr', cache_tier='breaking_news', feed_topic='general', verified='2026-11-17'),
        _rss('dunya', 'Dünya', 'https://www.dunya.com/rss?dunya', ('dunya.com',), ('economy', 'economy_tr'), lang='tr', cache_tier='breaking_news', feed_topic='economy', verified='2026-11-17'),
        _rss('bloomberg', 'Bloomberg HT', 'https://www.bloomberght.com/rss/tum-haberler.xml', ('bloomberght.com',), ('economy', 'economy_tr'), lang='tr', cache_tier='breaking_news', feed_topic='economy', verified='2026-11-17'),
        _rss('ekonomim', 'Ekonomim', 'https://www.ekonomim.com/export/rss', ('ekonomim.com',), ('economy', 'economy_tr'), lang='tr', cache_tier='breaking_news', feed_topic='economy', verified='2026-11-17'),

        # --- AI & Technology RSS/Atom (5 preserved) ---
        _rss('openai', 'OpenAI', 'https://openai.com/news/rss.xml', ('openai.com',), ('technology', 'ai'), authority='official', tags=('ai', 'artificial intelligence', 'machine learning'), feed_topic='technology'),
        _rss('google-research', 'Google', 'https://blog.google/technology/ai/rss/', ('blog.google',), ('technology', 'ai'), authority='official', tags=('ai', 'artificial intelligence', 'machine learning'), feed_topic='technology'),
        _rss('techcrunch-ai', 'TechCrunch', 'https://techcrunch.com/category/artificial-intelligence/feed/', ('techcrunch.com',), ('technology', 'ai'), tags=('ai',), feed_topic='technology'),
        _rss('mit-ai', 'MIT Technology Review', 'https://www.technologyreview.com/topic/artificial-intelligence/feed/', ('technologyreview.com',), ('technology', 'ai'), authority='research_institution', tags=('ai',), feed_topic='technology'),
        _rss('verge-ai', 'The Verge', 'https://www.theverge.com/rss/ai-artificial-intelligence/index.xml', ('theverge.com',), ('technology', 'ai'), tags=('ai',), feed_topic='technology'),

        # --- Turkey Technology RSS/Atom (3 preserved) ---
        _rss('aa-tech', 'Anadolu Ajansı', 'https://www.aa.com.tr/tr/rss/default?cat=bilim-teknoloji', ('aa.com.tr',), ('technology_tr',), lang='tr', feed_topic='technology_tr'),
        _rss('webrazzi', 'Webrazzi', 'https://webrazzi.com/feed', ('webrazzi.com',), ('technology_tr',), lang='tr', feed_topic='technology_tr'),
        _rss('shiftdelete', 'ShiftDelete.Net', 'https://shiftdelete.net/feed', ('shiftdelete.net',), ('technology_tr',), lang='tr', feed_topic='technology_tr'),

        # --- Science RSS/Atom (4 preserved + 1 live-verified) ---
        _rss('mit-research', 'MIT News', 'https://news.mit.edu/rss/research', ('news.mit.edu',), ('science',), authority='research_institution', tags=('research',), feed_topic='science'),
        _rss('science-news', 'Science News', 'https://www.sciencenews.org/feed', ('sciencenews.org',), ('science',), feed_topic='science'),
        _rss('sciencedaily', 'ScienceDaily', 'https://www.sciencedaily.com/rss/all.xml', ('sciencedaily.com',), ('science',), feed_topic='science'),
        _rss('nasa', 'NASA', 'https://www.nasa.gov/news-release/feed/', ('nasa.gov',), ('science', 'space'), authority='official', feed_topic='science'),
        _rss('physorg', 'Phys.org', 'https://phys.org/rss-feed/', ('phys.org',), ('science',), tags=('research', 'study'), feed_topic='science'),

        # --- Space RSS/Atom (5 preserved) ---
        _rss('esa', 'ESA', 'https://www.esa.int/rssfeed/TopNews', ('esa.int',), ('space', 'science'), authority='official', feed_topic='space'),
        _rss('spaceflightnow', 'Spaceflight Now', 'https://spaceflightnow.com/feed/', ('spaceflightnow.com',), ('space',), feed_topic='space'),
        _rss('nasa-station', 'NASA', 'https://www.nasa.gov/blogs/spacestation/feed/', ('nasa.gov',), ('space',), authority='official', tags=('space station',), feed_topic='space'),
        _rss('spacenews', 'SpaceNews', 'https://spacenews.com/feed/', ('spacenews.com',), ('space',), feed_topic='space'),

        # --- Software & Releases RSS/Atom (4 preserved + 3 live-verified) ---
        _rss('python-releases', 'Python Software Foundation', 'https://www.python.org/downloads/feed.rss', ('python.org',), ('software', 'release'), authority='official', tags=('release',), feed_topic='software'),
        _rss('rust-releases', 'Rust Release Team', 'https://blog.rust-lang.org/tags/release/feed.xml', ('blog.rust-lang.org',), ('software', 'release'), authority='official', tags=('release',), feed_topic='software'),
        _rss('postgresql-news', 'PostgreSQL', 'https://www.postgresql.org/news.rss', ('postgresql.org',), ('software', 'release'), authority='official', tags=('release',), feed_topic='software'),
        _rss('golang-blog', 'Go Blog', 'https://go.dev/blog/feed.atom', ('go.dev',), ('software',), authority='official', tags=('release',), feed_topic='software'),
        _rss('kubernetes-blog', 'Kubernetes', 'https://kubernetes.io/feed.xml', ('kubernetes.io',), ('software', 'linux'), authority='official', tags=('release',), feed_topic='software'),
        _rss('mozilla', 'Mozilla', 'https://blog.mozilla.org/en/feed/', ('blog.mozilla.org',), ('software',), authority='official', feed_topic='software'),
        _rss('libreoffice', 'The Document Foundation', 'https://blog.documentfoundation.org/feed/', ('blog.documentfoundation.org',), ('software',), authority='official', feed_topic='software'),

        # --- World News RSS/Atom (4 live-verified) ---
        _rss('bbc-world', 'BBC News', 'https://feeds.bbci.co.uk/news/world/rss.xml', ('bbc.com', 'bbc.co.uk'), ('world',), cache_tier='breaking_news', feed_topic='world'),
        _rss('dw-world', 'DW', 'https://rss.dw.com/xml/rss-en-world', ('dw.com',), ('world',), cache_tier='breaking_news', feed_topic='world'),
        _rss('aljazeera', 'Al Jazeera', 'https://www.aljazeera.com/xml/rss/all.xml', ('aljazeera.com',), ('world',), cache_tier='breaking_news', feed_topic='world'),
        _rss('france24', 'France 24', 'https://www.france24.com/en/rss', ('france24.com',), ('world',), cache_tier='breaking_news', feed_topic='world'),

        # --- Linux & Open Source RSS/Atom (5 live-verified) ---
        _rss('phoronix', 'Phoronix', 'https://www.phoronix.com/rss.php', ('phoronix.com',), ('linux', 'hardware'), tags=('linux', 'open source'), feed_topic='linux'),
        _rss('lwn', 'LWN.net', 'https://lwn.net/headlines/rss', ('lwn.net',), ('linux', 'open_source'), tags=('linux', 'kernel'), feed_topic='linux'),
        _rss('fedora-mag', 'Fedora Magazine', 'https://fedoramagazine.org/feed/', ('fedoramagazine.org',), ('linux', 'open_source'), authority='official', tags=('linux', 'fedora'), feed_topic='linux'),
        _rss('omgubuntu', 'OMG! Ubuntu', 'https://www.omgubuntu.co.uk/feed', ('omgubuntu.co.uk',), ('linux', 'open_source'), tags=('linux', 'ubuntu'), feed_topic='linux'),
        _rss('archlinux', 'Arch Linux', 'https://archlinux.org/feeds/news/', ('archlinux.org',), ('linux', 'open_source'), authority='official', tags=('linux', 'arch'), feed_topic='linux'),

        # --- Cybersecurity RSS/Atom (3 live-verified) ---
        _rss('cisa-advisories', 'CISA', 'https://www.cisa.gov/cybersecurity-advisories/all.xml', ('cisa.gov',), ('security',), authority='official', tags=('cve', 'advisory', 'vulnerability', 'security'), feed_topic='security'),
        _rss('bleepingcomputer', 'BleepingComputer', 'https://www.bleepingcomputer.com/feed/', ('bleepingcomputer.com',), ('security',), tags=('security', 'vulnerability'), feed_topic='security'),
        _rss('thehackernews', 'The Hacker News', 'https://feeds.feedburner.com/TheHackersNews', ('thehackernews.com',), ('security',), tags=('security', 'vulnerability'), feed_topic='security'),

        # --- Hardware RSS/Atom (4 live-verified) ---
        _rss('techpowerup', 'TechPowerUp', 'https://www.techpowerup.com/rss/news', ('techpowerup.com',), ('hardware',), tags=('gpu', 'cpu', 'hardware'), feed_topic='hardware'),
        _rss('videocardz', 'VideoCardz', 'https://videocardz.com/rss-feed', ('videocardz.com',), ('hardware',), tags=('gpu', 'cpu', 'hardware'), feed_topic='hardware'),
        _rss('servethehome', 'ServeTheHome', 'https://www.servethehome.com/feed/', ('servethehome.com',), ('hardware',), tags=('cpu', 'server', 'hardware'), feed_topic='hardware'),
        _rss('notebookcheck', 'Notebookcheck', 'https://www.notebookcheck.net/News.152.100.html', ('notebookcheck.net',), ('hardware',), tags=('gpu', 'cpu', 'laptop', 'hardware'), feed_topic='hardware'),

        # --- Health RSS/Atom (5 live-verified) ---
        _rss('medicalxpress', 'Medical Xpress', 'https://medicalxpress.com/rss-feed/', ('medicalxpress.com',), ('health', 'science'), tags=('health', 'medical', 'study'), feed_topic='health'),
        _rss('bbc-health', 'BBC Health', 'https://feeds.bbci.co.uk/news/health/rss.xml', ('bbc.com', 'bbc.co.uk'), ('health',), tags=('health', 'medical'), feed_topic='health'),
        _rss('sciencedaily-health', 'ScienceDaily Health', 'https://www.sciencedaily.com/rss/health_medicine.xml', ('sciencedaily.com',), ('health', 'science'), tags=('health', 'medical'), feed_topic='health'),
        _rss('statnews', 'STAT News', 'https://www.statnews.com/feed/', ('statnews.com',), ('health',), tags=('health', 'medicine'), feed_topic='health'),
        _rss('who-news', 'WHO', 'https://www.who.int/rss-feeds/news-english.xml', ('who.int',), ('health',), authority='official', tags=('health', 'who'), feed_topic='health'),

        # --- Education RSS/Atom (3 live-verified) ---
        _rss('bbc-education', 'BBC Education', 'https://feeds.bbci.co.uk/news/education/rss.xml', ('bbc.com', 'bbc.co.uk'), ('education',), tags=('education', 'school', 'university'), feed_topic='education'),
        _rss('edsurge', 'EdSurge', 'https://www.edsurge.com/articles_rss', ('edsurge.com',), ('education',), tags=('education', 'learning'), feed_topic='education'),
        _rss('hechinger', 'The Hechinger Report', 'https://hechingerreport.org/feed/', ('hechingerreport.org',), ('education',), tags=('education', 'school'), feed_topic='education'),

        # --- Global Economy RSS/Atom (3 live-verified) ---
        _rss('bbc-business', 'BBC Business', 'https://feeds.bbci.co.uk/news/business/rss.xml', ('bbc.com', 'bbc.co.uk'), ('economy_global',), tags=('economy', 'market', 'business'), feed_topic='economy_global'),
        _rss('dw-business', 'DW Business', 'https://rss.dw.com/xml/rss-en-bus', ('dw.com',), ('economy_global',), tags=('economy', 'business'), feed_topic='economy_global'),
        _rss('fed-press', 'Federal Reserve', 'https://www.federalreserve.gov/feeds/press_all.xml', ('federalreserve.gov',), ('economy_global',), authority='official', tags=('economy', 'interest rate', 'fed'), feed_topic='economy_global'),

        # --- Direct Data APIs ---
        SourceEntry(id='coinbase-ticker', name='Coinbase Exchange', kind='data_api', domains=('market', 'crypto'),
                    url='https://api.exchange.coinbase.com/products/BTC-USD/ticker', hosts=('api.exchange.coinbase.com',),
                    language='multi', authority='open_data', access='public_free', cache_tier='live_price',
                    terms_note='Public exchange ticker JSON; exact trade timestamp required.', verified_date='2026-11-21'),
        SourceEntry(id='frankfurter-fx', name='Frankfurter', kind='data_api', domains=('market', 'economy_tr', 'economy_global'),
                    url='https://api.frankfurter.dev/v2/rate/usd/try', hosts=('api.frankfurter.dev',),
                    language='multi', authority='open_data', access='public_free', cache_tier='release_ref',
                    terms_note='Daily ECB reference FX rates; not live retail bid/ask.', verified_date='2026-11-21'),
        SourceEntry(id='gold-api-spot', name='Gold API', kind='data_api', domains=('market',),
                    url='https://api.gold-api.com/price/XAU', hosts=('api.gold-api.com',),
                    language='multi', authority='open_data', access='public_free', cache_tier='live_price',
                    terms_note='Spot XAU/USD quote; distinct from retail jeweller price.', verified_date='2026-11-21'),
        SourceEntry(id='cisa-kev-json', name='CISA KEV Catalog', kind='data_api', domains=('security',),
                    url='https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json',
                    hosts=('cisa.gov',), language='en', authority='official', access='public_free',
                    cache_tier='weekly_news', terms_note='Official US CISA KEV public JSON.', verified_date='2026-11-21'),
        SourceEntry(id='artificial-analysis-free-api', name='Artificial Analysis Free Data API', kind='data_api',
                    domains=('ai', 'technology'), url='https://artificialanalysis.ai/api/v2/language/models/free',
                    hosts=('artificialanalysis.ai',), language='en', authority='independent_benchmark',
                    access='optional_api_key', cache_tier='benchmark_table',
                    terms_note='Requires user x-api-key (free Insights account) and attribution to https://artificialanalysis.ai/; Pro API disabled by default.',
                    verified_date='2026-11-21'),

        # --- Independent Benchmarks ---
        SourceEntry(id='artificial-analysis-models', name='Artificial Analysis LLM Leaderboard', kind='benchmark',
                    domains=('ai', 'technology'), url='https://artificialanalysis.ai/leaderboards/models',
                    hosts=('artificialanalysis.ai',), language='en', authority='independent_benchmark',
                    access='public_free', cache_tier='benchmark_table',
                    terms_note='robots.txt Allow: /; attribution to https://artificialanalysis.ai/; composite Intelligence Index is distinct from agentic benchmarks.',
                    verified_date='2026-11-21'),

        # --- Official Reference Web Pages ---
        SourceEntry(id='sqlite-official', name='SQLite Official', kind='official_web', domains=('software', 'release'),
                    url='https://sqlite.org/', hosts=('sqlite.org',), language='en', authority='official',
                    access='public_free', cache_tier='release_ref', verified_date='2026-11-21'),
        SourceEntry(id='python-downloads', name='Python.org Downloads', kind='official_web', domains=('software', 'release'),
                    url='https://www.python.org/downloads/', hosts=('python.org',), language='en', authority='official',
                    access='public_free', cache_tier='release_ref', verified_date='2026-11-21'),
        SourceEntry(id='rust-official', name='Rust Releases', kind='official_web', domains=('software', 'release'),
                    url='https://releases.rs/', hosts=('releases.rs',), language='en', authority='official',
                    access='public_free', cache_tier='release_ref', verified_date='2026-11-21'),
        SourceEntry(id='kernel-official', name='Linux Kernel Archives', kind='official_web', domains=('linux', 'software', 'release'),
                    url='https://www.kernel.org/', hosts=('kernel.org',), language='en', authority='official',
                    access='public_free', cache_tier='release_ref', verified_date='2026-11-21'),
        SourceEntry(id='afad-earthquakes', name='AFAD Son Depremler', kind='official_web', domains=('turkey', 'disaster'),
                    url='https://deprem.afad.gov.tr/last-earthquakes.html', hosts=('deprem.afad.gov.tr',),
                    language='tr', authority='official', access='public_free', cache_tier='breaking_news', verified_date='2026-11-21'),
        SourceEntry(id='tcmb-repo', name='TCMB 1 Hafta Repo', kind='official_web', domains=('economy_tr', 'turkey'),
                    url='https://www.tcmb.gov.tr/wps/wcm/connect/tr/tcmb%2Btr/main%2Bmenu/temel%2Bfaaliyetler/para%2Bpolitikasi/merkez%2Bbankasi%2Bfaiz%2Boranlari/1%2Bhafta%2Brepo',
                    hosts=('tcmb.gov.tr',), language='tr', authority='official', access='public_free',
                    cache_tier='release_ref', verified_date='2026-11-21'),
        SourceEntry(id='sbb-inflation', name='SBB Enflasyon', kind='official_web', domains=('economy_tr', 'turkey'),
                    url='https://www.sbb.gov.tr/enflasyon/', hosts=('sbb.gov.tr',), language='tr',
                    authority='official', access='public_free', cache_tier='release_ref', verified_date='2026-11-21'),
        SourceEntry(id='debian-dsa', name='Debian Security Advisories', kind='official_web', domains=('linux', 'security'),
                    url='https://www.debian.org/security/dsa', hosts=('debian.org', 'lists.debian.org'),
                    language='en', authority='official', access='public_free', cache_tier='weekly_news', verified_date='2026-11-21'),
        SourceEntry(id='archwiki', name='ArchWiki', kind='official_web', domains=('linux', 'software'),
                    url='https://wiki.archlinux.org/', hosts=('wiki.archlinux.org',),
                    language='en', authority='official', access='public_free', cache_tier='evergreen_doc', verified_date='2026-11-22'),
        SourceEntry(id='cachyos-wiki', name='CachyOS Wiki', kind='official_web', domains=('linux', 'software'),
                    url='https://wiki.cachyos.org/', hosts=('wiki.cachyos.org',),
                    language='en', authority='official', access='public_free', cache_tier='evergreen_doc', verified_date='2026-11-22'),
    )


class SourceCatalog:
    """Configurable registry separating permanent catalog entries from ephemeral leads."""

    def __init__(self, entries=None):
        self._permanent = {}
        self._ephemeral = {}
        for entry in (builtin_sources() if entries is None else entries):
            self.register(entry)

    def register(self, entry):
        if not isinstance(entry, SourceEntry):
            raise TypeError('SourceEntry required')
        if entry.permanent:
            self._permanent[entry.id] = entry
        else:
            self._ephemeral[entry.id] = entry
            while len(self._ephemeral) > 64:
                self._ephemeral.pop(next(iter(self._ephemeral)))
        return entry

    def get(self, source_id):
        return self._permanent.get(source_id) or self._ephemeral.get(source_id)

    def permanent_sources(self):
        return tuple(self._permanent.values())

    def ephemeral_sources(self):
        return tuple(self._ephemeral.values())

    def query(self, *, domain=None, domains=None, kind=None, kinds=None,
              language=None, include_ephemeral=False, include_paid=False):
        wanted_domains = set(domains or ())
        if domain:
            wanted_domains.add(domain)
        wanted_kinds = set(kinds or ())
        if kind:
            wanted_kinds.add(kind)
        pool = list(self._permanent.values())
        if include_ephemeral:
            pool.extend(self._ephemeral.values())
        out = []
        for entry in pool:
            if not include_paid and entry.access == 'paid_disabled':
                continue
            if wanted_kinds and entry.kind not in wanted_kinds:
                continue
            if wanted_domains and not (wanted_domains & set(entry.domains)):
                continue
            if language and entry.language != 'multi' and entry.language != language:
                continue
            out.append(entry)
        return out

    def topic_feeds(self, topic):
        """Return RSS/Atom feed tuples for a topic in catalog order."""
        return tuple(
            e.to_feed_tuple()
            for e in self._permanent.values()
            if e.kind == 'rss_atom' and e.feed_topic == topic
        )

    def domains_covered(self):
        return sorted({d for e in self._permanent.values() for d in e.domains})

    def has_host(self, url, *, permanent_only=True):
        host = (urlsplit(str(url or '')).hostname or '').lower().removeprefix('www.')
        if not host:
            return False
        pool = self._permanent.values() if permanent_only else (*self._permanent.values(), *self._ephemeral.values())
        return any(host == h or host.endswith('.' + h) for e in pool for h in e.hosts)


DEFAULT_CATALOG = SourceCatalog()
SHARED_CACHE = TTLCache(max_entries=128)

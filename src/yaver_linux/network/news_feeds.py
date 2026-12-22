"""Publisher RSS/Atom discovery and selective article verification, no paid API.

Catalog URLs were actually read on 2026-11-17; discovery/access evidence is in
.dev/multisource-news-2026-11-17/feed-probe.json. A feed summary is publisher
content, not a full article or an independent confirmation.
"""
from concurrent.futures import Future, ThreadPoolExecutor
from copy import copy, deepcopy
from collections import Counter
from datetime import datetime,timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.client import HTTPException
import re,time,threading
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
from .web import listing_url,page_publication,read_document,request,read_page,safe_url
from .news_agenda import TZ,_terms,importance,origin,candidate_urls,lead_query,article_identity,independent_pages
from .relevance import fold

# Neutral publisher rotation; no political labels or viewpoint scores.
SOURCES=(
 ('aa','Anadolu Ajansı','https://www.aa.com.tr/tr/rss/default?cat=guncel',('aa.com.tr',),'general'),
 ('bbc','BBC Türkçe','https://feeds.bbci.co.uk/turkce/rss.xml',('bbc.com','bbc.co.uk'),'general'),
 ('cumhuriyet','Cumhuriyet','https://www.cumhuriyet.com.tr/rss',('cumhuriyet.com.tr',),'general'),
 ('ntv','NTV','https://www.ntv.com.tr/son-dakika.rss',('ntv.com.tr',),'general'),
 ('ntv-tr','NTV (Türkiye)','https://www.ntv.com.tr/turkiye.rss',('ntv.com.tr',),'general'),
 ('trt','TRT Haber','https://www.trthaber.com/sondakika_articles.rss',('trthaber.com',),'general'),
 ('birgun','BirGün','https://www.birgun.net/rss/home',('birgun.net',),'general'),
 ('dw','DW Türkçe','https://rss.dw.com/rdf/rss-tur-all',('dw.com',),'general'),
 ('sozcu','Sözcü','https://www.sozcu.com.tr/feeds-rss-category-sozcu',('sozcu.com.tr',),'general'),
 ('haberturk','Habertürk','https://www.haberturk.com/rss',('haberturk.com',),'general'),
 ('cnn','CNN Türk','https://www.cnnturk.com/feed/rss/all/news',('cnnturk.com',),'general'),
 ('diken','Diken','https://www.diken.com.tr/feed/',('diken.com.tr',),'general'),
 ('evrensel','Evrensel','https://www.evrensel.net/rss/haber.xml',('evrensel.net',),'general'),
 ('hurriyet','Hürriyet','https://www.hurriyet.com.tr/rss/gundem',('hurriyet.com.tr',),'general'),
 ('milliyet','Milliyet','https://www.milliyet.com.tr/rss/rssnew/gundemrss.xml',('milliyet.com.tr',),'general'),
 ('sabah','Sabah','https://www.sabah.com.tr/rss/gundem.xml',('sabah.com.tr',),'general'),
 ('karar','Karar','https://www.karar.com/service/rss.php',('karar.com',),'general'),
 ('euronews-tr','Euronews Türkçe','https://tr.euronews.com/rss?level=theme&name=news',('tr.euronews.com',),'general'),
 ('independent-tr','Independent Türkçe','https://www.indyturk.com/rss.xml',('indyturk.com',),'general'),
 ('yenisafak','Yeni Şafak','https://www.yenisafak.com/rss?xml=gundem',('yenisafak.com',),'general'),
 ('dunya','Dünya','https://www.dunya.com/rss?dunya',('dunya.com',),'economy'),
 ('bloomberg','Bloomberg HT','https://www.bloomberght.com/rss/tum-haberler.xml',('bloomberght.com',),'economy'),
 ('ekonomim','Ekonomim','https://www.ekonomim.com/export/rss',('ekonomim.com',),'economy'),
 ('aa-ekonomi','Anadolu Ajansı (Ekonomi)','https://www.aa.com.tr/tr/rss/default?cat=ekonomi',('aa.com.tr',),'economy'),
 ('trt-ekonomi','TRT Haber (Ekonomi)','https://www.trthaber.com/ekonomi_articles.rss',('trthaber.com',),'economy'),
 ('haberturk-ekonomi','Habertürk (Ekonomi)','https://www.haberturk.com/rss/ekonomi.xml',('haberturk.com',),'economy'),
 ('bbc-business','BBC Business','https://feeds.bbci.co.uk/news/business/rss.xml',('bbc.com','bbc.co.uk'),'economy'),
 ('dw-business','DW Business','https://rss.dw.com/xml/rss-en-bus',('dw.com',),'economy'),
 ('euronews-bus','Euronews','https://www.euronews.com/rss?level=theme&name=business',('euronews.com',),'economy'),
 ('nyt-bus','The New York Times (Business)','https://rss.nytimes.com/services/xml/rss/nyt/Business.xml',('nytimes.com',),'economy'),
 ('ft-home','Financial Times','https://www.ft.com/rss/home',('ft.com',),'economy'),
 ('fed-press','Federal Reserve','https://www.federalreserve.gov/feeds/press_all.xml',('federalreserve.gov',),'economy'))
TOPIC_SOURCES = {
    'technology': (
        ('openai', 'OpenAI', 'https://openai.com/news/rss.xml', ('openai.com',), 'technology', ('ai', 'artificial intelligence', 'machine learning')),
        ('google-research', 'Google', 'https://blog.google/technology/ai/rss/', ('blog.google',), 'technology', ('ai', 'artificial intelligence', 'machine learning')),
        ('techcrunch-ai', 'TechCrunch', 'https://techcrunch.com/category/artificial-intelligence/feed/', ('techcrunch.com',), 'technology', ('ai',)),
        ('mit-ai', 'MIT Technology Review', 'https://www.technologyreview.com/topic/artificial-intelligence/feed/', ('technologyreview.com',), 'technology', ('ai',)),
        ('verge-ai', 'The Verge', 'https://www.theverge.com/rss/ai-artificial-intelligence/index.xml', ('theverge.com',), 'technology', ('ai',)),
        ('zdnet-ai', 'ZDNET', 'https://www.zdnet.com/topic/artificial-intelligence/rss.xml', ('zdnet.com',), 'technology', ('ai',)),
        ('huggingface', 'Hugging Face', 'https://huggingface.co/blog/feed.xml', ('huggingface.co',), 'technology', ('ai',)),
        ('deepmind', 'Google DeepMind', 'https://deepmind.google/blog/rss.xml', ('deepmind.google',), 'technology', ('ai',)),
        ('arstechnica', 'Ars Technica', 'https://feeds.arstechnica.com/arstechnica/technology-lab', ('arstechnica.com',), 'technology', ('ai', 'technology')),
        ('nvidia-blog', 'NVIDIA Blog', 'https://blogs.nvidia.com/feed/', ('blogs.nvidia.com', 'nvidia.com'), 'technology', ('ai', 'gpu')),
        ('simonw', 'Simon Willison', 'https://simonwillison.net/atom/everything/', ('simonwillison.net',), 'technology', ('ai', 'llm')),
        ('webrazzi', 'Webrazzi', 'https://webrazzi.com/feed', ('webrazzi.com',), 'technology', ('yapay zeka', 'teknoloji')),
        ('shiftdelete', 'ShiftDelete.Net', 'https://shiftdelete.net/feed', ('shiftdelete.net',), 'technology', ('yapay zeka', 'teknoloji')),
        ('donanimhaber', 'DonanımHaber', 'https://www.donanimhaber.com/rss/tum/', ('donanimhaber.com',), 'technology', ('yapay zeka', 'teknoloji')),
        ('webtekno', 'Webtekno', 'https://www.webtekno.com/rss.xml', ('webtekno.com',), 'technology', ('yapay zeka', 'teknoloji')),
        ('chip-tr', 'CHIP Online', 'https://www.chip.com.tr/rss', ('chip.com.tr',), 'technology', ('yapay zeka', 'teknoloji')),
        ('aa-tech', 'Anadolu Ajansı (Bilim-Teknoloji)', 'https://www.aa.com.tr/tr/rss/default?cat=bilim-teknoloji', ('aa.com.tr',), 'technology', ('yapay zeka', 'teknoloji')),
    ),
    'science': (
        ('mit-research', 'MIT News', 'https://news.mit.edu/rss/research', ('news.mit.edu',), 'science', ('research', 'science')),
        ('science-news', 'Science News', 'https://www.sciencenews.org/feed', ('sciencenews.org',), 'science', ('science', 'research')),
        ('sciencedaily', 'ScienceDaily', 'https://www.sciencedaily.com/rss/all.xml', ('sciencedaily.com',), 'science', ('science', 'research')),
        ('nasa', 'NASA', 'https://www.nasa.gov/news-release/feed/', ('nasa.gov',), 'science', ('science', 'research')),
        ('physorg', 'Phys.org', 'https://phys.org/rss-feed/', ('phys.org',), 'science', ('research', 'study')),
        ('esa', 'ESA', 'https://www.esa.int/rssfeed/TopNews', ('esa.int',), 'science', ('space', 'science')),
        ('quanta', 'Quanta Magazine', 'https://www.quantamagazine.org/feed/', ('quantamagazine.org',), 'science', ('science', 'research')),
        ('arstechnica-sci', 'Ars Technica Science', 'https://feeds.arstechnica.com/arstechnica/science', ('arstechnica.com',), 'science', ('science', 'research')),
        ('evrimagaci', 'Evrim Ağacı', 'https://evrimagaci.org/rss.xml', ('evrimagaci.org',), 'science', ('bilim', 'arastirma')),
        ('sarkac', 'Sarkaç', 'https://sarkac.org/feed/', ('sarkac.org',), 'science', ('bilim', 'arastirma')),
    ),
    'space': (
        ('esa', 'ESA', 'https://www.esa.int/rssfeed/TopNews', ('esa.int',), 'science', ('space', 'mission')),
        ('spaceflightnow', 'Spaceflight Now', 'https://spaceflightnow.com/feed/', ('spaceflightnow.com',), 'space', ('space', 'space launch')),
        ('nasa-station', 'NASA', 'https://www.nasa.gov/blogs/spacestation/feed/', ('nasa.gov',), 'space', ('space station', 'space')),
        ('spacenews', 'SpaceNews', 'https://spacenews.com/feed/', ('spacenews.com',), 'space', ('space', 'mission')),
        ('nasa', 'NASA', 'https://www.nasa.gov/news-release/feed/', ('nasa.gov',), 'science'),
    ),
    'technology_tr': (
        ('aa-tech', 'Anadolu Ajansı', 'https://www.aa.com.tr/tr/rss/default?cat=bilim-teknoloji', ('aa.com.tr',), 'technology_tr'),
        ('webrazzi', 'Webrazzi', 'https://webrazzi.com/feed', ('webrazzi.com',), 'technology_tr'),
        ('shiftdelete', 'ShiftDelete.Net', 'https://shiftdelete.net/feed', ('shiftdelete.net',), 'technology_tr'),
        ('webtekno', 'Webtekno', 'https://www.webtekno.com/rss.xml', ('webtekno.com',), 'technology_tr'),
        ('chip-tr', 'CHIP Online', 'https://www.chip.com.tr/rss', ('chip.com.tr',), 'technology_tr'),
        ('log-tr', 'LOG', 'https://www.log.com.tr/feed/', ('log.com.tr',), 'technology_tr'),
    ),
    'software': (
        ('python-releases', 'Python Software Foundation', 'https://www.python.org/downloads/feed.rss', ('python.org',), 'software', ('release',)),
        ('rust-releases', 'Rust Release Team', 'https://blog.rust-lang.org/tags/release/feed.xml', ('blog.rust-lang.org',), 'software', ('release',)),
        ('postgresql-news', 'PostgreSQL', 'https://www.postgresql.org/news.rss', ('postgresql.org',), 'software', ('release',)),
        ('golang-blog', 'Go Blog', 'https://go.dev/blog/feed.atom', ('go.dev',), 'software', ('release',)),
        ('kubernetes-blog', 'Kubernetes', 'https://kubernetes.io/feed.xml', ('kubernetes.io',), 'software', ('release',)),
        ('mozilla', 'Mozilla', 'https://blog.mozilla.org/en/feed/', ('blog.mozilla.org',), 'software'),
        ('libreoffice', 'The Document Foundation', 'https://blog.documentfoundation.org/feed/', ('blog.documentfoundation.org',), 'software'),
    ),
    'world': (
        ('france24', 'France 24', 'https://www.france24.com/en/rss', ('france24.com',), 'world', ('world', 'international')),
        ('euronews-world', 'Euronews', 'https://www.euronews.com/rss?level=theme&name=news', ('euronews.com',), 'world', ('world', 'international')),
        ('cbs-world', 'CBS News', 'https://www.cbsnews.com/latest/rss/world', ('cbsnews.com',), 'world', ('world', 'international')),
        ('dw-world', 'DW', 'https://rss.dw.com/xml/rss-en-world', ('dw.com',), 'world', ('world', 'international')),
        ('bbc-world', 'BBC News', 'https://feeds.bbci.co.uk/news/world/rss.xml', ('bbc.com', 'bbc.co.uk'), 'world', ('world', 'international')),
        ('aljazeera', 'Al Jazeera', 'https://www.aljazeera.com/xml/rss/all.xml', ('aljazeera.com',), 'world', ('world', 'international')),
        ('globalnews-world', 'Global News', 'https://globalnews.ca/world/feed/', ('globalnews.ca',), 'world', ('world', 'international')),
        ('npr-world', 'NPR', 'https://feeds.npr.org/1004/rss.xml', ('npr.org',), 'world', ('world', 'international')),
        ('sky-world', 'Sky News', 'https://feeds.skynews.com/feeds/rss/world.xml', ('news.sky.com', 'sky.com'), 'world', ('world', 'international')),
        ('nyt-world', 'The New York Times', 'https://rss.nytimes.com/services/xml/rss/nyt/World.xml', ('nytimes.com',), 'world', ('world', 'international')),
        ('cbc-world', 'CBC News', 'https://www.cbc.ca/webfeed/rss/rss-world', ('cbc.ca',), 'world', ('world', 'international')),
        ('politico-eu', 'Politico Europe', 'https://www.politico.eu/feed/', ('politico.eu',), 'world', ('world', 'international')),
        ('rte-world', 'RTÉ News', 'https://www.rte.ie/feeds/rss/?index=/news/world/', ('rte.ie',), 'world', ('world', 'international')),
        ('smh-world', 'Sydney Morning Herald', 'https://www.smh.com.au/rss/world.xml', ('smh.com.au',), 'world', ('world', 'international')),
        ('aa-world', 'Anadolu Ajansı (Dünya)', 'https://www.aa.com.tr/tr/rss/default?cat=dunya', ('aa.com.tr',), 'world', ('dunya', 'world')),
        ('trt-dunya', 'TRT Haber (Dünya)', 'https://www.trthaber.com/dunya_articles.rss', ('trthaber.com',), 'world', ('dunya', 'world')),
        ('ntv-dunya', 'NTV (Dünya)', 'https://www.ntv.com.tr/dunya.rss', ('ntv.com.tr',), 'world', ('dunya', 'world')),
        ('haberturk-dunya', 'Habertürk (Dünya)', 'https://www.haberturk.com/rss/dunya.xml', ('haberturk.com',), 'world', ('dunya', 'world')),
        ('cumhuriyet-dunya', 'Cumhuriyet (Dünya)', 'https://www.cumhuriyet.com.tr/rss/dunya', ('cumhuriyet.com.tr',), 'world', ('dunya', 'world')),
        ('euronews-tr-world', 'Euronews Türkçe', 'https://tr.euronews.com/rss?level=theme&name=news', ('tr.euronews.com',), 'world', ('dunya', 'world')),
    ),
    'linux': (
        ('phoronix', 'Phoronix', 'https://www.phoronix.com/rss.php', ('phoronix.com',), 'linux', ('linux', 'open source')),
        ('lwn', 'LWN.net', 'https://lwn.net/headlines/rss', ('lwn.net',), 'linux', ('linux', 'kernel')),
        ('linuxiac', 'Linuxiac', 'https://linuxiac.com/feed/', ('linuxiac.com',), 'linux', ('linux', 'open source')),
        ('omgubuntu', 'OMG! Ubuntu', 'https://www.omgubuntu.co.uk/feed', ('omgubuntu.co.uk',), 'linux', ('linux', 'ubuntu')),
        ('gamingonlinux', 'GamingOnLinux', 'https://www.gamingonlinux.com/article_rss.php', ('gamingonlinux.com',), 'linux', ('linux', 'gaming', 'open source')),
        ('kde-news', 'KDE Announcements', 'https://kde.org/index.xml', ('kde.org',), 'linux', ('linux', 'kde', 'plasma')),
        ('kde-blog', 'KDE Blogs', 'https://blogs.kde.org/index.xml', ('blogs.kde.org', 'kde.org'), 'linux', ('linux', 'kde')),
        ('fedora-mag', 'Fedora Magazine', 'https://fedoramagazine.org/feed/', ('fedoramagazine.org',), 'linux', ('linux', 'fedora')),
        ('archlinux', 'Arch Linux', 'https://archlinux.org/feeds/news/', ('archlinux.org',), 'linux', ('linux', 'arch')),
        ('opensuse', 'openSUSE News', 'https://news.opensuse.org/feed.xml', ('news.opensuse.org', 'opensuse.org'), 'linux', ('linux', 'opensuse')),
        ('linuxtoday', 'LinuxToday', 'https://www.linuxtoday.com/feed/', ('linuxtoday.com',), 'linux', ('linux', 'open source')),
        ('ubuntu-blog', 'Ubuntu Blog', 'https://ubuntu.com/blog/feed', ('ubuntu.com',), 'linux', ('linux', 'ubuntu')),
        ('cachyos', 'CachyOS', 'https://cachyos.org/blog/rss.xml', ('cachyos.org',), 'linux', ('linux', 'cachyos', 'arch')),
    ),
    'security': (
        ('cisa-advisories', 'CISA', 'https://www.cisa.gov/cybersecurity-advisories/all.xml', ('cisa.gov',), 'security', ('cve', 'advisory', 'vulnerability', 'security')),
        ('bleepingcomputer', 'BleepingComputer', 'https://www.bleepingcomputer.com/feed/', ('bleepingcomputer.com',), 'security', ('security', 'vulnerability')),
        ('thehackernews', 'The Hacker News', 'https://feeds.feedburner.com/TheHackersNews', ('thehackernews.com',), 'security', ('security', 'vulnerability')),
    ),
    'hardware': (
        ('techpowerup', 'TechPowerUp', 'https://www.techpowerup.com/rss/news', ('techpowerup.com',), 'hardware', ('gpu', 'cpu', 'hardware')),
        ('videocardz', 'VideoCardz', 'https://videocardz.com/rss-feed', ('videocardz.com',), 'hardware', ('gpu', 'cpu', 'hardware')),
        ('servethehome', 'ServeTheHome', 'https://www.servethehome.com/feed/', ('servethehome.com',), 'hardware', ('cpu', 'server', 'hardware')),
        ('notebookcheck', 'Notebookcheck', 'https://www.notebookcheck.net/News.152.100.html', ('notebookcheck.net',), 'hardware', ('gpu', 'cpu', 'laptop', 'hardware')),
    ),
    'health': (
        ('medicalxpress', 'Medical Xpress', 'https://medicalxpress.com/rss-feed/', ('medicalxpress.com',), 'health', ('health', 'medical', 'study')),
        ('bbc-health', 'BBC Health', 'https://feeds.bbci.co.uk/news/health/rss.xml', ('bbc.com', 'bbc.co.uk'), 'health', ('health', 'medical')),
        ('sciencedaily-health', 'ScienceDaily Health', 'https://www.sciencedaily.com/rss/health_medicine.xml', ('sciencedaily.com',), 'health', ('health', 'medical')),
        ('statnews', 'STAT News', 'https://www.statnews.com/feed/', ('statnews.com',), 'health', ('health', 'medicine')),
        ('who-news', 'WHO', 'https://www.who.int/rss-feeds/news-english.xml', ('who.int',), 'health', ('health', 'who')),
    ),
    'education': (
        ('bbc-education', 'BBC Education', 'https://feeds.bbci.co.uk/news/education/rss.xml', ('bbc.com', 'bbc.co.uk'), 'education', ('education', 'school', 'university')),
        ('edsurge', 'EdSurge', 'https://www.edsurge.com/articles_rss', ('edsurge.com',), 'education', ('education', 'learning')),
        ('hechinger', 'The Hechinger Report', 'https://hechingerreport.org/feed/', ('hechingerreport.org',), 'education', ('education', 'school')),
    ),
    'economy_global': (
        ('bbc-business', 'BBC Business', 'https://feeds.bbci.co.uk/news/business/rss.xml', ('bbc.com', 'bbc.co.uk'), 'economy_global', ('economy', 'market', 'business')),
        ('dw-business', 'DW Business', 'https://rss.dw.com/xml/rss-en-bus', ('dw.com',), 'economy_global', ('economy', 'business')),
        ('fed-press', 'Federal Reserve', 'https://www.federalreserve.gov/feeds/press_all.xml', ('federalreserve.gov',), 'economy_global', ('economy', 'interest rate', 'fed')),
    ),
}
_PRIMARY_TOPIC_FEEDS = {
    'archlinux', 'cachyos', 'fedora-mag', 'kde-news', 'kde-blog', 'opensuse',
    'python-releases', 'rust-releases', 'postgresql-news',
    'golang-blog', 'kubernetes-blog', 'mozilla', 'libreoffice', 'openai', 'google-research',
    'nasa', 'nasa-station', 'esa', 'cisa-advisories', 'who-news', 'fed-press', 'deepmind',
}
_CACHE={};_RETRY={};_ROTATION={}
_ARTICLES={};_ARTICLE_RETRY={}
_REFRESH_LOCK=threading.Lock()
_FEED_REFRESH={}
_ARTICLE_REFRESH={}
MAX_FEED_BYTES=1_500_000

TECHNOLOGY_SOURCES = (
    ('heise-tech', 'heise online', 'https://www.heise.de/rss/heise-atom.xml', ('heise.de',), 'technology', ('technology',)),
    ('donanimhaber', 'DonanımHaber', 'https://www.donanimhaber.com/rss/tum/', ('donanimhaber.com',), 'technology', ('technology',)),
    ('techcrunch', 'TechCrunch', 'https://techcrunch.com/feed/', ('techcrunch.com',), 'technology', ('technology',)),
    ('shiftdelete', 'ShiftDelete.Net', 'https://shiftdelete.net/feed', ('shiftdelete.net',), 'technology', ('technology',)),
    ('verge', 'The Verge', 'https://www.theverge.com/rss/index.xml', ('theverge.com',), 'technology', ('technology',)),
)
TURKISH_SCIENCE_SOURCES = (
    ('evrimagaci', 'Evrim Ağacı', 'https://evrimagaci.org/rss.xml',
     ('evrimagaci.org',), 'science', ('research', 'science')),
    ('sarkac', 'Sarkaç', 'https://sarkac.org/feed/',
     ('sarkac.org',), 'science', ('research', 'science')),
)


def _broad_technology(plan):
    terms = {fold(term) for term in (plan or {}).get('feed_terms', ())}
    return 'technology' in terms and not terms & {'ai', 'artificial intelligence', 'machine learning', 'yapay zeka'}


def _topic_sources(news_scope, plan):
    if (plan or {}).get('_source_language') == 'tr':
        if news_scope == 'science':
            return TURKISH_SCIENCE_SOURCES
        if news_scope in ('technology', 'technology_tr', 'software', 'hardware', 'linux', 'security'):
            return TOPIC_SOURCES.get('technology_tr', ())
        if news_scope in ('world', 'economy_global'):
            return tuple(s for s in SOURCES if s[0] in ('bbc', 'dw', 'aa', 'trt', 'ntv'))
    if news_scope == 'technology' and _broad_technology(plan):
        return TECHNOLOGY_SOURCES
    return TOPIC_SOURCES.get(news_scope, ())


_NEWSROOMS={
    'abc-news':('ABC News',('abcnews.com','abcnews.go.com')),
    'ap-news':('Associated Press',('apnews.com',)),
    'reuters':('Reuters',('reuters.com',)),
    'guardian':('The Guardian',('theguardian.com',)),
    'euronews':('Euronews',('euronews.com',)),
    'sky-news':('Sky News',('news.sky.com','sky.com')),
    'npr':('NPR',('npr.org',)),
    'cbc-news':('CBC News',('cbc.ca',)),
    'cbs-news':('CBS News',('cbsnews.com',)),
    'nbc-news':('NBC News',('nbcnews.com',)),
    'pbs-news':('PBS News',('pbs.org',)),
    'cnbc':('CNBC',('cnbc.com',)),
    'independent':('The Independent',('independent.co.uk',)),
    'yonhap':('Yonhap News',('en.yna.co.kr','yna.co.kr')),
    'nhk-world':('NHK World',('www3.nhk.or.jp','nhk.or.jp')),
    'cnn':('CNN',('cnn.com','edition.cnn.com')),
    'nyt':('The New York Times',('nytimes.com',)),
    'wapo':('The Washington Post',('washingtonpost.com',)),
    'politico':('Politico',('politico.com','politico.eu')),
    'bloomberg':('Bloomberg',('bloomberg.com',)),
    'ft':('Financial Times',('ft.com',)),
    'axios':('Axios',('axios.com',)),
    'thehill':('The Hill',('thehill.com',)),
    'time':('TIME',('time.com',)),
    'globalnews':('Global News',('globalnews.ca',)),
    'toi':('The Times of India',('timesofindia.indiatimes.com',)),
    'france24-web':('France 24',('france24.com',)),
    'dw-web':('DW',('dw.com',)),
    'aljazeera-web':('Al Jazeera',('aljazeera.com',)),
    'bbc-web':('BBC',('bbc.com','bbc.co.uk')),
    'techcrunch-web':('TechCrunch',('techcrunch.com',)),
    'theverge-web':('The Verge',('theverge.com',)),
    'arstechnica-web':('Ars Technica',('arstechnica.com',)),
    'wired-web':('Wired',('wired.com',)),
    'zdnet-web':('ZDNET',('zdnet.com',)),
    'venturebeat-web':('VentureBeat',('venturebeat.com',)),
    'sciencedaily-web':('ScienceDaily',('sciencedaily.com',)),
    'physorg-web':('Phys.org',('phys.org',)),
    'nature-web':('Nature',('nature.com',)),
    'mit-news-web':('MIT News',('news.mit.edu',)),
    'newscientist-web':('New Scientist',('newscientist.com',)),
    'hurriyet-web':('Hürriyet',('hurriyet.com.tr',)),
    'oksijen-web':('Gazete Oksijen',('gazeteoksijen.com',)),
    't24-web':('T24',('t24.com.tr',)),
    'diken-web':('Diken',('diken.com.tr',)),
    'ekonomim-web':('Ekonomim',('ekonomim.com',)),
    'bloomberght-web':('Bloomberg HT',('bloomberght.com',)),
}


def _registered_publisher(url, publisher_id=''):
    host = (urlsplit(url).hostname or '').removeprefix('www.')
    for catalog in (SOURCES, TECHNOLOGY_SOURCES, TURKISH_SCIENCE_SOURCES, *TOPIC_SOURCES.values()):
        for key, name, _, hosts, *_ in catalog:
            if (not publisher_id or key == publisher_id) and any(host == h or host.endswith('.'+h) for h in hosts):
                return key, name
    for key,(name,hosts) in _NEWSROOMS.items():
        if (not publisher_id or publisher_id==key) and host in hosts:
            return key,name
    return '', ''


def known_feed_publisher(page):
    """Return the registered publisher of a readable article or RSS summary."""
    if (not page.get('published') or page.get('live_read_failed') or page.get('read_error')
            or page.get('from_llm_context') or page.get('snippet_only')
            or not page.get('publisher_id') or not (page.get('is_page_read') or page.get('from_publisher_feed'))):
        return ''
    return _registered_publisher(page['url'], page['publisher_id'])[1]


class Text(HTMLParser):
    def __init__(self):super().__init__(convert_charrefs=True);self.parts=[];self.hidden=0
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style','iframe'):self.hidden+=1
        if tag in ('br','p','div'):self.parts.append(' ')
    def handle_endtag(self,tag):
        if tag in ('script','style','iframe'):self.hidden=max(0,self.hidden-1)
    def handle_data(self,data):
        if not self.hidden:self.parts.append(data)
def plain(text):
    p=Text();p.feed(text or '');return ' '.join(''.join(p.parts).split())[:6000]
def _local(tag):return tag.rsplit('}',1)[-1]
def _date(raw):
    try:dt=datetime.fromisoformat(raw.strip().replace('Z','+00:00'))
    except (ValueError,TypeError,AttributeError):
        try:dt=parsedate_to_datetime(raw)
        except (ValueError,TypeError,IndexError):return ''
    if not dt.tzinfo:return ''
    return dt.isoformat()

def parse_feed(document,source):
    key,name,feed_url,hosts,topic=source[:5];text=document['text']
    if len(text.encode())>MAX_FEED_BYTES or re.search(r'<!DOCTYPE|<!ENTITY',text,re.I):raise ValueError('feed_size_or_dtd')
    root=ET.fromstring(text)
    if _local(root.tag) not in ('rss','feed','RDF'):raise ValueError('not_a_feed')
    rows=[];seen=set()
    for entry in [e for e in root.iter() if _local(e.tag) in ('item','entry')][:200]:
        fields={};url=''
        for child in entry:
            tag=_local(child.tag)
            if tag=='link':
                if child.get('rel','alternate')=='alternate':url=child.get('href') or child.text or url
            else:fields[tag]=''.join(child.itertext()).strip()
        try:url=safe_url(url.strip())
        except (ValueError,AttributeError):continue
        host=(urlsplit(url).hostname or '').lower().removeprefix('www.')
        if not any(host==h or host.endswith('.'+h) for h in hosts) or url in seen:continue
        published=_date(fields.get('pubDate') or fields.get('published') or fields.get('date') or '')
        # Atom updated is not substituted for first publication.
        body=plain(fields.get('encoded') or fields.get('content') or fields.get('description') or fields.get('summary'))
        title=plain(fields.get('title',''))[:200]
        seen.add(url)
        agency_text=plain(fields.get('source','')+' '+fields.get('creator','')+' '+fields.get('author',''))
        agency=next((label for label,pattern in (('aa',r'\bAA\b|Anadolu'),('dha',r'\bDHA\b|Demirören'),('iha',r'\bİHA\b|İhlas')) if re.search(pattern,agency_text,re.I)),'')
        rows.append(dict(url=url,title=title,text=body,published=published,modified=_date(fields.get('updated','')),
                         retrieved=document['retrieved'],feed_url=feed_url,publisher_id=key,publisher_name=name,
                         from_publisher_feed=True,content_scope='publisher_summary',agency_origin=agency,
                         untrusted=True,snippet_only=not bool(body)))
    return rows

def read_feed(source, *, previous=None, include_validators=False):
    def fetch(url, **kwargs):
        return request(url,limit=MAX_FEED_BYTES,timeout=2.5,**kwargs)
    stored_url, validators = previous or ('', {})
    conditional = (stored_url, lambda url:fetch(url,validators=validators)) if any(validators.values()) else None
    doc=read_document(source[2],fetch,types=('application/rss+xml','application/atom+xml','application/xml','text/xml','text/plain'),
                      **({'revalidate':conditional} if conditional else {}))
    # Redirect transport is public/SSRF checked; additionally retain publisher identity.
    start=(urlsplit(source[2]).hostname or '').removeprefix('www.')
    end=(urlsplit(doc['url']).hostname or '').removeprefix('www.')
    if end!=start:raise ValueError('feed_publisher_redirect')
    if doc.get('not_modified'):
        updated = {**validators, **{k:v for k,v in doc['validators'].items() if v}}
        return None,(doc['url'],updated)
    rows=parse_feed(doc,source)
    return (rows,(doc['url'],doc['validators'])) if include_validators else rows

def in_window(rows,plan,now):
    from .research_policy import window,_stamp,news_date_status
    span=window(plan,now);out=[];rejected={'unknown_publication':0,'outside_time_window':0,'empty_summary':0}
    for p in rows:
        dt=_stamp(p.get('published',''),now)
        if not dt:rejected['unknown_publication']+=1;continue
        reason=news_date_status(p.get('published',''),plan,now,span)
        if reason:
            update=_date(p.get('modified',''))
            if (span and dt<span[0] and plan.get('news_scope') and plan.get('_news_quality_fallback')
                    and not plan.get('news_report_snapshot') and update and not news_date_status(update,plan,span=span)):
                p=dict(p,news_update_lead=True)
            else:
                rejected[reason]+=1;continue
        if len(p.get('text',''))<35:rejected['empty_summary']+=1;continue
        out.append(p)
    return out,rejected

def select_sources(news_scope,clock=time.monotonic,plan=None,now=None):
    from .source_catalog import CACHE_TTL
    if news_scope in TOPIC_SOURCES:
        return [source for source in _topic_sources(news_scope, plan) if _RETRY.get(source[0], 0) <= clock()]
    sources=[s for s in SOURCES if _RETRY.get(s[0],0)<=clock()]
    preferred=[s for s in sources if s[4]==('economy' if news_scope=='economy' else 'general')]
    other=[s for s in sources if s not in preferred]
    source_cap = 7 if (plan or {}).get('news_limit', 5) > 5 else 5
    if not preferred:return other[:source_cap]
    if (plan or {}).get('time')=='yesterday':
        # Observed lookback on 2026-11-17, supplemented by actual cached date
        # coverage. This chooses which feeds to refresh, never returns stale news.
        history={'birgun','ntv','dw','bbc'}
        def coverage(source):
            old=_CACHE.get(source[0])
            count=len(in_window(old[1],plan,now or datetime.now(TZ))[0]) if old else 0
            return count>0,count,source[0] in history
        return (sorted(preferred,key=coverage,reverse=True)+other)[:source_cap]
    # Keep fresh in-TTL cached feeds on repeat queries instead of rotating to cold feeds.
    feed_ttl=CACHE_TTL['breaking_news']
    now_t=clock()
    if not (plan or {}).get('force') and news_scope in _ROTATION:
        prev_start=(_ROTATION[news_scope]-2)%len(preferred)
        prev_ordered=preferred[prev_start:]+preferred[:prev_start]
        fresh_hits=sum(1 for s in prev_ordered[:4] if (c:=_CACHE.get(s[0])) and 0<=now_t-c[0]<feed_ttl)
        if fresh_hits>=min(3,len(prev_ordered)):
            return (prev_ordered+other)[:source_cap]
    start=_ROTATION.get(news_scope,0)%len(preferred);preferred=preferred[start:]+preferred[:start]
    _ROTATION[news_scope]=start+2
    return (preferred+other)[:source_cap]

def collect(plan,reader=None,now=None,clock=time.monotonic,*,cache=None):
    from .source_catalog import CACHE_TTL
    now=(now or datetime.now(TZ)).astimezone(TZ)
    if cache and not reader and not plan.get('force'):
        from .background_worker import category_sources
        from .research_cache import FEED_MAX_AGE
        candidates = category_sources(plan['news_scope'])
        # Respect a Turkish-only follow-up and narrow source catalogs.
        if plan.get('feed_topic') or plan.get('_source_language'):
            allowed = {s[2] for s in _topic_sources(plan['news_scope'], plan)}
            if allowed:
                candidates = [s for s in candidates if s[2] in allowed]
        warm = [s for s in candidates if cache.get('feed', s[2], FEED_MAX_AGE)[0]]
    else:
        warm = []
    chosen=list({s[2]:s for s in warm + select_sources(plan['news_scope'],clock,plan,now)}.values())
    diag={'sources':[],'received':0,'eligible':0,'rejected':{}}
    feed_ttl=CACHE_TTL['weekly_news'] if (plan.get('time')=='week' and plan.get('news_scope') in TOPIC_SOURCES) else CACHE_TTL['breaking_news']
    def refresh(source,old):
        try:
            previous=old[2] if old and len(old)>2 else None
            rows,meta=(reader(source),None) if reader else read_feed(source,previous=previous,include_validators=True)
            state='live'
            if rows is None and old and not reader:
                rows=old[1]
                state='revalidated'
            if not rows:raise ValueError('empty_feed')
            with _REFRESH_LOCK:
                _CACHE[source[0]]=(clock(),deepcopy(rows),meta)
                while len(_CACHE)>48:
                    _CACHE.pop(next(iter(_CACHE)))
                _RETRY.pop(source[0],None)
            if cache and reader is None:
                cache.put('feed', source[2], dict(rows=[dict(row,text=row['text'][:2000]) for row in rows[:100]], validators=meta))
            return source,rows,0,state
        except (ValueError,OSError,ET.ParseError,HTTPException):
            with _REFRESH_LOCK:
                _RETRY[source[0]]=clock()+180
                while len(_RETRY)>128:
                    _RETRY.pop(next(iter(_RETRY)))
            return source,[],0,'unavailable'

    def one(source):
        if cache and reader is None:
            from .research_cache import FEED_MAX_AGE
            disk, disk_age = cache.get('feed', source[2])
            if disk and not plan.get('force') and (disk_age <= FEED_MAX_AGE or (
                    plan.get('news_scope') in ('science', 'linux') and plan.get('time') == 'week' and disk_age <= 3 * 3600)):
                return source,disk['rows'],round(disk_age,2),'local_store'
            if disk:
                with _REFRESH_LOCK:
                    _CACHE.setdefault(source[0], (clock() - disk_age, disk['rows'], disk['validators']))
        with _REFRESH_LOCK:
            old=_CACHE.get(source[0]);age=clock()-old[0] if old else None
            if not plan.get('force') and old and 0<=age<feed_ttl:
                return source,deepcopy(old[1]),round(age,2),'cached'
            key=source[2],reader
            pending=_FEED_REFRESH.get(key)
            if pending is None:
                pending=_FEED_REFRESH[key]=Future()
                owns_refresh=True
            else:
                owns_refresh=False
        if not owns_refresh:
            _,rows,age,state=pending.result()
            return source,deepcopy(rows),age,'coalesced' if state!='unavailable' else state
        try:
            result=refresh(source,old)
            pending.set_result(result)
            return result
        except BaseException as exc:
            pending.set_exception(exc)
            raise
        finally:
            with _REFRESH_LOCK:
                _FEED_REFRESH.pop(key,None)
    rows=[]
    is_topic_scope = plan.get('news_scope') in TOPIC_SOURCES
    batch_size = min(len(chosen), 8) if is_topic_scope else (6 if (plan.get('news_limit', 5) > 5 and len(chosen) > 4) else 4)
    def batch(sources):
        with ThreadPoolExecutor(max_workers=min(6,len(sources) or 1)) as pool:results=list(pool.map(one,sources))
        for source,items,age,state in results:
            eligible,rejected=in_window(items,plan,now);rows.extend(eligible)
            diag['received']+=len(items)
            diag['sources'].append(dict(id=source[0],name=source[1],url=source[2],state=state,cache_age_seconds=age,received=len(items),eligible=len(eligible)))
            for key,count in rejected.items():diag['rejected'][key]=diag['rejected'].get(key,0)+count
    batch(chosen[:batch_size])
    eligible_publishers=sum(s['eligible']>0 for s in diag['sources'])
    if (eligible_publishers<3 or (is_topic_scope and len(rows)<6)) and len(chosen)>batch_size:
        extra = 4 if is_topic_scope else (2 if plan.get('feed_topic') and eligible_publishers < 2 else 1)
        batch(chosen[batch_size:batch_size+extra])
    diag['eligible']=len(rows)
    return rows,diag

_EVENT_STOP = {'turkiye','haber','son','dakika','bugun'}
_EVENT_CONTEXT_STOP = {'the','and','for','that','after','from','with','while','said','today','news',
    'announced','resigned','resigns','votes','voted','election','sunday','monday','tuesday','wednesday',
    'thursday','friday','saturday','bakan','acikladi','istifa','secim','pazar','pazartesi'}
_NAME_STOP = {'turkiye','turk','bakan','bakanligi','cumhurbaskani','meclis','tbmm','ankara','istanbul','son','gundem','merkez','bankasi','anayasa','mahkemesi','mevcut','kamu','yeni','genel','baskani','cumhuriyet','bassavciligi','belediyesi','belediye','muduru','mudurlugu'}
_NAME_RE = re.compile(r'\b[A-ZÇĞİÖŞÜ][A-Za-zÇĞİÖŞÜçğıöşü]{1,}\b')
_FAMILY_PATTERNS = (
    ('law', re.compile(r'operasyon|gozalti|kayy[ui]m|sorusturma|mahkumiyet')),
    ('forecast', re.compile(r'tahmin|stratejist|beklenti|degerlendirme')),
    ('disaster', re.compile(r'deprem|buyuk yangin|ucak kazasi')),
    ('budget', re.compile(r'butce.*(?:gorus|komisyon)|(?:gorus|komisyon).*butce')),
    ('resignation', re.compile(r'\b(?:resign\w*|steps down|istifa)\b')),
    ('incident', re.compile(r'\b(?:explosion|blast|crash|patlama|kaza)\b')),
    ('election', re.compile(r'\b(?:votes?|ballots?|election|secim|oylama)\b')),
)


def _event_signals(p):
    text=p['title']+' '+p.get('text','')[:180];q=fold(text)
    names={fold(w) for w in _NAME_RE.findall(text)}-_NAME_STOP
    families={name for name,pattern in _FAMILY_PATTERNS if pattern.search(q)}
    return names,families


def same_event(a,b):
    """Group alternate angles, without treating agreement as verification."""
    return len(cluster((a,b))[0])==1


def _stem_terms(words):
    """Turkish/English stem-prefix reduction for alphabetic words so inflected variants cluster together without colliding numbered tokens."""
    return {(w[:5] if (len(w) >= 6 and w.isalpha()) else w) for w in words}


_HISTORICAL_RECAP_RE = re.compile(
    r'\b(?:yil\s+donumu|yildonumu|yil\s+once|ay\s+once|gecen\s+yil|hatirlanacagi\s+uzere|'
    r'tarihte\s+bugun|on\s+this\s+day|anniversary|years?\s+ago|months?\s+ago|retrospective|throwback)\b',
    re.I,
)


def detect_historical_event_reference(title, text, published_iso=''):
    """Distinguish a newly published retrospective/anniversary article from a genuinely new event."""
    head = fold((title or '') + ' ' + (text or '')[:320])
    if _HISTORICAL_RECAP_RE.search(head):
        return True
    pub_year = 0
    m_pub = re.match(r'(20\d{2})-', str(published_iso or ''))
    if m_pub:
        pub_year = int(m_pub.group(1))
    if pub_year >= 2020:
        for m_yr in re.finditer(r"\b(19\d{2}|20\d{2})(?:['’]?(?:te|ta|de|da|ten|tan|den|dan|nin|nun|in|un))?\b", fold(title or '')):
            yr = int(m_yr.group(1))
            if 1950 <= yr <= pub_year - 2:
                return True
    return False


def _cluster_match(terms, previous, names, old_names, families, old_families, context, old_context, stems=None, old_stems=None):
    # Every new entry meets every group so far: what is cheap and rarely true is asked first.
    if families and not families.isdisjoint(old_families) and len(names & old_names) >= 2 and not context.isdisjoint(old_context):
        return True
    shared = terms & previous
    common = len(shared)
    if (common >= 4
            and (common / max(1, len(terms | previous)) >= 0.44 or common / max(1, min(len(terms), len(previous))) >= 0.75)
            and shared - names - old_names - _EVENT_CONTEXT_STOP):
        return True
    stems = _stem_terms(terms) if stems is None else stems
    old_stems = _stem_terms(previous) if old_stems is None else old_stems
    stem_common = len(stems & old_stems)
    if stem_common < 3:
        return False
    # Never merge two separate events solely because they share the same actor/entity names.
    excluded = _stem_terms(names | old_names | _EVENT_CONTEXT_STOP)
    shared_topic_stems = (stems & old_stems) - excluded
    if len(shared_topic_stems) < 2:
        return False
    min_sz = max(1, min(len(stems), len(old_stems)))
    if stem_common / max(1, len(stems | old_stems)) >= 0.40 or stem_common / min_sz >= 0.50:
        return True
    return False


def cluster(rows):
    groups=[];group_meta=[];duplicates=0
    for row in rows:
        terms=_terms(row['title'])-_EVENT_STOP
        stems=_stem_terms(terms)
        names,families=_event_signals(row)
        context=_terms(row['title']+' '+row.get('text','')[:180])-names-_EVENT_CONTEXT_STOP
        instant=_published_instant(row)
        identity=article_identity(row['url'])
        match=None
        for idx,group in enumerate(groups):
            old=group[0]
            previous,old_stems,old_names,old_families,old_instant,old_identity,old_context=group_meta[idx]
            same_date=(not row.get('event_date') or not old.get('event_date') or row['event_date']==old['event_date'])
            close=instant.year==1 or old_instant.year==1 or abs(instant-old_instant)<=timedelta(hours=36)
            if (identity==old_identity or (same_date and close and _cluster_match(terms,previous,names,old_names,families,old_families,context,old_context,stems,old_stems))):
                match=group;break
        if match is None:
            groups.append([row])
            group_meta.append((terms,stems,names,families,instant,identity,context))
        else:
            match.append(row);duplicates+=1
    return groups,duplicates


def agenda_evidence(pages, plan, pinned=(), evaluated=None):
    """Select discoveries and independent or temporal additions for review."""
    from .research_policy import event_day_hints

    groups,_=cluster(pages)
    evaluated=evaluated or {}
    pinned_ids={p['id'] for p in pinned}
    scope=plan['news_scope']
    candidates=[]
    for group in groups:
        lead=group[0]['id']
        importance=event_rank(group,scope)
        if importance<=-100:
            continue
        days={p['id']:event_day_hints(p,plan) for p in group}
        best=sorted(group,key=lambda p:(bool(days[p['id']]),p.get('primary',False),p['id'] in pinned_ids,
                    bool(known_feed_publisher(p)),not p.get('from_publisher_feed')),reverse=True)
        witnesses=independent_pages(best)
        origins={origin(p) for p in witnesses}
        event_days=set().union(*(days[p['id']] for p in witnesses))
        prior=[p for p in group if p['id'] in pinned_ids]
        old_origins,old_days=evaluated.get(lead,({origin(p) for p in prior},
                                               set().union(*(days[p['id']] for p in prior))))
        reasons=[]
        if lead not in evaluated and not prior:
            reasons.append('new_event')
        else:
            if len(old_origins)<2 and origins-old_origins and len(origins|old_origins)>=2:
                reasons.append('independent_confirmation')
            if any(all(older_day!=day or strength>older_strength for older_day,older_strength in old_days)
                   for day,strength in event_days):
                reasons.append('event_date_evidence')
        if reasons:
            reliable=len(witnesses)>=2 or any(p.get('primary') or known_feed_publisher(p) for p in witnesses)
            rank=(reliable,bool(event_days),importance,_published_instant(group[0]))
            candidates.append((rank,lead,witnesses,reasons))
    selected={p['id']:p for p in pinned}
    changes={}
    assessed={}
    event_cap=max(5,min(12,int(plan.get('news_limit') or 10)))
    page_cap=max(10,min(16,event_cap+4))
    # If the free discovery pool already fits the existing prompt page budget,
    # assess it together. The answer's event limit is enforced separately.
    # Otherwise an underfilled first draft can trigger a provider request and
    # a second model round just to see the articles already in this pool.
    if event_cap >= 10 and not evaluated and len(pages) <= 16:
        event_cap = page_cap = 16
    for _,lead,witnesses,reasons in sorted(candidates,key=lambda item:item[0],reverse=True)[:event_cap]:
        visible=[]
        # Use the event's new witness before filling an already-stored pair.
        known_origins,known_days=evaluated.get(lead,(set(),set()))
        if 'independent_confirmation' in reasons:
            witnesses=sorted(witnesses,key=lambda p:origin(p) not in known_origins,reverse=True)
        for page in witnesses[:2]:
            if len(selected)>=page_cap and page['id'] not in selected:
                continue
            selected[page['id']]=dict(selected.get(page['id'],page),news_event_group=lead,agenda_event=lead)
            visible.append(page)
        if visible:
            changes[lead]=reasons
            assessed[lead]=(known_origins|{origin(p) for p in visible},
                            known_days|set().union(*(event_day_hints(p,plan) for p in visible)))
    return list(selected.values()),changes,assessed,len(groups)


def event_rank(group,news_scope):
    p=group[0];text=p['title']+' '+p['text'];q=fold(text)
    hist_penalty = -12 if detect_historical_event_reference(p.get('title', ''), p.get('text', ''), p.get('published', '')) else 0
    if hist_penalty:
        p['historical_event_reference'] = True
    if news_scope in TOPIC_SOURCES:
        headline = fold(p['title'])
        action = bool(re.search(r'\b(?:introduc\w*|launch\w*|releas\w*|discover\w*|finding\w*|announc\w*|available|approv\w*|acikladi|duyurdu|yayimlandi|gelistirildi|tamamlandi)\b',
                                headline))
        evergreen = bool(re.search(r'\b(?:review|guide|deals?|how to|tips?)\b|\bproves?\b', headline))
        corroborated = len(independent_pages(group)) >= 2
        score = p.get('topic_score', 0) + 6 * action - 5 * evergreen + (4 if corroborated else 0) + hist_penalty
        if p.get('broad_technology'):
            if evergreen or re.search(r'\b(?:vergleich|ratgeber|workshop|angebot|inceledi[km]|kampanya)\b', headline):
                return -100
            if re.search(r'\b(?:patch|verfugbar|fordert|restricts?|patent\w*|kapandi|sonlandirdi|sunuldu|tanitti|duyurdu)\b',
                         headline + ' ' + fold(p['text'][:250])):
                score += 6
        if news_scope == 'technology' and re.search(r'\b(?:partnership|conference|webinar|event tickets|claims? to have|hype index)\b', headline):
            score -= 5
        if news_scope == 'technology_tr':
            if re.search(r'\b(?:etkinligi|indirim|kampanya|fiyati|fiyat listesi|stratejik kaldirac)\b', headline):
                score -= 6
            if re.search(r'\b(?:mevzuat|rekabet kurumu|yatirim aldi|altyapi|arastirma|patent|yazilim)\b', headline):
                score += 4
        if news_scope == 'software':
            release_signal = re.search(r'\bv?\d+\.\d+|\b(?:release[ds]?|version|security update|preview|beta|alpha|surum)\b', headline)
            if not release_signal:
                return -100
        if news_scope == 'world':
            if re.search(r'\b(?:the week in pictures|latest news bulletin|news roundup|weekly roundup)\b',headline):
                return -100
            if re.search(r'\b(?:world news summary|global news highlights|news briefs|headlines roundup)\b',headline):
                score -= 12
            if ('/videos/' in p.get('url', '') or '/video/' in p.get('url', '')
                    or re.search(r'\b(?:gta\s*6|video game|real-world inspiration|celebrity|box office|red carpet|video content|watch:)\b', headline + ' ' + fold(p.get('text', '')[:200]))):
                score -= 10
        if news_scope == 'space':
            milestone = re.search(r'\b(?:launch\w*|dock\w*|undock\w*|orbit\w*|landing|landed|flyby|light.day|first (?:images|signal)|spacewalk)\b', headline)
            if re.search(r'\b(?:partnership|mou|webinar|funding|conference|press briefing)\b', headline):
                return -100
            score += 7 * bool(milestone)
            if re.search(r'\b(?:prepare\w*|plans?|202[7-9]|watch live|to launch|to flight.test)\b', headline):
                score -= 8
        return score
    if news_scope=='parliament' and not re.search(r'tbmm|genel kurul|plan ve butce|kanun teklifi|yasama|meclis(?:te|in|e|ten|i|\b)',q):return -100
    if news_scope=='politics' and not re.search(r'cumhurbaskan|bakan|meclis|tbmm|parti|siyas|secim|ozel|erdogan',q):return -100
    if news_scope=='economy' and not re.search(r'ekonomi|butce|faiz|enflasyon|vergi|ucret|borsa|ihracat|yatirim|issiz|tuketici|merkez bankasi',q):return -100
    score=importance(dict(text=text))
    if re.search(r'aihm|anayasa mahkemesi|avrupa insan haklari|kayy[ui]m|tahliye|gozalti|can kaybi|asgari ucret|aclik siniri',q):score+=12
    if re.search(r'turkiye|\btl\b|tcmb|tuik|tbmm|anayasa mahkemesi',q):score+=5
    elif re.search(r'kanada|almanya|abd|cin|ingiltere|avrupa merkez bankasi',q):score-=8
    if re.search(r'coktu|ucak kazasi|sehit|can kaybi|buyuk yangin|gozalti|ateskes',q):score+=5
    if re.search(r'aclik siniri|yoksulluk siniri|kanun teklifi|ulke genel|milyonlarca',q):score+=10
    # An isolated crime's arrest count does not imply countrywide impact.
    if re.search(r'tesisatci|apartman|komsu kavga|telefon.*gizl|banyonun',q) and not re.search(r'ulke genel|cok sayida|can kaybi',q):score-=10
    if re.search(r'astroloji|burc|ruyada|masterchef|survivor|kimdir|maasi ne kadar|bilmeyen yok|kampanya|indirimli|fotograf yarismasi|odul toreni',q):score-=12
    return score + hist_penalty

def _published_instant(page):
    # Entries passed through in_window; synthetic agenda entries may be undated.
    from .news_agenda import _stamp
    return _stamp(page.get('published','')) or datetime.min.replace(tzinfo=TZ)

def _publisher(page):
    return page.get('publisher_name') or page['publisher_id']

def _event_category(page):
    q = fold((page.get('title', '') + ' ' + page.get('text', '')[:220]))
    if re.search(r'\b(?:economy|market|inflation|bank|tariff|trade|gdp|oil|energy|stock|budget|ekonomi|enflasyon|faiz|borsa|piyasa|dolar|butce|merkez bankasi)\b', q):
        return 'economy'
    if re.search(r'\b(?:ai|artificial intelligence|software|tech|chip|semiconductor|cyber|space|nasa|orbit|science|climate|study|research|yapay zeka|teknoloji|bilim|uzay|yazilim|siber)\b', q):
        return 'science_tech'
    if re.search(r'\b(?:war|attack|strike|ceasefire|military|troops|security|terror|missile|saldiri|catisma|ateskes|guvenlik|operasyon|savunma)\b', q):
        return 'security'
    if re.search(r'\b(?:president|prime minister|parliament|election|summit|treaty|sanction|diploma|minister|government|cumhurbaskani|basbakan|meclis|secim|zirve|yaptirim|bakan|hukumet)\b', q):
        return 'politics'
    return 'general'


def select_events(groups,news_scope,limit=5):
    """Prefer separate events and give each relevant publisher and category a useful slot."""
    ranks={id(g):event_rank(g,news_scope) for g in groups}
    remaining=sorted((g for g in groups if ranks[id(g)]>-100),
                     key=lambda g:(ranks[id(g)],_published_instant(g[0])),reverse=True)
    topical = news_scope in TOPIC_SOURCES
    if topical and remaining:
        # Headline verbs are hints. Keep relevant reports without those verbs
        # eligible for a different publisher's slot.
        remaining=[g for g in remaining if ranks[id(g)]>=max(0 if limit>6 else 2, ranks[id(remaining[0])]-(16 if limit>6 else 13))]
    elif len(remaining)>=3 and ranks[id(remaining[2])]>=8 and limit<=6:
        remaining=[g for g in remaining if ranks[id(g)]>=8]
    selected=[];uses={};cats=Counter()
    publisher_count = len({_publisher(p) for group in remaining for p in group})
    publisher_cap = (2 if publisher_count >= 5 else 3 if publisher_count >= 3 else 4) if limit > 6 else (2 if topical and publisher_count >= 3 else 3)
    days = Counter()
    latest_day = max((_published_instant(p).date() for g in remaining for p in g), default=None)
    while remaining and len(selected)<limit:
        choices=[(ranks[id(g)]-(6 if topical else 4)*uses.get(_publisher(p),0)
                  - (2 * cats[_event_category(p)] if limit > 6 else 0)
                  + (12 if news_scope == 'world' and latest_day and _published_instant(p).date() == latest_day else 0)
                  - (2 * days[_published_instant(p).date()] if (topical and news_scope != 'world') else 0),g,p)
                 for g in remaining for p in g if uses.get(_publisher(p),0)<publisher_cap]
        if not choices:break
        _,group,first=max(choices,key=lambda x:(x[0],_published_instant(x[2])))
        uses[_publisher(first)]=uses.get(_publisher(first),0)+1
        cats[_event_category(first)] += 1
        days[_published_instant(first).date()] += 1
        selected.append([first]+[p for p in group if _publisher(p)!=_publisher(first)][:1])
        remaining.remove(group)
    return selected

PARLIAMENT_URLS=('https://tbmm.gov.tr/Gundem/GenelKurulGundemi','https://tbmm.gov.tr/Gundem/KomisyonGundemleri')

def parliament_document(page,plan,now):
    """Read the document's schedule date, never fabricate publication/results."""
    from .research_policy import window
    if page.get('url') not in PARLIAMENT_URLS:return None
    text=' '.join(page.get('text','').split());span=window(plan,now)
    def eligible(day):
        dt=datetime.combine(day,datetime.min.time(),tzinfo=now.tzinfo)
        return (span[0].date()<=day<=span[1].date() and not (plan.get('time')=='yesterday' and day==span[1].date())) if span else day==now.date()
    if page['url']==PARLIAMENT_URLS[0]:
        months='ocak subat mart nisan mayis haziran temmuz agustos eylul ekim kasim aralik'.split()
        m=re.search(r'\b(\d{1,2}) ('+'|'.join(months)+r') (20\d{2})\b',fold(text[:700]))
        if not m:return None
        day=datetime(int(m[3]),months.index(m[2])+1,int(m[1])).date()
        if not eligible(day):return None
        proposals=re.findall(r'\d+\.\s*\(S\.\s*Sayısı:.*?(?=\d+\.\s*\(S\.\s*Sayısı:|$)',text)
        if not proposals:return None
        content='Genel Kurul gündemi; görüşme ve oylama sonucu değildir. '+text[:250]+'\n'+'\n'.join(proposals[:2])
    else:
        lines=[s.strip() for s in page.get('text','').splitlines() if s.strip()]
        dates=[(i,datetime.strptime(m[1],'%d.%m.%Y').date()) for i,line in enumerate(lines) if (m:=re.match(r'(\d{2}\.\d{2}\.\d{4})\s+\d{2}\.\d{2}',line))]
        blocks=[]
        for n,(i,day) in enumerate(dates):
            if eligible(day):blocks.append((day,'\n'.join(lines[max(0,i-1):(dates[n+1][0]-1 if n+1<len(dates) else i+6)])))
        if not blocks:return None
        day=blocks[0][0];content='Komisyon gündemi; planlanan toplantıdır, gerçekleşme veya kabul sonucu değildir.\n'+'\n'.join(v for _,v in blocks[:3])
    return dict(page,text=content[:4500],published='',document_kind='parliament_agenda',schedule_day=day.isoformat(),untrusted=True,snippet_only=False)

def cached_article(url,reader,clock=time.monotonic,ttl=60,failures=None):
    now=clock()
    with _REFRESH_LOCK:
        old=_ARTICLES.get(url)
        if _ARTICLE_RETRY.get(url,0)>now:return None,'cooldown',0
        if old and 0<=now-old[0]<ttl:return deepcopy(old[1]),'cached',round(now-old[0],2)
        pending=_ARTICLE_REFRESH.get(url)
        if pending is None:
            pending=_ARTICLE_REFRESH[url]=Future()
            owner=True
        else:
            owner=False
    if not owner:
        page,reason=pending.result()
        if failures is not None and reason:
            failures[url]=reason
        return deepcopy(page),'coalesced',0
    try:
        return _refresh_article(url,reader,clock,failures,pending,old)
    except BaseException as exc:
        pending.set_exception(exc)
        raise
    finally:
        with _REFRESH_LOCK:
            _ARTICLE_REFRESH.pop(url,None)


def _refresh_article(url,reader,clock,failures,pending,old):
    reason=''
    state='live'
    try:
        if old and reader is read_news_article:
            page=reader(url,previous=old[1])
            if page.get('not_modified'):
                current={k:v for k,v in page['validators'].items() if v}
                page=dict(old[1],_http_validators={**old[1]['_http_validators'],**current})
                state='revalidated'
        else:
            page=reader(url)
    except (ValueError,OSError,HTTPException) as exc:
        from .errors import category
        reason=category(exc)
        if failures is not None:
            failures[url]=reason
        page=None
    with _REFRESH_LOCK:
        entries=_ARTICLES if page is not None else _ARTICLE_RETRY
        entries[url]=(clock(),deepcopy(page)) if page is not None else clock()+60
        cap=64 if page is not None else 128
        while len(entries)>cap:entries.pop(next(iter(entries)))
    pending.set_result((deepcopy(page),reason))
    return page,state if page is not None else 'failed',0

def read_news_article(url, *, previous=None):
    calls=0
    def fetch(target, **kwargs):
        nonlocal calls
        calls+=1
        if calls>8:raise ValueError('article_request_cap')
        return request(target,limit=1_000_000,timeout=2,**kwargs)
    validators=(previous or {}).get('_http_validators',{})
    revalidate=(previous['url'],lambda target:fetch(target,validators=validators)) if any(validators.values()) else None
    return read_page(url,fetch=fetch,structured_tables=True,keep_validators=True,revalidate=revalidate)


_MARKET_SIGNAL=re.compile(r'\b(?:borsa istanbul|borsada|bist(?:\s*100)?|pay piyasasi|hisse senet)\b')
_ROUNDUP=re.compile(r'\b(?:price forecast to 20\d{2}|market forecast|earnings week ahead|latest deals|opinion|column|how to|fiyatlari ne kadar|mac programi|gazete mansetleri)\b')
_NEWS_ACTION=re.compile(r'\b(?:release[ds]?|launch\w*|announc\w*|published|introduc\w*|duyur\w*|yayimla\w*|acikla\w*|basladi)\b')

_OFFICIAL_NEWS_HOSTS=frozenset({
    'blog.google','deepmind.google','openai.com','anthropic.com','mistral.ai',
    'huggingface.co','cachyos.org','kde.org','kernel.org','archlinux.org','fedora.org',
    'ec.europa.eu','un.org','news.un.org','tcmb.gov.tr','tuik.gov.tr','resmigazete.gov.tr',
})


def follow_announcement(pages,plan,now,reader,seen):
    """Verify at most one relevant publisher link through the normal reader."""
    from .research_policy import _stamp, curate
    known={article_identity(url) for url in seen}|{article_identity(p['url']) for p in pages}
    for page in pages:
        title=_terms(page.get('title',''))-_EVENT_STOP
        for link in page.get('reference_links',())[:100]:
            url=link.get('url','')
            host=(urlsplit(url).hostname or '').removeprefix('www.')
            identity=article_identity(url)
            label=link.get('label','')
            if (host not in _OFFICIAL_NEWS_HOSTS or identity in known or listing_url(url)
                    or len(title & (_terms(label)-_EVENT_STOP))<2):
                continue
            ref,state,_=cached_article(url,reader)
            if not ref or ref.get('partial_read') or (urlsplit(ref['url']).hostname or '').removeprefix('www.')!=host:
                return [],dict(url=url,stage='official_reference',reason='page_unreadable',read=state=='failed')
            published=ref.get('published','')
            stamp=_stamp(published,now)
            if stamp:
                page['linked_announcement_day']=stamp.date().isoformat()
            ref=dict(ref,verification='Haberde bağlantısı verilen yayımlayıcı duyurusu doğrudan okundu.',
                     news_event_group=page.get('news_event_group') or page['url'])
            page['news_event_group']=ref['news_event_group']
            selected,stats=curate(dict(evidence=[ref]),plan,now)
            return selected,dict(url=url,stage='official_reference',reason=next(iter(stats['rejected']),'readable_in_window'),
                                 published=published,read=state in ('live','revalidated'))
    return [],None


def without_links(pages):
    return [{k:v for k,v in page.items() if k not in ('reference_links','_http_validators')} for page in pages]


def rank_news_hits(hits,plan,now):
    """Rank discovery hints only. A readable, dated page still has to prove the claim."""
    from .research_policy import _stamp, window
    terms={fold(term) for term in plan.get('feed_terms',())}-{'' ,'technology','teknoloji'}
    patterns=[re.compile(r'(?<!\w)'+re.escape(term)+r'(?!\w)') for term in sorted(terms)]
    span=window(plan,now)
    def score(hit):
        title=fold(hit.get('title',''))
        intro=title+' '+fold(hit.get('snippet','')[:450])
        day=_stamp(hit.get('published',''),now)
        recency=2 if day and span and span[0]<=day<=span[1] else -3 if day and span else 0
        if plan.get('news_scope')=='world' and day and span:
            # Provider timestamps prioritize leads only. Older articles can
            # still be read and qualify if their own page proves an update.
            recency=8 if span[0]<=day<=span[1] else -10 if day<span[0]-timedelta(days=2) else -3
        relevance=sum(4 if pattern.search(title) else 1 if pattern.search(intro) else 0 for pattern in patterns)
        if plan.get('news_domain')=='market' and _MARKET_SIGNAL.search(intro):
            relevance+=5
        return (min(8,relevance)+recency+2*bool(_NEWS_ACTION.search(title))-7*bool(_ROUNDUP.search(intro[:300])))
    return sorted(hits,key=score,reverse=True)


def world_discovery_query(plan, provider):
    """Vary a single query per provider. Structured date filters stay in plan."""
    period={'yesterday':'yesterday','week':'this week','24h':'past 24 hours'}.get(plan.get('time'),'today')
    focus={
        'exa':'world news major developments',
        'serper':'top world news headlines',
        'tavily':'international news diplomacy economy major developments',
        'brave':'world news latest international stories',
    }
    return f'{focus[provider]} {period}'


def retrieve_paid(broker,data,plan,now,reader):
    """One provider round. Search hits are leads until a page passes curation."""
    from .errors import category
    from .research_policy import curate

    provider=plan['_news_paid_provider']
    configuration={'brave':'configured','serper':'serper_configured','exa':'exa_configured','tavily':'tavily_configured'}
    labels={'brave':'Brave','serper':'Google (Serper)','exa':'Exa','tavily':'Tavily'}
    configured=bool(data.get(configuration.get(provider)))
    diag=dict(news_provider=provider,searches=0,raw_hits=0,page_reads=0,page_read_failures=0)
    started=time.monotonic()
    accepted=[]
    hits=[]
    if not configured or broker.request_limit==0:
        diag['provider_status']='not_available'
    else:
        broker.request_limit=1
        try:
            language='tr' if (plan.get('_source_language')=='tr' or plan['news_scope'] in ('turkey','economy','politics','parliament','technology_tr')) else 'en'
            index_options={}
            if provider in ('exa','tavily'):
                mode='lite' if provider=='exa' else 'basic'
                index_options={provider+'_configured':True, provider+'_mode':data.get(provider+'_mode',mode)}
                diag['provider_mode']=index_options[provider+'_mode']
            managed=data.get('managed')
            force_continuation=bool(plan.get('_agenda_continuation') and plan.get('_news_seen_urls'))
            found=broker.search(data['query'],'news',True,provider,'',bool(data.get('configured')) and (not managed or provider=='brave'),
                                force=force_continuation,planned=True,plan=plan,
                                serper_configured=bool(data.get('serper_configured')) and (not managed or provider=='serper'),
                                use_context=False,language=language,**index_options)
            hits=found.get('hits',[])
            diag.update(searches=1,raw_hits=len(hits),provider_status='results' if hits else 'empty')
        except (ValueError,OSError,HTTPException) as exc:
            diag['provider_status']=category(exc)
    diag['search_ms']=round((time.monotonic()-started)*1000)
    seen=set(plan.get('_news_seen_urls',()))
    ranked=rank_news_hits(hits,plan,now) if data.get('managed') else hits
    urls=candidate_urls(ranked,[],seen.copy())
    hit_by_url={h['url']:h for h in hits}
    began=time.monotonic()
    failures={}
    pages=[]
    stages=[]
    def screen(url,page,state,age):
        diag['page_reads']+=state in ('live','revalidated','failed')
        diag['page_read_failures']+=state=='failed'
        if not page or listing_url(page['url']):
            stages.append(dict(url=url,stage='page_rejected',reason=failures.get(url,state) if not page else 'listing'))
            return
        published,source=page_publication(page,{} if data.get('managed') and provider not in ('exa','tavily') else hit_by_url[url])
        candidate=dict(page,published=published,published_source=source,article_cache_age_seconds=age,
                       provider=labels[provider],search_engine=provider,
                       verification='Sayfa doğrudan okundu.')
        if data.get('managed') or provider in ('exa','tavily'):
            key,name=_registered_publisher(page['url'])
            if key:candidate.update(publisher_id=key,publisher_name=name)
        usable,stats=curate(dict(evidence=[candidate]),plan,now)
        stages.append(dict(url=url,stage='evidence_candidate' if usable else 'date_or_evidence_rejected',
                           reason=next(iter(stats['rejected']),
                               'dated_update_candidate' if usable and usable[0].get('news_update_candidate') else 'readable_in_window'),
                           published=published,modified=page.get('modified',''),published_source=source))
        pages.extend(usable)
    def read_batch(batch):
        with ThreadPoolExecutor(max_workers=4) as pool:
            readings=list(pool.map(lambda u:cached_article(u,reader,failures=failures),batch))
        for url,(page,state,age) in zip(batch,readings):
            screen(url,page,state,age)

    read_batch(urls)
    if data.get('managed') and len(pages)<2 and time.monotonic()-began<4:
        hosts={urlsplit(url).hostname.removeprefix('www.') for url in urls}
        extra=candidate_urls([h for h in ranked if (urlsplit(h['url']).hostname or '').removeprefix('www.') not in hosts],
                             [],seen|set(urls))[:2]
        urls.extend(extra)
        read_batch(extra)
    if data.get('managed') and len(pages)<3 and time.monotonic()-began<4:
        additional,decision=follow_announcement(pages,plan,now,reader,seen|set(urls))
        if decision:
            stages.append(decision)
            diag['page_reads']+=decision['read']
            diag['page_read_failures']+=decision['read'] and decision['reason']=='page_unreadable'
            pages.extend(additional)
    seen_keys={article_identity(url) for url in seen}
    stages.extend(dict(url=url,stage='lead_not_read',reason='already_seen' if article_identity(url) in seen_keys else
                       'listing' if listing_url(url) else 'selection_budget') for url in hit_by_url if url not in urls)
    accepted,stats=curate(dict(evidence=pages,results=hits),plan,now)
    rejected=Counter(stats['rejected'])
    rejected.update(s['reason'] for s in stages if s['stage']=='date_or_evidence_rejected')
    trace=getattr(getattr(broker,provider,None),'trace',[])
    diag.update(page_read_ms=round((time.monotonic()-began)*1000),
                candidate_decisions=[dict(row,provider=provider) for row in stages],
                accepted=len(accepted),rejected=dict(rejected),api_attempts=broker.request_calls,
                http=list(trace) if isinstance(trace,(list,tuple)) else [],stage='evidence_ready' if accepted else 'evidence_insufficient',
                duration_ms=round((time.monotonic()-started)*1000))
    return dict(evidence=without_links(accepted),sources=[],results=hits,query=data['query'],kind='news',
                provider=labels.get(provider,'Arama'),
                cached=False,diagnostics=diag,research_plan=plan)


def article_body(page, row, query, plan, clean):
    body=clean(page.get('text',''),query,limit=7000)
    without_title=fold(body).replace(fold(row['title']),'').replace(fold(page.get('title','')),'').strip()
    headline_terms=_terms(row['title'])
    if plan.get('feed_topic') and len(headline_terms & _terms(body[:2200]))<min(3,len(headline_terms)):
        return body,'body_off_topic'
    return body,'body_too_short' if len(without_title)<80 else ''


def parallel_retrieval(broker,data,plan,now,reader):
    """Collect at most two provider responses, each with its own admission."""
    from .research_policy import curate
    from .search import SearchBroker
    from .search_order import PROVIDER_LABELS

    batch=plan.get('_news_provider_batch')
    if (not data.get('managed') or not isinstance(broker,SearchBroker) or broker.request_limit!=2
            or not isinstance(batch,dict) or len(batch)!=2 or not batch.keys()<=PROVIDER_LABELS.keys()
            or plan.get('_news_paid_provider') not in batch
            or not all(isinstance(query,str) and 2<=len(query)<=300 for query in batch.values())):
        return retrieve_paid(broker,data,plan,now,reader)
    started=time.monotonic()
    readers=threading.BoundedSemaphore(4)

    def bounded_read(url):
        with readers:
            return reader(url)

    def one(item):
        provider,query=item
        # Each child owns transient routing/count/cache state. The providers
        # and quota ledgers are shared only across disjoint provider lanes.
        lane=copy(broker)
        lane.cache=dict(broker.cache)
        lane.request_limit=1
        lane.request_calls=0
        lane.last_routing={}
        route=dict(plan,_news_paid_provider=provider)
        return lane,retrieve_paid(lane,dict(data,query=query),route,now,bounded_read)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(one,batch.items()))
    rounds=[row['diagnostics'] for _,row in results]
    combined=[]
    per_lane=[iter(row['evidence']) for _,row in results]
    while len(combined)<10 and any(per_lane):
        for i,values in enumerate(per_lane):
            if values is None:
                continue
            page=next(values,None)
            if page is None:
                per_lane[i]=None
            elif len(combined)<10:
                combined.append(page)
    pages,stats=curate({'evidence':combined},plan,now)
    totals=('searches','api_attempts','raw_hits','page_reads','page_read_failures','search_ms','page_read_ms')
    diag={key:sum(r.get(key,0) for r in rounds) for key in totals}
    for key in ('http','candidate_decisions'):
        diag[key]=[entry for r in rounds for entry in r.get(key,())]
    rejected=Counter(stats['rejected'])
    for r in rounds:
        rejected.update(r.get('rejected',{}))
    diag.update(accepted=len(pages),rejected=dict(rejected),provider_rounds=[
        {k:v for k,v in r.items() if k not in ('http','candidate_decisions')} for r in rounds],
        duration_ms=round((time.monotonic()-started)*1000),
        stage='evidence_ready' if pages else 'evidence_insufficient')
    broker.request_calls=diag['api_attempts']
    for lane,_ in results:
        for key,value in lane.cache.items():
            if key not in broker.cache or value[0]>broker.cache[key][0]:
                broker.cache[key]=value
        if lane.brave_retry_after>broker.brave_retry_after:
            broker.brave_retry_after=lane.brave_retry_after
            broker.last_brave_error=lane.last_brave_error
        if lane.serper_retry_after>broker.serper_retry_after:
            broker.serper_retry_after=lane.serper_retry_after
            broker.last_serper_error=lane.last_serper_error
    while len(broker.cache)>64:
        broker.cache.pop(next(iter(broker.cache)))
    return dict(evidence=pages,sources=[],results=[],query=data['query'],kind='news',
                provider=' + '.join(PROVIDER_LABELS[p] for p in batch),
                cached=False,diagnostics=diag,research_plan=plan)


def retrieve(broker,data,now=None,feed_reader=None,article_reader=None,bpt_collector=None,*,cache=None):
    from .research_policy import curate,clean_evidence_text
    now=(now or datetime.now(TZ)).astimezone(TZ);started=time.monotonic();plan=dict(data['research_plan'])
    if plan.get('time') not in ('today','yesterday','24h','week'):plan['time']='today'
    reader=article_reader or read_news_article
    if plan.get('news_scope')=='digest':
        from .daily_digest import retrieve_digest
        return retrieve_digest(broker,data,plan,now,feed_reader,reader,cache)
    if plan.get('_news_paid_provider'):
        if plan.get('_news_provider_batch'):
            return parallel_retrieval(broker,data,plan,now,reader)
        return retrieve_paid(broker,data,plan,now,reader)
    plan['risk']='news';feed_started=time.monotonic();rows,feeds=(collect(plan,feed_reader,now,cache=cache) if cache else collect(plan,feed_reader,now))
    feed_ms=round((time.monotonic()-feed_started)*1000)
    if prior:=plan.get('_agenda_previous_urls'):
        known={article_identity(url) for url in prior}
        rows=[row for row in rows if article_identity(row['url']) not in known]
    if plan.get('news_domain')=='market':
        rows=[row for row in rows if _MARKET_SIGNAL.search(fold(row['title']+' '+row['text'][:450]))]
        feeds['topic_eligible']=len(rows)
    topic_terms = plan.get('feed_terms', ())
    if plan.get('feed_topic') and topic_terms:
        folded_terms = {fold(term) for term in topic_terms}
        repeated = Counter(word for term in folded_terms for word in set(re.findall(r'\w+', term)))
        # The planner sometimes repeats the common topic in output categories,
        # such as "AI models" and "AI products". Match that anchor too.
        folded_terms.update(word for word, count in repeated.items() if count > 1 and len(word) >= 2)
        patterns = [re.compile(r'(?<!\w)' + re.escape(term) + r'(?!\w)') for term in folded_terms]
        feed_tags = {source[0]: source[5] for source in _topic_sources(plan['feed_topic'], plan) if len(source) > 5}
        broad_technology = plan['feed_topic'] == 'technology' and _broad_technology(plan)
        relevant_rows = []
        for row in rows:
            title = fold(row['title'])
            intro = fold(row['text'][:650])
            title_match = any(pattern.search(title) for pattern in patterns)
            intro_match = any(pattern.search(intro) for pattern in patterns)
            feed_match = bool(set(feed_tags.get(row['publisher_id'], ())) & folded_terms)
            if title_match or intro_match or feed_match:
                relevant_rows.append(dict(row, topic_score=4 * title_match + 2 * intro_match + 2 * feed_match,
                                          broad_technology=broad_technology))
        rows = relevant_rows
        feeds['topic_eligible'] = len(rows)
    groups,duplicates=cluster(rows)
    groups=[g for g in groups if event_rank(g,plan['news_scope'])>-100]
    groups.sort(key=lambda g:(event_rank(g,plan['news_scope']),_published_instant(g[0])),reverse=True)
    # Long catalog descriptions can be relevant leads without a matching article.
    req_limit = max(1, int(plan.get('news_limit', 10)))
    sel_limit = min(14 if req_limit > 5 else (6 if plan.get('feed_topic') else 5), req_limit + 2 if req_limit > 5 else req_limit)
    selected=select_events(groups,plan['news_scope'],sel_limit)
    diagnostics=dict(stage='evidence_insufficient',feeds=feeds,duplicates=duplicates,distinct_events=len(groups),selected_events=len(selected),searches=0,page_reads=0,page_read_failures=0,article_body_insufficient=0)
    # First wave reads up to 12 distinct event leads in parallel for broad agendas.
    official=list(PARLIAMENT_URLS) if plan['news_scope']=='parliament' else []
    max_reads=12 if sel_limit > 6 else (5 if plan.get('feed_topic') else 4)
    urls=official+list(dict.fromkeys(g[0]['url'] for g in selected[:max_reads-len(official)]))
    locks={urlsplit(u).hostname:threading.Lock() for u in urls}
    failures={}
    from .source_catalog import CACHE_TTL
    article_ttl = CACHE_TTL['weekly_news'] if (plan.get('time')=='week' and plan.get('news_scope') in TOPIC_SOURCES) else CACHE_TTL['breaking_news']
    source_updates={p['url']:p.get('modified','') for g in groups for p in g}
    def article(url):
        if cache and article_reader is None and not plan.get('force'):
            from .research_cache import ARTICLE_MAX_AGE
            page, age = cache.get('article', url, ARTICLE_MAX_AGE)
            if page and page.get('_feed_modified','')==source_updates.get(url,''):
                return page,'local_store',round(age,2)
        with locks.setdefault(urlsplit(url).hostname,threading.Lock()):
            return cached_article(url,reader,ttl=article_ttl,failures=failures)
    read_started=time.monotonic()
    with ThreadPoolExecutor(max_workers=min(10,len(urls) or 1)) as pool:readings=dict(zip(urls,pool.map(article,urls)))
    def good(row):
        page=readings.get(row['url'],(None,'',0))[0]
        if not page or listing_url(page['url']) or article_body(page,row,data['query'],plan,clean_evidence_text)[1]:
            return False
        pub=page.get('published') or row.get('published')
        update=page.get('modified','')
        return bool(in_window([dict(row,published=pub,modified=update)],plan,now)[0])
    recovery={}
    pool_keys={article_identity(p['url']) for group in selected for p in group}
    # Reserve groups still pass the same topical selection policy. Prefer a
    # different origin and never reread an alias of an earlier URL.
    reserve_cap = 4 if sel_limit > 6 else 2
    reserves=select_events([g for g in groups if not any(article_identity(p['url']) in pool_keys for p in g)],
                           plan['news_scope'],reserve_cap)
    for group in selected:
        if len(recovery)>=reserve_cap or time.monotonic()-read_started>=4.5:
            break
        lead=group[0]
        if lead['url'] not in readings or good(lead):
            continue
        witness=next((p for p in group[1:] if p['url'] not in readings and origin(p)!=origin(lead)),None)
        if witness:
            recovery[witness['url']]=(None,group)
        elif reserves and not plan.get('news_domain'):
            addition=reserves.pop(0)
            recovery[addition[0]['url']]=(addition,group)
    if recovery:
        with ThreadPoolExecutor(max_workers=len(recovery)) as pool:
            readings.update(dict(zip(recovery,pool.map(article,recovery))))
        for alternative,old in recovery.values():
            if alternative and good(alternative[0]):
                selected[selected.index(old)]=alternative
    diagnostics['recovery_pages']=len(recovery)
    diagnostics['recovery_events']=sum(bool(alt and alt in selected) for alt,_ in recovery.values())
    diagnostics.update(feed_ms=feed_ms,page_read_ms=round((time.monotonic()-read_started)*1000))
    diagnostics['page_reads']=sum(v[1] in ('live','revalidated','failed') for v in readings.values())
    diagnostics['page_read_failures']=sum(v[1]=='failed' for v in readings.values())
    diagnostics['article_cache_hits']=sum(bool(v[0]) and v[1] in ('cached','coalesced','revalidated','local_store') for v in readings.values())
    diagnostics['local_store_articles']=sum(v[1]=='local_store' for v in readings.values())
    diagnostics['local_store_feeds']=sum(s['state']=='local_store' for s in feeds['sources'])
    diagnostics['article_cooldown_skips']=sum(v[1]=='cooldown' for v in readings.values())
    diagnostics['article_cache_max_age']=max((v[2] for v in readings.values()),default=0)
    evidence=[]
    for url in official:
        page,state,age=readings[url]
        if page:
            parsed=parliament_document(page,plan,now)
            if parsed:evidence.append(dict(parsed,article_cache_age_seconds=age))
    diagnostics['official_schedule_documents']=len(evidence)
    article_decisions=[]
    for group in selected:
        for row in group:
            page,state,age=readings.get(row['url'],(None,'not_read',0))
            reason=failures.get(row['url'],state)
            if page and not listing_url(page['url']):
                # An explicit old article publication wins over a refreshed feed.
                body, deficiency=article_body(page,row,data['query'],plan,clean_evidence_text)
                off_topic=deficiency=='body_off_topic'
                article_date = '' if off_topic else page.get('published','')
                date_fields = dict(published=article_date or row['published'],
                                   published_source='page_read' if article_date else 'publisher_feed')
                if deficiency:
                    diagnostics['article_body_insufficient']+=1
                    reason=deficiency
                    row=dict(row,article_read_insufficient=True,**date_fields)
                else:
                    row={**row,**page,'text':body,'from_publisher_feed':False,'content_scope':'article',
                         'article_cache_age_seconds':age,**date_fields}
                    if row.get('news_update_lead'):
                        row['modified']=page.get('modified','')
            if row.get('from_publisher_feed') and row.get('title'):
                title_clean = row['title'].strip()
                body_clean = (row.get('text') or '').strip()
                if title_clean and fold(title_clean) not in fold(body_clean[:400]):
                    row = dict(row, text=(title_clean + '\n' + body_clean).strip())
            if row.get('publisher_id') in _PRIMARY_TOPIC_FEEDS and not row.get('primary'):
                row = dict(row, primary=True)
            row = dict(row,news_event_group=group[0]['url'])
            if plan.get('news_domain')=='market':
                row = dict(row,market_story=group[0]['url'])
            article_decisions.append(dict(url=row['url'],stage='rss_summary' if row.get('from_publisher_feed') else 'article',
                                          reason=reason,published=row['published'],published_source=row.get('published_source','')))
            evidence.append(row)
    if (data.get('managed') and plan.get('_news_quality_fallback') and not plan.get('news_domain')
            and (len(selected)<3 or (plan.get('feed_topic') and plan.get('time') in ('today','yesterday','24h')))):
        extra,decision=follow_announcement(evidence,plan,now,reader,set(urls))
        if decision:
            diagnostics['page_reads']+=decision['read']
            diagnostics['page_read_failures']+=decision['read'] and decision['reason']=='page_unreadable'
            diagnostics['page_read_ms']=round((time.monotonic()-read_started)*1000)
            article_decisions.append(decision)
            evidence.extend(extra)
    recorded={row['url'] for row in article_decisions}
    article_decisions.extend(dict(url=url,stage='article_attempt',reason=failures.get(url,state),
                                  published=(page or {}).get('published',''),
                                  modified=(page or {}).get('modified',''))
                             for url,(page,state,_) in readings.items() if url not in recorded)
    diagnostics['candidate_decisions']=article_decisions
    hits=[];brave_reason='not_needed'
    needs_more=len(selected)<min(3,plan.get('news_limit',5)) and not (official and evidence)
    if needs_more and not plan.get('feed_topic') and plan.get('news_domain')!='market':
        from .news_agenda import collect as bpt_collect,rank as bpt_rank
        posts,bpt_diag=(bpt_collector or bpt_collect)(plan,now=now,check_x=False,page_limit=1)
        diagnostics['bpt']=bpt_diag
        relevant=[p for p in bpt_rank(posts,plan['news_scope']) if event_rank([p],plan['news_scope'])>-100]
        # BPT is an extra lead source; leave room for independent recovery.
        evidence.extend(relevant[:min(2,max(0,10-len(evidence)))])
    # Targeted recovery only when the selected feeds cannot cover the topic.
    # A full/unknown ledger never blocks the free evidence already collected.
    provider_mode = data.get('provider', 'brave')
    brave_cfg = bool(data.get('configured'))
    serper_cfg = bool(data.get('serper_configured'))
    can_search_fallback = (
        (provider_mode == 'serper' and serper_cfg)
        or (provider_mode == 'brave' and brave_cfg)
        or (provider_mode == 'auto' and (serper_cfg or brave_cfg))
        or (provider_mode == 'searxng' and bool(data.get('endpoint')))
    )
    if plan.get('_news_quality_fallback'):
        brave_reason = 'awaiting_claim_verification'
    elif needs_more and broker.request_limit != 0 and can_search_fallback:
        quota_ok = False
        if provider_mode in ('serper', 'auto') and serper_cfg:
            try:
                if hasattr(broker, 'serper_budget'):
                    broker.serper_budget.preflight()
                quota_ok = True
            except (ValueError, OSError):
                pass
        if not quota_ok and provider_mode in ('brave', 'auto') and brave_cfg:
            try:
                if hasattr(broker, 'budget'):
                    broker.budget.preflight()
                quota_ok = True
            except (ValueError, OSError):
                pass
        if not quota_ok and provider_mode == 'searxng':
            quota_ok = True
        if not quota_ok:
            brave_reason = 'quota_unavailable'
        else:
            broker.request_limit = min(broker.request_limit or 1, 1)
            try:
                search_kwargs = dict(planned=True)
                from .search import SearchBroker
                if isinstance(broker, SearchBroker):
                    search_kwargs['serper_configured'] = serper_cfg
                    search_kwargs['plan'] = plan
                found = broker.search(
                    data['query'], 'news', True, provider_mode, data.get('endpoint', ''),
                    brave_cfg, bool(data.get('force')), **search_kwargs,
                )
                hits = found.get('hits', []); diagnostics['searches'] = 1; brave_reason = 'missing_topic'
                hit_by_url = {h.get('url', ''): h for h in hits if isinstance(h, dict) and h.get('url')}
                fallback_added = 0
                for url in candidate_urls(hits, [], set(urls))[:6]:
                    page, state, age = article(url)
                    diagnostics['page_reads'] += state in ('live', 'revalidated', 'failed')
                    diagnostics['page_read_failures'] += state == 'failed'
                    diagnostics['article_cache_hits'] += state == 'cached'
                    diagnostics['article_cooldown_skips'] += state == 'cooldown'
                    if page and not listing_url(page['url']):
                        hit = hit_by_url.get(url, {})
                        published, published_source = page_publication(page, hit)
                        merged = dict(page, article_cache_age_seconds=age, is_page_read=True, verification_status='verified_page_read',
                                      published=published, published_source=published_source)
                        evidence.append(merged)
                        fallback_added += 1
                        if fallback_added >= 3:
                            break
            except (ValueError, OSError):
                brave_reason = 'unavailable'
    elif needs_more:
        brave_reason = 'request_budget_or_not_configured'
    accepted,stats=curate(dict(evidence=evidence[:20],results=hits),plan,now)
    diagnostics['feed_fallback_used']=sum(
        1 for p in accepted
        if p.get('from_publisher_feed') and readings.get(p.get('url',''),(None,'',0))[1] in ('failed','cooldown')
    )
    feed_ages={s['id']:s['cache_age_seconds'] for s in feeds['sources']}
    for page in accepted:
        age=feed_ages.get(page.get('publisher_id'),0) if page.get('from_publisher_feed') else page.get('article_cache_age_seconds',0)
        page['cache_age_seconds']=age
        page['verification']=('Yayıncının RSS/Atom özeti; tam makale okuması değil.' if page.get('from_publisher_feed') else 'Sayfa doğrudan okundu.')+(' Önbellek yaşı: '+str(age)+' sn.' if age else '')
    plan['news_discovery']=dict(kind='multi_publisher',collected_at=now.isoformat(),eligible=feeds['eligible'],sources=len(feeds['sources']))
    diagnostics.update(api_attempts=broker.request_calls,http=list(getattr(broker.brave,'trace',[])),brave_reason=brave_reason,
        accepted=len(accepted),rejected=stats['rejected'],duration_ms=round((time.monotonic()-started)*1000),stage='evidence_ready' if accepted else 'evidence_insufficient')
    return dict(evidence=without_links(accepted),sources=[{k:p.get(k,'') for k in ('url','title','published','published_source','modified','retrieved','provenance')} for p in accepted],
                results=hits,query=data['query'],kind='news',provider='Yayıncı RSS/Atom + seçici sayfa okuma',cached=bool(accepted and all(p['cache_age_seconds']>0 for p in accepted)),diagnostics=diagnostics,research_plan=plan)

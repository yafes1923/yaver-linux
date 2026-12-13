"""Explainable news importance ranking, clean Turkish headlines, and pre-built SQLite agendas.

Zero LLM calls and zero paid search API calls. Standard daily/category agenda
queries serve directly from the hourly background store in <500 ms while
preserving exact source mappings, time-window isolation, and follow-up tracking.
"""
from collections import Counter
from datetime import datetime, timedelta
import re
from urllib.parse import urlsplit

from . import news_feeds as feeds
from .news_agenda import TZ, article_identity, independent_pages, origin, _terms
from .relevance import fold
from .research_cache import AGENDA_MAX_AGE, ARTICLE_MAX_AGE, FEED_MAX_AGE, SCHEMA_VERSIONS, cached_forecast

AGENDA_SCHEMA_VERSION = SCHEMA_VERSIONS['agenda']

# Explainable importance weights (total 100):
# - impact:        30% (societal, national, global, economic, scientific/tech significance)
# - recency:       20% (freshness decay from now)
# - corroboration: 20% (independent publisher origins; syndicated wire copies collapsed)
# - reliability:   15% (editorial / institutional tier; politically neutral)
# - relevance:     15% (category fit + topical diversity)
WEIGHTS = {
    'impact': 30,
    'recency': 20,
    'corroboration': 20,
    'reliability': 15,
    'relevance': 15,
}

CATEGORY_LABELS = {
    'turkey': '🇹🇷 Türkiye gündemi',
    'world': '🌍 Dünya gündemi',
    'x_trends': '𝕏 X Türkiye gündemi',
    'technology': '💻 Teknoloji ve yapay zekâ',
    'economy': '📈 Ekonomi',
    'science': '🔬 Bilim',
    'linux': '🐧 Linux ve açık kaynak',
}

DIGEST_QUOTAS = {
    'turkey': 6,
    'world': 6,
    'technology': 4,
    'economy': 4,
    'science': 2,
    'linux': 2,
}

CATEGORY_QUOTAS = {
    'turkey': 7,
    'world': 7,
    'economy': 6,
    'technology': 6,
    'science': 5,
    'linux': 5,
}

_TURKISH_PUBLISHER_IDS = frozenset({
    'aa', 'aa-world', 'aa-ekonomi', 'aa-tech',
    'trt', 'trt-dunya', 'trt-ekonomi', 'trt-tech',
    'bbc', 'dw', 'ntv', 'ntv-tr', 'ntv-dunya', 'ntv-tech',
    'cumhuriyet', 'cumhuriyet-dunya', 'birgun', 'sozcu',
    'haberturk', 'haberturk-dunya', 'haberturk-ekonomi',
    'cnn', 'diken', 'evrensel', 'hurriyet', 'hurriyet-dunya',
    'milliyet', 'sabah', 'karar', 'euronews-tr', 'euronews-tr-world',
    'independent-tr', 'yenisafak',
    'dunya', 'bloomberg', 'ekonomim',
    'webrazzi', 'shiftdelete', 'donanimhaber', 'webtekno', 'chip-tr', 'log-tr',
    'evrimagaci', 'sarkac',
})

_PRIMARY_INSTITUTIONS = frozenset({
    'openai', 'google-research', 'deepmind', 'huggingface', 'nvidia-blog',
    'mit-research', 'nasa', 'esa', 'fed-press', 'ecb-press',
    'archlinux', 'fedora-mag', 'kde-news', 'kde-blog', 'kde-planet', 'ubuntu-blog', 'opensuse',
})

_TIER1_NEWSROOMS = frozenset({
    'aa', 'aa-world', 'aa-ekonomi', 'aa-tech',
    'bbc', 'bbc-world', 'bbc-business',
    'dw', 'dw-world', 'dw-business',
    'trt', 'trt-dunya', 'trt-ekonomi',
    'france24', 'euronews-world', 'euronews-tr', 'euronews-tr-world', 'euronews-bus',
    'aljazeera', 'cbs-world', 'npr-world', 'nyt-world', 'nyt-bus', 'ft-home',
    'cbc-world', 'politico-eu', 'rte-world', 'sky-world', 'smh-world',
    'bloomberg', 'dunya', 'ekonomim',
    'lwn', 'phoronix', 'science-news', 'sciencedaily', 'physorg', 'quanta', 'mit-ai', 'arstechnica', 'arstechnica-sci',
    'evrimagaci', 'sarkac',
})

_TIER2_NEWSROOMS = frozenset({
    'ntv', 'ntv-tr', 'ntv-dunya', 'cumhuriyet', 'cumhuriyet-dunya', 'birgun',
    'sozcu', 'haberturk', 'haberturk-dunya', 'haberturk-ekonomi', 'cnn',
    'diken', 'evrensel', 'hurriyet', 'milliyet', 'sabah', 'karar',
    'independent-tr', 'yenisafak', 'globalnews-world',
    'techcrunch-ai', 'verge-ai', 'verge', 'zdnet-ai', 'simonw',
    'webrazzi', 'shiftdelete', 'donanimhaber', 'webtekno', 'chip-tr', 'log-tr', 'heise-tech',
    'linuxiac', 'omgubuntu', 'gamingonlinux', 'linuxtoday',
})

_HIGH_IMPACT = re.compile(
    r'\b(?:tbmm|meclis|anayasa mahkemesi|yargitay|cumhurbaskan\w*|basbakan\w*|disisleri|milli savunma|'
    r'merkez bankasi|tcmb|tuik|enflasyon|faiz|asgari ucret|butce|vergi|resmi gazete|secim|yasa|kanun|'
    r'deprem|afet|sel|yangin|can kaybi|sehit|ateskes|saldiri|savas|yaptirim|zirve|antlasma|nato|bm|'
    r'fed|ecb|imf|borsa|bist|dolar|euro|altin|petrol|ihracat|ithalat|gsyh|buyume|issizlik|'
    r'openai|anthropic|claude|gemini|google|deepmind|nvidia|microsoft|apple|meta|yapay zeka|model|'
    r'linux|kernel|wayland|kde|gnome|fedora|arch|ubuntu|cachyos|flatpak|mesa|vulkan|guvenlik acigi|cve|'
    r'nasa|esa|teleskop|kuantum|kanser|genetik|tedavi|kesif|iklim|enerji|nukleer)\b'
)
_MEDIUM_IMPACT = re.compile(
    r'\b(?:sorusturma|gozalti|tutuklan\w*|beraat|tahliye|dava|karar|acikladi|duyurdu|yayimlandi|yayinlandi|'
    r'yatirim|ihale|anlasma|proje|rapor|arastirma|guncelleme|surum|destek|uyari|tedbir|operasyon|'
    r'announced|released|launched|update|security|vulnerability|study|discovered|approved|signed|treaty)\b'
)
_TRIVIAL_NOISE = re.compile(
    r'\b(?:burc|astroloji|ruyada|magazin|unlu oyuncu|sevgilisi|evlendi|bosandi|survivor|masterchef|'
    r'kimdir|kac yasinda|nereli|ne zaman basliyor|hangi kanalda|saat kacta|ilk 11|canli izle|'
    r'fenerbahce|galatasaray|besiktas|trabzonspor|super lig|sampiyonlar ligi|mac ozeti|gol atti|transfer|'
    r'indirim|kampanya|fiyat listesi|butce rehberi|satin alma rehberi|kimler icin uygun|bim|a101|sok aktuel|'
    r'cekilis|sans topu|sayisal loto|milli piyango|'
    r'horoscope|celebrity|red carpet|box office|wordle|crossword|deals?|sponsored|podcast|watch live|'
    r'black friday|cyber monday|ad network|reminder:|patreon|merchandise|giveaway|'
    r'quiz|gallery|foto galeri|video haber)\b'
)

_CATEGORY_TERMS = {
    'turkey': re.compile(
        r'\b(?:turkiye|ankara|istanbul|izmir|tbmm|meclis|bakan\w*|cumhurbaskan\w*|tcmb|tuik|belediye|'
        r'valilik|emniyet|yargitay|anayasa|chp|ak parti|mhp|dem parti|iyi parti|resmi gazete|tl)\b'
    ),
    'world': re.compile(
        r'\b(?:abd|avrupa|rusya|ukrayna|cin|israil|gazze|filistin|iran|suriye|irak|yemen|almanya|fransa|'
        r'ingiltere|italya|japonya|hindistan|brezilya|kanada|nato|bm|ab|kuresel|uluslararasi|zirve|'
        r'dunya|diplomasi|world|international|global|un|nato|eu|europe|middle east|asia|africa)\b'
    ),
    'economy': re.compile(
        r'\b(?:ekonomi|enflasyon|faiz|tcmb|merkez bankasi|borsa|bist|dolar|euro|altin|kur|doviz|petrol|'
        r'butce|vergi|ihracat|ithalat|cari acik|buyume|gsyh|issizlik|asgari ucret|kredi|banka|mevduat|'
        r'piyasa|yatirim|hisse|tahvil|hazine|fed|ecb|tufe|ufe|fiyat|zam|maliyet|inflation|interest rate|'
        r'central bank|economy|market|tariff|gdp|trade|bank|stock|oil|fiscal)\b'
    ),
    'technology': re.compile(
        r'\b(?:yapay zeka|ai|llm|openai|chatgpt|claude|anthropic|gemini|google|deepmind|nvidia|amd|intel|'
        r'apple|microsoft|meta|tesla|cip|yariletken|yazilim|uygulama|bulut|siber|robot|otonom|teknoloji|'
        r'startup|girisim|yatirim|mcp|ajan|model|artificial intelligence|software|hardware|chip|cloud)\b'
    ),
    'science': re.compile(
        r'\b(?:bilim|arastirma|bilim insan\w*|uzay|nasa|esa|teleskop|gezegen|yildiz|galaksi|kuasar|ay|mars|'
        r'kuantum|fizik|kimya|biyoloji|genetik|dna|kanser|tip|saglik|beyin|fosil|arkeoloji|iklim|enerji|'
        r'nukleer|deney|kesif|science|research|study|scientists|space|quantum|biology|physics|climate)\b'
    ),
    'linux': re.compile(
        r'\b(?:linux|kernel|cekirdek|ubuntu|fedora|arch|debian|cachyos|opensuse|mint|gentoo|manjaro|tails|'
        r'kde|plasma|gnome|wayland|x11|mesa|vulkan|proton|steam deck|steamos|flatpak|snap|systemd|docker|'
        r'acik kaynak|open source|gnu|pipewire|firefox|libreoffice|thunderbird|wine|hyprland|grub|btrfs)\b'
    ),
}

_CLICKBAIT_PREFIX = re.compile(
    r'^(?:SON\s+DAKİKA|CANLI|FLAŞ|ÖZEL\s+HABER|GÜNDEM|VİDEO|FOTO\s+GALERİ|ANALİZ|HABER)\s*[:|\-–—]\s*',
    re.I,
)
_SITE_SUFFIX = re.compile(
    r'\s*(?:\||—|–|\s-\s)\s*(?:Anadolu Ajansı|AA|TRT Haber|BBC News Türkçe|BBC Türkçe|BBC News|DW Türkçe|DW|'
    r'Euronews(?:\s+Türkçe)?|NTV(?:\s+Haber)?|Cumhuriyet|BirGün|Sözcü|Habertürk|CNN Türk|Diken|Evrensel|'
    r'Hürriyet|Milliyet|Sabah|Karar|Independent Türkçe|Yeni Şafak|Dünya|Bloomberg HT|Ekonomim|'
    r'France 24|Al Jazeera|CBS News|Global News|NPR|Sky News|The New York Times|CBC News|Politico|'
    r'Webrazzi|ShiftDelete(?:\.Net)?|DonanımHaber|Webtekno|CHIP Online|LOG|Evrim Ağacı|Sarkaç|'
    r'Phoronix|LWN\.net|Linuxiac|OMG!\s*Ubuntu|GamingOnLinux|Fedora Magazine|MIT News|Phys\.org|ScienceDaily)\s*$',
    re.I,
)
_SOURCE_LEAD_PREFIX = re.compile(
    r'^(?:(?:Anadolu Ajansı|AA|TRT Haber|BBC(?: Türkçe)?|DW(?: Türkçe)?|Euronews(?: Türkçe)?|'
    r'France 24|Al Jazeera|CBS News|TechCrunch|Reuters|AP|NTV|Cumhuriyet|Habertürk|Sözcü|BirGün)'
    r"(?:['’](?:n[ıiuü]n|e|a|ye|ya|dan|den|tan|ten))?\s+"
    r'(?:haberine|aktardığına|bildirdiğine|göre|konuşan)\s*,?\s*)',
    re.I,
)


def is_turkish_row(row):
    """True when a feed item is natively Turkish (by publisher catalog or Turkish diacritics/markers)."""
    if row.get('publisher_id') in _TURKISH_PUBLISHER_IDS:
        return True
    sample = f"{row.get('title', '')} {row.get('text', '')[:160]}"
    if sum(sample.count(ch) for ch in 'çğıöşüÇĞİÖŞÜ') >= 3:
        return True
    return False


def _published_dt(row):
    raw = str(row.get('published') or '').strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        return dt.astimezone(TZ) if dt.tzinfo else None
    except ValueError:
        return None


_EVERGREEN_QUESTION = re.compile(
    r'(?:\b(?:bir gun|her zaman|neden|nedir|nasil calisir|nasil uretiliyor|nasil olusur|nasil yapilir|'
    r'hangi alanlarda kullanilir|hangi alanlarda kullaniliyor|etkisi nasildir|faydalari nelerdir|'
    r'ne ise yarar|tarihcesi|miydi|mıydı|olabilir mi|kazanabilecek mi|gerekli mi|dogru mu|'
    r'what is|how does|how do|explained|beginner.?s? guide)\b)',
    re.I,
)
_CONCRETE_NEWS_SIGNAL = re.compile(
    r'\b(?:acikladi|duyurdu|yayimlandi|yayinlandi|tanitti|kesfetti|kesfedildi|bulundu|buldu|'
    r'gelistirdi|gelistirildi|tespit edildi|gozlemlendi|firlatildi|onayladi|kanitlandi|'
    r'vefat|hayatini kaybetti|gozalti|tutuklandi|saldiri|ateskes|deprem|surum|guncelleme|rekor|'
    r'ilk kez|yeni calisma|yeni arastirma|'
    r'discovered|announced|released|launched|approved|confirmed|detected|found|observed|breakthrough|trial)\b',
    re.I,
)
_FOREIGN_ONLY_SIGNAL = re.compile(
    r'\b(?:fransa|paris|sarkozy|carla bruni|macron|abd|washington|trump|biden|kongre|pentagon|cia|fbi|'
    r'rusya|moskova|putin|ukrayna|kiev|zelenski|zelensky|cin|pekin|xi jinping|japonya|tokyo|'
    r'ingiltere|londra|starmer|almanya|berlin|italya|roma|ispanya|madrid|israil|tel aviv|netanyahu|'
    r'gazze|filistin|iran|tahran|suudi arabistan|riyad|yemen|hindistan|brezilya|kanada|avustralya|'
    r'guney kore|kuzey kore|meksika|arjantin|ubs|wall street|fed|ecb|nasdaq|silicon valley|'
    r'silikon vadisi|anthropic|openai|beyaz saray|kremlin|avrupa parlamentosu|cop\s*\d+|cop\s+zirve\w*)\b'
)
_TURKEY_GEO_SIGNAL = re.compile(
    r'\b(?:turkiye\w*|turk\w*|ankara|istanbul|izmir|bursa|antalya|adana|konya|gaziantep|diyarbakir|'
    r'trabzon|erzurum|samsun|kayseri|eskisehir|karabuk|tbmm|erdogan|'
    r'kurtulmus|fidan|guler|bayraktar|kalin|simsek|yilmaz|goktas|ciftci|ozel|bahceli|imamoglu|yavas|'
    r'valilik|valiler|valisi|emniyet|msb|tsk|mit\b|tcmb|tuik|yargitay|anayasa mahkemesi|'
    r'resmi gazete|disk\b|chp|akp|ak parti|mhp|dem parti|iyi parti|tl\b|lira|emekli|asgari ucret)\b'
)


def score_event(group, category, now=None, *, query=''):
    """Compute transparent 0..100 importance score using the 30/20/20/15/15 model."""
    now = (now or datetime.now(TZ)).astimezone(TZ)
    lead = group[0]
    title = str(lead.get('title') or '')
    text = str(lead.get('text') or '')[:600]
    blob = fold(title + ' ' + text)

    # Hard noise filter
    if (_TRIVIAL_NOISE.search(fold(title))
            or re.search(r'/(?:opinion|editorials?|columns?|yorum|kose-yazilari|kose-yazisi|yazarlar|makale)/',
                         str(lead.get('url') or ''), re.I)
            or re.match(r'^(?:kose yazisi|editorial|opinion|commentary)\s*[:|–—-]', fold(title))):
        return {
            'total': -10.0, 'impact': 0.0, 'recency': 0.0, 'corroboration': 0.0,
            'reliability': 0.0, 'relevance': 0.0, 'independent_sources': 0, 'origins': [],
            'rejected_noise': True,
        }
    if '/video/' in lead.get('url', '') or '/videos/' in lead.get('url', '') or '/galeri/' in lead.get('url', ''):
        return {
            'total': -10.0, 'impact': 0.0, 'recency': 0.0, 'corroboration': 0.0,
            'reliability': 0.0, 'relevance': 0.0, 'independent_sources': 0, 'origins': [],
            'rejected_noise': True,
        }

    # 1. Impact (0..30)
    high_hits = len(set(_HIGH_IMPACT.findall(blob)))
    med_hits = len(set(_MEDIUM_IMPACT.findall(blob)))
    noise_body = bool(_TRIVIAL_NOISE.search(blob))
    impact = min(30.0, 8.0 + 6.5 * min(high_hits, 3) + 2.5 * min(med_hits, 2))
    if noise_body:
        impact = max(0.0, impact - 12.0)
    # Demote or reject generic evergreen educational articles (especially in Science!)
    f_title = fold(title).strip()
    is_evergreen_explainer = bool(_EVERGREEN_QUESTION.search(f_title)) or (f_title.endswith('?') and not _CONCRETE_NEWS_SIGNAL.search(f_title))
    if category == 'science' and is_evergreen_explainer and not _CONCRETE_NEWS_SIGNAL.search(blob):
        return {
            'total': -10.0, 'impact': 0.0, 'recency': 0.0, 'corroboration': 0.0,
            'reliability': 0.0, 'relevance': 0.0, 'independent_sources': 0, 'origins': [],
            'rejected_evergreen': True,
        }
    if is_evergreen_explainer:
        impact = max(2.0, impact - 10.0)

    # Strict geographical relevance for Turkey category: keep purely foreign stories in World, not Turkey!
    if category == 'turkey':
        has_tr = bool(_TURKEY_GEO_SIGNAL.search(blob))
        foreign_hits = len(set(_FOREIGN_ONLY_SIGNAL.findall(blob)))
        if not has_tr and foreign_hits >= 1:
            return {
                'total': -10.0, 'impact': 0.0, 'recency': 0.0, 'corroboration': 0.0,
                'reliability': 0.0, 'relevance': 0.0, 'independent_sources': 0, 'origins': [],
                'rejected_offtopic': True,
            }

    # 2. Recency (0..20)
    instants = [dt for p in group if (dt := _published_dt(p)) is not None]
    newest = max(instants) if instants else None
    if newest is None:
        recency = 4.0
    else:
        age_h = max(0.0, (now - newest).total_seconds() / 3600.0)
        if age_h <= 2:
            recency = 20.0
        elif age_h <= 6:
            recency = 17.5
        elif age_h <= 12:
            recency = 14.5
        elif age_h <= 24:
            recency = 11.0
        elif age_h <= 48:
            recency = 7.0
        elif age_h <= 168:
            recency = 4.0
        else:
            recency = 1.0

    # 3. Corroboration across INDEPENDENT origins (0..20)
    # independent_pages() collapses syndicated AA/DHA/İHA/Reuters/AP/AFP wire copies.
    witnesses = independent_pages(group)
    indep_origins = list(dict.fromkeys(origin(p) for p in witnesses))
    indep_n = len(indep_origins)
    has_primary = any(p.get('publisher_id') in _PRIMARY_INSTITUTIONS for p in group)
    if indep_n >= 3:
        corroboration = 20.0
    elif indep_n == 2:
        corroboration = 16.0
    elif has_primary:
        corroboration = 14.0
    else:
        corroboration = 8.0

    # 4. Reliability (0..15) — neutral editorial/institutional tier
    pids = {p.get('publisher_id', '') for p in group}
    if pids & _PRIMARY_INSTITUTIONS:
        reliability = 15.0
    elif pids & _TIER1_NEWSROOMS:
        reliability = 13.0
    elif pids & _TIER2_NEWSROOMS:
        reliability = 11.0
    else:
        reliability = 9.0

    # 5. Category & query relevance (0..15)
    pat = _CATEGORY_TERMS.get(category)
    cat_hits = len(set(pat.findall(blob))) if pat else 1
    if category == 'economy' and cat_hits == 0:
        return {
            'total': -10.0, 'impact': impact, 'recency': recency, 'corroboration': corroboration,
            'reliability': reliability, 'relevance': 0.0, 'independent_sources': indep_n,
            'origins': indep_origins, 'rejected_offtopic': True,
        }
    if category == 'linux' and cat_hits == 0:
        return {
            'total': -10.0, 'impact': impact, 'recency': recency, 'corroboration': corroboration,
            'reliability': reliability, 'relevance': 0.0, 'independent_sources': indep_n,
            'origins': indep_origins, 'rejected_offtopic': True,
        }
    if category == 'science' and cat_hits == 0:
        return {
            'total': -10.0, 'impact': impact, 'recency': recency, 'corroboration': corroboration,
            'reliability': reliability, 'relevance': 0.0, 'independent_sources': indep_n,
            'origins': indep_origins, 'rejected_offtopic': True,
        }
    relevance = min(13.0, 5.0 + 3.0 * min(cat_hits, 3))
    if query:
        q_toks = _terms(query)
        overlap = len(q_toks & _terms(title + ' ' + text))
        relevance = min(15.0, relevance + min(2.0, overlap * 1.0))
    else:
        relevance = min(15.0, relevance + (2.0 if cat_hits >= 2 else 0.0))

    total = round(impact + recency + corroboration + reliability + relevance, 1)
    return {
        'total': total,
        'impact': round(impact, 1),
        'recency': round(recency, 1),
        'corroboration': round(corroboration, 1),
        'reliability': round(reliability, 1),
        'relevance': round(relevance, 1),
        'independent_sources': indep_n,
        'origins': indep_origins,
    }


def clean_headline(raw_title, fallback_text=''):
    """Produce a natural, complete, non-truncated headline with zero trailing ellipsis."""
    title = ' '.join(str(raw_title or '').replace('**', '').split())
    title = _CLICKBAIT_PREFIX.sub('', title).strip()
    title = _SITE_SUFFIX.sub('', title).strip()
    title = _SOURCE_LEAD_PREFIX.sub('', title).strip()
    title = re.sub(r'\s*(?:\.\.\.|…)+\s*$', '', title).strip(' -–—:;,.')
    if not title and fallback_text:
        first = re.split(r'(?<=[.!?])\s+', ' '.join(str(fallback_text).split()), maxsplit=1)[0]
        title = _SOURCE_LEAD_PREFIX.sub('', first).strip().rstrip('.…')
    if len(title) > 115:
        # Prefer natural clause boundary (colon / dash / semicolon / comma) instead of mid-word truncation
        for sep in (': ', ' — ', ' – ', '; ', ' - '):
            if sep in title:
                head = title.split(sep, 1)[0].strip()
                if 24 <= len(head) <= 105:
                    title = head
                    break
    if title and title[0].islower():
        title = title[0].upper() + title[1:]
    return title or 'Güncel gelişme'


_BOILERPLATE_CLEANERS = (
    # Embedded copyright + timestamp watermarks like "24/11/2026 21:22© TRT HABER." or "24.11.2026 - 20:15 © AA"
    re.compile(r'\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\s*(?:[-–—|]\s*)?\d{1,2}:\d{2}\s*(?:©|\(c\))?\s*(?:TRT\s+HABER|AA|Anadolu\s+Ajansı|İHA|DHA|BBC|DW|NTV|Euronews)?\.?', re.I),
    re.compile(r'(?:©|\(c\))\s*(?:20\d{2}\s*)?[A-ZÇĞİÖŞÜa-zçğıöşü0-9.\-&\s]{1,45}\.?'),
    re.compile(r'\b(?:Son\s+Güncelleme|Güncelleme\s+Tarihi|Giriş\s+Tarihi|Yayın\s+Tarihi|Haber\s+Merkezi|Editör|Yazar|Muhabir)\s*[:|\-–—]\s*[^.!?\n]{0,70}', re.I),
    # Inline ad banners, navigation widgets, and author/editor byline prefixes
    re.compile(r'\b(?:Reklam\s+Tüm\s+Reklamları\s+Kapat|Tüm\s+Reklamları\s+Kapat|Reklamı\s+Kapat|Reklamı\s+Geç|Reklam\s+Alanı|Sponsored\s+Content|Advertisement)\b', re.I),
    re.compile(r'^(?:[A-ZÇĞİÖŞÜ][a-zçğıöşü]+(?:\s+[A-ZÇĞİÖŞÜ][a-zçğıöşü]+){1,3})\s+(?:Dış\s+[Hh]aberler\s+[Ee]ditörü|Ekonomi\s+[Ee]ditörü|Haber\s+[Mm]üdürü|Haber\s+[Ee]ditörü|Genel\s+Yayın\s+Yönetmeni|[Ee]ditör|[Mm]uhabir|[Kk]öşe\s+[Yy]azarı)\s*[-–—:|]?\s*'),
    re.compile(r'^(?:[A-ZÇĞİÖŞÜ][a-zçğıöşü]+(?:\s+[A-ZÇĞİÖŞÜ][a-zçğıöşü]+)?\s+[A-ZÇĞİÖŞÜ]{2,})\s*/\s*[A-ZÇĞİÖŞÜ]{3,}\s*[-–—:|]?\s*'),
    re.compile(r'(?:^|\s)[A-ZÇĞİÖŞÜ][a-zçğıöşü]+(?:\s+[A-ZÇĞİÖŞÜ][a-zçğıöşü]+){1,2}\s+\[email\s+protected\]\s*', re.I),
    re.compile(r'\[email\s+protected\]\s*', re.I),
    re.compile(r'(?:^|\s)(?:Canlı\s+İzle\s+Son\s+Dakika\s+NTV|Canlı\s+İzle\s+Son\s+Dakika|Son\s+Dakika\s+NTV)\s*', re.I),
    re.compile(r'(?:^|\s)(?:[A-ZÇĞİÖŞÜ][a-zçğıöşü]+\s+[A-ZÇĞİÖŞÜ][a-zçğıöşü]+)\s+(?:\d+\s+(?:saat|dakika|gün)\s+önce\s+)?(?:okunma\s+)?Paylaş(?:\s+(?:Facebook|Twitter|Linkedin|Paylaş|E-posta\s+gönder|Bağlantıyı\s+kopyala|Bu\s+haberin\s+özeti))+\s*', re.I),
    re.compile(r'\bPaylaş\s+(?:Facebook|Twitter|Linkedin)(?:\s+(?:Facebook|Twitter|Linkedin|Paylaş|E-posta\s+gönder|Bağlantıyı\s+kopyala))+\s*', re.I),
    re.compile(r'(?:^|\s)(?:ANKARA|İSTANBUL|İZMİR|WASHINGTON|BRÜKSEL|MOSKOVA|LONDRA|PARİS|BERLİN)\s*\((?:AA|İHA|DHA|Reuters|AP|AFP)\)\s*[-–—:]?\s*'),
    re.compile(r'(?:^|\s)\((?:AA|İHA|DHA|Reuters|AP|AFP)\)\s*[-–—:]?\s*'),
    re.compile(r'^(?:Reuters|AP|AFP|AA|İHA|DHA)\s+(?=[A-ZÇĞİÖŞÜ])'),
    re.compile(r'\bRead the full article on [^.]+\.?', re.I),
    re.compile(r'\b(?:Devamı için tıklayınız|Haberin devamı|Haberi[nm]\s+devamı|Ayrıntılar geliyor|Okuma süresi\s*:\s*\d+\s*dk|Paylaş\s*:|Continue reading|Read more)\b[^.!?\n]*\.?', re.I),
)
_DANGLING_ENDINGS = frozenset({
    've', 'ile', 'icin', 'gore', 'ama', 'fakat', 'ancak', 'olarak', 'uzere',
    'kadar', 'de', 'da', 'ki', 'bir', 'bu', 'su', 'o', 'ise', 'sonra', 'once',
    'hv', 'plt', 'alb', 'org', 'tugg', 'bnb', 'yzb', 'tgm', 'utgm', 'asb', 'uzm', 'dr',
    'prof', 'doc', 'av', 'bsk', 'gn', 'no', 'vb', 'vs', 'vd', 'bkz', 'yy', 'mr', 'mrs', 'ms', 'st', 'p',
})
_ABBREV_DOT_RE = re.compile(
    r'(?:\b(?:Hv|Plt|Alb|Org|Tuğg|Tugg|Tümğ|Korg|Bnb|Yzb|Ütğm|Tğm|Tgm|Asb|Uzm|Çvş|Onb|'
    r'Dr|Prof|Doç|Doc|Yrd|Av|Bşk|Gn|No|Mah|Cad|Sok|Apt|vb|vs|vd|bkz|yy|dk|sn|'
    r'Mr|Mrs|Ms|St|Jr|Sr|Inc|Ltd|vs|etc)\.$|\b[A-ZÇĞİÖŞÜ]\.$)',
)


def _strip_boilerplate(text):
    clean = ' '.join(str(text or '').split())
    clean = re.sub(r'https?://\S+', '', clean)
    for pat in _BOILERPLATE_CLEANERS:
        clean = pat.sub(' ', clean)
    # Remove stray leading datestamp or wire tag
    clean = re.sub(r'^\s*\d{1,2}[./-]\d{1,2}[./-]\d{2,4}(?:\s+[-–—|]?\s*\d{1,2}:\d{2})?\s*[-–—|:]?\s*', '', clean)
    return ' '.join(clean.split())


def _sentences(text):
    clean = _strip_boilerplate(text)
    if not clean:
        return []
    raw_parts = re.split(r'(?<=[.!?])\s+', clean)
    merged = []
    for part in raw_parts:
        p = part.strip()
        if not p:
            continue
        if merged and _ABBREV_DOT_RE.search(merged[-1]):
            merged[-1] = merged[-1] + ' ' + p
        else:
            merged.append(p)
    return [s for s in merged if len(s) >= 24]


def _looks_incomplete_sentence(s):
    s = s.strip()
    if not s or len(s) < 24:
        return True
    if s.endswith(('...', '…', ':', ',', ';', '-', '–', '—', '(')):
        return True
    if _ABBREV_DOT_RE.search(s):
        return True
    # Unbalanced straight double quotes indicate truncated quoted speech
    if s.count('"') % 2 == 1:
        return True
    if not s.rstrip('"”’\'').endswith(('.', '!', '?')):
        return True
    # Mid-sentence fragment starting with lowercase letter (ignoring numbers/quotes)
    if s[0].islower():
        return True
    # Check if ends with dangling preposition/conjunction/abbreviation before punctuation
    bare = s.rstrip('.!?').strip()
    if not bare:
        return True
    last_word = fold(bare.split()[-1]) if bare.split() else ''
    if last_word in _DANGLING_ENDINGS:
        return True
    return False


def _too_similar(a, b, *, threshold=0.88):
    ta = _terms(a)
    tb = _terms(b)
    if not ta or not tb:
        return False
    overlap = len(ta & tb)
    return overlap / max(1, min(len(ta), len(tb))) >= threshold


def clean_summary(headline, row, article_page=None):
    """Build a crisp 1–2 sentence non-repeating, boilerplate-free description without trailing ellipsis."""
    candidates = []
    subject_terms = _terms(headline) - _GENERIC_ENTITY_WORDS
    if article_page and article_page.get('text'):
        paragraphs = article_page['text'][:2400].splitlines()
        for paragraph in paragraphs:
            if re.match(r'\s*(?:ilgili haberler|ilginizi cekebilir|bunlar da ilginizi cekebilir|'
                        r'ayrica okuyun|related (?:news|stories|articles)|recommended|you may also like)\b', fold(paragraph)):
                break
            candidates.extend(s for s in _sentences(paragraph)
                              if len(subject_terms & _terms(s)) >= min(2, len(subject_terms)))
    if row.get('text'):
        candidates.extend(_sentences(row['text'][:1600]))

    chosen = []
    seen_norm = set()
    for sent in candidates:
        s = _CLICKBAIT_PREFIX.sub('', _strip_boilerplate(sent)).strip()
        s = re.sub(r'\s*(?:TRT\s+HABER|Anadolu\s+Ajansı|AA|İHA|DHA)\s*\.?$', '', s, flags=re.I).strip()
        if not s or len(s) < 24 or len(s) > 340:
            continue
        if _looks_incomplete_sentence(s):
            continue
        if re.match(r'^[“"«]|^(?:ben|benim|bana|biz|bizim|bize)\b', s, re.I):
            continue
        if re.search(r'(?:abone ol|çerez|cookie|sign up|subscribe|newsletter|copyright|tüm hakları saklıdır|©|haber merkezi\s*:|yazar\s*:|tümü\s+popüler\s+içerikler|anasayfa\s+haber\s+video|favorilerim)', s, re.I):
            continue
        if fold(s).strip(' .!?') == fold(headline).strip(' .!?') or _too_similar(headline, s, threshold=0.86):
            continue
        key = fold(s)
        numbers = set(re.findall(r'\d+(?:[.,]\d+)*', s))
        if key in seen_norm or any(
                _too_similar(s, prev, threshold=0.61)
                and numbers.issubset(set(re.findall(r'\d+(?:[.,]\d+)*', prev)))
                for prev in chosen):
            continue
        seen_norm.add(key)
        if s[-1] not in '.!?':
            s += '.'
        chosen.append(s)
        if len(chosen) >= 2 or sum(len(x) for x in chosen) >= 220:
            break
    return ' '.join(chosen)


# --- Strong event-level deduplication (within-category + cross-category + follow-ups) ---

_GENERIC_ENTITY_WORDS = frozenset({
    'eski', 'yeni', 'turk', 'turkiye', 'son', 'buyuk', 'ilk', 'ikinci', 'ucuncu', 'kod',
    'abd', 'ab', 'bm', 'nato', 'chp', 'ak', 'akp', 'mhp', 'dem', 'iyi', 'tbmm', 'tcmb', 'tuik',
    'genel', 'baskan', 'baskani', 'basbakan', 'yardimcisi', 'bakan', 'bakani', 'bakanligi',
    'cumhurbaskani', 'cumhuriyeti', 'devlet', 'hukumet', 'meclis', 'parti', 'partisi',
    'belediye', 'valiligi', 'emniyet', 'mahkeme', 'mahkemesi', 'savcilik', 'haber', 'haberleri',
    'dunya', 'avrupa', 'asya', 'afrika', 'ortadogu', 'ankara', 'istanbul', 'izmir', 'gundem',
    'ekonomi', 'teknoloji', 'bilim', 'yapay', 'zeka', 'sirketi', 'merkez', 'bankasi', 'borsa',
    'the', 'new', 'how', 'why', 'what', 'when', 'where', 'with', 'from', 'into', 'over',
    'after', 'before', 'says', 'said', 'warns', 'report', 'news', 'today', 'world', 'global',
    'president', 'minister', 'prime', 'united', 'states', 'european', 'union', 'national',
})
# High-frequency political leaders require an additional shared topic token so distinct daily speeches never collide
_FREQUENT_FIGURES = frozenset({
    ('recep', 'tayyip'), ('tayyip', 'erdogan'), ('ozgur', 'ozel'), ('devlet', 'bahceli'),
    ('ekrem', 'imamoglu'), ('mansur', 'yavas'), ('mehmet', 'simsek'), ('hakan', 'fidan'),
    ('donald', 'trump'), ('vladimir', 'putin'), ('volodimir', 'zelenski'), ('volodymyr', 'zelensky'),
    ('benjamin', 'netanyahu'), ('emmanuel', 'macron'), ('keir', 'starmer'), ('xi', 'jinping'),
    ('elon', 'musk'), ('sam', 'altman'), ('jensen', 'huang'),
})


def _extract_entity_bigrams(raw_title):
    """Extract distinctive adjacent capitalized entity/product pairs (e.g. 'Hikmet Çetin', 'Claude Ship')."""
    text = str(raw_title or '')
    bigrams = set()
    # Match sequences of capitalized words (allowing Turkish letters and digits like 'Claude 5', 'Linux 7')
    for seq in re.findall(r'[A-ZÇĞİÖŞÜ][A-Za-zÇĞİÖŞÜçğıöşü0-9’\'-]+(?:\s+[A-ZÇĞİÖŞÜ][A-Za-zÇĞİÖŞÜçğıöşü0-9’\'-]+)+', text):
        raw_words = seq.split()
        norm_words = []
        for w in raw_words:
            # Strip Turkish apostrophe suffix ("Çetin'i" -> "Çetin", "Ship'i" -> "Ship")
            base = re.split(r"['’]", w, maxsplit=1)[0]
            fw = re.sub(r'[^a-z0-9]', '', fold(base))
            if len(fw) >= 3:
                norm_words.append(fw)
        for i in range(len(norm_words) - 1):
            a, b = norm_words[i], norm_words[i + 1]
            if a in _GENERIC_ENTITY_WORDS and b in _GENERIC_ENTITY_WORDS:
                continue
            if a in _GENERIC_ENTITY_WORDS or b in _GENERIC_ENTITY_WORDS:
                continue
            bigrams.add((a, b))
    return bigrams


def _event_signature(obj):
    """Build normalized signature dict for either a raw feed row or a built ready-agenda item."""
    url = obj.get('url') or obj.get('id') or ''
    title = obj.get('headline') or obj.get('title') or ''
    body = (obj.get('body') or obj.get('text') or '')[:320]
    t_terms = _terms(title)
    full_terms = _terms(title + ' ' + body)
    bigrams = _extract_entity_bigrams(title)
    # Also scan first sentence of body for entity bigrams (catches "Anthropic ... Claude Ship'i tanıttı")
    first_sent = body.split('.', 1)[0]
    bigrams |= _extract_entity_bigrams(first_sent)
    return {
        'ident': article_identity(url) if url else '',
        'title_fold': fold(title),
        'full_fold': fold(title + ' ' + body),
        'title_terms': t_terms,
        'full_terms': full_terms,
        'bigrams': bigrams,
    }


def events_overlap(obj_a, obj_b):
    """True when two articles or ready-agenda items describe the SAME underlying real-world event."""
    sa = obj_a if 'bigrams' in obj_a else _event_signature(obj_a)
    sb = obj_b if 'bigrams' in obj_b else _event_signature(obj_b)
    if sa['ident'] and sa['ident'] == sb['ident']:
        return True
    if sa['title_fold'] and sa['title_fold'] == sb['title_fold']:
        return True

    shared_bigrams = sa['bigrams'] & sb['bigrams']
    if shared_bigrams:
        specific_bigrams = shared_bigrams - _FREQUENT_FIGURES
        if specific_bigrams:
            # Distinctive person/product/event pair (e.g. "Hikmet Çetin", "Claude Ship", "Nikol Paşinyan")
            return True
        # Frequent political/world leader pair: require >= 1 additional shared non-name topic term
        fig_words = {w for pair in shared_bigrams for w in pair}
        extra_shared = (sa['full_terms'] & sb['full_terms']) - fig_words - _GENERIC_ENTITY_WORDS
        if len(extra_shared) >= 2:
            return True

    # Title term overlap (tuned for differently worded Turkish headlines about the same event)
    ta, tb = sa['title_terms'], sb['title_terms']
    if ta and tb:
        common_t = len(ta & tb)
        min_t = min(len(ta), len(tb))
        union_t = len(ta | tb)
        if common_t >= 3 and (common_t / max(1, union_t) >= 0.34 or common_t / max(1, min_t) >= 0.55):
            return True
    # Full lead overlap for cross-outlet rewrites of the exact same story
    fa, fb = sa['full_terms'] - _GENERIC_ENTITY_WORDS, sb['full_terms'] - _GENERIC_ENTITY_WORDS
    if fa and fb:
        common_f = len(fa & fb)
        union_f = len(fa | fb)
        if common_f >= 6 and common_f / max(1, union_f) >= 0.38:
            return True
    # Group closely related angles of the same day's marquee event (e.g. same-day decree / observance / incident)
    _THEMATIC_ANCHORS = (
        re.compile(r'\b(?:valiler\s+kararnamesi|il\w*\s+valisi|yeni\s+valisi|vali\s+oldu|vali\s+atam\w*)\b'),
        re.compile(r'\b(?:25\s+kasim|kadina\s+yonelik\s+siddet\w*)\b'),
        re.compile(r'\b(?:helikopter\w*.*(?:sehit|kaza\w*|dus\w*)|(?:sehit|kaza\w*).*helikopter\w*|cougar.*helikopter|askeri\s+helikopter)\b'),
    )
    a_blob = sa.get('full_fold') or sa['title_fold']
    b_blob = sb.get('full_fold') or sb['title_fold']
    for anchor in _THEMATIC_ANCHORS:
        if anchor.search(a_blob) and anchor.search(b_blob):
            return True
    return False


def _merge_overlapping_clusters(groups):
    """Merge clusters that describe the same event (e.g. differently worded Turkish headlines) into one cluster."""
    merged = []
    sigs = []
    for group in groups:
        if not group:
            continue
        g_sig = _event_signature(group[0])
        # Combine entity bigrams across all witnesses in group
        for w in group[1:3]:
            ws = _event_signature(w)
            g_sig['bigrams'] |= ws['bigrams']
            g_sig['title_terms'] |= ws['title_terms']
        target_idx = None
        for idx, existing_sig in enumerate(sigs):
            if events_overlap(g_sig, existing_sig):
                target_idx = idx
                break
        if target_idx is None:
            merged.append(list(group))
            sigs.append(g_sig)
        else:
            existing_urls = {article_identity(p.get('url', '')) for p in merged[target_idx]}
            for row in group:
                rid = article_identity(row.get('url', ''))
                if rid not in existing_urls:
                    merged[target_idx].append(row)
                    existing_urls.add(rid)
            sigs[target_idx]['bigrams'] |= g_sig['bigrams']
            sigs[target_idx]['title_terms'] |= g_sig['title_terms']
    return merged


_GENERIC_EN_SUBJ = frozenset({
    'new', 'the', 'how', 'why', 'what', 'when', 'where', 'this', 'these', 'here', 'more', 'some',
    'security', 'update', 'updates', 'report', 'study', 'research', 'scientists', 'researchers',
    'biologists', 'physicists', 'astronomers', 'chemists', 'engineers', 'doctors', 'experts', 'j-pal',
    'latest', 'today', 'weekly', 'daily', 'first', 'second', 'major', 'breaking', 'opinion', 'review',
    'so', 'need', 'humanity', 'building', 'following', 'set', 'get', 'gets', 'using', 'open', 'free',
})
_KNOWN_TECH_PROJECTS = (
    'Linux Kernel', 'Linux', 'Kernel', 'Mesa', 'Vulkan', 'Wayland', 'PipeWire', 'Flatpak', 'Snap', 'Systemd',
    'KDE Plasma', 'KDE', 'KWin', 'GNOME', 'COSMIC Epoch', 'COSMIC', 'Hyprland', 'Miracle-WM', 'Sway', 'Xfce', 'LXQt',
    'Firefox', 'LibreOffice', 'Thunderbird', 'Ladybird',
    'Ubuntu', 'Fedora', 'Arch Linux', 'CachyOS', 'Debian', 'openSUSE', 'Tails', 'Peppermint OS',
    'Mint', 'Manjaro', 'NixOS', 'SteamOS', 'Omarchy', 'Proton', 'Wine', 'DXVK', 'VKD3D', 'Steam',
    'Collabora Online', 'TornadoVM', 'CUDA-Oxide', 'AerynOS', 'Btrfs', 'ZFS', 'Docker', 'Podman',
    'Rust', 'Python', 'GCC', 'LLVM', 'QEMU', 'AMDGPU', 'RADV', 'DRM',
    'NVIDIA', 'AMD', 'Intel', 'OpenAI', 'Anthropic', 'Google', 'DeepMind', 'NASA', 'ESA', 'CERN',
)


def _extract_project_subject(raw_title):
    """Extract the actual software project immediately preceding its version number.

    Prevents misattributing headlines like "DXVK 3.2 Released with Improved Frame Pacing
    on Wayland" to a secondary keyword ("Wayland") appearing later in the sentence.
    """
    m_pre = re.match(
        r'^\s*(?:The\s+)?([A-Za-z][A-Za-z0-9._+-]*(?:\s+[A-Za-z][A-Za-z0-9._+-]*){0,2})\s+v?\d+(?:\.\d+)+',
        str(raw_title or ''),
    )
    if m_pre:
        cand = m_pre.group(1).strip()
        words = [w.casefold() for w in cand.split()]
        if cand and words[0] not in _GENERIC_EN_SUBJ:
            return cand
    low = raw_title.lower()
    for proj in _KNOWN_TECH_PROJECTS:
        m = re.search(r'(?<!\w)' + re.escape(proj.lower()) + r'(?!\w)', low)
        if m and m.start() <= 24:
            return proj
    return ''


def _format_english_technical_item(row, category):
    """Frame an English primary technical/Linux/science item faithfully in Turkish without inventing facts."""
    if category not in ('linux', 'technology', 'science'):
        return '', ''
    raw_title = clean_headline(row.get('title', ''))
    if not raw_title or len(raw_title) < 12:
        return '', ''
    # Skip subscriber-paywalled LWN stubs and non-news deals/ad notices
    if raw_title.startswith('[$]') or raw_title.lower().startswith(('reminder:', 'deal:', 'deals:')):
        return '', ''
    pub = row.get('publisher_name') or row.get('publisher_id') or 'Kaynak'
    date_s = str(row.get('published') or '')[:10]
    date_tr = ''
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', date_s):
        y, mo, d = date_s.split('-')
        date_tr = f'{d}.{mo}.{y}'
    if not date_tr:
        return '', ''

    subj = _extract_project_subject(raw_title)
    ver_m = re.search(r'\b(v?\d+(?:\.\d+)+(?:-(?:rc\d*|beta\d*|alpha\d*|[a-z0-9]+))?)\b', raw_title, re.I)
    ver = ver_m.group(1) if ver_m else ''
    low = raw_title.lower()

    if subj and ver and re.search(r'\b(?:released|now available|is out|bugfix release|point release)\b', low):
        if re.search(r'\b(?:beta|alpha|rc\d*|preview|nightly)\b', low):
            return (
                f'{subj} {ver} test sürümü yayımlandı',
                f'{pub}, {date_tr} tarihli haberinde {subj} {ver} test sürümünün yayımlandığını bildirdi.',
            )
        if not re.search(r'\b(?:plans?|expected|rumou?red)\b', low):
            return (
                f'{subj} {ver} yayımlandı',
                f'{pub}, {date_tr} tarihli haberinde {subj} {ver} sürümünün yayımlandığını bildirdi.',
            )

    if re.search(r'\b(?:end of life|eol)\b', low):
        label = f'{subj} {ver}'.strip() if subj else raw_title
        return (
            f'{label} için destek süresi sona erdi',
            f'{pub} ({date_tr}), {label} sürümü için resmî destek ve güvenlik güncellemesi döneminin sona erdiğini duyurdu.',
        )

    if re.search(r'\b(?:cve-\d{4}-\d+|security|vulnerability|patch(?:es)?|fix(?:es)?)\b', low):
        cve_m = re.search(r'\b(CVE-\d{4}-\d+)\b', raw_title, re.I)
        cve_tag = f' ({cve_m.group(1).upper()})' if cve_m else ''
        label = f'{subj} {ver}'.strip() if subj else ''
        if label:
            return (
                f'{label} güvenlik güncellemesi yayımlandı{cve_tag}',
                f'{pub} ({date_tr}), {label} için güvenlik açığı giderimi ve hata yaması içeren yeni güncellemeyi bildirdi.',
            )

    if subj and re.search(r'\b(?:iso|install(?:er|ation)?\s+image|monthly\s+snapshot)\b', low):
        return (
            f'{subj} yeni kurulum kalıbı yayımlandı',
            f'{pub} ({date_tr}), güncel çekirdek ve sistem paketleriyle hazırlanan yeni {subj} kurulum imajının sunulduğunu bildirdi.',
        )

    if subj and re.search(r'\b(?:introduce|add|adds|adding|bring|brings|support|merge|merges|enable|enables|improve|improves)\b', low):
        tech_terms = [
            t for t in ('QUIC', 'Wayland', 'Vulkan', 'Rust', 'PCIe', 'HDR', 'Mesa', 'AMDGPU', 'NVIDIA', 'Btrfs', 'XWayland')
            if re.search(rf'\b{re.escape(t)}\b', raw_title, re.I)
        ]
        label = f'{subj} {ver}'.strip()
        if tech_terms:
            tech_str = ' ve '.join(tech_terms[:2])
            return (
                f'{label} ile {tech_str} desteği geliyor',
                f'{pub} ({date_tr}), {label} kapsamında {tech_str} desteğinin ve çekirdek/altyapı iyileştirmelerinin ekleneceğini bildirdi.',
            )

    # Never expose untranslated English RSS descriptions or empty generic filler ("bu gelişmeyi paylaştı").
    # Items without structured Turkish framing are left for the live AI summarizer when online.
    return '', ''


def _pick_representative(group, prefer_turkish=True):
    """Choose the best witness from an event cluster (prefer Turkish + primary + richer summary)."""
    def key(p):
        tr = is_turkish_row(p) if prefer_turkish else False
        prim = p.get('publisher_id') in _PRIMARY_INSTITUTIONS
        t1 = p.get('publisher_id') in _TIER1_NEWSROOMS
        body_len = min(500, len(str(p.get('text') or '')))
        return (tr, prim, t1, body_len, p.get('published', ''))
    return max(group, key=key)


def _source_record(row, article_page=None, cache_age=None):
    age_note = f' Önbellek yaşı: {round(cache_age, 1)} sn.' if isinstance(cache_age, (int, float)) and cache_age > 0 else ''
    if article_page and not article_page.get('from_publisher_feed'):
        ver = 'Sayfa doğrudan okundu.' + age_note
        prov = 'page_read'
    else:
        ver = 'Yayıncının doğrulanmış RSS/Atom kaydı.' + age_note
        prov = 'publisher_feed'
    return {
        'url': (article_page or row).get('url') or row['url'],
        'title': clean_headline((article_page or row).get('title') or row.get('title', '')),
        'publisher': row.get('publisher_name') or row.get('publisher_id') or '',
        'language': 'tr' if is_turkish_row(row) else '',
        'published': (article_page or row).get('published') or row.get('published', ''),
        'modified': (article_page or row).get('modified') or row.get('modified', ''),
        'retrieved': (article_page or row).get('retrieved') or row.get('retrieved', ''),
        'provenance': prov,
        'verification': ver,
    }


_SAME_ACTION = (
    re.compile(r'\b(?:vefat|yasamini yitirdi|hayatini kaybetti|died|death)\b'),
    re.compile(r'\b(?:duyurdu|tanitti|announced|unveiled|introduced)\b'),
)


def _corroborates_lead(lead, candidate):
    left_host = (urlsplit(lead['url']).hostname or '').removeprefix('www.')
    right_host = (urlsplit(candidate['url']).hostname or '').removeprefix('www.')
    if left_host == right_host:
        return False
    left, right = _event_signature(lead), _event_signature(candidate)
    shared = (left['title_terms'] & right['title_terms']) - _GENERIC_ENTITY_WORDS
    if len(shared) >= 3 and feeds.same_event(lead, candidate):
        return True
    roles = left['bigrams'] & right['bigrams']
    if not roles:
        return False
    text = [fold(row.get('title','') + ' ' + row.get('text','')[:240]) for row in (lead, candidate)]
    return bool(shared) and any(all(pattern.search(part) for part in text) for pattern in _SAME_ACTION)


def build_category_entries(category, rows, cache, now, *, period='24h', max_pool=25):
    """Score, deduplicate, diversify, and format clean ready-to-serve items for a category/window."""
    eligible, _ = feeds.in_window(rows, {'news_scope': category, 'time': period}, now)
    if not eligible:
        return []
    groups, _ = feeds.cluster(eligible)
    groups = _merge_overlapping_clusters(groups)

    scored = []
    for group in groups:
        rep = _pick_representative(group, prefer_turkish=True)
        # Reorder group so representative leads
        ordered = [rep] + [p for p in group if p is not rep]
        sc = score_event(ordered, category, now)
        if sc['total'] <= 0:
            continue
        is_tr = is_turkish_row(rep)
        # For categories with abundant native Turkish sources, strongly prioritize Turkish witnesses
        # while keeping full international corroboration score intact!
        lang_bonus = 14.0 if (is_tr and category in ('turkey', 'world', 'economy', 'technology', 'science')) else (8.0 if is_tr else 0.0)
        scored.append((sc['total'] + lang_bonus, sc, ordered, is_tr))

    scored.sort(key=lambda item: (item[0], item[2][0].get('published', '')), reverse=True)

    # Publisher & topical diversity selection (Pass 1: diverse leads, Pass 2: overflow pool for follow-ups)
    selected = []
    pub_counts = Counter()
    seen_identities = set()
    selected_sigs = []
    deferred = []
    inspect_limit = max_pool * 3
    for item_tuple in scored:
        _, sc, ordered, is_tr = item_tuple
        rep = ordered[0]
        ident = article_identity(rep['url'])
        if ident in seen_identities:
            continue
        rep_sig = _event_signature(rep)
        if any(events_overlap(rep_sig, prev) for prev in selected_sigs):
            continue
        pub = rep.get('publisher_name') or rep.get('publisher_id') or ''
        max_per_pub = 2 if len(scored) >= 8 else 3
        if pub_counts[pub] >= max_per_pub and len(selected) < 10:
            deferred.append(item_tuple)
            continue
        selected.append(item_tuple)
        seen_identities.add(ident)
        selected_sigs.append(rep_sig)
        pub_counts[pub] += 1
        if len(selected) >= inspect_limit:
            break
    for item_tuple in deferred:
        if len(selected) >= inspect_limit:
            break
        rep = item_tuple[2][0]
        ident = article_identity(rep['url'])
        if ident in seen_identities:
            continue
        rep_sig = _event_signature(rep)
        if any(events_overlap(rep_sig, prev) for prev in selected_sigs):
            continue
        selected.append(item_tuple)
        seen_identities.add(ident)
        selected_sigs.append(rep_sig)

    built = []
    for _, sc, ordered, is_tr in selected:
        rep = ordered[0]
        lead = rep
        page = age = None
        if is_tr:
            for row in filter(is_turkish_row, ordered):
                headline = clean_headline(row.get('title', ''), row.get('text', ''))
                article, article_age = cache.get('article', row['url'], ARTICLE_MAX_AGE) if cache else (None, None)
                body = ''
                if article:
                    actual_date = article.get('published') or row.get('published')
                    if feeds.in_window([dict(row, published=actual_date)],
                                       {'news_scope':category,'time':period}, now)[0]:
                        body = clean_summary(headline, dict(row,text=''), article)
                        if body:
                            page, age = article, article_age
                if not body:
                    body = clean_summary(headline, row)
                if body:
                    lead = row
                    break
            if not body:
                continue
        else:
            headline, body = _format_english_technical_item(rep, category)
            if not headline or not body:
                continue
        # Keep non-factual issue framing scoped to the publisher. A question
        # alone cannot establish a new development.
        if str(lead.get('title', '')).strip().endswith('?') and not _CONCRETE_NEWS_SIGNAL.search(fold(headline)):
            headline = f'İnceleme · {headline}'

        # Recheck secondary links against the actual summary lead, independent
        # of the looser grouping used for discovery and de-duplication.
        related = [p for p in ordered if p is not lead and _corroborates_lead(lead, p)]
        witnesses = independent_pages([lead, *related])
        sources = [_source_record(lead, page, age)]
        sources.extend(_source_record(p) for p in witnesses if p is not lead)
        built.append({
            'id': lead['url'],
            'category': category,
            'headline': headline,
            'body': body,
            'published': sources[0]['published'],
            'publisher': lead.get('publisher_name') or lead.get('publisher_id') or '',
            'is_turkish': is_tr,
            'score': sc,
            'sources': sources[:2],
        })
        if len(built) >= max_pool:
            break

    return built


def build_and_store_ready_agendas(cache, category_rows, now, *, weather_data=None, x_trends_data=None):
    """Build and persist ready-to-serve category pools in SQLite (atomic per key)."""
    if not cache or not cache.usable:
        return {}
    now = (now or datetime.now(TZ)).astimezone(TZ)
    windows_by_cat = {
        'turkey': ('today', '24h', 'week'),
        'world': ('24h', 'today', 'week'),
        'economy': ('today', '24h', 'week'),
        'technology': ('today', '24h', 'week'),
        'science': ('week', 'today', '24h'),
        'linux': ('week', '24h', 'today'),
    }
    stats = {}
    all_tr_items = []
    for cat, rows in category_rows.items():
        if cat not in windows_by_cat:
            continue
        for period in windows_by_cat[cat]:
            entries = build_category_entries(cat, rows, cache, now, period=period, max_pool=24)
            key = f'{cat}:{period}'
            payload = {
                'schema_version': AGENDA_SCHEMA_VERSION,
                'category': cat,
                'period': period,
                'built_at': now.isoformat(timespec='seconds'),
                'day': now.date().isoformat(),
                'items': entries,
            }
            if entries:
                cache.put('agenda', key, payload)
                if period in ('today', '24h') and cat in ('turkey', 'world', 'economy', 'technology'):
                    all_tr_items.extend(entries)
            stats[key] = len(entries)

    # Enrich cached X trends using BOTH built agenda entries AND the full 48h fresh RSS pool across all feeds!
    if x_trends_data and x_trends_data.get('trends'):
        from .x_trends import enrich_trends_with_news
        cutoff = now - timedelta(hours=48)
        broad_pool = list(all_tr_items)
        seen_urls = {article_identity(it.get('id', '')) for it in broad_pool if it.get('id')}
        for cat in ('turkey', 'world', 'economy', 'technology', 'science'):
            for row in (category_rows.get(cat) or ()):
                url = row.get('url') or ''
                ident = article_identity(url) if url else ''
                if ident and ident in seen_urls:
                    continue
                dt = _published_dt(row)
                if dt is not None and dt < cutoff:
                    continue
                if ident:
                    seen_urls.add(ident)
                hl = clean_headline(row.get('title', ''), row.get('text', ''))
                body = clean_summary(hl, row)
                broad_pool.append({
                    'id': url,
                    'headline': hl,
                    'body': body or hl,
                    'publisher': row.get('publisher_name') or row.get('publisher_id') or '',
                    'published': row.get('published', ''),
                    'sources': [{'url': url, 'publisher': row.get('publisher_name') or row.get('publisher_id') or ''}],
                })
        enriched = enrich_trends_with_news(x_trends_data, broad_pool, now=now)
        cache.put('x_trends', 'turkey', enriched)

    return stats


def _period_label(period):
    return {
        'today': 'Bugün',
        '24h': 'Son 24 saat',
        'week': 'Bu hafta',
    }.get(period, 'Güncel')


def _render_entries(entries, *, start_index=1, source_offset=0, include_citations=False):
    from .news_outcome import news_item_markdown
    blocks = []
    sources = []
    next_src = source_offset + 1
    for i, item in enumerate(entries, start=start_index):
        cites = []
        for src in (item.get('sources') or ())[:2]:
            sources.append(src)
            if include_citations:
                cites.append(f'[Kaynak {next_src}]')
            next_src += 1
        cite_str = ' '.join(cites)
        body = item['body'].strip()
        if include_citations and cite_str:
            body = f'{body} {cite_str}'
        blocks.append(news_item_markdown(i, item["headline"], body))
    return blocks, sources


def _load_category_pool(cache, category, period, now, *, force_rebuild=False, calendar_week=False):
    """Read fresh pre-built agenda pool from SQLite; lazily build from cached feeds if absent."""
    if not cache or not cache.usable:
        return None, 0.0
    key = f'{category}:{period}'
    from .research_policy import window
    start, end = window({'news_scope':category, 'time':period, 'news_calendar_week':calendar_week}, now)

    def in_range(items):
        return [item for item in items if (stamp := _published_dt(item)) and start <= stamp <= end]

    if not force_rebuild:
        stored, age = cache.get('agenda', key, AGENDA_MAX_AGE)
        if stored and stored.get('items') and stored.get('schema_version') == AGENDA_SCHEMA_VERSION:
            # Ensure calendar-'today' agenda actually belongs to today!
            if period != 'today' or stored.get('day') == now.date().isoformat():
                valid = in_range(stored['items'])
                if valid:
                    return dict(stored, items=valid), age
    # Lazy rebuild from cached feeds (still 0 network & 0 model calls if feeds are warm!)
    from .background_worker import category_sources
    rows = []
    for src in category_sources(category):
        fd, _ = cache.get('feed', src[2], FEED_MAX_AGE)
        if fd and fd.get('rows'):
            rows.extend(fd['rows'])
    if not rows:
        return None, 0.0
    entries = build_category_entries(category, rows, cache, now, period=period, max_pool=24)
    if not entries:
        return None, 0.0
    payload = {
        'schema_version': AGENDA_SCHEMA_VERSION,
        'category': category,
        'period': period,
        'built_at': now.isoformat(timespec='seconds'),
        'day': now.date().isoformat(),
        'items': entries,
    }
    cache.put('agenda', key, payload)
    return dict(payload, items=in_range(entries)), 0.0


def local_feed_scope(plan):
    return (
        plan.get('news_scope') if plan and not plan.get('news_domain')
        and plan.get('news_scope') in ('digest', 'turkey', 'world', 'economy', 'technology', 'science', 'linux')
        and plan.get('time') in ('today', '24h', 'yesterday', 'week') else None
    )


def serve_feed_agenda(cache, plan, data):
    """Serve a direct agenda through the shared RSS store and formatter."""
    scope = local_feed_scope(plan)
    if not scope:
        raise ValueError('Bu gündem kapsamı RSS/Atom akışında bulunmuyor.')
    ready = serve_ready_agenda(cache, plan, data)
    if ready:
        return ready
    now = datetime.now(TZ)
    if scope == 'digest':
        from concurrent.futures import ThreadPoolExecutor
        from .daily_digest import weather_for_digest
        from .research_policy import window

        periods = {'turkey': 'today', 'world': '24h', 'technology': 'today',
                   'economy': 'today', 'science': 'week', 'linux': 'week'}

        def collect_category(category):
            period = periods[category]
            scoped = dict(plan, news_scope=category, time=period)
            _, reference = window(scoped, now)
            pool, _ = _load_category_pool(cache, category, period, reference)
            if pool:
                return pool['items']
            rows, _ = feeds.collect(scoped, now=now, cache=cache)
            return build_category_entries(category, rows, cache, reference, period=period)

        meteo = weather_for_digest(data, cache, cached_only=True)
        parts = ['# 📰 Günlük gündem', '## 🌤️ Hava durumu\n\n' + (meteo.get('text') or meteo['status'])]
        sources = list(meteo.get('sources') or ())
        items = []
        seen = set()
        with ThreadPoolExecutor(max_workers=2) as pool:
            for category, candidates in zip(periods, pool.map(collect_category, periods)):
                chosen = []
                for candidate in candidates:
                    references = {article_identity(source['url']) for source in candidate.get('sources', [])}
                    if not references or seen & references:
                        continue
                    seen.update(references)
                    chosen.append(candidate)
                    if len(chosen) >= DIGEST_QUOTAS[category]:
                        break
                if chosen:
                    blocks, citations = _render_entries(
                        chosen, start_index=len(items) + 1, source_offset=len(sources),
                        include_citations=bool(plan.get('_show_sources')),
                    )
                    parts.append(f"## {CATEGORY_LABELS[category]} ({_period_label(periods[category])})")
                    parts.extend(blocks)
                    sources.extend(citations)
                    items.extend(chosen)
        if not items:
            raise ValueError('Günlük gündem için RSS/Atom akışlarında tarihli haber bulunamadı.')
        parts.append('Bu derleme erişilebilen RSS/Atom yayınlarıyla sınırlı.')
        return dict(text='\n\n'.join(parts), sources=sources, provider='RSS/Atom', items=items, scope=scope)
    rows, _ = feeds.collect(plan, now=now, cache=cache)
    if plan.get('_source_language') in ('en', 'tr'):
        rows = [row for row in rows if is_turkish_row(row) == (plan['_source_language'] == 'tr')]
    period = plan['time']
    limit = plan.get('news_limit') or CATEGORY_QUOTAS.get(scope, 6)
    items = build_category_entries(scope, rows, cache, now, period=period, max_pool=limit)[:limit]
    supplemented_24h = False
    if period == 'today' and len(items) < min(3, limit):
        plan_24h = dict(plan, time='24h')
        rows_24h, _ = feeds.collect(plan_24h, now=now, cache=cache)
        if plan.get('_source_language') in ('en', 'tr'):
            rows_24h = [row for row in rows_24h if is_turkish_row(row) == (plan['_source_language'] == 'tr')]
        extra_24h = build_category_entries(scope, rows_24h, cache, now, period='24h', max_pool=limit + 6)
        seen_ids = {article_identity(it['id']) for it in items}
        seen_sigs = [_event_signature(it) for it in items]
        for cand in extra_24h:
            cid = article_identity(cand['id'])
            if cid in seen_ids:
                continue
            csig = _event_signature(cand)
            if any(events_overlap(csig, prev) for prev in seen_sigs):
                continue
            items.append(cand)
            seen_ids.add(cid)
            seen_sigs.append(csig)
            supplemented_24h = True
            if len(items) >= limit:
                break
    if not items:
        raise ValueError('Bu zaman aralığı için RSS/Atom akışlarından uygun ve tarihli haber bulunamadı.')
    show_cites = bool(plan.get('_show_sources'))
    blocks, sources = _render_entries(items, start_index=1, source_offset=0, include_citations=show_cites)
    period_hdr = 'Bugün ve son 24 saat' if supplemented_24h else _period_label(period)
    return dict(text='\n\n'.join([f"## {CATEGORY_LABELS[scope]} ({period_hdr})", *blocks]),
                sources=sources, provider='RSS/Atom', items=items, scope=scope, period=period)


def serve_ready_agenda(cache, plan, data, *, now=None):
    """Serve a standard general digest or category agenda directly from SQLite (0 model/search calls).

    Returns None when the request requires live/special research (e.g. yesterday,
    force refresh, specific narrow sub-question, or empty/stale local store).
    """
    if not cache or not cache.usable or not plan:
        return None
    if plan.get('force') or plan.get('news_domain') or plan.get('news_limit') == 1:
        return None
    scope = plan.get('news_scope') or ''
    if scope not in ('digest', 'turkey', 'world', 'economy', 'technology', 'science', 'linux'):
        return None
    # Respect explicit language-only follow-ups (e.g. "sadece İngilizce kaynak") via live pipeline
    if plan.get('_source_language') == 'en':
        return None

    now = (now or datetime.now(TZ)).astimezone(TZ)
    period = plan.get('time') or ('week' if scope in ('science', 'linux') else '24h' if scope == 'world' else 'today')
    if period not in ('today', '24h', 'week'):
        return None
    from .research_policy import window
    _, now = window(dict(plan, time=period), now)
    calendar_week = bool(plan.get('news_calendar_week') or plan.get('calendar_week'))

    excluded = {article_identity(u) for u in (plan.get('_agenda_previous_urls') or ())}
    prev_sigs = [_event_signature({'headline': h, 'id': ''}) for h in (plan.get('_agenda_previous_headlines') or ()) if h]
    is_followup = bool(plan.get('_agenda_continuation'))
    shown_sigs = list(prev_sigs)

    def _filter_unseen(items, limit):
        out = []
        for it in items:
            if plan.get('_source_language') == 'tr' and not (
                it.get('is_turkish') and all(s.get('language') == 'tr' for s in it.get('sources') or ())
            ):
                continue
            if article_identity(it['id']) in excluded:
                continue
            # Also exclude if any supporting source URL was already shown in a previous turn or category
            if any(article_identity(s.get('url', '')) in excluded for s in (it.get('sources') or ()) if s.get('url')):
                continue
            sig = _event_signature(it)
            if any(events_overlap(sig, prev) for prev in shown_sigs):
                continue
            shown_sigs.append(sig)
            excluded.add(article_identity(it['id']))
            for s in (it.get('sources') or ()):
                if s.get('url'):
                    excluded.add(article_identity(s['url']))
            out.append(it)
            if len(out) >= limit:
                break
        return out

    if scope == 'digest':
        parts = ['# 📰 Günlük gündem']
        all_sources = []
        used_items = []

        # The prebuilt agenda is a cache path. A live, requested refresh uses
        # the separate publisher pipeline with its normal network budget.
        from .daily_digest import weather_for_digest
        meteo = weather_for_digest(data, cache, cached_only=True)
        parts.append('## 🌤️ Hava durumu\n\n' + (meteo.get('text') or meteo.get('status') or 'Hava tahmini alınamadı.'))
        for wsrc in (meteo.get('sources') or ()):
            all_sources.append(wsrc)

        # 2. All news categories + X Turkey trends
        story_num = 1
        cat_counts = {}
        for cat in ('turkey', 'world', 'x_trends', 'technology', 'economy', 'science', 'linux'):
            label = CATEGORY_LABELS[cat]
            if cat == 'x_trends':
                from .research_cache import X_TRENDS_MAX_AGE
                from .x_trends import format_x_trends_answer
                xt, _ = cache.get('x_trends', 'turkey', X_TRENDS_MAX_AGE)
                parts.append('## ' + label + '\n\n' + format_x_trends_answer(xt, limit=5, digest_section=True))
                continue
            cat_period = 'week' if cat in ('science', 'linux') else ('24h' if cat == 'world' else 'today')
            pool, _ = _load_category_pool(cache, cat, cat_period, now)
            if not pool and cat_period == 'today':
                pool, _ = _load_category_pool(cache, cat, '24h', now)
                if pool:
                    cat_period = '24h'
            chosen = _filter_unseen((pool or {}).get('items') or (), DIGEST_QUOTAS[cat])
            if not chosen:
                continue
            blocks, srcs = _render_entries(
                chosen, start_index=story_num, source_offset=len(all_sources),
                include_citations=bool(plan.get('_show_sources')),
            )
            story_num += len(chosen)
            all_sources.extend(srcs)
            used_items.extend(chosen)
            cat_counts[cat] = len(chosen)
            parts.append(f'## {label} ({_period_label(cat_period)})\n\n' + '\n\n'.join(blocks))

        if len(used_items) < 6:
            return None

        return {
            'text': '\n\n'.join(parts),
            'sources': all_sources,
            'items': used_items,
            'scope': scope,
            'period': period,
            'category_counts': cat_counts,
            'provider': 'Yerel hazır gündem deposu (RSS/Atom)',
            'cached': True,
        }

    # Single category agenda
    pool, age = _load_category_pool(cache, scope, period, now, calendar_week=calendar_week)
    fallback_note = ''
    if (not pool or (not is_followup and len(pool.get('items') or ()) < 3)) and period == 'today':
        # Never serve a sparse 1-item cached today pool without checking live RSS / 24h coverage.
        if not pool or len(pool.get('items') or ()) < 2:
            return None
        pool_24h, age_24h = _load_category_pool(cache, scope, '24h', now)
        if pool_24h and len(pool_24h.get('items') or ()) > len(pool.get('items') or ()):
            pool, age = pool_24h, age_24h
            fallback_note = 'Not: Bugüne ait kayıt sayısı sınırlı olduğu için son 24 saatteki gelişmelerle tamamlandı.'
    if not pool or not pool.get('items'):
        return None

    limit = CATEGORY_QUOTAS.get(scope, 6)
    chosen = _filter_unseen(pool['items'], limit)
    if not chosen:
        if is_followup:
            return {
                'text': 'Bu kategori ve zaman aralığında daha önce göstermediğim başka doğrulanmış gelişme kalmadı. Dilersen yeni güncellemeler için yenileme yapabilirim.',
                'sources': [],
                'items': [],
                'scope': scope,
                'period': period,
                'provider': 'Yerel hazır gündem deposu (RSS/Atom)',
                'cached': True,
                'exhausted': True,
            }
        return None

    show_cites = bool(plan.get('_show_sources'))
    blocks, all_sources = _render_entries(chosen, start_index=1, source_offset=0, include_citations=show_cites)
    header = f"## {CATEGORY_LABELS.get(scope, 'Gündem')} ({_period_label('24h' if fallback_note else period)})"
    parts = [header] + blocks
    if fallback_note:
        parts.append(fallback_note)
    return {
        'text': '\n\n'.join(parts),
        'sources': all_sources,
        'items': chosen,
        'scope': scope,
        'period': period,
        'provider': 'Yerel hazır gündem deposu (RSS/Atom)',
        'cached': True,
        'cache_age_seconds': round(age, 1),
    }

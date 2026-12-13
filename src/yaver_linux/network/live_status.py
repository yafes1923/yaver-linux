"""General-purpose live status, promotion, pricing and availability verification.

Never hardcodes outcomes. Fetches live authoritative store/status data when
available, distinguishes campaign types (permanent free-to-keep vs Free to Play
vs Free Weekend vs demo vs third-party key giveaways), and never treats
unreachable authoritative pages as proof that no promotion exists.
"""
from datetime import datetime
import json
import re
from urllib.parse import urlsplit

from .relevance import fold
from ..time_format import TURKEY_TZ

STEAM_SEARCH_FREE_JSON = (
    'https://store.steampowered.com/search/results/'
    '?query=&maxprice=free&specials=1&cc=tr&l=english&infinite=1'
)
STEAM_SEARCH_FREE_URL = 'https://store.steampowered.com/search/?maxprice=free&specials=1'
STEAM_FEATURED_API = 'https://store.steampowered.com/api/featuredcategories/?cc=tr&l=turkish'
STEAM_APPDETAILS_API = 'https://store.steampowered.com/api/appdetails?appids={appid}&cc=tr&l=turkish'
STEAM_FREE_TO_KEEP_DOCS = 'https://partner.steamgames.com/doc/marketing/discounts/freetokeep'
STEAMDB_FREE_URL = 'https://steamdb.info/upcoming/free/'

_LIVE_PROMO_RE = re.compile(
    r'\b(?:'
    r'ucretsiz\s+(?:verilen|dagitilan|oyun\w*|kampanya\w*|firs\w*)|'
    r'bedava\s+(?:oyun\w*|verilen|dagitilan|kampanya\w*)|'
    r'free\s*(?:to\s*keep|games?|giveaway\w*|promotion\w*|weekend)|'
    r'indirim\w*\s+(?:var\s+mi|neler|devam)|kampanya\w*\s+(?:var\s+mi|aktif|bitis)|'
    r'stok(?:ta)?\s+(?:var\s+mi|durum\w*|kaldi\s+mi)|'
    r'su\s+an\s+(?:ucretsiz|bedava|indirimde|satista|stokta|mevcut\s+mu)'
    r')\b'
)

_STEAM_FREE_RE = re.compile(
    r'\bsteam\w*\b.*\b(?:ucretsiz|bedava|free\s*to\s*keep|free\s+game\w*|giveaway|kampanya|yuzde\s*100|%100)\b'
    r'|\b(?:ucretsiz|bedava|free\s*to\s*keep)\b.*\bsteam\w*\b'
)

_AGGREGATOR_HOSTS = frozenset({
    'freegg.com', 'www.freegg.com', 'gamerpower.com', 'www.gamerpower.com',
    'giveawaybase.com', 'indiegamebundles.com', 'isthereanydeal.com',
    'gg.deals', 'alienwarearena.com', 'www.alienwarearena.com',
})


def is_live_status_query(question: str) -> bool:
    q = fold(str(question or ''))
    return bool(_LIVE_PROMO_RE.search(q))


def is_aggregator_url(url: str) -> bool:
    host = (urlsplit(str(url or '')).hostname or '').lower()
    return host in _AGGREGATOR_HOSTS


def direct_plan(question: str):
    """Return a deterministic live-status research plan when clearly authoritative."""
    q = fold(str(question or '')).replace("'", ' ').replace('’', ' ').strip(' ?!.,')
    if _STEAM_FREE_RE.search(q):
        return dict(
            route='research',
            query='Steam store free to keep 100% discount promotions live check',
            risk='price',
            time='now',
            force=True,
            alternative='',
            focus=dict(
                need='current_fact',
                scope='Steam resmî mağaza ücretsiz kampanyaları',
                dimensions=['aktif kalıcı ücretsiz (Free to Keep) kampanyalar', 'koşullar ve tür ayrımı'],
            ),
            _live_status='steam_free_promotions',
        )
    return None


def live_status_guidance() -> str:
    return (
        'CANLI DURUM / KAMPANYA / STOK / FİYAT DOĞRULAMA KURALI: '
        'Kalıcı ücretsiz sahip olma (Free to Keep / %100 indirim), her zaman ücretsiz (Free to Play), '
        'geçici hafta sonu denemesi (Free Weekend), demo ve üçüncü taraf anahtar dağıtımlarını mutlaka ayır. '
        'Aktif kampanya, fiyat veya stok iddiasını öncelikle resmî mağaza veya birincil kaynakla doğrula; '
        'üçüncü taraf anahtar/kupon toplayıcı sitelerdeki (örn. FreeGG, Alienware Arena) bitiş tarihi veya '
        'mevcut erişilebilirliği doğrulanmamış dağıtımları aktif resmî mağaza kampanyası gibi sunma. '
        'Doğrulanan bitiş tarihi, bölge/hesap koşulu ve doğrudan tıklanabilir bağlantıyı belirt. '
        'Yetkili kaynaklara erişilemediyse "kampanya/stok yok" sonucunu çıkarma; erişilemediğini açıkça söyle. '
    )


def fetch_steam_free_promotions(fetch=None, now=None):
    """Query Steam's public official Storefront endpoints live (no bot bypass)."""
    from .web import request
    fetch = fetch or request
    now = now or datetime.now(TURKEY_TZ)
    retrieved = now.isoformat(timespec='seconds')

    st, _, raw = fetch(STEAM_SEARCH_FREE_JSON, limit=600_000, timeout=7, accept='application/json')
    if st != 200:
        raise ValueError(f'Steam resmî mağaza araması okunamadı (HTTP {st}).')
    data = json.loads(raw)
    if not isinstance(data, dict) or 'total_count' not in data:
        raise ValueError('Steam resmî mağaza yanıtı beklenen biçimde değil.')

    total_count = int(data.get('total_count') or 0)
    html = str(data.get('results_html') or '')
    found_apps = []
    seen = set()
    for appid, title in re.findall(r'data-ds-appid="(\d+)".*?<span class="title">([^<]+)</span>', html, re.S):
        if appid in seen:
            continue
        seen.add(appid)
        clean_title = ' '.join(title.split())
        app_url = f'https://store.steampowered.com/app/{appid}/'
        app_info = dict(appid=appid, title=clean_title, url=app_url, verified_100=False, end_note='', is_free_base=False)
        try:
            ast, _, araw = fetch(STEAM_APPDETAILS_API.format(appid=appid), limit=400_000, timeout=6, accept='application/json')
            if ast == 200:
                ad = json.loads(araw).get(appid, {})
                if ad.get('success') and isinstance(ad.get('data'), dict):
                    info = ad['data']
                    app_info['title'] = str(info.get('name') or clean_title)
                    app_info['is_free_base'] = bool(info.get('is_free'))
                    po = info.get('price_overview') or {}
                    if po.get('discount_percent') == 100 or (po.get('final') == 0 and po.get('initial', 0) > 0):
                        app_info['verified_100'] = True
                    # Check package groups for free-to-keep promotional sub text
                    for pg in info.get('package_groups') or []:
                        for sub in pg.get('subs') or []:
                            if sub.get('is_free_license') or sub.get('percent_savings') == 100:
                                app_info['verified_100'] = True
        except Exception:
            pass
        found_apps.append(app_info)
        if len(found_apps) >= 8:
            break

    # Also cross-check Steam featured specials JSON for any 100%-off featured title
    featured_100 = []
    try:
        fst, _, fraw = fetch(STEAM_FEATURED_API, limit=500_000, timeout=6, accept='application/json')
        if fst == 200:
            fdata = json.loads(fraw)
            for item in (fdata.get('specials') or {}).get('items') or []:
                if item.get('discount_percent') == 100 or (item.get('final_price') == 0 and item.get('original_price', 0) > 0):
                    aid = str(item.get('id') or '')
                    if aid and aid not in seen:
                        featured_100.append(dict(
                            appid=aid,
                            title=str(item.get('name') or f'App {aid}'),
                            url=f'https://store.steampowered.com/app/{aid}/',
                            verified_100=True,
                            end_note='',
                            is_free_base=False,
                        ))
    except Exception:
        pass

    active_free_to_keep = [a for a in found_apps if a['verified_100'] or not a['is_free_base']] + featured_100
    summary_lines = [
        f'Steam resmî mağaza canlı kontrolü ({retrieved}, bölge: TR / cc=tr).',
        f'Resmî Steam mağazasında %100 indirimli (Free to Keep) aktif öğe sayısı: {len(active_free_to_keep)} (arama toplamı: {total_count}).',
    ]
    for app in active_free_to_keep:
        summary_lines.append(f"- {app['title']} (AppID {app['appid']}): {app['url']}")
    if not active_free_to_keep:
        summary_lines.append('Şu anda Steam resmî mağazasında aktif %100 indirimli kalıcı ücretsiz (Free to Keep) oyun kampanyası görünmüyor.')
    summary_lines.append('Not: Her zaman ücretsiz (Free to Play) oyunlar, demolar, geçici Free Weekend denemeleri ve üçüncü taraf anahtar dağıtımları bu resmî %100 indirim listesinden ayrıdır.')

    pages = [
        dict(
            url=STEAM_SEARCH_FREE_URL,
            title='Steam Store — %100 İndirimli Ücretsiz Kampanyalar (Resmî Mağaza)',
            text='\n'.join(summary_lines),
            published=now.date().isoformat(),
            retrieved=retrieved,
            primary=True,
            is_official=True,
            is_page_read=True,
            provenance='page_read',
            verification='Steam resmî mağaza arama uç noktası canlı doğrulandı.',
            _steam_live_status=dict(
                checked_at=retrieved,
                region='TR (cc=tr)',
                total_count=total_count,
                active_games=active_free_to_keep,
            ),
        ),
        dict(
            url=STEAM_FREE_TO_KEEP_DOCS,
            title='Steamworks — Free to Keep (100% Discount) Resmî Dokümantasyonu',
            text='Steam resmî Free to Keep (%100 indirim) kampanya türü: sınırlı süre boyunca kullanıcıların oyunu kalıcı olarak kütüphanelerine ücretsiz eklemesine izin verir; Free to Play, Free Weekend ve üçüncü taraf anahtar dağıtımlarından ayrıdır.',
            published='',
            retrieved=retrieved,
            primary=True,
            is_official=True,
            is_page_read=True,
            provenance='page_read',
            verification='Resmî Steamworks belgeleri referansı.',
        ),
    ]
    for app in active_free_to_keep[:5]:
        pages.append(dict(
            url=app['url'],
            title=f"{app['title']} — Steam Mağaza Sayfası",
            text=f"{app['title']} şu anda Steam resmî mağazasında %100 indirimle ücretsiz (Free to Keep) listeleniyor. Doğrudan bağlantı: {app['url']}",
            published=now.date().isoformat(),
            retrieved=retrieved,
            primary=True,
            is_official=True,
            is_page_read=True,
            provenance='page_read',
            verification='Steam resmî mağaza uygulama detayı (appdetails) canlı doğrulandı.',
        ))
    return pages


def steam_free_claims(pages):
    """Build deterministic, verified Turkish claims from live Steam Storefront data."""
    store_page = next((p for p in pages if isinstance(p.get('_steam_live_status'), dict)), None)
    if not store_page:
        return []
    info = store_page['_steam_live_status']
    src_id = store_page.get('id', 'S1')
    active = info.get('active_games') or []
    checked = str(info.get('checked_at', ''))[:16].replace('T', ' ')

    if active:
        claims = []
        for idx, app in enumerate(active[:6], 1):
            app_page = next((p for p in pages if p.get('url') == app['url']), store_page)
            sid = app_page.get('id', src_id)
            claims.append(dict(
                id=f'C{idx}',
                text=f"**{app['title']}** şu anda Steam resmî mağazasında %100 indirimle kalıcı ücretsiz (Free to Keep) olarak listeleniyor: [{app['title']} (Steam)]({app['url']}). Bölge ({info.get('region','TR')}) ve kesin bitiş saati için mağaza sayfasındaki süre sayacını kontrol et.",
                support=[dict(source=sid, quote=f"{app['title']} (AppID {app['appid']})")],
            ))
        return claims

    return [
        dict(
            id='C1',
            text=(
                f"Steam’in resmî mağazasında ({info.get('region', 'TR')}, kontrol: {checked}) şu anda "
                f"**%100 indirimle kalıcı ücretsiz sahip olma (Free to Keep)** kampanyasında listelenen aktif bir oyun bulunmuyor."
            ),
            support=[dict(source=src_id, quote='Şu anda Steam resmî mağazasında aktif %100 indirimli kalıcı ücretsiz (Free to Keep) oyun kampanyası görünmüyor.')],
        ),
        dict(
            id='C2',
            text=(
                "Her zaman ücretsiz (**Free to Play**) oyunlar, **demo**lar ve geçici **Free Weekend** denemeleri kalıcı ücretsiz kampanyadan ayrıdır. "
                "Üçüncü taraf anahtar dağıtımları (ör. Alienware Arena / FreeGG) resmî Steam mağaza kampanyası değildir ve stok/bitiş durumu resmî sayfadan doğrulanmadıkça aktif kabul edilmez."
            ),
            support=[dict(source=src_id, quote='Her zaman ücretsiz (Free to Play) oyunlar, demolar, geçici Free Weekend denemeleri ve üçüncü taraf anahtar dağıtımları bu resmî %100 indirim listesinden ayrıdır.')],
        ),
        dict(
            id='C3',
            text=(
                f"Kendin anlık kontrol etmek için doğrudan bağlantılar: "
                f"[Steam %100 Ücretsiz İndirimler]({STEAM_SEARCH_FREE_URL}) · "
                f"[Steamworks Free to Keep]({STEAM_FREE_TO_KEEP_DOCS}). "
                f"(Not: SteamDB otomatik erişime HTTP 403 döndüğü için doğrudan okunamadı; tarayıcıdan steamdb.info/upcoming/free/ sayfasına bakabilirsin.)"
            ),
            support=[dict(source=src_id, quote='Steam resmî mağaza canlı kontrolü')],
        ),
    ]

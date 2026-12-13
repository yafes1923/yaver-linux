"""Public market/reference data. Exact instrument, currency and data time are mandatory."""
from datetime import datetime,timezone,date,timedelta
from decimal import Decimal,InvalidOperation
import re
from zoneinfo import ZoneInfo
from ..time_format import format_local_date, format_local_datetime
from .services import get_json, last_cache_meta
from ..time_format import TURKEY_TZ

BIST_FAQ = 'https://borsaistanbul.com/en/faq/equity-market'
BIST_HOLIDAYS = 'https://borsaistanbul.com/en/official-holidays'
BIST_TZ = ZoneInfo('Europe/Istanbul')
_WEEKEND_RULE = 'Borsa İstanbul does not operate on weekends and on public holidays.'
_HOLIDAY_HEADER = re.compile(r'(?m)^\s*Date\s*\|\s*Official Holidays\s*\|\s*State[ \t]*$')
_HOLIDAY_ROW = re.compile(r'(?m)^[ \t]*(\d{1,2}(?:-\d{1,2})*) ([A-Za-z]+) (\d{4}),[^\n|]+\|([^\n|]+)\|([^\n|]+)$')


def _holiday_states(text, year):
    from .release_reference import _parse_en_date
    for table in _HOLIDAY_HEADER.split(text)[1:]:
        # Each year starts on 1 January. A malformed row in the requested
        # table makes the calendar inconclusive, even when today's row is absent.
        lines = [line.strip() for line in table.splitlines() if re.match(r'\s*\d', line) and '|' in line]
        if not lines or not re.match(rf'1 January {year},', lines[0]):
            continue
        days = {}
        for line in lines:
            row = _HOLIDAY_ROW.fullmatch(line)
            if not row or int(row[3]) != year:
                return None
            for day in row[1].split('-'):
                parsed = _parse_en_date(f'{day} {row[2]} {row[3]}')
                if not parsed or parsed in days:
                    return None
                days[parsed] = (row[4].strip(), row[5].strip(), line)
        return days
    return None


def bist_session(pages, now=None):
    """Return the Istanbul equity-market schedule, never a live quote."""
    now = (now or datetime.now(BIST_TZ)).astimezone(BIST_TZ)
    day = now.date()
    label = format_local_date(day.isoformat(), tz_name='Europe/Istanbul')
    records = {p['url']: p for p in pages if p.get('url') in (BIST_FAQ, BIST_HOLIDAYS)
               and not any(p.get(key) for key in ('partial_read', 'snippet_only', 'read_error',
                                                'from_llm_context', 'from_publisher_feed', 'live_read_failed'))}
    faq = records.get(BIST_FAQ, {})
    calendar = records.get(BIST_HOLIDAYS, {})
    ordinary_rule = _WEEKEND_RULE in faq.get('text', '')
    days = _holiday_states(calendar.get('text', ''), day.year)
    if days and day in days:
        _, state, row = days[day]
        if state == 'Closed':
            return 'closed', f'Borsa İstanbul, {label} günü resmî tatil nedeniyle işleme kapalı. Bugüne ait yeni bir kapanış yok.', [(calendar, row)]
        until = re.fullmatch(r'Until ((?:[01]\d|2[0-3]):[0-5]\d)', state)
        if until:
            return 'special', f'Borsa İstanbul’un takviminde {label} için kısaltılmış seans var. Pay Piyasası işlemleri Türkiye saatiyle {until[1]}’e kadar planlanmış.', [(calendar, row)]
        return None
    if day.weekday() >= 5 and ordinary_rule:
        weekday = 'Cumartesi' if day.weekday() == 5 else 'Pazar'
        return 'closed', f'Borsa İstanbul {label} {weekday} günü hafta sonu nedeniyle kapalı. Bugün işlem yapılmadığı için yeni bir kapanış değeri yok.', [(faq, _WEEKEND_RULE)]
    if ordinary_rule and days:
        return 'scheduled', f'Borsa İstanbul’un resmî takvimine göre {label} normal işlem günü. Bu bilgi seansın anlık durumunu veya kapanış değerini göstermez.', [(faq, _WEEKEND_RULE), (calendar, 'Official Holidays')]
    return None


def distinct_market_claims(claims, events, pages, *, closed=False):
    """One development per event identity or story, even with several details."""
    by_id = {page['id']: page.get('market_story', page.get('url', '')) for page in pages}
    seen_events, seen_stories = set(), set()
    distinct = []
    for claim in claims:
        if closed:
            from .relevance import fold
            text=fold(claim['text'])
            if re.search(r'\b(?:bist\s*100|endeks\w*)\b',text) and re.search(
                    r'kapan\w*|yuksel\w*|gerile\w*|dus\w*|puan\w*|yuzde|%',text):
                continue
        event = events.get(claim['id'], {}).get('key', '')
        stories = {by_id.get(support['source']) for support in claim['support']} - {'', None}
        if (event and event in seen_events) or stories & seen_stories:
            continue
        distinct.append(claim)
        if event:
            seen_events.add(event)
        seen_stories.update(stories)
    return distinct


def _cache_info(fetch):
    return dict(last_cache_meta()) if fetch is get_json else {'cached': False, 'cache_age_seconds': 0.0}


def number(value):
    try:
        result=Decimal(str(value))
        if not result.is_finite() or result<=0: raise InvalidOperation
        return format(result,'f')
    except (InvalidOperation,TypeError,ValueError): raise ValueError('Sayısal veri geçersiz; fiyat uydurulmadı.') from None


def crypto(product,fetch=get_json,now=None):
    if product not in ('BTC-USD','ETH-USD','BTC-EUR','ETH-EUR'):
        raise ValueError('Bu doğrudan veri kaynağında istenen kripto/para çifti desteklenmiyor; sayı üretilmedi.')
    now=now or datetime.now(timezone.utc)
    data=fetch('api.exchange.coinbase.com','/products/'+product+'/ticker',{})
    cache_meta=_cache_info(fetch)
    try:
        stamp=datetime.fromisoformat(data['time'].replace('Z','+00:00'))
        if stamp.tzinfo is None or stamp>now.replace(microsecond=0)+timedelta(seconds=60): raise ValueError
    except (KeyError,TypeError,ValueError): raise ValueError('Kripto verisinin gerçek işlem zamanı doğrulanamadı; sayı gösterilmedi.') from None
    price=number(data.get('price'));base,currency=product.split('-')
    stale=(now-stamp).total_seconds()>900
    text=f'{base}: {price} {currency} · Coinbase Exchange son işlem fiyatı.\nVeri zamanı: {format_local_datetime(stamp)} (TSİ).'
    text+='\nVeri eski; canlı fiyat olarak kullanılamaz.' if stale else '\nBu borsanın son işlemidir; alış/satış garantisi değildir.'
    retrieved=now.isoformat(timespec='seconds')
    text+='\nErişim zamanı: '+format_local_datetime(now)+' (TSİ)'
    return {'text':text,'spoken_text':(('Güncel fiyat doğrulanamadı; veri eski.' if stale else ('Bitcoin' if base=='BTC' else 'Ethereum')+' '+price+' '+('Amerikan doları' if currency=='USD' else 'avro')+'. Kaynak Coinbase Exchange.')),'sources':[{'title':'Coinbase Exchange '+product,'url':'https://api.exchange.coinbase.com/products/'+product+'/ticker',
             'published':'','data_time':stamp.isoformat(),'retrieved':retrieved,'verification':'İşlem zamanı API’den alındı; yayın tarihi değildir.'}],
            'provider':'Coinbase Exchange','value':price,'currency':currency,'data_time':stamp.isoformat(),'stale':stale,**cache_meta}


def exchange(pair,fetch=get_json,now=None):
    currencies=('USD','EUR','TRY','GBP','CHF','JPY')
    try:base,quote=pair.split('-')
    except ValueError: raise ValueError('Döviz çifti geçersiz.') from None
    if base not in currencies or quote not in currencies or base==quote: raise ValueError('Döviz çifti desteklenmiyor.')
    now=now or datetime.now(timezone.utc)
    data=fetch('api.frankfurter.dev',f'/v2/rate/{base.lower()}/{quote.lower()}',{})
    cache_meta=_cache_info(fetch)
    try:
        stamp=date.fromisoformat(data['date'])
        if stamp>now.date() or data['base'].upper()!=base or data['quote'].upper()!=quote: raise ValueError
    except (KeyError,ValueError,TypeError): raise ValueError('Döviz verisinin tarihi/para birimi doğrulanamadı; sayı gösterilmedi.') from None
    rate=number(data.get('rate'));stale=(now.date()-stamp).days>7
    retrieved=now.astimezone(TURKEY_TZ).isoformat(timespec='seconds')
    text=f'1 {base} = {rate} {quote}.\nReferans (orta) kur tarihi: {stamp.isoformat()}. Günlük referans verisidir; anlık piyasa/alış-satış kuru değildir.'
    if stale:text+='\nVeri eski; güncel kabul edilmedi.'
    text+='\nKaynak: Frankfurter · Erişim: '+retrieved
    return {'text':text,'spoken_text':('Güncel kur doğrulanamadı; veri eski.' if stale else 'Bir '+base+', '+rate+' '+quote+'. Bu günlük referans kurudur. Kaynak Frankfurter.'),'sources':[{'title':'Frankfurter '+pair,'url':f'https://api.frankfurter.dev/v2/rate/{base.lower()}/{quote.lower()}',
             'published':'','data_time':stamp.isoformat(),'retrieved':retrieved,'verification':'Günlük referans veri tarihi; haber yayın tarihi değildir.'}],
            'provider':'Frankfurter','value':rate,'currency':quote,'data_time':stamp.isoformat(),'stale':stale,**cache_meta}


def gold_gram_spot(fetch=get_json,now=None):
    """Estimate 24K spot-equivalent TRY/gram from live XAU/USD and daily USD/TRY.

    This is deliberately not described as a Turkish jeweller's buy/sell quote.
    The two inputs have different timestamps and neither is hidden.
    """
    now=now or datetime.now(timezone.utc)
    data=fetch('api.gold-api.com','/price/XAU',{})
    spot_cache=_cache_info(fetch)
    try:
        if data.get('symbol')!='XAU':raise ValueError
        stamp=datetime.fromisoformat(str(data['updatedAt']).replace('Z','+00:00'))
        if stamp.tzinfo is None or stamp>now+timedelta(seconds=60):raise ValueError
    except (KeyError,TypeError,ValueError):
        raise ValueError('Altın spot verisinin sembolü/zamanı doğrulanamadı; fiyat gösterilmedi.') from None
    usd_oz=Decimal(number(data.get('price')))
    fx=exchange('USD-TRY',fetch,now)
    # Troy ounce = 31.1034768 grams. Keep enough precision before display.
    try: rate=Decimal(fx['value']); grams=usd_oz*rate/Decimal('31.1034768')
    except (InvalidOperation,KeyError,TypeError):raise ValueError('Altın TRY/gram dönüşümü doğrulanamadı.') from None
    stale=(now-stamp).total_seconds()>180
    value=format(grams.quantize(Decimal('0.01')),'f')
    retrieved=now.astimezone(TURKEY_TZ).isoformat(timespec='seconds')
    text=(f'Tahmini 24 ayar spot karşılığı: {value} TL/gram. Bu, Türkiye’deki kuyumcu satış/alış fiyatı değildir.\n'
          f'Altın spot verisi: {usd_oz} USD/troy ons, {format_local_datetime(stamp)} (TSİ).\n'
          f'USD/TRY günlük referans kuru: {fx["value"]}, tarih {fx["data_time"]}.\nErişim zamanı: {format_local_datetime(now)} (TSİ).')
    if stale:text+='\nAltın spot verisi eski; güncel fiyat olarak değerlendirilmemeli.'
    sources=[{'title':'Gold API XAU spot','url':'https://gold-api.com/price/XAU','data_time':stamp.isoformat(),'retrieved':retrieved,
              'verification':'USD/troy ons spot kotasyonu; sağlayıcı zamanı kullanıldı; perakende fiyatı değildir.'},
             dict(fx['sources'][0],verification='Frankfurter günlük USD/TRY referans kuru; spot verisinden farklı zaman ölçeği.')]
    both_cached=bool(spot_cache['cached'] and fx.get('cached'))
    return {'text':text,'spoken_text':('Güncel altın fiyatı doğrulanamadı.' if stale else f'Tahmini spot karşılığı gram altın {value} Türk lirası; kuyumcu fiyatı değildir.'),
            'sources':sources,'provider':'Gold API + Frankfurter','value':value,'currency':'TRY/gram','data_time':stamp.isoformat(),
            'fx_data_time':fx['data_time'],'stale':stale,'cached':both_cached,
            'cache_age_seconds':max(spot_cache['cache_age_seconds'],fx.get('cache_age_seconds',0.0)) if both_cached else 0.0}

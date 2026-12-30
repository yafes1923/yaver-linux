from collections import OrderedDict
import copy
import http.client
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
import unicodedata
from datetime import datetime, date, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, quote
from .ssrf import is_blocked_metadata_host, is_blocked_non_global_ip, parse_ip_any_form
from ..time_format import TURKEY_TZ

ALLOWED_HOSTS = frozenset({
    'geocoding-api.open-meteo.com',
    'api.open-meteo.com',
    'api.met.no',
    'tr.wikipedia.org',
    'api.exchange.coinbase.com',
    'api.frankfurter.dev',
    'api.gold-api.com',
})
USER_AGENT = 'YaverLinux/0.4 (https://github.com/yaver-linux/yaver-linux)'
_CACHE: OrderedDict[tuple[str, str, str], tuple[float, object]] = OrderedDict()
_CACHE_LOCK = threading.Lock()
_LAST_META = threading.local()


def last_cache_meta():
    return getattr(_LAST_META, 'value', {'cached': False, 'cache_age_seconds': 0.0})


def _cache_ttl(host, path):
    if host == 'api.exchange.coinbase.com':
        return 5
    if host == 'api.gold-api.com':
        return 30
    if host == 'api.frankfurter.dev':
        return 300
    if host == 'geocoding-api.open-meteo.com':
        return 86400
    if host == 'api.open-meteo.com':
        return 300
    return 0


class PinnedHTTPS(http.client.HTTPSConnection):
    MAX_CONNECT_IPS = 4

    def connect(self):
        if is_blocked_metadata_host(self.host):
            raise ValueError('Sağlayıcı adresi güvenli bir genel ağ adresine çözümlenmedi.')
        addresses = socket.getaddrinfo(self.host, 443, type=socket.SOCK_STREAM)
        if not addresses:
            raise ValueError('Sağlayıcı adresi güvenli bir genel ağ adresine çözümlenmedi.')
        valid_ips: list[str] = []
        for item in addresses:
            ip_str = item[4][0]
            ip_obj, _ = parse_ip_any_form(ip_str)
            if ip_obj is None or is_blocked_non_global_ip(ip_obj):
                raise ValueError('Sağlayıcı adresi güvenli bir genel ağ adresine çözümlenmedi.')
            if ip_str not in valid_ips:
                valid_ips.append(ip_str)
        # Pin validated IP(s), trying sequentially on connect/TLS OSError while verifying TLS hostname.
        last_exc: OSError | None = None
        for ip_str in valid_ips[:self.MAX_CONNECT_IPS]:
            raw_sock = None
            try:
                raw_sock = socket.create_connection((ip_str, 443), timeout=self.timeout)
                self.sock = self._context.wrap_socket(raw_sock, server_hostname=self.host)
                return
            except OSError as exc:
                last_exc = exc
                if raw_sock is not None:
                    try:
                        raw_sock.close()
                    except OSError:
                        pass
                self.sock = None
        assert last_exc is not None
        raise last_exc


def _remaining_timeout(timeout_s: float, deadline: float | None) -> float:
    base = max(0.5, float(timeout_s or 8.0))
    if deadline is None:
        return base
    rem = float(deadline) - time.monotonic()
    if rem <= 0:
        raise TimeoutError('Ağ isteği süre sınırını aştı.')
    return min(base, rem)


def _apply_deadline(connection, timeout_s: float, deadline: float | None) -> None:
    if deadline is None:
        return
    rem = _remaining_timeout(timeout_s, deadline)
    sock = getattr(connection, 'sock', None)
    if sock is not None and hasattr(sock, 'settimeout'):
        sock.settimeout(rem)


def get_json_with_headers(host, path, params, extra_headers=None, *, timeout_s: float = 8.0, deadline: float | None = None):
    """Fetch JSON over SSRF-pinned HTTPS with conditional-request support (If-Modified-Since / 304)."""
    if host not in ALLOWED_HOSTS or not path.startswith('/') or path.startswith('//'):
        raise ValueError('İzin verilmeyen ağ hedefi.')
    eff_timeout = _remaining_timeout(timeout_s, deadline)
    connection = PinnedHTTPS(host, timeout=eff_timeout, context=ssl.create_default_context())
    try:
        query = urlencode(params)
        headers = {'User-Agent': USER_AGENT, 'Accept': 'application/json'}
        if extra_headers:
            for k, v in extra_headers.items():
                if v:
                    headers[str(k)] = str(v)
        _apply_deadline(connection, timeout_s, deadline)
        connection.request('GET', path + (('?' + query) if query else ''), headers=headers)
        _apply_deadline(connection, timeout_s, deadline)
        response = connection.getresponse()
        _apply_deadline(connection, timeout_s, deadline)
        resp_headers = {k.lower(): v for k, v in response.getheaders()}
        if response.status == 304:
            response.read(1024)
            return 304, None, resp_headers
        if response.status != 200:
            raise ValueError(f'Sağlayıcı isteği tamamlamadı (HTTP {response.status}).')
        raw = response.read(1_000_001)
        if len(raw) > 1_000_000:
            raise ValueError('Ağ yanıtı boyut sınırını aştı.')
        return 200, json.loads(raw), resp_headers
    finally:
        connection.close()


def get_json(host, path, params, *, timeout_s: float = 8.0, deadline: float | None = None):
    if host not in ALLOWED_HOSTS or not path.startswith('/') or path.startswith('//'):
        raise ValueError('İzin verilmeyen ağ hedefi.')
    cache_key = (host, path, urlencode(params))
    ttl = _cache_ttl(host, path)
    now = time.monotonic()
    _LAST_META.value = {'cached': False, 'cache_age_seconds': 0.0}
    if ttl:
        with _CACHE_LOCK:
            cached = _CACHE.get(cache_key)
            if cached and now - cached[0] < ttl:
                _CACHE.move_to_end(cache_key)
                _LAST_META.value = {'cached': True, 'cache_age_seconds': round(now - cached[0], 2)}
                return copy.deepcopy(cached[1])
            _CACHE.pop(cache_key, None)
    _, data, _ = get_json_with_headers(host, path, params, timeout_s=timeout_s, deadline=deadline)
    if ttl:
        with _CACHE_LOCK:
            _CACHE[cache_key] = (time.monotonic(), copy.deepcopy(data))
            _CACHE.move_to_end(cache_key)
            while len(_CACHE) > 256:
                _CACHE.popitem(last=False)
    return data


def locate(query, fetch=get_json):
    query = query.strip()
    if not 2 <= len(query) <= 120:
        raise ValueError('Yer adı 2–120 karakter olmalı.')
    data = fetch('geocoding-api.open-meteo.com', '/v1/search', {'name': query, 'count': 8, 'language': 'tr', 'format': 'json'})
    places = [
        {
            'id': str(x['id']),
            'name': ', '.join(str(x[k]) for k in ('name', 'admin1', 'country') if x.get(k)),
            'latitude': x['latitude'],
            'longitude': x['longitude'],
        }
        for x in data.get('results', [])
    ]

    def normalized(value):
        value = value.casefold().replace('ı', 'i')
        return ''.join(c for c in unicodedata.normalize('NFKD', value) if not unicodedata.combining(c)).strip()

    exact = [place for place, raw in zip(places, data.get('results', [])) if normalized(str(raw.get('name', ''))) == normalized(query)]
    # Prefer a uniquely exact settlement (e.g. Erzurum municipality) over
    # airport/region records returned alongside it by the geocoder.
    return exact if len(exact) == 1 else places


WEATHER_CODES = {
    0: 'Açık',
    1: 'Çoğunlukla açık',
    2: 'Parçalı bulutlu',
    3: 'Kapalı',
    45: 'Sisli',
    48: 'Kırağılı sis',
    51: 'Hafif çisenti',
    53: 'Çisenti',
    55: 'Yoğun çisenti',
    56: 'Hafif donan çisenti',
    57: 'Yoğun donan çisenti',
    61: 'Hafif yağmur',
    63: 'Yağmur',
    65: 'Kuvvetli yağmur',
    66: 'Hafif donan yağmur',
    67: 'Kuvvetli donan yağmur',
    71: 'Hafif kar yağışı',
    73: 'Kar yağışı',
    75: 'Yoğun kar yağışı',
    77: 'Kar taneleri',
    80: 'Hafif sağanak',
    81: 'Sağanak',
    82: 'Kuvvetli sağanak',
    85: 'Hafif kar sağanağı',
    86: 'Yoğun kar sağanağı',
    95: 'Gök gürültülü fırtına',
    96: 'Hafif dolu ile gök gürültülü fırtına',
    99: 'Kuvvetli dolu ile gök gürültülü fırtına',
}

_SNOW_CODES = frozenset({71, 73, 75, 77, 85, 86})
_RAIN_CODES = frozenset({51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99})


def weather_icon_for_code(code) -> str:
    if code is None:
        return '🌤️'
    c = int(code)
    if c == 0:
        return '☀️'
    if c == 1:
        return '🌤️'
    if c == 2:
        return '⛅'
    if c == 3:
        return '☁️'
    if c in (45, 48):
        return '🌫️'
    if c in (51, 53, 55, 56, 57):
        return '🌦️'
    if c in (61, 63, 65, 66, 67, 80, 81, 82):
        return '🌧️'
    if c in (71, 73, 75, 77, 85, 86):
        return '❄️'
    if c in (95, 96, 99):
        return '⛈️'
    return '🌤️'


def _met_symbol_to_code(symbol: str) -> int:
    s = str(symbol or '').lower()
    if 'thunder' in s:
        return 95
    if 'heavysnow' in s:
        return 75
    if 'snowshowers' in s or 'sleetshowers' in s:
        return 85
    if 'lightsnow' in s or 'lightsleet' in s:
        return 71
    if 'snow' in s or 'sleet' in s:
        return 73
    if 'heavyrain' in s:
        return 65
    if 'rainshowers' in s:
        return 80
    if 'lightrain' in s:
        return 61
    if 'rain' in s:
        return 63
    if 'fog' in s:
        return 45
    if 'clearsky' in s:
        return 0
    if 'fair' in s:
        return 1
    if 'partlycloudy' in s:
        return 2
    if 'cloudy' in s:
        return 3
    return 2


def format_short_location(name):
    """Shorten redundant geocoder names: 'Palandöken, Erzurum, Türkiye Cumhuriyeti' -> 'Palandöken, Erzurum'."""
    parts = [p.strip() for p in str(name or '').split(',') if p.strip()]
    if not parts:
        return ''
    dedup = []
    for p in parts:
        if not dedup or p.casefold() != dedup[-1].casefold():
            dedup.append(p)
    if len(dedup) >= 3:
        dedup = dedup[:2]
    elif len(dedup) == 2 and dedup[1].casefold() in ('türkiye cumhuriyeti', 'türkiye', 'turkey'):
        dedup = dedup[:1]
    return ', '.join(dedup)


def _tr_num(val, decimals=1):
    if val is None:
        return ''
    if isinstance(val, int):
        return str(val)
    num = float(val)
    if abs(num) < 0.05:
        num = 0.0
    if decimals == 0:
        return str(round(num))
    return f'{num:.{decimals}f}'.replace('.', ',')


def format_temp_range(tmin, tmax) -> str:
    """Format daily min/max temperatures unambiguously (especially when values are negative)."""
    if tmin is not None and tmax is not None:
        lo, hi = float(tmin), float(tmax)
        if lo < 0 or hi < 0:
            return f'{_tr_num(tmin, 1)} °C / {_tr_num(tmax, 1)} °C'
        return f'{_tr_num(tmin, 1)}–{_tr_num(tmax, 1)}°C'
    if tmax is not None:
        return f'{_tr_num(tmax, 1)}°C'
    return 'Ölçüm yok'


def _parse_http_expires(expires_hdr: str, fallback_seconds: int = 1800) -> float:
    if expires_hdr:
        try:
            dt = parsedate_to_datetime(expires_hdr)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=TURKEY_TZ)
            return max(time.time() + 60, dt.timestamp())
        except (ValueError, TypeError):
            pass
    return time.time() + fallback_seconds


def met_norway_forecast(place, days=7, *, fetch_headers=get_json_with_headers, cache=None, now=None):
    """Fallback weather provider: MET Norway Locationforecast 2.0 (CC BY 4.0, Expires/If-Modified-Since compliant)."""
    lat = round(float(place['latitude']), 2)
    lon = round(float(place['longitude']), 2)
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError('Konum koordinatları geçersiz.')
    cache_key = f'met:{lat:.2f}:{lon:.2f}'
    now_ts = time.time()
    stored = None
    if cache is not None and getattr(cache, 'usable', False):
        stored, _ = cache.get('weather_met', cache_key, max_age=24 * 3600)
        if isinstance(stored, dict) and stored.get('data') and float(stored.get('expires_ts') or 0) > now_ts:
            raw_data = stored['data']
            return _normalize_met_payload(raw_data, place, days=days, now=now, cached=True)

    extra = {}
    if isinstance(stored, dict) and stored.get('last_modified'):
        extra['If-Modified-Since'] = stored['last_modified']

    status, payload, resp_headers = fetch_headers(
        'api.met.no',
        '/weatherapi/locationforecast/2.0/compact',
        {'lat': f'{lat:.2f}', 'lon': f'{lon:.2f}'},
        extra_headers=extra,
    )
    expires_ts = _parse_http_expires(resp_headers.get('expires', ''), fallback_seconds=3600)
    last_mod = resp_headers.get('last-modified', '') or (stored.get('last_modified', '') if isinstance(stored, dict) else '')
    if status == 304 and isinstance(stored, dict) and stored.get('data'):
        raw_data = stored['data']
    elif isinstance(payload, dict):
        raw_data = payload
    else:
        raise ValueError('MET Norway geçerli tahmin verisi döndürmedi.')

    if cache is not None and getattr(cache, 'usable', False):
        cache.put('weather_met', cache_key, {
            'data': raw_data,
            'expires_ts': expires_ts,
            'last_modified': last_mod,
        })
    return _normalize_met_payload(raw_data, place, days=days, now=now, cached=False)


def _normalize_met_payload(raw_data: dict, place: dict, *, days: int = 7, now=None, cached: bool = False) -> dict:
    series = ((raw_data or {}).get('properties') or {}).get('timeseries') or []
    if not series:
        raise ValueError('MET Norway bu konum için zaman serisi döndürmedi.')

    first = series[0]
    first_inst = ((first.get('data') or {}).get('instant') or {}).get('details') or {}
    first_next = ((first.get('data') or {}).get('next_1_hours') or (first.get('data') or {}).get('next_6_hours') or {})
    first_sym = ((first_next.get('summary') or {}).get('symbol_code') or '')
    cur_code = _met_symbol_to_code(first_sym)
    cur_wind_ms = first_inst.get('wind_speed')
    current = {
        'temperature_2m': first_inst.get('air_temperature'),
        'apparent_temperature': None,
        'relative_humidity_2m': first_inst.get('relative_humidity'),
        'weather_code': cur_code,
        'wind_speed_10m': round(float(cur_wind_ms) * 3.6, 1) if cur_wind_ms is not None else None,
    }

    by_day: dict[str, dict] = {}
    for entry in series:
        t_raw = str(entry.get('time') or '')
        try:
            dt = datetime.fromisoformat(t_raw.replace('Z', '+00:00')).astimezone(TURKEY_TZ)
        except ValueError:
            continue
        day_key = dt.date().isoformat()
        bucket = by_day.setdefault(day_key, {
            'temps': [], 'winds': [], 'codes': [], 'precip_mm': 0.0, 'probs': [], 'snow_flag': False,
        })
        inst = ((entry.get('data') or {}).get('instant') or {}).get('details') or {}
        if inst.get('air_temperature') is not None:
            bucket['temps'].append(float(inst['air_temperature']))
        if inst.get('wind_speed') is not None:
            bucket['winds'].append(float(inst['wind_speed']) * 3.6)
        step = (entry.get('data') or {}).get('next_6_hours') or (entry.get('data') or {}).get('next_1_hours') or {}
        sym = ((step.get('summary') or {}).get('symbol_code') or '')
        if sym:
            c = _met_symbol_to_code(sym)
            bucket['codes'].append(c)
            if c in _SNOW_CODES:
                bucket['snow_flag'] = True
        det = step.get('details') or {}
        if det.get('precipitation_amount') is not None:
            bucket['precip_mm'] += float(det['precipitation_amount'])
        if det.get('probability_of_precipitation') is not None:
            bucket['probs'].append(float(det['probability_of_precipitation']))

    dates = sorted(by_day.keys())[:min(16, max(1, int(days)))]
    daily = {
        'time': dates,
        'temperature_2m_min': [round(min(by_day[d]['temps']), 1) if by_day[d]['temps'] else None for d in dates],
        'temperature_2m_max': [round(max(by_day[d]['temps']), 1) if by_day[d]['temps'] else None for d in dates],
        'weather_code': [
            (73 if by_day[d]['snow_flag'] else (max(set(by_day[d]['codes']), key=by_day[d]['codes'].count) if by_day[d]['codes'] else 2))
            for d in dates
        ],
        'precipitation_probability_max': [
            (round(max(by_day[d]['probs'])) if by_day[d]['probs'] else (65 if by_day[d]['precip_mm'] >= 1.0 else (30 if by_day[d]['precip_mm'] > 0 else 5)))
            for d in dates
        ],
        'wind_speed_10m_max': [round(max(by_day[d]['winds']), 1) if by_day[d]['winds'] else None for d in dates],
        'snowfall_sum': [round(by_day[d]['precip_mm'], 1) if by_day[d]['snow_flag'] else 0.0 for d in dates],
        'precipitation_sum': [round(by_day[d]['precip_mm'], 1) for d in dates],
    }
    return {
        'current': current,
        'daily': daily,
        'provider': 'MET Norway',
        'provider_url': 'https://api.met.no/weatherapi/locationforecast/2.0/documentation',
        'provider_license': 'CC BY 4.0',
        'cache_hit': cached,
    }


def _build_weather_direct_answer(
    *,
    short_name: str,
    current_line: str,
    current: dict,
    selected_cards: list[dict],
    question: str = '',
    horizon_label: str = '',
) -> tuple[str, str]:
    """Answer the user's actual weather question directly in 1–2 crisp Turkish sentences (prose + spoken)."""
    from .relevance import fold
    q = fold(question or '')
    loc_prefix = f'{short_name} için ' if short_name else ''
    loc_in = f"{short_name}'da " if short_name else ''

    # 1. Snow-specific question ("bu hafta kar yağacak mı", "yarın kar var mı")
    if re.search(r'\bkar\b', q):
        snow_days = [c for c in selected_cards if c.get('isSnow') or float(c.get('snowfallCm') or 0) > 0]
        scope_txt = horizon_label.lower() if horizon_label else 'bu dönemde'
        if snow_days:
            day_bits = []
            for c in snow_days[:5]:
                p_txt = f" (%{c['precipProb']})" if c.get('precipProb') is not None else ''
                cm_txt = f" · {_tr_num(c['snowfallCm'], 1)} cm" if float(c.get('snowfallCm') or 0) >= 0.2 else ''
                day_bits.append(f"{c['day']}{p_txt}{cm_txt}")
            ans = f"Evet, {loc_in}{scope_txt} {len(snow_days)} gün kar yağışı bekleniyor: {', '.join(day_bits)}."
            if current_line:
                ans += f" {current_line}."
            return ans, ans
        ans = f"Hayır, {loc_in}{scope_txt} kar yağışı beklenmiyor."
        if current_line:
            ans += f" {current_line}."
        return ans, ans

    # 2. Rain / precipitation question
    if re.search(r'\b(?:yagmur|yagis|saganak)\b', q):
        wet_days = [c for c in selected_cards if c.get('isRain') or c.get('isSnow') or (c.get('precipProb') is not None and int(c['precipProb']) >= 35)]
        scope_txt = horizon_label.lower() if horizon_label else 'bu dönemde'
        if wet_days:
            day_bits = [f"{c['day']} (%{c['precipProb']})" if c.get('precipProb') is not None else c['day'] for c in wet_days[:5]]
            ans = f"Evet, {loc_in}{scope_txt} yağış bekleniyor: {', '.join(day_bits)}."
            return ans, ans
        ans = f"Hayır, {loc_in}{scope_txt} belirgin bir yağış beklenmiyor."
        return ans, ans

    # 3. Tomorrow-specific question
    if re.search(r'\byarin\b', q) and len(selected_cards) >= 2:
        tom = selected_cards[1]
        ans = f"{loc_prefix}{tom['summary']}"
        return ans, ans

    # 4. Current temperature / cold-warm question
    if current_line and (len(selected_cards) == 1 or re.search(r'\b(?:kac derece|disarida|disarda|su an|simdi|soguk mu|sicak mi)\b', q)):
        ans = f"{loc_prefix}{current_line}. {selected_cards[0]['summary']}"
        return ans, ans

    # 5. Multi-day general summary
    if len(selected_cards) > 1:
        mins = [c['tempMin'] for c in selected_cards if c.get('tempMin') is not None]
        maxs = [c['tempMax'] for c in selected_cards if c.get('tempMax') is not None]
        snow_cnt = sum(1 for c in selected_cards if c.get('isSnow'))
        scope_txt = horizon_label or f'Önümüzdeki {len(selected_cards)} gün'
        bits = [f"{loc_prefix}{scope_txt.lower()}"]
        if mins and maxs:
            bits[0] += f" sıcaklıklar {format_temp_range(min(mins), max(maxs))} aralığında"
        if snow_cnt:
            bits.append(f"{snow_cnt} gün kar yağışı bekleniyor")
        lead = ', '.join(bits) + '.'
        if current_line:
            lead = f"{current_line}. {lead}"
        return lead, lead

    spoken = (loc_prefix + ((current_line + '. ') if current_line else '') + selected_cards[0]['summary']).strip()
    return '', spoken


def build_weather_presentation(
    *,
    place: dict,
    current: dict,
    all_cards: list[dict],
    requested: int,
    provider: str = 'Open-Meteo',
    provider_url: str = 'https://open-meteo.com/en/docs',
    provider_license: str = 'CC BY 4.0',
    calendar_week: bool = False,
    weekend_only: bool = False,
    question: str = '',
    cache_hit: bool = False,
    now=None,
) -> dict:
    """Slice calendar-week / weekend / N-day horizon and build clean prose + `jarvis-weather` card."""
    now_dt = (now or datetime.now(TURKEY_TZ)).astimezone(TURKEY_TZ)
    today = now_dt.date()

    horizon_label = ''
    selected = list(all_cards)
    if weekend_only:
        weekend_cards = []
        for c in all_cards:
            try:
                st = date.fromisoformat(c['date'])
                if st.weekday() in (5, 6) and (st - today).days <= 7:
                    weekend_cards.append(c)
            except (ValueError, TypeError):
                continue
        if weekend_cards:
            selected = weekend_cards
        horizon_label = 'Bu hafta sonu'
    elif calendar_week:
        sunday = today + timedelta(days=6 - today.weekday())
        week_cards = []
        for c in all_cards:
            try:
                st = date.fromisoformat(c['date'])
                if today <= st <= sunday:
                    week_cards.append(c)
            except (ValueError, TypeError):
                continue
        if week_cards:
            selected = week_cards
        horizon_label = f"Bu hafta ({today.strftime('%d.%m')}–{sunday.strftime('%d.%m')})"
    else:
        selected = all_cards[:min(requested, len(all_cards))]
        if len(selected) == 7:
            horizon_label = 'Önümüzdeki 7 gün'
        elif len(selected) > 1:
            horizon_label = f'Önümüzdeki {len(selected)} gün'
        else:
            horizon_label = 'Bugün'

    if not selected:
        raise ValueError('Sağlayıcı bu konum için tahmin döndürmedi.')

    current_line = ''
    cur_temp = current.get('temperature_2m') if isinstance(current, dict) else None
    cur_app = current.get('apparent_temperature') if isinstance(current, dict) else None
    cur_code = current.get('weather_code') if isinstance(current, dict) else None
    cur_wind = current.get('wind_speed_10m') if isinstance(current, dict) else None
    cur_hum = current.get('relative_humidity_2m') if isinstance(current, dict) else None
    cur_cond = WEATHER_CODES.get(cur_code, '') if cur_code is not None else ''
    if cur_temp is not None:
        seg = f'Şu an: {_tr_num(cur_temp, 1)} °C'
        if cur_app is not None:
            seg += f' (hissedilen {_tr_num(cur_app, 1)} °C)'
        if cur_cond:
            seg += f', {cur_cond.lower()}'
        if cur_wind is not None:
            seg += f' · Rüzgâr {_tr_num(cur_wind, 0)} km/sa'
        current_line = seg

    short_name = format_short_location(place.get('name', ''))
    direct_lead, spoken = _build_weather_direct_answer(
        short_name=short_name,
        current_line=current_line,
        current=current or {},
        selected_cards=selected,
        question=question,
        horizon_label=horizon_label,
    )

    # Structured weather card payload for QML WeatherCard.qml
    card_payload = {
        'location': short_name or 'Konum',
        'horizon': horizon_label,
        'provider': provider,
        'cached': bool(cache_hit),
        'current': {
            'temp': f'{_tr_num(cur_temp, 1)} °C' if cur_temp is not None else '',
            'feelsLike': f'{_tr_num(cur_app, 1)} °C' if cur_app is not None else '',
            'condition': cur_cond,
            'icon': weather_icon_for_code(cur_code),
            'wind': f'{_tr_num(cur_wind, 0)} km/sa' if cur_wind is not None else '',
            'humidity': f'%{round(float(cur_hum))}' if cur_hum is not None else '',
        } if cur_temp is not None else {},
        'days': [
            {
                'day': c['day'],
                'date': c['date'],
                'icon': c.get('icon', '🌤️'),
                'condition': c.get('conditionLabel', ''),
                'tempMin': f"{_tr_num(c['tempMin'], 1)}°" if c.get('tempMin') is not None else '',
                'tempMax': f"{_tr_num(c['tempMax'], 1)}°" if c.get('tempMax') is not None else '—',
                'precipProb': int(c['precipProb']) if c.get('precipProb') is not None else -1,
                'snowfallCm': round(float(c.get('snowfallCm') or 0), 1),
                'isSnow': bool(c.get('isSnow')),
                'windMax': f"{_tr_num(c['windMax'], 0)} km/sa" if c.get('windMax') is not None and float(c['windMax']) >= 20 else '',
            }
            for c in selected
        ],
    }

    details = f'İstenen: {requested} gün; sağlayıcıdan alınan: {len(all_cards)} gün.'
    rows_text = [c['summary'] for c in selected]
    asked_parts = _asked_day_parts(question)
    part_lines: list[str] = []
    if asked_parts:
        q_fold = (question or '').casefold()
        named = [c for c in selected if str(c.get('day') or '').split(' ')[0].casefold() in q_fold]
        for c in (named or selected):
            for key in asked_parts:
                info = (c.get('dayParts') or {}).get(key)
                if info:
                    part_lines.append(f"{c['day']} {info}")
        # Daily min/max hides the asked period (a -0.5 °C night min read as "morning near zero", 2026-12-12 live).
    # Keep concise direct answer + structured card for rich UI; preserve classic header+rows when no specific question is passed
    if direct_lead and (question or '').strip():
        text_parts = [direct_lead]
        if len(selected) == 1 and rows_text[0] not in direct_lead:
            text_parts.append(rows_text[0])
        elif any(c.get('tempMax') is None for c in selected):
            text_parts.extend(rows_text)
    else:
        body_lines = ([current_line] if current_line else []) + rows_text
        text_parts = [(short_name + '\n' if short_name else '') + '\n'.join(body_lines)]
    if part_lines:
        text_parts.append('\n'.join(part_lines))
    if not calendar_week and not weekend_only and requested > len(all_cards):
        text_parts.append('İstenen sürenin tamamı için tahmin bulunamadı.')
    card_block = '```jarvis-weather\n' + json.dumps(card_payload, ensure_ascii=False) + '\n```'
    full_text = '\n\n'.join(text_parts) + '\n\n' + card_block

    retrieved = now_dt.isoformat(timespec='minutes')
    return {
        'text': full_text,
        'spoken_text': spoken.strip(),
        'current_line': current_line,
        'current': current or {},
        'provider': provider,
        'cache_hit': bool(cache_hit),
        'card': card_payload,
        'sources': [{
            'title': f'{provider} hava tahmini',
            'url': provider_url,
            'retrieved': retrieved,
            'verification': f'{details} Kaynak: {provider}, {provider_license}. Uzun vadeli tahminler daha belirsizdir.',
        }],
        'days': len(selected),
        'horizon': horizon_label,
        'place': place,
        'weather': selected,
        'all_weather': all_cards,
        'details': details,
    }



_DAY_PARTS = (
    ("sabah", "sabah (06–11)", range(6, 12), ("sabah", "morning", "kahvalt")),
    ("ogle", "öğle/öğleden sonra (12–17)", range(12, 18), ("öğle", "ogle", "öğleden", "afternoon", "noon")),
    ("aksam", "akşam (18–22)", range(18, 23), ("akşam", "aksam", "evening")),
    ("gece", "gece (23–05)", (23, 0, 1, 2, 3, 4, 5), ("gece", "night")),
)


def _asked_day_parts(question: str) -> list[str]:
    q = (question or '').casefold()
    return [key for key, _label, _hours, words in _DAY_PARTS if any(w in q for w in words)]


def _hourly_day_parts(hourly) -> dict[str, dict[str, str]]:
    """Per-date day-part summaries from Open-Meteo hourly data: {'2026-12-13': {'sabah': 'sabah (06–11): …'}}."""
    if not isinstance(hourly, dict):
        return {}
    times = hourly.get('time') or []
    temps = hourly.get('temperature_2m') or []
    feels = hourly.get('apparent_temperature') or []
    probs = hourly.get('precipitation_probability') or []
    winds = hourly.get('wind_speed_10m') or []
    gusts = hourly.get('wind_gusts_10m') or []
    buckets: dict[tuple[str, str], dict[str, list[float]]] = {}
    for i, stamp in enumerate(times):
        try:
            day, hour = str(stamp)[:10], int(str(stamp)[11:13])
        except (ValueError, TypeError):
            continue
        for key, _label, hours, _words in _DAY_PARTS:
            if hour in hours:
                # Night belongs to the evening it starts on: 00–05 counts toward the previous date.
                owner = day
                if key == 'gece' and hour <= 5:
                    try:
                        owner = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
                    except ValueError:
                        continue
                b = buckets.setdefault((owner, key), {'t': [], 'f': [], 'p': [], 'w': [], 'g': []})
                for name, series in (('t', temps), ('f', feels), ('p', probs), ('w', winds), ('g', gusts)):
                    if i < len(series) and series[i] is not None:
                        b[name].append(float(series[i]))
    out: dict[str, dict[str, str]] = {}
    labels = {key: label for key, label, _h, _w in _DAY_PARTS}
    for (day, key), b in buckets.items():
        if not b['t']:
            continue
        text = f"{labels[key]}: {_tr_num(min(b['t']), 1)}–{_tr_num(max(b['t']), 1)} °C"
        if b['f']:
            text += f" (hissedilen en düşük {_tr_num(min(b['f']), 1)} °C)"
        if b['p']:
            text += f", yağış olasılığı en çok %{round(max(b['p']))}"
        if b['w']:
            # Same part of the day as the question ("rüzgâr sert mi?" asked for the evening, 2026-12-13 live).
            text += f", rüzgâr en çok {round(max(b['w']))} km/sa"
            if b['g'] and max(b['g']) >= max(b['w']) + 10:
                text += f" (hamlede {round(max(b['g']))} km/sa)"
        out.setdefault(day, {})[key] = text + '.'
    return out

def forecast(
    place,
    days=1,
    fetch=get_json,
    *,
    calendar_week=False,
    weekend_only=False,
    question='',
    cache=None,
    now=None,
    met_fetch=None,
    allow_fallback=None,
):
    lat, lon = float(place['latitude']), float(place['longitude'])
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError('Konum koordinatları geçersiz.')
    requested = max(1, int(days))
    # When filling persistent SQLite cache or calendar-week queries, fetch >= 7 days so subsequent queries hit cache.
    fetch_days = min(16, max(7, requested)) if (cache is not None or calendar_week or weekend_only) else min(16, requested)

    provider = 'Open-Meteo'
    provider_url = 'https://open-meteo.com/en/docs'
    provider_license = 'CC BY 4.0'
    cache_hit = False

    # Enable MET Norway fallback automatically for live requests (or when explicitly enabled)
    use_fallback = (fetch is get_json) if allow_fallback is None else bool(allow_fallback)

    try:
        data = fetch('api.open-meteo.com', '/v1/forecast', {
            'latitude': round(lat, 2) if cache is not None else lat,
            'longitude': round(lon, 2) if cache is not None else lon,
            'current': 'temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m',
            'daily': 'temperature_2m_max,temperature_2m_min,precipitation_probability_max,snowfall_sum,precipitation_sum,weather_code,wind_speed_10m_max',
            'hourly': 'temperature_2m,apparent_temperature,precipitation_probability,wind_speed_10m,wind_gusts_10m',
            'forecast_days': fetch_days,
            'timezone': TURKEY_TZ.key,
        })
    except (ValueError, OSError, TimeoutError, http.client.HTTPException):
        if not use_fallback:
            raise
        met_res = met_norway_forecast(
            place,
            days=fetch_days,
            fetch_headers=met_fetch or get_json_with_headers,
            cache=cache,
            now=now,
        )
        data = {'current': met_res['current'], 'daily': met_res['daily']}
        provider = met_res['provider']
        provider_url = met_res['provider_url']
        provider_license = met_res['provider_license']
        cache_hit = bool(met_res.get('cache_hit'))

    daily = data.get('daily', {})
    day_parts = _hourly_day_parts(data.get('hourly'))
    current = data.get('current', {}) if isinstance(data.get('current'), dict) else {}
    dates = daily.get('time', [])
    all_cards = []

    now_dt = (now or datetime.now(TURKEY_TZ)).astimezone(TURKEY_TZ)
    today = now_dt.date()
    weekdays = ('Pazartesi', 'Salı', 'Çarşamba', 'Perşembe', 'Cuma', 'Cumartesi', 'Pazar')
    for i, day in enumerate(dates[:min(fetch_days, 16)]):
        try:
            stamp = date.fromisoformat(day)
        except (ValueError, TypeError):
            continue
        label = (
            'Bugün' if stamp == today
            else 'Yarın' if stamp == today + timedelta(days=1)
            else weekdays[stamp.weekday()] + ' ' + stamp.strftime('%d.%m')
        )
        codes = daily.get('weather_code', [])
        code = codes[i] if i < len(codes) else None
        cond_title = WEATHER_CODES.get(code, '')
        condition = cond_title.lower()
        t_mins = daily.get('temperature_2m_min', [])
        t_maxs = daily.get('temperature_2m_max', [])
        p_probs = daily.get('precipitation_probability_max', [])
        winds = daily.get('wind_speed_10m_max', [])
        snows = daily.get('snowfall_sum', [])
        precips = daily.get('precipitation_sum', [])
        tmin = t_mins[i] if i < len(t_mins) else None
        tmax = t_maxs[i] if i < len(t_maxs) else None
        prob = p_probs[i] if i < len(p_probs) else None
        wmax = winds[i] if i < len(winds) else None
        snow_cm = snows[i] if i < len(snows) else 0.0
        precip_mm = precips[i] if i < len(precips) else 0.0

        temp_str = format_temp_range(tmin, tmax)
        is_snow = (code in _SNOW_CODES) or (snow_cm is not None and float(snow_cm) > 0.1)
        is_rain = (code in _RAIN_CODES)

        parts = [f'{label}: {temp_str}' + (f', {condition}' if condition else '')]
        if prob is not None:
            parts.append(f'Yağış olasılığı %{round(float(prob))}')
        if snow_cm is not None and float(snow_cm) >= 0.2:
            parts.append(f'kar {_tr_num(snow_cm, 1)} cm')
        if wmax is not None and float(wmax) >= 20:
            parts.append(f'en yüksek rüzgâr {_tr_num(wmax, 0)} km/sa')
        summary = ' · '.join(parts) + '.'
        all_cards.append({
            'day': label,
            'date': day,
            'summary': summary,
            'code': code,
            'icon': weather_icon_for_code(code),
            'conditionLabel': cond_title,
            'tempMin': tmin,
            'tempMax': tmax,
            'precipProb': round(float(prob)) if prob is not None else None,
            'snowfallCm': round(float(snow_cm or 0), 1),
            'precipMm': round(float(precip_mm or 0), 1),
            'windMax': wmax,
            'isSnow': is_snow,
            'isRain': is_rain,
            **({'dayParts': day_parts[day]} if day in day_parts else {}),
        })

    if not all_cards:
        raise ValueError('Sağlayıcı bu konum için tahmin döndürmedi.')

    return build_weather_presentation(
        place=place,
        current=current,
        all_cards=all_cards,
        requested=requested,
        provider=provider,
        provider_url=provider_url,
        provider_license=provider_license,
        calendar_week=calendar_week,
        weekend_only=weekend_only,
        question=question,
        cache_hit=cache_hit,
        now=now_dt,
    )


def search(query, fetch=get_json):
    query = query.strip()
    if not 2 <= len(query) <= 240:
        raise ValueError('Arama 2–240 karakter olmalı.')
    data = fetch('tr.wikipedia.org', '/w/api.php', {
        'action': 'query', 'list': 'search', 'srsearch': query,
        'srlimit': 5, 'srprop': 'timestamp', 'format': 'json', 'utf8': 1,
    })
    results = data.get('query', {}).get('search', [])
    sources = [
        {
            'title': x['title'],
            'url': 'https://tr.wikipedia.org/wiki/' + quote(x['title'].replace(' ', '_'), safe=''),
            'updated': x.get('timestamp', ''),
        }
        for x in results
    ]
    text = 'Vikipedi kaynak araması; genel web/haber araması değildir.\n'
    text += '\n'.join(f"{x['title']} · Son düzenleme: {x['updated']}" for x in sources) or 'Sonuç bulunamadı.'
    return {'text': text, 'sources': sources}

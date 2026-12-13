"""Consistent local Turkish date, time, and duration formatting for UI surfaces."""
from datetime import datetime, timedelta
import re
from zoneinfo import ZoneInfo

TURKEY_TZ = ZoneInfo('Europe/Istanbul')
MONTHS_TR = (
    'Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran',
    'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık',
)


def _target_tz(tz_name=None):
    return ZoneInfo(tz_name) if tz_name else TURKEY_TZ


def turkey_now(now=None):
    if now is None:
        return datetime.now(TURKEY_TZ)
    return now.astimezone(TURKEY_TZ) if now.tzinfo else now.replace(tzinfo=TURKEY_TZ)


def turkey_day_bounds(offset=0, *, now=None):
    midnight = turkey_now(now).replace(hour=0, minute=0, second=0, microsecond=0)
    start = midnight + timedelta(days=offset)
    return start, start + timedelta(days=1)


def parse_local(value, *, tz_name=None):
    """Parse an ISO 8601 timestamp or datetime into the target local timezone."""
    if isinstance(value, datetime):
        dt = value
    else:
        raw = str(value or '').strip()
        if not raw:
            return None
        try:
            dt = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        except ValueError:
            return None
    tz = _target_tz(tz_name)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def format_local_datetime(value, *, tz_name=None):
    """Format timestamp as '21 Kasım 2026 · 23:24' in local timezone."""
    dt = parse_local(value, tz_name=tz_name)
    if dt is None:
        return str(value or '').strip()
    return f'{dt.day} {MONTHS_TR[dt.month - 1]} {dt.year} · {dt.strftime("%H:%M")}'


def format_local_time(value, *, tz_name=None):
    """Format timestamp as '23:24' in local timezone."""
    dt = parse_local(value, tz_name=tz_name)
    if dt is None:
        return str(value or '').strip()
    return dt.strftime('%H:%M')


def format_local_date(value, *, tz_name=None):
    """Format timestamp date as '21 Kasım 2026' in local timezone."""
    dt = parse_local(value, tz_name=tz_name)
    if dt is None:
        return ''
    return f'{dt.day} {MONTHS_TR[dt.month - 1]} {dt.year}'


def format_message_time(value, *, now=None, tz_name=None):
    """Format chat timestamp: 'HH:MM' if today, '21 Kasım 2026 · HH:MM' on another day."""
    raw = str(value or '').strip()
    if not raw:
        return ''
    if len(raw) == 5 and raw[2] == ':' and raw[:2].isdigit() and raw[3:].isdigit():
        return raw
    dt = parse_local(raw, tz_name=tz_name)
    if dt is None:
        return raw
    ref = parse_local(now, tz_name=tz_name) if now is not None else datetime.now().astimezone(_target_tz(tz_name))
    if ref and dt.date() == ref.date():
        return dt.strftime('%H:%M')
    return f'{dt.day} {MONTHS_TR[dt.month - 1]} {dt.year} · {dt.strftime("%H:%M")}'


def format_duration_ms(ms):
    """Format milliseconds into natural Turkish duration ('51,5 saniye', '1 dakika 12 saniye')."""
    try:
        total_ms = max(0.0, float(ms))
    except (TypeError, ValueError):
        return ''
    seconds = total_ms / 1000.0
    if seconds < 60.0:
        formatted = f'{seconds:.1f}'.replace('.', ',')
        if formatted.endswith(',0'):
            formatted = formatted[:-2]
        return f'{formatted} saniye'
    mins = int(seconds // 60)
    rem = int(round(seconds - mins * 60))
    if rem == 60:
        mins += 1
        rem = 0
    return f'{mins} dakika {rem} saniye' if rem else f'{mins} dakika'


_SOURCE_DATE = re.compile(r'\d{4}-\d{2}-\d{2}')
_SOURCE_TIMESTAMP = re.compile(
    r'\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?'
    r'(?:\s?UTC|Z|[+-]\d{2}:?\d{2})(?![\d:])'
)


def source_timestamp(value):
    """Normalize source data without attributing a time to a date-only publication."""
    raw = str(value or '').strip()
    if not raw or _SOURCE_DATE.fullmatch(raw):
        return raw
    if not _SOURCE_TIMESTAMP.fullmatch(raw):
        return raw
    normalized = re.sub(r'\s?UTC$', '+00:00', raw)
    dt = parse_local(normalized)
    return dt.isoformat(timespec='seconds') if dt else raw


def format_source_datetime(value):
    raw = source_timestamp(value)
    if _SOURCE_DATE.fullmatch(raw):
        return format_local_date(raw)
    if _SOURCE_TIMESTAMP.fullmatch(raw) and parse_local(raw):
        return f'{format_local_datetime(raw)} TSİ'
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?', raw) and parse_local(raw):
        # Without an offset, only the publication date is known.
        return format_local_date(raw)
    return raw


def localize_research_times(text):
    """Localize full timestamps in research prose while preserving links and code."""
    parts = re.split(r'(```.*?```|`[^`\n]+`|https?://[^\s<>)]+)', text, flags=re.S)
    return ''.join(
        _SOURCE_TIMESTAMP.sub(lambda m: format_source_datetime(m[0]), part) if i % 2 == 0 else part
        for i, part in enumerate(parts)
    )

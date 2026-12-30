"""Private, bounded cache shared by the foreground and background workers."""
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import time
from ..time_format import TURKEY_TZ

CATEGORIES = ('turkey', 'world', 'x_trends', 'technology', 'economy', 'science', 'linux', 'weather', 'ai_models')
INTERVALS = (30, 60, 120, 180)
FEED_MAX_AGE = 75 * 60
ARTICLE_MAX_AGE = 75 * 60
WEATHER_CURRENT_MAX_AGE = 15 * 60
WEATHER_DAILY_MAX_AGE = 60 * 60
WEATHER_MAX_AGE = 65 * 60
X_TRENDS_MAX_AGE = 65 * 60
AI_MODELS_MAX_AGE = 75 * 60
AGENDA_MAX_AGE = 75 * 60
RETENTION = 8 * 86400
SCHEMA_VERSIONS = {
    'ai_models': 2,
    'state': 2,
    'agenda': 8,
    'x_trends': 3,
    'weather': 3,
}
LIMITS = {
    'feed': (180, 240_000),
    'article': (480, 48_000),
    'agenda': (32, 320_000),
    'weather': (8, 64_000),
    'weather_met': (4, 180_000),
    'x_trends': (2, 32_000),
    'ai_models': (4, 1_200_000),
    'source_backoff': (2, 32_000),
    'state': (1, 140_000),
}


class ResearchCache:
    def __init__(self, path, *, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        self.usable = False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(self.path, os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            try:
                import stat
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                    return
            finally:
                os.close(fd)
            with self.connection() as db:
                db.execute('PRAGMA journal_mode=WAL')
                db.execute('PRAGMA synchronous=NORMAL')
                db.execute('CREATE TABLE IF NOT EXISTS objects (kind TEXT, key TEXT, stored REAL NOT NULL, '
                           'payload TEXT NOT NULL, PRIMARY KEY (kind,key))')
                db.execute('CREATE INDEX IF NOT EXISTS objects_age ON objects(kind,stored)')
            self.usable = True
        except (OSError, sqlite3.Error):
            pass

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=2.0)
        try:
            db.execute('PRAGMA synchronous=NORMAL')
            db.execute('PRAGMA temp_store=MEMORY')
            with db:
                yield db
        finally:
            db.close()

    def get(self, kind, key, max_age=RETENTION):
        if self.usable:
            try:
                with self.connection() as db:
                    row = db.execute('SELECT stored,payload FROM objects WHERE kind=? AND key=?',
                                     (kind, key)).fetchone()
                if row and 0 <= (age := self.clock() - row[0]) <= max_age:
                    return json.loads(row[1]), age
            except (sqlite3.Error, ValueError):
                pass
        return None, None

    def invalidate(self, kind, key=None):
        if not self.usable:
            return False
        try:
            with self.connection() as db:
                if key is None:
                    db.execute('DELETE FROM objects WHERE kind=?', (kind,))
                else:
                    db.execute('DELETE FROM objects WHERE kind=? AND key=?', (kind, key))
            return True
        except sqlite3.Error:
            return False

    def prune_expired(self, retention=RETENTION):
        if not self.usable:
            return 0
        cutoff = self.clock() - retention
        try:
            with self.connection() as db:
                cur = db.execute('DELETE FROM objects WHERE stored<?', (cutoff,))
                return int(cur.rowcount or 0)
        except sqlite3.Error:
            return 0

    def put(self, kind, key, value):
        if not self.usable:
            return False
        cap, size = LIMITS[kind]
        payload = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
        if len(payload.encode()) > size:
            return False
        now = self.clock()
        try:
            with self.connection() as db:
                db.execute('INSERT INTO objects VALUES(?,?,?,?) ON CONFLICT(kind,key) DO UPDATE '
                           'SET stored=excluded.stored,payload=excluded.payload', (kind, key, now, payload))
                db.execute('DELETE FROM objects WHERE kind=? AND stored<?', (kind, now - RETENTION))
                # Kept deliberately bounded, including the public full-text extracts.
                db.execute('DELETE FROM objects WHERE kind=? AND key IN (SELECT key FROM objects '
                           'WHERE kind=? ORDER BY stored DESC,key LIMIT -1 OFFSET ?)', (kind, kind, cap))
            return True
        except sqlite3.Error:
            return False


def weather_key(place):
    # 0.01° rounding (~1 km) preserves privacy and increases persistent SQLite cache hit rate.
    coords = ':'.join(f'{float(place[k]):.2f}' for k in ('latitude', 'longitude'))
    return sha256(coords.encode()).hexdigest()


def store_weather_forecast(cache, place, result):
    if not cache or not getattr(cache, 'usable', False) or not isinstance(result, dict):
        return False
    cards = result.get('all_weather') or result.get('weather') or []
    if not cards:
        return False
    payload = {
        'schema_version': SCHEMA_VERSIONS['weather'],
        'provider': result.get('provider') or 'Open-Meteo',
        'sources': result.get('sources') or [],
        'days': len(cards),
        'weather': cards,
        'details': result.get('details') or '',
        'current_line': result.get('current_line') or '',
        'current': result.get('current') or {},
        'text': result.get('text') or '',
        'spoken_text': result.get('spoken_text') or '',
    }
    return cache.put('weather', weather_key(place), payload)


def cached_forecast(cache, place, days=1, *, now=None, calendar_week=False, weekend_only=False, question=''):
    if not cache or days < 1 or days > 10:
        return None
    max_age = WEATHER_CURRENT_MAX_AGE if (days == 1 and not calendar_week and not weekend_only) else WEATHER_DAILY_MAX_AGE
    stored, age = cache.get('weather', weather_key(place), max_age)
    if not stored:
        return None
    now_dt = (now or datetime.now(TURKEY_TZ)).astimezone(TURKEY_TZ)
    stamp = now_dt.date().isoformat()
    weather_days = list(stored.get('weather') or ())
    if not weather_days or weather_days[0].get('date') != stamp:
        return None
    needed = 7 if (calendar_week or weekend_only) else days
    if len(weather_days) < needed:
        return None
    # Rebuild fresh structured presentation & direct question answer from cached normalized data
    if 'tempMax' in weather_days[0] or 'icon' in weather_days[0]:
        from .services import build_weather_presentation
        src0 = (stored.get('sources') or [{}])[0]
        return build_weather_presentation(
            place=place,
            current=stored.get('current') or {},
            all_cards=weather_days,
            requested=days,
            provider=stored.get('provider') or 'Open-Meteo',
            provider_url=src0.get('url') or 'https://open-meteo.com/en/docs',
            calendar_week=calendar_week,
            weekend_only=weekend_only,
            question=question,
            cache_hit=True,
            now=now_dt,
        )
    # Legacy schema fallback
    from .services import format_short_location
    short_name = format_short_location(place.get('name', ''))
    selected_days = weather_days[:days]
    current_line = str(stored.get('current_line') or '').strip()
    body_lines = ([current_line] if current_line else []) + [d['summary'] for d in selected_days]
    text = (short_name + '\n' if short_name else '') + '\n'.join(body_lines)
    spoken = (short_name + ' için ' if short_name else '') + (current_line + ' ' if current_line else '') + selected_days[0]['summary']
    return dict(
        stored,
        days=len(selected_days),
        weather=selected_days,
        text=text,
        cache_hit=True,
        spoken_text=spoken.strip(),
    )

"""Deterministic Turkish reading for common dates, times, units and numbers."""
import re

ONES = ('sıfır', 'bir', 'iki', 'üç', 'dört', 'beş', 'altı', 'yedi', 'sekiz', 'dokuz')
TENS = ('', 'on', 'yirmi', 'otuz', 'kırk', 'elli', 'altmış', 'yetmiş', 'seksen', 'doksan')
MONTHS = ('', 'Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran', 'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık')


def number(value):
    n = int(value)
    if n < 0: return 'eksi ' + number(-n)
    if n < 10: return ONES[n]
    if n < 100: return TENS[n // 10] + (' ' + ONES[n % 10] if n % 10 else '')
    if n < 1000: return (ONES[n // 100] + ' ' if n // 100 > 1 else '') + 'yüz' + (' ' + number(n % 100) if n % 100 else '')
    if n < 1_000_000: return (number(n // 1000) + ' ' if n // 1000 > 1 else '') + 'bin' + (' ' + number(n % 1000) if n % 1000 else '')
    if n < 1_000_000_000: return number(n // 1_000_000) + ' milyon' + (' ' + number(n % 1_000_000) if n % 1_000_000 else '')
    return ' '.join(ONES[int(c)] for c in str(n))


def _part(digits):
    # "05" in "2.05" is read digit by digit so the leading zero is not lost.
    return ' '.join(ONES[int(c)] for c in digits) if len(digits) > 1 and digits[0] == '0' else number(digits)


def normalize(text):
    def date(match):
        year, month, day = map(int, match.groups())
        if not 1 <= month <= 12 or not 1 <= day <= 31:
            return match.group(0)
        return f'{number(day)} {MONTHS[month]} {number(year)}'
    text = re.sub(r'\b(\d{4})-(\d{2})-(\d{2})\b', date, text)
    text = re.sub(r'\b(\d{2})\.(\d{2})\.(\d{4})\b', lambda m: date(re.match(r'(\d+)-(\d+)-(\d+)', f'{m[3]}-{m[2]}-{m[1]}')), text)
    def clock(match):
        hour, minute = map(int, match.groups())
        if hour > 23 or minute > 59: return match[0]
        return 'saat ' + number(hour) + (' ' + number(minute) if minute else '')
    text = re.sub(r'\b(\d{1,2}):(\d{2})\b', clock, text)
    text = re.sub(r'(?i)\bsaat\s+saat\b', 'saat', text)
    text = re.sub(r'%\s*(\d+(?:[.,]\d+)?)', r'yüzde \1', text)
    text = re.sub(r'(\d+(?:[.,]\d+)?)\s*%', r'yüzde \1', text)
    # Turkish thousands-grouped integers (e.g. 12.500 -> 12500) before decimal conversion
    text = re.sub(r'(?<!\w)(\d{1,3}(?:\.\d{3})+)(?!(?:[.,]\d|\w))', lambda m: number(m[1].replace('.', '')), text)
    text = re.sub(r'\bTL\b|₺', 'lira', text)
    # Turkish writes decimals with a comma. A dot between digits (after dates and thousands above) is a
    # version or a foreign-style decimal: read each part as a number joined by "nokta" ("6.18", "1.28.10").
    text = re.sub(r'(?<![\w.])\d+(?:\.\d+)+(?![\w]|\.\d)', lambda m: ' nokta '.join(_part(p) for p in m[0].split('.')), text)
    # Numeric ranges ("12-15 derece", "1-3 cümle", "12 - 15", "1–3", "-5 - -2") read as "ile",
    # never "eksi", while keeping real standalone negative numbers ("-5 derece", "%42 -3,5") intact.
    text = re.sub(
        r'(?<![\w.–-])(-?\d+(?:,\d+)?)(?:[-–]|\s+[-–]\s+)(\d+(?:,\d+)?)(?![\w.–-])',
        r'\1 ile \2',
        text,
    )
    text = re.sub(
        r'(?<![\w.–-])(-?\d+(?:,\d+)?)(?:–|\s+[-–]\s+)(-\d+(?:,\d+)?)(?![\w.–-])',
        r'\1 ile \2',
        text,
    )
    text = re.sub(r'(?<!\w)(-?\d+),(\d+)(?!\w)', lambda m: number(m[1]) + ' virgül ' + ' '.join(ONES[int(c)] for c in m[2]), text)
    # Domains and file names ("itch.io", "rapor.pdf"): a dot directly followed by a lower-case word.
    text = re.sub(r'(?<=[A-Za-z0-9])\.(?=[a-z]{2,6}\b)', ' nokta ', text)
    return re.sub(r'(?<!\w)-?\d+(?!\w)', lambda m: number(m[0]), text)

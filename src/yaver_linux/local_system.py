"""Model-independent, zero-API natural Turkish local system & telemetry query router/formatter.

Strictly read-only (R0). Never fabricates missing sensor values.
Explicitly distinguishes installed local versions from online latest-release queries,
and distinguishes missing fan sensors from 0 RPM readings.
"""
from datetime import datetime
import json
import os
import platform
import re
import socket
import subprocess
import time

from .memory_store import fold

_TR_MONTHS: tuple[str, ...] = (
    '', 'Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran',
    'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık',
)
_TR_WEEKDAYS: tuple[str, ...] = (
    'Pazartesi', 'Salı', 'Çarşamba', 'Perşembe', 'Cuma', 'Cumartesi', 'Pazar',
)

_LOCAL_TIME_RE = re.compile(
    r'^(?:(?:su\s+an|simdi|acaba|lutfen|bana)\s+){0,3}'
    r'(?:saat\s+kac(?:\s+oldu)?|saat\s+nedir|saati\s+soyle(?:r\s+misin)?)'
    r'(?:\s+(?:su\s+an|simdi|acaba|lutfen|soyler\s+misin|soyle|oldu)){0,2}$'
)
_LOCAL_DATE_RE = re.compile(
    r'^(?:(?:acaba|lutfen|bana|su\s+an|simdi)\s+){0,2}'
    r'(?:'
    r'(?:bugun\s+)?tarih\s+(?:ne|nedir|kac)|'
    r'bugunun\s+tarihi(?:\s+(?:ne|nedir|kac))?|'
    r'(?:bugun\s+)?ayin\s+(?:kaci|kacindayiz|kacinci\s+gunu)|'
    r'(?:bugun\s+)?hangi\s+(?:gun|gundeyiz|aydayiz)|'
    r'(?:bugun\s+)?gunlerden\s+(?:ne|nedir|hangi\s+gun)|'
    r'bugun\s+(?:ne\s+gunu|kaci)'
    r')'
    r'(?:\s+(?:acaba|lutfen|soyler\s+misin|soyle)){0,2}$'
)
_LOCAL_DATETIME_RE = re.compile(
    r'^(?:(?:acaba|lutfen|bana|su\s+an|simdi|bugun)\s+){0,2}'
    r'(?:tarih\s+ve\s+saat|saat\s+ve\s+tarih)'
    r'(?:\s+(?:ne|nedir|kac))?'
    r'(?:\s+(?:acaba|lutfen|soyler\s+misin|soyle)){0,2}$'
)


def classify_local_time_date(text: str):
    """Strictly match plain local R0 Turkish time/date questions; defer cities/timezones/events/compounds to model."""
    if not text or not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw or len(raw) > 80 or raw.count('?') >= 2:
        return None
    no_prefix = re.sub(r'(?i)^yaver[, ]+', '', raw).strip()
    if any(sep in no_prefix for sep in (',', ';', ':')):
        return None
    q = fold(no_prefix).replace("'", '').replace('’', '').strip(' ?!.,')
    if not q:
        return None
    if _LOCAL_TIME_RE.match(q):
        return ('system.local', {'aspect': 'time'})
    if _LOCAL_DATE_RE.match(q):
        return ('system.local', {'aspect': 'date'})
    if _LOCAL_DATETIME_RE.match(q):
        return ('system.local', {'aspect': 'datetime'})
    return None


def format_local_datetime(aspect: str, now: datetime | None = None) -> str:
    """Format local system time/date in natural Turkish without depending on OS locale."""
    dt = now if now is not None else datetime.now()
    if aspect == 'time':
        return f"Saat {dt.strftime('%H:%M')}."
    if aspect == 'date':
        return f"Bugün {dt.day} {_TR_MONTHS[dt.month]} {dt.year} {_TR_WEEKDAYS[dt.weekday()]}."
    if aspect == 'datetime':
        return f"Bugün {dt.day} {_TR_MONTHS[dt.month]} {dt.year} {_TR_WEEKDAYS[dt.weekday()]}, saat {dt.strftime('%H:%M')}."
    raise ValueError('Desteklenmeyen yerel zaman/tarih sorgusu.')


def _assess_temp(
    title: str,
    value: float,
    *,
    max_c: float | None = None,
    crit_c: float | None = None,
    threshold_source: str = '',
) -> tuple[str, str]:
    """Return `(label_tr, tone)` thermal assessment using device-specific hwmon thresholds when available,
    or explicit uncertainty / conservative sensor-class bounds when no calibrated hardware threshold exists."""
    low = str(title or '').casefold()
    v = float(value)
    # 1. Prefer real kernel/hwmon device-specific thresholds whenever valid
    if crit_c is not None and 30.0 <= float(crit_c) <= 150.0:
        c = float(crit_c)
        m = float(max_c) if (max_c is not None and 25.0 <= float(max_c) < c) else (c - 12.0)
        if v >= c:
            return (f'Kritik (eşik {c:g} °C)', 'danger')
        if v >= m:
            return (f'Yüksek / sınıra yakın (maks {m:g} °C)', 'warning')
        if v < m - 20.0:
            return (f'Serin (eşik {c:g} °C)', 'success')
        return (f'Normal (eşik {c:g} °C)', 'success')
    if max_c is not None and 30.0 <= float(max_c) <= 130.0:
        m = float(max_c)
        if v >= m:
            return (f'Yüksek (maks {m:g} °C)', 'danger')
        if v >= m - 8.0:
            return (f'Ilık / sınıra yakın (maks {m:g} °C)', 'warning')
        return (f'Normal (maks {m:g} °C)', 'success')
    # 2. Explicitly state uncertainty for uncalibrated/sentinel secondary sensors (e.g. NVMe Sensor 2)
    if threshold_source in ('uncalibrated_sentinel', 'unknown') and any(k in low for k in ('sensor 2', 'sensor 3', 'nvme', 'ssd', 'disk')):
        return ('Cihaz eşiği belirtilmemiş (kalibrasyon belirsiz)', 'neutral')
    if any(k in low for k in ('nvme', 'ssd', 'disk', 'depolama', 'ram', 'bellek', 'spd')):
        if v < 45:
            return ('Serin', 'success')
        if v < 60:
            return ('Normal', 'success')
        if v < 75:
            return ('Ilık / izlenebilir', 'warning')
        return ('Yüksek', 'danger')
    if any(k in low for k in ('hotspot', 'junction', 'bağlantı', 'baglanti')):
        if v < 65:
            return ('Normal', 'success')
        if v < 90:
            return ('Yük altında normal', 'warning')
        return ('Yüksek', 'danger')
    # CPU / GPU edge / chipset default thresholds (when driver exposes no crit/max)
    if v < 50:
        return ('Serin', 'success')
    if v < 72:
        return ('Normal', 'success')
    if v < 85:
        return ('Ilık / yük altında', 'warning')
    return ('Yüksek', 'danger')


def _usage_tone(pct: float) -> str:
    if pct >= 85.0:
        return 'danger'
    if pct >= 65.0:
        return 'warning'
    return 'success'

VALID_ASPECTS = frozenset({
    'cpu_temp', 'cpu_usage', 'cpu_info', 'cpu_eval',
    'gpu_temp', 'gpu_usage', 'gpu_info',
    'ram', 'disk', 'fans', 'temps',
    'os_desktop', 'kernel', 'network', 'summary', 'security',
    'time', 'date', 'datetime',
})

MAX_COMPOUND_ASPECTS = 3


def valid_aspect(value) -> bool:
    """One aspect, or up to three distinct ones joined with '+' for a compound question."""
    parts = str(value or '').split('+')
    return 1 <= len(parts) <= MAX_COMPOUND_ASPECTS and len(set(parts)) == len(parts) and all(p in VALID_ASPECTS for p in parts)


# Hardware topics a single sentence can ask about together ("işlemci sıcaklığı ve bellek kullanımı").
_TOPIC_RES = (
    re.compile(r'\b(?:islemci\w*|cpu\w*)\b'),
    re.compile(r'\b(?:ekran\s+kart\w*|gpu\w*|grafik\s+kart\w*|vram)\b'),
    re.compile(r'\b(?:ram\w*|bellek\w*)\b'),
    re.compile(r'\b(?:disk\w*|depolama\w*|ssd\w*|hdd\w*|nvme\w*)\b'),
    re.compile(r'\b(?:fan\w*|pervane\w*)\b'),
    re.compile(r'\b(?:internet\w*|wifi|wi-fi|ethernet)\b'),
)
_PART_SPLIT_RE = re.compile(r'\s*,\s*|\s+(?:ve|ile|hem)\s+')


_REQUEST_SPLIT_RE = re.compile(
    r'\s*[,;]\s*(?:(?:ve|ayrıca|bir\s+de|sonra|ardından)\s+)?|[.?!]\s+|\s+(?:ve|ayrıca|bir\s+de|sonra|ardından)\s+', re.IGNORECASE)
_OWN_PREDICATE_RE = re.compile(
    r'\b(?:nedir|neler|nasil|kac\w*|hangi\w*|kim|nerede|neden|niye|ne\s+kadar|mi|mu)\b|\bne$|'
    r'\b(?:ac|kapat|bul|goster|soyle|listele|anlat|acikla|oku|yaz|bak|ara|yap|hesapla|ozetle|karsilastir|cevir|cal|oynat|'
    r'durdur|baslat|calistir|gonder|tasi|kopyala|olc|incele|(?:kontrol|test|not)\s+et)$')
# "kontrol et ve bana kısaca söyle": how to report the same thing, not a second request.
_REPORT_ONLY_RE = re.compile(
    r'^(?:(?:bana|bize|sonucu|sonuclari|durumu|bunu|onu|kisaca|kisa|hemen|lutfen|tek|cumleyle|cumlede|turkce)\s+)*'
    r'(?:goster|soyle|anlat|acikla|yaz|ozetle|listele|bak)$')


def has_second_request(text: str) -> bool:
    """Two questions or orders in one message ("diskte ne kadar yer var ve hangi uygulama belleği dolduruyor"). A local
    shortcut answers one of them and drops the other without a word, so the whole message belongs to the model."""
    parts = [fold(p).replace("'", '').replace('’', '').strip(' ?!.,') for p in _REQUEST_SPLIT_RE.split(str(text or '').strip())]
    return sum(1 for p in parts if _OWN_PREDICATE_RE.search(p) and not _REPORT_ONLY_RE.match(p)) >= 2


def _compound_local_query(raw_q: str, q: str):
    """Several hardware topics in one question: answer each locally, or let the model answer all of it."""
    if sum(1 for rx in _TOPIC_RES if rx.search(q)) < 2:
        # One metric plus a separate non-telemetry question ("sıcaklığım kaç ve bu oyun için yeterli mi"):
        # a telemetry line alone would answer only half of it.
        parts = [fold(p) for p in _PART_SPLIT_RE.split(raw_q.strip()) if p.strip()]
        if len(parts) >= 2 and any(
            not any(rx.search(p) for rx in _TOPIC_RES)
            and re.search(r'\b(?:mi|mu|mı|mü|mis|mus)\b|\b(?:neden|niye|nasil|hangi\w*|ne\s+yapmal\w*)\b', p)
            for p in parts[1:]
        ):
            return None
        return False
    # Carry the personal/possessive lead ("bilgisayarımın şu anki") over to every part.
    parts = [p for p in _PART_SPLIT_RE.split(raw_q.strip().rstrip('?.! ')) if p.strip()]
    aspects: list[str] = []
    for part in parts:
        pf = fold(part)
        if not any(rx.search(pf) for rx in _TOPIC_RES):
            if _OWN_PREDICATE_RE.search(pf.strip()) and not _REPORT_ONLY_RE.match(pf.strip()):
                return None  # something else is asked too
            continue
        tail = re.split(r'[.?!]', raw_q.split(part, 1)[-1])[0] if not re.search(
            r'\b(?:nasil|kac|ne\s+kadar|nedir|durum\w*|goster)\b', pf) else ''
        res = classify_local_query(f"{part} {tail}".strip(), _compound=False)
        if not res:
            return None
        aspect = 'disk' if res[0] == 'disk.usage' else res[1].get('aspect')
        if not aspect or aspect in ('summary', 'security') or '+' in aspect:
            return None
        if aspect not in aspects:
            aspects.append(aspect)
    if len(aspects) < 2 or len(aspects) > MAX_COMPOUND_ASPECTS:
        return None
    return ('system.local', {'aspect': '+'.join(aspects)})


# Security investigations ("şüpheli uygulama/bağlantı var mı", "virüs var mı", "beni izleyen var mı") are not
# connectivity or telemetry questions: they get the read-only security investigation.
_SECURITY_INTENT_RE = re.compile(
    r'\b(?:supheli\w*|zararli\w*|virus\w*|malware|kotu\s+amacli|trojan\w*|truva\w*|casus\w*|spyware|'
    r'rootkit\w*|keylogger\w*|hack\w*|ele\s+gecir\w*|izinsiz|yetkisiz|saldiri\w*|tehdit\w*|'
    r'(?:beni|bilgisayarimi|pcmi)\s+(?:biri\s+)?izliyor|garip\s+(?:baglanti|surec|uygulama|program)\w*|'
    r'acik\s+port\w*\s+guvenli|portlar\w*\s+guvenli)\b'
)

# Queries containing these general-knowledge, comparison, buying, troubleshooting,
# online-release, or action signals must NEVER be hijacked by local telemetry.
_BLOCKED_RE = re.compile(
    r'\b(?:'
    r'karsilastir\w*|vs\b|fark(?:i|lari|li)?|hangisi\s+daha|daha\s+mantikli|daha\s+iyi|'
    r'en\s+iyi|tavsiye|oner\w*|fiyat\w*|satin\s+al\w*|alinir\s+mi|'
    r'nasil\s+(?:cozulur|duzeltilir|kurulur|yuksel\w*|artir\w*|dusur\w*|bakilir|ogrenilir|yapilir|calisir)|'
    r'ne\s+ise\s+yarar|ne\s+demek|tarihce\w*|avantaj\w*|dezavantaj\w*|'
    r'kac\s+olmali|normal\s+mi|zararli\s+mi|tehlikeli\s+mi|'
    r'en\s+guncel\s+surum\w*|son\s+(?:kararli\s+)?surum\w*|yeni\s+surum\w*|'
    r'cikti\s+mi|ne\s+zaman\s+cikti|yayinlandi|guncelle\w*|'
    r'internette|arastir\w*|haber\w*|gundem\w*|'
    r'benchmark\w*|oyun\s+test\w*|testlerin\w*|fps\s+test\w*|inceleme\w*|performans\s+test\w*|'
    r'sorun\s+var\s+mi|sikinti\w*|ariza\w*|bozuk\s+mu|windows\w*\s+gore|linux\w*\s+gore|'
    r'pipewire|pulseaudio|firefox|chrome|chromium|python|sqlite|rust|docker|nvidia\s+surucu|'
    r'format|bicimlendir|bolumle|mount|bagla|ayir|sil\b|kaldir\b|kur\b|indir\b|yukle\b|kapat\b|'
    r'hata\w*|uyar\w*|haber\s+ver\w*|bildir\w*|alarm\w*|hatirlat\w*|takip\s+et\w*|izle\w*|guardian|otomasyon\w*|'
    r'gecerse|asarsa|olursa|duserse|artarsa|yukselirse|dolarsa|her\s+(?:gun|saat|hafta|ay|dakika|\d+)|'
    r'log\w*|gunluk\w*|servis\w*|neden\s+(?:kasiyor|yavas|isiniyor|donuyor|calismiyor)|'
    r'kwin\w*|amdgpu|nouveau|mesa|vulkan|drm|compositor|modeset\w*|swapchain|'
    r'esik\w*|termal\s+sinir\w*|kritik\s+sicak\w*|'
    r'son\s+\d+\s+gun\w*|son\s+gun\w*|gecmis\w*|cokme\w*|donma\w*|timeout\w*|zaman\s+asim\w*|'
    r'tam\s+model\w*|kesin\s+model\w*|'
    r'rapor\w*|dosya\w*|belge\w*|hazirla\w*|olustur\w*|kaydet\w*|disa\s+aktar\w*|markdown|pdf|secenek\w*|karar\s+ver\w*|polkit|yetkilendir\w*|'
    r'temizl\w*|gereksiz\w*|artik\w*|onbellek\w*|cache|yetim\w*|orphan|cop\s+kutusu\w*|tara\w*|analiz\w*|'
    r'cozunurluk\w*|yenileme\s+hiz\w*|tazeleme\s+hiz\w*|olcekle\w*|olcek\w*|dpi\b|scale\b|scaling\b|monitor\w*|hdr\b|vrr\b|freesync|'
    r'ekran\s+(?:cozunurluk\w*|ayar\w*|mod\w*|kip\w*|olcek\w*|parlaklik\w*|yenileme\w*|tazeleme\w*)|'
    r'guvenlik\s+duvar\w*|firewall|ufw|nftables|iptables|dinleyen\s+port\w*|acik\s+port\w*(?!\s+guvenli)|dns\s+bilgi\w*|ip\s+adres\w*'
    r')\b'
)

# Work on a page, message or draft that merely mentions a hardware/desktop word ("Masaüstü Ortamları bölümünde taslağım
# var, yayınla"): a telemetry line would answer something nobody asked and leave the work undone.
_WORK_ELSEWHERE_RE = re.compile(
    r'\b(?:forum\w*|taslag\w*|taslak\w*|sekme\w*|gonderi\w*|yorum\w*|'
    r'yayinla|paylas|gonder|duzenle|degistir|ekle|tikla|doldur|yapistir|kopyala|tasi|begen|cevapla|yanitla|ilet|'
    r'(?!bana\b)\w+[ae]\s+yaz)\b'
)

_LATEST_VERSION_RE = re.compile(
    r'\b(?:son|en\s+son|en\s+guncel|guncel|kararli|yeni)\s+(?:kararli\s+)?(?:surum|versiyon|release)\b'
)

_QUESTION_CLAUSE_RE = re.compile(
    r'\b(?:nedir|nasil|kac|hangi\w*|olmus\s+mu|var\s+mi|ne\s+kadar)\b'
)


def classify_local_query(text: str, _compound: bool = True):
    """Return ('system.local', {'aspect': ...}) for local read-only system queries, or None."""
    if not text or not isinstance(text, str):
        return None
    raw_q = text.strip()
    q = fold(raw_q).replace("'", '').replace('’', '').strip(' ?!.,')
    q = re.sub(r'^yaver[, ]+', '', q).strip()
    # A request to stay offline is a constraint, not a second telemetry topic.
    q = re.sub(r'^(?:internete (?:cikmadan|baglanmadan|girmeden)|interneti kullanmadan|'
               r'cevrimdisi olarak)[, ]+', '', q)
    if not q or len(q) > 160:
        return None
    if _BLOCKED_RE.search(q) or _WORK_ELSEWHERE_RE.search(q):
        return None
    # "steam yüklersem ne kadar yer kaplar" is a hypothetical about an action, not a disk query.
    from .request_shape import analyze_request
    if analyze_request(raw_q).shaped_action:
        return None
    # Compound / multi-question prompts must be handled by the full model instead of answering only one fragment.
    if raw_q.count('?') >= 2:
        return None
    if (',' in raw_q or re.search(r'\bveya\b', q)) and len(_QUESTION_CLAUSE_RE.findall(q)) >= 2:
        return None
    # Distinguish "linux kernel son sürüm kaç" (online) from "kernel sürümüm kaç" / "kurulu çekirdek" (local).
    has_personal = bool(re.search(
        r'\b(?:benim|bende|sistemim\w*|bilgisayarim\w*|cihazim\w*|pc\w*m|'
        r'islemcim\w*|cpum|ekran\s+kartim\w*|gpum|ramim\w*|bellegim\w*|diskim\w*|depolamam\w*|'
        r'surumum\w*|cekirdegim\w*|internetim\w*|baglantim\w*|kullanimi?m|kullaniyorum|kurulu|yuklu|su\s+an|mevcut)\b',
        q,
    ))
    if _LATEST_VERSION_RE.search(q) and not re.search(r'\b(?:kurulu|yuklu|bende|sistemim\w*|surumum\w*|cekirdegim\w*)\b', q):
        return None

    if _SECURITY_INTENT_RE.search(q):
        return ('system.local', {'aspect': 'security'})

    # 0. Plain local time/date queries (zero-LLM, R0; cities/timezones/events/compounds always defer to model)
    time_date = classify_local_time_date(raw_q)
    if time_date is not None:
        return time_date

    if _compound and not re.search(
        r'\b(?:sistem\s+durum\w*|sistem\s+saglig\w*|sistem\s+ozet\w*|genel\s+(?:sistem|donanim)\s+\w+)\b', q
    ):
        compound = _compound_local_query(raw_q, q)
        if compound is not False:
            return compound
        if has_second_request(raw_q):
            return None

    # 1. Network / Internet connectivity
    if re.search(r'\b(?:internet\w*|ag\s+baglanti\w*|wifi|wi-fi|ethernet|cevrimici)\b', q) and re.search(
        r'\b(?:var\s+mi|calisiyor\s+mu|aktif\s+mi|bagli\s+mi|durum\w*|kontrol|kesik\s+mi|koptu\s+mu|nasil)\b', q
    ):
        return ('system.local', {'aspect': 'network'})

    # 2. Fan speeds
    if re.search(r'\b(?:fan\w*|pervane\w*)\b', q) and re.search(
        r'\b(?:rpm|devir|hiz\w*|donuyor|donme|kac|durum\w*|nasil|ne\s+kadar|goster|calisiyor\s+mu)\b', q
    ):
        return ('system.local', {'aspect': 'fans'})

    # 3. GPU temp / usage / model
    has_gpu = bool(re.search(r'\b(?:ekran\s+kart\w*|gpu\w*|grafik\s+kart\w*|vram)\b', q))
    if has_gpu:
        if re.search(r'\b(?:derece|sicak\w*|isi\w*|temp\w*)\b', q):
            return ('system.local', {'aspect': 'gpu_temp'})
        if re.search(r'\b(?:kullanim\w*|yuk\w*|yuzde|ne\s+kadar|kac)\b', q) and not re.search(r'\b(?:model\w*|marka\w*|ne\b|nedir|hangi\w*)\b', q):
            return ('system.local', {'aspect': 'gpu_usage'})
        if has_personal or re.search(r'\b(?:kullanim\w*|durum\w*|goster|bilgi\w*|vram)\b', q):
            return ('system.local', {'aspect': 'gpu_info'})

    # 4. CPU temp / usage / evaluation / model
    has_cpu = bool(re.search(r'\b(?:islemci\w*|cpu\w*)\b', q))
    if has_cpu:
        if re.search(r'\b(?:derece|sicak\w*|isi\w*|temp\w*)\b', q):
            return ('system.local', {'aspect': 'cpu_temp'})
        if re.search(r'\b(?:kullanim\w*|yuk\w*|yuzde|ne\s+kadar|kac\s+kullaniyor)\b', q):
            return ('system.local', {'aspect': 'cpu_usage'})
        if has_personal and re.search(r'\b(?:iyi\s+mi|guclu\s+mu|yeterli\s+mi|nasil|performans\w*)\b', q):
            return ('system.local', {'aspect': 'cpu_eval'})
        if has_personal or re.search(r'\b(?:model\w*|hangi\w*|nedir|ne\b|cekirdek\s+sayisi|goster|durum\w*)\b', q):
            return ('system.local', {'aspect': 'cpu_info'})

    # 5. RAM capacity / usage / free (defer hardware speed/DDR/DIMM/slot queries to agent + dmidecode)
    if (
        re.search(r'\b(?:ram\w*|bellek\w*|hafiza\s+kullanim\w*)\b', q)
        and not re.search(r'\b(?:hiz\w*|frekans\w*|mhz|mt/s|ddr\d?|dimm|slot|yuva\w*|xmp|expo|cl\d+|marka\w*|model\w*|uretici\w*|parca)\b', q)
        and re.search(
            r'\b(?:kullanim\w*|bos\w*|dolu\w*|kapasite\w*|ne\s+kadar|kac\s*(?:gb|gib|mb)?|yuzde|nasil|durum\w*|goster|kaldi|var|nedir|ne\b)\b', q
        )
    ):
        return ('system.local', {'aspect': 'ram'})

    # 6. Disk capacity / usage / free (defer to disk.usage for full deduplicated disk report)
    if re.search(r'\b(?:disk\w*|depolama\w*|ssd\w*|hdd\w*|nvme\w*)\b', q) and re.search(
        r'\b(?:yer\w*|alan\w*|bos\w*|dolu\w*|kapasite\w*|kullanim\w*|ne\s+kadar|kac\s*(?:gb|tb|gib)?|kaldi|durum\w*|nasil|goster|nedir|ne\b)\b', q
    ) and not re.search(r'\b(?:tut(?:uyor|ar|an|tugu)|kapl(?:iyor|ar|ayan|adigi)|harc(?:iyor|ar)|isgal)\w*', q):
        if has_personal or re.search(r'\b(?:diskte|diskimde|depolamada|bos\s+(?:yer|alan)|ne\s+kadar\s+yer)\b', q):
            return ('disk.usage', {})

    # 7. Installed kernel version (strictly local, never "linux kernel son sürüm")
    if re.search(r'\b(?:kernel\w*|cekirdek\w*)\b', q) and (
        has_personal or re.search(r'\b(?:surumu?m|kurulu|yuklu|su\s+an|mevcut|kullandigim|kullaniyorum|sistemdeki)\b', q)
    ) and re.search(r'\b(?:surum\w*|versiyon\w*|kac|ne\b|nedir|hangi\w*|yuklu|kurulu|goster)\b', q):
        return ('system.local', {'aspect': 'kernel'})

    # 8. OS / Distro / Desktop environment / Session type
    if re.search(r'\b(?:isletim\s+sistem\w*|dagitim\w*|distro\w*|masaustu\s+ortam\w*|oturum\s+tur\w*|wayland|x11)\b', q) and (
        has_personal or re.search(r'\b(?:hangi\w*|kullaniyorum|kurulu|yuklu|nedir|ne\b|goster|var|mi\b|mı\b)\b', q)
    ):
        return ('system.local', {'aspect': 'os_desktop'})

    # 9. General temperatures (check before broad summary so "sıcaklıklarım nasıl" returns detailed temps,
    # while "sistem sağlığı ve sıcaklıklar nasıl" returns full health summary WITH all temperatures)
    has_health = bool(re.search(
        r'\b(?:sistem\s+durum\w*|sistem\s+saglig\w*|sistemim\w*\s+(?:durum\w*|saglig\w*|nasil$)|'
        r'bilgisayar\w*\s+(?:durum\w*|saglig\w*|nasil$)|donanim\w*\s+(?:durum\w*|ozet\w*|bilgi\w*|nasil$)|'
        r'genel\s+(?:sistem|donanim)\s+(?:durum\w*|saglig\w*|ozet\w*)|sistem\s+ozet\w*)\b',
        q,
    ))
    if has_health:
        return ('system.local', {'aspect': 'summary'})

    if re.search(r'\b(?:sicaklik\w*|kac\s+derece|termal\w*)\b', q) and (
        has_personal or re.search(r'\b(?:sistem\w*|bilgisayar\w*|donanim\w*|goster|nasil|nedir|kac|tum|butun|hepsi|sensor\w*)\b', q)
    ):
        return ('system.local', {'aspect': 'temps'})

    return None


def _gib(num_bytes):
    if not isinstance(num_bytes, (int, float)) or num_bytes < 0:
        return None
    return round(num_bytes / (1024 ** 3), 1)


def _format_fans(fans):
    if not fans:
        return 'Fan hızı sensörü sistemden okunamadı (donanım veya sürücü RPM sensörü paylaşmıyor olabilir; bu durum fanların durduğu anlamına gelmez).'
    lines = []
    for f in fans:
        title = f"{f.get('name', 'fan')}/{f.get('label', 'fan')}"
        val = f.get('value')
        raw = f.get('rawValue')
        if isinstance(val, (int, float)) and val > 0:
            lines.append(f"• {title}: {int(val)} RPM")
        elif raw is not None and raw == 0:
            lines.append(f"• {title}: 0 RPM (sensör 0 devir bildiriyor; sıfır devir/durgun modda olabilir veya fan takılı olmayabilir)")
        else:
            lines.append(f"• {title}: sensör okunamadı")
    return 'Yerel fan hızları:\n' + '\n'.join(lines)


def _format_network():
    import psutil
    active_if = []
    addrs = psutil.net_if_addrs()
    stats = psutil.net_if_stats()
    for iface, st in sorted(stats.items()):
        if iface == 'lo' or not st.isup:
            continue
        ips = [
            a.address for a in addrs.get(iface, [])
            if getattr(a.family, 'name', '') in ('AF_INET', 'AF_INET6') and not a.address.startswith('fe80:')
        ]
        active_if.append(f"{iface} ({', '.join(ips[:2]) if ips else 'IP yok'})")

    has_route = False
    gateway = ''
    try:
        out = subprocess.run(
            ['/usr/bin/ip', 'route', 'show', 'default'],
            capture_output=True, text=True, timeout=3, check=False,
        )
        if out.returncode == 0 and out.stdout.strip():
            has_route = True
            gateway = out.stdout.strip().splitlines()[0]
    except OSError:
        pass

    dns_ok = False
    tcp_ok = False
    if active_if and has_route:
        resolved_ips = []
        try:
            infos = socket.getaddrinfo('example.com', 443, type=socket.SOCK_STREAM)
            dns_ok = bool(infos)
            resolved_ips = [info[4][0] for info in infos[:2]]
        except OSError:
            dns_ok = False
        # Verify real external reachability with a short-timeout TCP handshake
        # (never equate an active local interface or cached DNS alone with internet access).
        for host_ip in (resolved_ips[:1] + ['1.1.1.1']):
            try:
                with socket.create_connection((host_ip, 443), timeout=1.2):
                    tcp_ok = True
                    break
            except OSError:
                continue

    if not active_if:
        return 'Aktif bir ağ arayüzü görünmüyor; internet bağlantısı yok.'
    if not has_route:
        return f"Aktif yerel ağ arayüzü: {', '.join(active_if)}. Ancak varsayılan ağ geçidi yok; internet bağlantısı görünmüyor."
    if dns_ok and tcp_ok:
        return f"İnternet bağlantısı aktif (DNS ve dış bağlantı doğrulandı). Aktif arayüz: {', '.join(active_if)}."
    if dns_ok and not tcp_ok:
        return f"Yerel ağ arayüzü aktif ({', '.join(active_if)}) ve DNS yanıt veriyor, ancak dış internet bağlantısı (HTTPS/443) doğrulanamadı."
    if tcp_ok and not dns_ok:
        return f"Dış ağ bağlantısı kuruldu ancak DNS çözümlemesi başarısız ({', '.join(active_if)})."
    return f"Yerel ağ arayüzü aktif ({', '.join(active_if)}), ancak internet/DNS erişimi doğrulanamadı."


def execute_local_query(aspect: str) -> str:
    """Execute a strictly read-only local query using TelemetryReader, psutil, and system_info."""
    if '+' in str(aspect or ''):
        if not valid_aspect(aspect):
            raise ValueError('Desteklenmeyen yerel sistem sorgusu.')
        return '\n'.join(execute_local_query(part) for part in aspect.split('+'))
    if aspect not in VALID_ASPECTS:
        raise ValueError('Desteklenmeyen yerel sistem sorgusu.')

    if aspect in ('time', 'date', 'datetime'):
        return format_local_datetime(aspect)

    import psutil
    from .telemetry import TelemetryReader
    from .system_info import inventory, plasma_version, software_info

    if aspect == 'security':
        from .agent.security_investigation import investigate
        return investigate()['summary']
    if aspect == 'network':
        return _format_network()

    if aspect == 'disk':
        from .actions.disks import disk_report
        return disk_report()['text']

    if aspect == 'ram':
        vm = psutil.virtual_memory()
        total = _gib(vm.total)
        used = _gib(vm.used)
        avail = _gib(vm.available)
        return (
            f"RAM kullanımı: %{vm.percent:.1f} "
            f"(kullanılan {used} GiB / toplam {total} GiB, kullanılabilir boş alan {avail} GiB)."
        )

    if aspect == 'kernel':
        sw = software_info()
        distro = sw.get('distribution') or sw.get('distro') or platform.system()
        return f"Kurulu çekirdek (kernel) sürümün: {sw.get('kernel') or platform.release()} ({distro})."

    if aspect == 'os_desktop':
        sw = software_info()
        distro = sw.get('distribution') or sw.get('distro') or platform.system()
        pv = str(plasma_version() or '').replace('plasmashell ', '').strip()
        desktop = sw.get('desktop') or 'Bilinmiyor'
        if pv and 'kde' in desktop.casefold():
            desktop = f"{desktop} (Plasma {pv})"
        session = sw.get('session') or os.environ.get('XDG_SESSION_TYPE') or 'Bilinmiyor'
        return (
            f"İşletim sistemi: {distro}\n"
            f"Masaüstü ortamı: {desktop}\n"
            f"Oturum türü: {session}\n"
            f"Kurulu çekirdek (kernel): {sw.get('kernel') or platform.release()}"
        )

    reader = TelemetryReader()

    # Fast, lightweight CPU-only paths: never spawn lspci, plasmashell --version,
    # or scan unrelated DRM/NVMe/disk devices when answering CPU queries.
    if aspect in ('cpu_temp', 'cpu_usage', 'cpu_info', 'cpu_eval'):
        cpu_name = reader.cpu_name
        if aspect == 'cpu_temp':
            t = reader.read_cpu_temp()
            if t is not None:
                return f"İşlemci sıcaklığı: {t} °C ({cpu_name})."
            return f"İşlemci sıcaklık sensörü okunamadı ({cpu_name}). Desteklenen bir CPU sıcaklık sensörü bulunamadı."

        try:
            usage = psutil.cpu_percent(interval=0.1)
        except (OSError, RuntimeError):
            usage = None
        cores = psutil.cpu_count(logical=False)
        threads = psutil.cpu_count(logical=True)
        core_txt = f", {cores} çekirdek / {threads} iş parçacığı" if cores and threads else ''

        if aspect == 'cpu_usage':
            if usage is None:
                return f"Anlık işlemci (CPU) kullanımı okunamadı ({cpu_name}{core_txt})."
            return f"Anlık işlemci (CPU) kullanımı: %{usage:.1f} ({cpu_name}{core_txt})."

        temp = reader.read_cpu_temp()
        cur_mhz, max_mhz = reader.read_cpu_freq()
        parts = [f"İşlemci: {cpu_name}"]
        if cores and threads:
            parts.append(f"Çekirdek: {cores} fiziksel / {threads} mantıksal")
        if cur_mhz is not None:
            freq_txt = f"{cur_mhz / 1000:.2f} GHz"
            if max_mhz is not None:
                freq_txt += f" (en fazla {max_mhz / 1000:.2f} GHz)"
            parts.append(f"Saat hızı: {freq_txt}")
        parts.append(f"Anlık kullanım: %{usage:.1f}" if usage is not None else "Anlık kullanım: okunamadı")
        parts.append(f"Sıcaklık: {temp} °C" if temp is not None else "Sıcaklık: sensör okunamadı")

        if aspect == 'cpu_eval':
            notes = []
            if isinstance(cores, int) and cores >= 8:
                notes.append(f"{cores} çekirdek / {threads or cores} iş parçacığı yapısı çoklu görev, oyun ve yazılım geliştirme için güçlü bir sınıf sunar.")
            elif isinstance(cores, int) and cores >= 6:
                notes.append(f"{cores} çekirdek / {threads or cores} iş parçacığı yapısı günlük kullanım, oyun ve orta-yoğun işler için dengeli ve yeterli bir düzeydedir.")
            elif isinstance(cores, int) and cores > 0:
                notes.append(f"{cores} çekirdek / {threads or cores} iş parçacığı yapısı temel ve günlük işler için uygundur; ağır çok çekirdekli yüklerde sınırlanabilir.")
            if temp is not None:
                if temp < 65:
                    notes.append(f"Anlık sıcaklık ({temp} °C) rahat aralıkta.")
                elif temp < 85:
                    notes.append(f"Anlık sıcaklık ({temp} °C) yük altında kabul edilebilir aralıkta.")
                else:
                    notes.append(f"Anlık sıcaklık ({temp} °C) yüksek; soğutma ve yük durumu izlenmeli.")
            if notes:
                parts.append("Kısa değerlendirme: " + " ".join(notes))
            parts.append("Not: Bu değerlendirme yerel donanım ve anlık sensör verisine dayanır; başka modellerle kıyaslama için güncel kıyaslama testi gerekir.")
        return '\n'.join(parts)

    sample = reader.sample()
    gpu = sample.get('gpu') or {}

    if aspect == 'gpu_temp':
        t = sample.get('gpuTemp')
        gname = gpu.get('name') or 'GPU'
        if t is not None:
            return f"Ekran kartı (GPU) sıcaklığı: {t} °C ({gname})."
        return f"Ekran kartı sıcaklık sensörü okunamadı ({gname})."

    if aspect == 'gpu_usage':
        gname = gpu.get('name') or 'GPU'
        if gpu.get('usageKind') == 'awake' and gpu.get('usage') is None:  # a share needs two readings
            time.sleep(0.25)
            gpu = reader.gpu()
        u = gpu.get('usage')
        vram_u, vram_t = _gib(gpu.get('vramUsed')), _gib(gpu.get('vramTotal'))
        vram_str = f" · VRAM: {vram_u} / {vram_t} GiB" if vram_u is not None and vram_t is not None else ''
        if u is not None and gpu.get('usageKind') == 'awake':
            return f"Ekran kartı (GPU) zamanın %{u:g} kadarında etkindi ({gname}; yükün üst sınırıdır)."
        if u is not None:
            return f"Ekran kartı (GPU) kullanımı: %{u:g} ({gname}{vram_str})."
        return f"Ekran kartı kullanım sayacı okunamadı ({gname}{vram_str})."

    if aspect == 'gpu_info':
        gname = gpu.get('name') or ''
        if not gname or gname == 'GPU':
            inv = inventory()
            gname = (inv.get('gpus')[0] if inv.get('gpus') else 'Bilinmiyor')
        u = gpu.get('usage')
        t = sample.get('gpuTemp')
        vram_u, vram_t = _gib(gpu.get('vramUsed')), _gib(gpu.get('vramTotal'))
        parts = [f"Ekran kartı (GPU): {gname}"]
        if vram_t is not None:
            parts.append(f"VRAM: {vram_u} / {vram_t} GiB" if vram_u is not None else f"VRAM: {vram_t} GiB")
        parts.append(f"Kullanım: %{u:g}" if u is not None else "Kullanım: sensör okunamadı")
        parts.append(f"Sıcaklık: {t} °C" if t is not None else "Sıcaklık: sensör okunamadı")
        return '\n'.join(parts)

    if aspect == 'fans':
        return _format_fans(sample.get('fans') or [])

    def _hwmon_lookup():
        try:
            from .system_info import read_hwmon_thermal_sensors
            return read_hwmon_thermal_sensors()
        except Exception:
            return []

    def _match_hwmon(sensor_item: dict, hw_list: list[dict]) -> dict:
        title_low = str(sensor_item.get('title') or '').casefold()
        raw_name = str(sensor_item.get('name') or '').casefold()
        raw_label = str(sensor_item.get('label') or '').casefold()
        for h in hw_list:
            chip = str(h.get('chip') or '').casefold()
            lbl = str(h.get('label') or '').casefold()
            if raw_name and raw_label and chip == raw_name and lbl == raw_label:
                return h
        for h in hw_list:
            chip = str(h.get('chip') or '').casefold()
            lbl = str(h.get('label') or '').casefold()
            if lbl and lbl in title_low and (chip in title_low or (chip == 'nvme' and ('nvme' in title_low or 'ssd' in title_low)) or (chip == 'amdgpu' and 'gpu' in title_low) or (chip == 'k10temp' and ('cpu' in title_low or 'işlemci' in title_low))):
                return h
        return {}

    if aspect == 'temps':
        friendly = sample.get('allTemperatures') or sample.get('friendlyTemperatures') or []
        raw_temps = sample.get('temperatures') or []
        sensors_out = friendly if friendly else [
            {'title': f"{t.get('name', 'sensör')}/{t.get('label', 'temp')}", 'value': t.get('value'), 'name': t.get('name', ''), 'label': t.get('label', '')}
            for t in raw_temps if t.get('value') is not None
        ]
        if not sensors_out:
            return 'Sistemden okunabilen bir sıcaklık sensörü bulunamadı.'
        hw_list = _hwmon_lookup()
        hot_sensors = []
        warm_sensors = []
        chart_items = []
        for s in sensors_out:
            val = float(s['value'])
            hm = _match_hwmon(s, hw_list)
            label_tr, tone = _assess_temp(
                s['title'], val,
                max_c=hm.get('max_c'),
                crit_c=hm.get('crit_c'),
                threshold_source=str(hm.get('threshold_source') or ''),
            )
            if tone == 'danger':
                hot_sensors.append(f"{s['title']} ({val:g} °C)")
            elif tone == 'warning':
                warm_sensors.append(f"{s['title']} ({val:g} °C)")
            chart_items.append({
                'label': s['title'],
                'value': round(val, 1),
                'displayValue': f"{val:g} °C · {label_tr}",
                'tone': tone,
            })
        fans = sample.get('fans') or []
        if fans:
            fan_parts = []
            for f in fans:
                fname = f"{f.get('name', 'fan')}/{f.get('label', 'fan')}"
                if isinstance(f.get('value'), (int, float)) and f['value'] > 0:
                    fan_parts.append(f"{fname}: {int(f['value'])} RPM")
                else:
                    fan_parts.append(f"{fname}: {f.get('status') or 'Ölçülemiyor'}")
            fan_summary = '; '.join(fan_parts)
        else:
            fan_summary = 'Okunabilir fan devir sensörü bulunamadı'
        if hot_sensors:
            lead = f"Sıcaklık durumu dikkat gerektiriyor: {', '.join(hot_sensors)} yüksek aralıkta."
            overall_tone, overall_badge = 'danger', 'Yüksek Sıcaklık'
        elif warm_sensors:
            lead = f"Genel sıcaklıklar dengeli; {', '.join(warm_sensors)} ılık aralıkta seyrediyor."
            overall_tone, overall_badge = 'warning', 'Ilık'
        else:
            lead = f"Tüm {len(sensors_out)} yerel sıcaklık sensörü serin ve normal aralıkta."
            overall_tone, overall_badge = 'success', 'Normal'
        temp_chart = json.dumps({
            'type': 'horizontal_bar',
            'title': f'Yerel sıcaklık sensörleri ({len(sensors_out)} sensör)',
            'subtitle': f'Fanlar: {fan_summary}',
            'unit': '°C',
            'maxValue': max(100.0, max(float(s['value']) for s in sensors_out) + 10.0),
            'items': chart_items,
        }, ensure_ascii=False)
        card = json.dumps({
            'title': 'Termal Değerlendirme',
            'tone': overall_tone,
            'badge': overall_badge,
            'summary': lead,
            'items': [
                {'label': 'Sensör sayısı', 'value': f'{len(sensors_out)} aktif sensör okundu', 'tone': 'info'},
                {'label': 'Fanlar', 'value': fan_summary, 'tone': 'neutral'},
            ],
        }, ensure_ascii=False)
        return f"{lead}\n\n```yaver-card\n{card}\n```\n\n```yaver-chart\n{temp_chart}\n```"

    # Broad system-health summary: compact modern card + usage bars + temperature chart + assessment
    vm = psutil.virtual_memory()
    try:
        sw = psutil.swap_memory()
    except OSError:
        sw = None
    cpu_pct = psutil.cpu_percent(interval=0.1)
    cur_mhz, max_mhz = reader.read_cpu_freq()
    sw_info = software_info()
    distro = sw_info.get('distribution') or sw_info.get('distro') or platform.system()
    cpu_temp = sample.get('cpuTemp')
    cpu_freq_txt = f" · {cur_mhz / 1000:.2f} GHz" if cur_mhz else ""
    cpu_temp_txt = f" · {cpu_temp:g} °C" if cpu_temp is not None else " · sıcaklık ölçülemiyor"

    gname = gpu.get('name') or ''
    if not gname or gname == 'GPU':
        inv = inventory()
        gname = (inv.get('gpus')[0] if inv.get('gpus') else 'Bilinmiyor')
    gpu_u = gpu.get('usage')
    gpu_t = sample.get('gpuTemp')
    vram_u, vram_t = _gib(gpu.get('vramUsed')), _gib(gpu.get('vramTotal'))
    gpu_parts = [f"%{gpu_u:g} yük" if gpu_u is not None else "kullanım ölçülemiyor"]
    if vram_u is not None and vram_t is not None:
        gpu_parts.append(f"VRAM {vram_u}/{vram_t} GiB")
    gpu_parts.append(f"{gpu_t:g} °C" if gpu_t is not None else "sıcaklık ölçülemiyor")
    if gpu.get('powerWatts') is not None:
        gpu_parts.append(f"{gpu['powerWatts']} W")

    swap_txt = (
        f" · Swap {_gib(sw.used)}/{_gib(sw.total)} GiB (%{sw.percent:.0f})"
        if sw and sw.total > 0
        else ""
    )

    storage_summary = ""
    root_disk_pct = None
    try:
        du = psutil.disk_usage('/')
        root_disk_pct = float(du.percent)
        storage_summary = f"Kök (/): {_gib(du.used)} / {_gib(du.total)} GiB (%{du.percent:.1f}, {_gib(du.free)} GiB boş)"
    except OSError:
        storage_summary = "Okunamadı"
    try:
        from .actions.disks import disk_report
        drep = disk_report()
        dlines = [ln.strip() for ln in str(drep.get('text') or '').splitlines() if ln.strip()]
        if dlines:
            storage_summary = " | ".join(dlines[:3])
    except Exception:
        pass

    friendly = sample.get('allTemperatures') or sample.get('friendlyTemperatures') or []
    fans = sample.get('fans') or []
    if fans:
        fan_items = [
            f"{f.get('name','fan')}/{f.get('label','fan')}: {int(f['value'])} RPM"
            if isinstance(f.get('value'), (int, float)) and f['value'] > 0
            else f"{f.get('name','fan')}/{f.get('label','fan')}: {f.get('status') or 'Ölçülemiyor'}"
            for f in fans
        ]
        fans_val = "; ".join(fan_items)
    else:
        fans_val = "Okunabilir fan devir sensörü bulunamadı"

    # Build usage bars chart (real metrics only)
    usage_items = [
        {
            'label': 'İşlemci (CPU)',
            'value': round(float(cpu_pct), 1),
            'max': 100.0,
            'displayValue': f"%{cpu_pct:.1f}" + (f" · {cur_mhz / 1000:.2f} GHz" if cur_mhz else ""),
            'tone': _usage_tone(float(cpu_pct)),
        },
        {
            'label': 'Bellek (RAM)',
            'value': round(float(vm.percent), 1),
            'max': 100.0,
            'displayValue': f"%{vm.percent:.1f} ({_gib(vm.used)}/{_gib(vm.total)} GiB)",
            'tone': _usage_tone(float(vm.percent)),
        },
    ]
    if gpu_u is not None:
        usage_items.append({
            'label': 'Ekran kartı (GPU)',
            'value': round(float(gpu_u), 1),
            'max': 100.0,
            'displayValue': f"%{gpu_u:g}" + (f" · {gpu['powerWatts']} W" if gpu.get('powerWatts') is not None else ""),
            'tone': _usage_tone(float(gpu_u)),
        })
    if vram_u is not None and vram_t:
        vram_pct = round((vram_u / max(vram_t, 0.01)) * 100.0, 1)
        usage_items.append({
            'label': 'VRAM',
            'value': vram_pct,
            'max': 100.0,
            'displayValue': f"%{vram_pct:.1f} ({vram_u}/{vram_t} GiB)",
            'tone': _usage_tone(vram_pct),
        })
    if root_disk_pct is not None:
        usage_items.append({
            'label': 'Depolama (/)',
            'value': round(root_disk_pct, 1),
            'max': 100.0,
            'displayValue': f"%{root_disk_pct:.1f}",
            'tone': _usage_tone(root_disk_pct),
        })

    # Build thermal chart & overall health status
    hw_list = _hwmon_lookup()
    temp_chart_items = []
    hot_alerts = []
    warm_alerts = []
    for s in friendly:
        val = float(s['value'])
        hm = _match_hwmon(s, hw_list)
        lbl, t_tone = _assess_temp(
            s['title'], val,
            max_c=hm.get('max_c'),
            crit_c=hm.get('crit_c'),
            threshold_source=str(hm.get('threshold_source') or ''),
        )
        if t_tone == 'danger':
            hot_alerts.append(f"{s['title']} {val:g} °C")
        elif t_tone == 'warning':
            warm_alerts.append(f"{s['title']} {val:g} °C")
        temp_chart_items.append({
            'label': s['title'],
            'value': round(val, 1),
            'displayValue': f"{val:g} °C · {lbl}",
            'tone': t_tone,
        })

    high_load = (cpu_pct >= 85.0 or vm.percent >= 85.0 or (root_disk_pct is not None and root_disk_pct >= 90.0))
    if hot_alerts or high_load:
        health_tone, health_badge = 'danger', 'Dikkat'
        issues = hot_alerts + ([f"CPU %{cpu_pct:.0f}"] if cpu_pct >= 85.0 else []) + ([f"RAM %{vm.percent:.0f}"] if vm.percent >= 85.0 else [])
        assessment = f"Sistemde dikkat edilmesi gereken değerler var: {', '.join(issues)}."
    elif warm_alerts or cpu_pct >= 65.0 or vm.percent >= 75.0:
        health_tone, health_badge = 'warning', 'Dengeli / Ilık'
        note_bits = warm_alerts[:2]
        assessment = (
            f"Sistem genel olarak sağlıklı; {', '.join(note_bits)} ılık aralıkta izlenebilir."
            if note_bits else "Sistem genel olarak sağlıklı, kaynak kullanımı orta düzeyde."
        )
    else:
        health_tone, health_badge = 'success', 'Sağlıklı'
        assessment = (
            f"Sistem sağlığı iyi: işlemci %{cpu_pct:.1f}, bellek %{vm.percent:.1f}"
            + (f", CPU {cpu_temp:g} °C" if cpu_temp is not None else "")
            + (f", GPU {gpu_t:g} °C" if gpu_t is not None else "")
            + " ile normal aralıkta."
        )

    temps_summary_val = (
        f"{len(friendly)} sensör okundu · " + ("Yüksek: " + ", ".join(hot_alerts) if hot_alerts else ("Ilık: " + ", ".join(warm_alerts[:2]) if warm_alerts else "tümü normal aralıkta"))
        if friendly else "Okunabilir sıcaklık sensörü bulunamadı"
    )

    health_card = json.dumps({
        'title': 'Sistem Sağlığı Özeti',
        'subtitle': f"{distro} · Çekirdek {sw_info.get('kernel')} · {sw_info.get('desktop')} / {sw_info.get('session')}",
        'tone': health_tone,
        'badge': health_badge,
        'summary': assessment,
        'items': [
            {'label': 'İşlemci (CPU)', 'value': f"{reader.cpu_name} — %{cpu_pct:.1f}{cpu_freq_txt}{cpu_temp_txt}", 'tone': _usage_tone(float(cpu_pct))},
            {'label': 'Ekran kartı (GPU)', 'value': f"{gname} — {', '.join(gpu_parts)}", 'tone': _usage_tone(float(gpu_u)) if gpu_u is not None else 'neutral'},
            {'label': 'Bellek (RAM)', 'value': f"{_gib(vm.used)} / {_gib(vm.total)} GiB (%{vm.percent:.1f}, boş {_gib(vm.available)} GiB){swap_txt}", 'tone': _usage_tone(float(vm.percent))},
            {'label': 'Depolama', 'value': storage_summary, 'tone': _usage_tone(root_disk_pct) if root_disk_pct is not None else 'neutral'},
            {'label': 'Sıcaklık sensörleri', 'value': temps_summary_val, 'tone': 'danger' if hot_alerts else ('warning' if warm_alerts else 'success')},
            {'label': 'Fanlar', 'value': fans_val, 'tone': 'neutral'},
        ],
    }, ensure_ascii=False)

    usage_chart = json.dumps({
        'type': 'progress',
        'title': 'Kaynak Kullanımı',
        'subtitle': 'Anlık doğrulanmış donanım kullanım oranları',
        'unit': '%',
        'maxValue': 100.0,
        'items': usage_items,
    }, ensure_ascii=False)

    blocks = [
        assessment,
        f"```yaver-card\n{health_card}\n```",
        f"```yaver-chart\n{usage_chart}\n```",
    ]
    if temp_chart_items:
        temp_chart = json.dumps({
            'type': 'horizontal_bar',
            'title': f'Sıcaklık Sensörleri ve Değerlendirme ({len(temp_chart_items)} sensör)',
            'subtitle': 'Sensör sınıfına göre anlık termal durum',
            'unit': '°C',
            'maxValue': max(100.0, max(float(s['value']) for s in friendly) + 10.0),
            'items': temp_chart_items,
        }, ensure_ascii=False)
        blocks.append(f"```yaver-chart\n{temp_chart}\n```")

    return "\n\n".join(blocks)

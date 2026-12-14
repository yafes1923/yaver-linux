"""Safe model-provider error taxonomy; HTTP throttling is NEVER confused with account quota.

Upstream Provenance & License Notice:
- `CONTEXT_LENGTH_MARKERS` phrasing heuristic selectively adapted from Stanford OpenYaver
  (`https://github.com/open-jarvis/OpenYaver`, commit `556ddf32456bdf5c40195714a3385b339b5f98f9`,
  `src/openjarvis/engine/_base.py`, Apache-2.0), extended into Yaver Linux's full Turkish
  provider error taxonomy without ever auto-switching to paid API usage.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import re
import time
from typing import Any

from ..time_format import TURKEY_TZ

UNKNOWN = 'İşlem tamamlanamadı. Kesin hata nedeni belirlenemedi. Ayrıntılar İşlem Kayıtları bölümünde.'

_RESET_DURATION_RE = re.compile(
    r'(?:resets?\s+in|try\s+again\s+in|available\s+in|in)\s+'
    r'(?:(?P<days>\d+)\s*d(?:ays?)?\s*)?'
    r'(?:(?P<hours>\d+)\s*h(?:ours?|r|rs)?\s*)?'
    r'(?:(?P<mins>\d+)\s*m(?:in(?:ute)?s?)?\s*)?'
    r'(?:(?P<secs>\d+)\s*s(?:ec(?:ond)?s?)?)?',
    re.I,
)


def parse_quota_reset(raw_text: str, *, now: datetime | None = None) -> dict[str, Any]:
    """Parse provider reset duration/timestamp into an exact Europe/Istanbul (TSİ) reset time."""
    text = str(raw_text or '').strip()
    now_dt = (now or datetime.now(TURKEY_TZ)).astimezone(TURKEY_TZ)
    if not text:
        return {'reset_seconds': 0, 'reset_ts': 0.0, 'reset_trt': '', 'remaining_tr': ''}

    # 1. Relative duration ("Resets in 40m53s", "Resets in 1h 12m", "in 90s")
    for m in _RESET_DURATION_RE.finditer(text):
        d = int(m.group('days') or 0)
        h = int(m.group('hours') or 0)
        mn = int(m.group('mins') or 0)
        s = int(m.group('secs') or 0)
        total_s = d * 86400 + h * 3600 + mn * 60 + s
        if total_s <= 0:
            continue
        target = now_dt + timedelta(seconds=total_s)
        if target.date() == now_dt.date():
            trt_str = target.strftime('%H:%M TSİ')
        else:
            trt_str = target.strftime('%d.%m %H:%M TSİ')
        if total_s >= 3600:
            hrs = total_s // 3600
            rem_m = round((total_s % 3600) / 60)
            rem_tr = f'{hrs} saat {rem_m} dakika' if rem_m else f'{hrs} saat'
        elif total_s >= 60:
            rem_m = max(1, round(total_s / 60))
            rem_tr = f'yaklaşık {rem_m} dakika'
        else:
            rem_tr = f'{total_s} saniye'
        return {
            'reset_seconds': total_s,
            'reset_ts': target.timestamp(),
            'reset_trt': trt_str,
            'remaining_tr': rem_tr,
        }

    # 2. ISO-8601 timestamp fallback
    iso_m = re.search(r'(20\d{2}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2}))', text)
    if iso_m:
        try:
            target = datetime.fromisoformat(iso_m.group(1).replace('Z', '+00:00')).astimezone(TURKEY_TZ)
            delta_s = max(0, int((target - now_dt).total_seconds()))
            trt_str = target.strftime('%H:%M TSİ') if target.date() == now_dt.date() else target.strftime('%d.%m %H:%M TSİ')
            rem_m = max(1, round(delta_s / 60)) if delta_s >= 60 else delta_s
            rem_tr = (f'yaklaşık {rem_m} dakika' if delta_s >= 60 else f'{delta_s} saniye') if delta_s > 0 else ''
            return {
                'reset_seconds': delta_s,
                'reset_ts': target.timestamp(),
                'reset_trt': trt_str,
                'remaining_tr': rem_tr,
            }
        except ValueError:
            pass
    return {'reset_seconds': 0, 'reset_ts': 0.0, 'reset_trt': '', 'remaining_tr': ''}


def format_turkish_quota_message(
    *,
    provider_label: str,
    model_label: str = '',
    raw_error: str = '',
    is_model_scoped: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build a concise Turkish quota message with exact model/provider scope and TRT reset time.

    Raw English provider messages are retained strictly in `technical_detail`, never in normal chat.
    """
    reset = parse_quota_reset(raw_error, now=now)
    reset_clause = ''
    if reset['reset_trt'] and reset['remaining_tr']:
        reset_clause = f" {reset['remaining_tr'].capitalize()} sonra ({reset['reset_trt']}) yenilenecek."
    elif reset['reset_trt']:
        reset_clause = f" Yenilenme zamanı: {reset['reset_trt']}."

    if is_model_scoped and model_label:
        msg = (
            f"{provider_label} bağlantısı aktif ancak seçili model ({model_label}) şu anda kullanım sınırına ulaştı.{reset_clause} "
            "Hesabındaki diğer modeller kullanılabilir olabilir; Ayarlar'dan başka bir model seçebilir veya "
            "yerel sistem, hafıza, hava durumu ve haber işlemlerini kotasız kullanmaya devam edebilirsin."
        )
        scope = 'model'
    elif model_label:
        msg = (
            f"{provider_label} ({model_label}) kullanım sınırına ulaştı.{reset_clause} "
            "Ücretli API'ye otomatik geçilmez; kota yenilendiğinde veya başka bir abonelik sağlayıcısı seçtiğinde tekrar deneyebilirsin."
        )
        scope = 'model'
    else:
        msg = (
            f"{provider_label} kullanım sınırına ulaştı.{reset_clause} "
            "Ücretli API'ye otomatik geçilmez; kota yenilendiğinde veya başka bir sağlayıcı seçtiğinde tekrar deneyebilirsin."
        )
        scope = 'provider'

    return {
        'message_tr': msg,
        'technical_detail': str(raw_error or '').strip()[:400],
        'reset_trt': reset['reset_trt'],
        'reset_ts': reset['reset_ts'],
        'reset_seconds': reset['reset_seconds'],
        'remaining_tr': reset['remaining_tr'],
        'scope': scope,
    }

CONTEXT_LENGTH_MARKERS: tuple[str, ...] = (
    'context length',
    'maximum context',
    'context window',
    'maximum_context',
    'context_length_exceeded',
    'prompt is too long',
    'bağlam sınırı',
)


def looks_like_context_length_error(text: str) -> bool:
    low = (text or '').casefold()
    return any(marker in low for marker in CONTEXT_LENGTH_MARKERS)


def model_failure(error) -> tuple[str, str]:
    """Classify provider/transport/protocol errors into a clear taxonomy with natural Turkish messages.

    Taxonomy categories:
    - `context_overflow`: Prompt/conversation exceeded model context window.
    - `model_quota`: Subscription/account quota exhaustion (NEVER confused with network/auth/429).
    - `model_rate_limit`: Temporary HTTP 429 / request rate throttling.
    - `model_auth` / `model_access`: Authentication or model permission failure.
    - `provider_outage`: Remote provider 502/503/504 / service unavailable / overloaded.
    - `unsupported_model`: Requested model does not exist or is unsupported for this account.
    - `malformed_response`: Corrupt JSON, invalid payload, or empty unexpected response.
    - `tool_protocol_failure`: Tool schema or function-call protocol error.
    - `cancelled`: User or system cancelled the request.
    - `model_timeout` / `dns` / `tls` / `network` / `unknown`.
    """
    if isinstance(error, dict):
        code = str(error.get('codexErrorInfo') or error.get('code') or '').strip().casefold()
        if code in ('usagelimitexceeded', 'usage_limit_exceeded', 'quota_exceeded', 'insufficient_quota'):
            return (
                'model_quota',
                'Yapay zekâ modelinin kullanım sınırına ulaşıldı. Abonelik kotan yenilendiğinde tekrar deneyebilirsin; ücretli API’ye otomatik geçilmez.',
            )
        if code in ('context_length_exceeded', 'context_overflow'):
            return (
                'context_overflow',
                'Bu konuşma veya istek seçili modelin bağlam sınırını aştı. Yeni sohbet açabilir veya isteği parçalayarak gönderebilirsin.',
            )
        if code in ('model_not_found', 'unsupported_model'):
            return (
                'unsupported_model',
                'Seçili yapay zekâ modeli bu hesapta desteklenmiyor veya bulunamadı. Ayarlardan başka bir model seç.',
            )

    text = str(error or '').casefold()

    if looks_like_context_length_error(text):
        return (
            'context_overflow',
            'Bu konuşma veya istek seçili modelin bağlam sınırını aştı. Yeni sohbet açabilir veya isteği parçalayarak gönderebilirsin.',
        )

    for category, terms, message in (
        (
            'cancelled',
            ('cancelled', 'canceled', 'aborted by user', 'iptal edildi', 'request aborted'),
            'İstek iptal edildi.',
        ),
        (
            'model_quota',
            ('usagelimitexceeded', 'usage_limit', 'quota_exceeded', 'usage limit', 'insufficient_quota', 'billing_hard_limit'),
            'Yapay zekâ modelinin kullanım sınırına ulaşıldı. Model bağlantısı yeniden kullanılabilir olduğunda tekrar deneyebilirsin.',
        ),
        (
            'model_rate_limit',
            ('429', 'too many requests', 'rate_limit', 'ratelimit'),
            'Model sağlayıcısının istek hız sınırına ulaşıldı. Biraz sonra tekrar deneyebilirsin.',
        ),
        (
            'model_auth',
            ('401', 'invalid_grant', 'token expired', 'invalid_api_key', 'unauthorized', 'authentication failed'),
            'Yapay zekâ modelinin oturumu doğrulanamadı. Yeniden giriş gerekli.',
        ),
        (
            'model_access',
            ('403', 'permission denied', 'access_denied'),
            'Seçili modele erişim izni doğrulanamadı. Hesap bağlantını kontrol et.',
        ),
        (
            'unsupported_model',
            ('model_not_found', 'unsupported model', 'does not exist', 'unknown model', 'invalid model'),
            'Seçili yapay zekâ modeli bu hesapta desteklenmiyor veya bulunamadı. Ayarlardan başka bir model seç.',
        ),
        (
            'provider_outage',
            ('502', '503', '504', 'service unavailable', 'bad gateway', 'gateway timeout', 'overloaded', 'server_error', '500 internal'),
            'Model sağlayıcısında geçici sunucu kesintisi veya yoğunluk var. Biraz sonra tekrar dene.',
        ),
        (
            'tool_protocol_failure',
            ('tool_call', 'function_call', 'invalid tool', 'tool schema', 'protocol error', 'json-rpc'),
            'Model ile araç protokolü arasında iletişim hatası oluştu. İşlem güvenli biçimde durduruldu.',
        ),
        (
            'malformed_response',
            ('malformed', 'jsondecodeerror', 'invalid json', 'unexpected end of json', 'empty response', 'corrupt payload'),
            'Model sağlayıcısından bozuk veya eksik yanıt alındı. İşlem tamamlanamadı.',
        ),
        (
            'model_timeout',
            ('timeout', 'timed out', 'zaman aşımı', 'zaman aşımına'),
            'Yapay zekâ modeli zamanında yanıt vermedi. İşlem tamamlanamadı.',
        ),
        (
            'dns',
            ('dns', 'name resolution', 'resolve host', 'temporary failure in name resolution'),
            'Sunucu adresi çözümlenemedi (DNS). İnternet bağlantını kontrol et.',
        ),
        (
            'tls',
            ('tls', 'certificate', 'ssl'),
            'Güvenli bağlantı kurulamadı (TLS). İşlem tamamlanamadı.',
        ),
        (
            'thread_state',
            (
                'compacting', 'compaction', 'thread_not_found', 'thread not found',
                'conversation not found', 'active turn', 'turn in progress',
                'already running', 'stream closed', 'unexpected eof', 'disconnected',
            ),
            'Sohbet oturumu sıkıştırma veya geçici bağlantı kopması nedeniyle kesildi. Temiz oturumla tekrar denenebilir.',
        ),
        (
            'network',
            ('network is unreachable', 'connection refused', 'connection reset', 'connection aborted', 'broken pipe'),
            'Model sunucusuna bağlantı kurulamadı. İnternet bağlantını kontrol et.',
        ),
    ):
        if any(t in text for t in terms):
            return category, message
    return 'unknown', UNKNOWN

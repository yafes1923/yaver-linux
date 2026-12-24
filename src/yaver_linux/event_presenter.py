"""Transform raw diagnostic events into human-readable Turkish log entries while
preserving full sanitized technical details for the optional developer view.
"""
import json
import re
from .diagnostics import sanitize
from .network.news_outcome import message as news_message
from .time_format import format_duration_ms, format_local_date, format_local_datetime, format_local_time

_LOW_LEVEL_RESEARCH_STAGES = {
    'decision_started', 'model_phase', 'decision', 'synthesis', 'grounding',
    'review_dimension', 'review', 'presentation', 'model_stage_skipped',
    'comparison_completion', 'draft_recovery', 'targeted_retry',
    'supplement_contribution', 'supplement_skipped', 'review_skipped',
}

_NOISY_VOICE_PREFIXES = (
    'Mikrofon etkinliği değişti',
    'Mikrofon kaydı başladı',
    'Mikrofon kaydı durdu',
    'Qt mikrofon durumu',
    'Ses durumu değişti:',
    'Qt çıkış durumu',
    'Oynatma başladı',
    'Seslendirme tamamlandı; sonraki duruma geçiliyor',
    'Ses bağlantısı kullanıcı isteğiyle yeniden başlatılıyor',
    'Pocket TTS kontrollü yeniden başlatılıyor',
)

_NOISY_CHAT_PREFIXES = (
    "Mesaj Codex'e gönderiliyor",
    "Onaylanan ekran karesi RAM üzerinden Codex'e gönderiliyor",
    'Yeni geçici sohbet başlatıldı',
)


def _strip_json_suffix(text):
    cleaned = re.sub(r'\s*·\s*\{.*$', '', str(text or '')).strip()
    cleaned = re.sub(r'\s*\{.*$', '', cleaned).strip()
    return cleaned


def _translate_event(event):
    """Return (summary, category, level) or None if low-level noise for simple view."""
    kind = str(event.get('kind') or '')
    level = str(event.get('level') or ('Hata' if kind == 'hata' else 'Uyarı' if kind in ('uyarı', 'güvenlik') else 'Bilgi'))
    detail = sanitize(str(event.get('detail') or '')).strip()

    if kind == 'ekran_tanı':
        return None

    if kind == 'hata_kategorisi':
        return None

    if kind == 'araştırma_tanı':
        try:
            obj = json.loads(detail)
        except (ValueError, TypeError):
            return None
        if not isinstance(obj, dict):
            return None
        stage = str(obj.get('stage') or '')
        if stage in _LOW_LEVEL_RESEARCH_STAGES or not stage:
            return None
        if stage == 'news_result':
            verified=int(obj.get('verified') or 0)
            summary=news_message(obj.get('reason'))
            if verified:
                summary+=f' · {verified} doğrulanmış gelişme'
            return summary,'Araştırma','Bilgi' if obj.get('reason')=='complete' else 'Uyarı'
        if stage == 'timing_summary':
            total_ms = obj.get('total_ms') or obj.get('duration_ms')
            dur = format_duration_ms(total_ms) if total_ms else ''
            msg = f'Sorunuz yanıtlandı · {dur}' if dur else 'Sorunuz yanıtlandı'
            return msg, 'Sohbet', 'Bilgi'
        if stage == 'completed':
            sources = int(obj.get('sources') or 0)
            verified = int(obj.get('verified_claims') or 0)
            if verified <= 0:
                return 'İnternet araştırması yeterli kanıt bulamadı', 'Araştırma', 'Uyarı'
            msg = f'İnternet araştırması tamamlandı · {sources} kaynak' if sources else 'İnternet araştırması tamamlandı'
            return msg, 'Araştırma', 'Bilgi'
        if stage in ('failed', 'model_failed', 'model_contract_rejected'):
            return 'İnternet araştırması tamamlanamadı', 'Araştırma', 'Hata'
        return None

    if kind == 'ekran':
        return None

    if kind == 'sohbet':
        head = _strip_json_suffix(detail)
        if not head or any(head.startswith(p) for p in _NOISY_CHAT_PREFIXES):
            return None
        if head == 'Yanıt durumu: completed':
            return 'Soru yanıtlandı', 'Sohbet', 'Bilgi'
        if head == 'Yanıt durumu: failed':
            return 'İşlem başarısız oldu', 'Sohbet', 'Hata'
        if head == 'Yanıt durumu: interrupted':
            return 'Yanıt durduruldu', 'Sohbet', 'Uyarı'
        return head, 'Sohbet', level

    if kind == 'ses':
        head = _strip_json_suffix(detail)
        if not head:
            return None
        if any(head.startswith(p) for p in _NOISY_VOICE_PREFIXES):
            return None
        if head.startswith('Oynatma tamamlandı'):
            return 'Sesli yanıt tamamlandı', 'Ses', 'Bilgi'
        if head.startswith('Ses kullanıcı tarafından kesildi'):
            return 'Sesli yanıt durduruldu', 'Ses', 'Bilgi'
        if head.startswith('Ses işlemi duraklatıldı'):
            return head, 'Ses', 'Hata'
        if head.startswith('Oynatma tamamlanma süresi aşıldı'):
            return 'Sesli yanıt oynatma zaman aşımına uğradı', 'Ses', 'Uyarı'
        if 'hata' in head.lower() or 'başarısız' in head.lower() or 'kullanılamadı' in head.lower():
            return head, 'Ses', 'Hata'
        return head, 'Ses', level

    head = _strip_json_suffix(detail)
    if not head:
        return None
    # Hide internal request IDs or pure JSON strings from simple view
    if head.startswith('{') and head.endswith('}'):
        return None
    head = re.sub(r'\b[0-9a-f]{24,32}\b', '', head).strip(' ·:-')
    if not head:
        return None
    cat_map = {
        'bağlantı': 'Bağlantı',
        'uygulama': 'Uygulama',
        'sohbet': 'Sohbet',
        'güvenlik': 'Güvenlik',
        'ayar': 'Ayarlar',
        'hata': 'Hata',
        'uyarı': 'Uyarı',
    }
    return head, cat_map.get(kind, 'Sistem'), level


def summarize_events(raw_events, *, tz_name=None):
    """Build clean, grouped, human-readable Turkish log rows from real EventStore records."""
    out = []
    finished_news=set()
    events_by_id={}
    for index,event in enumerate(raw_events or ()):
        if event.get('kind')=='araştırma_tanı':
            try:detail=json.loads(event.get('detail',''))
            except (ValueError,TypeError):continue
            if isinstance(detail,dict) and detail.get('request_id'):
                events_by_id[index]=detail
                if detail.get('stage')=='news_result':
                    finished_news.add(detail['request_id'])
    for index,event in enumerate(raw_events or ()):
        detail=events_by_id.get(index,{})
        if detail.get('request_id') in finished_news and detail.get('stage') in (
            'timing_summary','completed','failed','model_failed','model_contract_rejected'):
            continue
        translated = _translate_event(event)
        if not translated:
            continue
        summary, category, level = translated
        raw_time = event.get('time', '')
        hhmm = format_local_time(raw_time, tz_name=tz_name)
        day_label = format_local_date(raw_time, tz_name=tz_name)
        full_time = format_local_datetime(raw_time, tz_name=tz_name)
        if (event.get('kind')=='sohbet' and summary in ('Soru yanıtlandı','İşlem başarısız oldu')
                and any(events_by_id.get(i,{}).get('stage')=='completed'
                        and events_by_id[i]['request_id'] in finished_news
                        for i in (index-1,index+1))):
            continue
        # Avoid duplicate generic "Soru yanıtlandı" right next to a detailed timing summary in the same minute.
        if (
            out
            and out[-1]['time'] == hhmm
            and out[-1]['date'] == day_label
            and (
                (summary == 'Soru yanıtlandı' and out[-1]['summary'].startswith('Sorunuz yanıtlandı'))
                or (summary.startswith('Sorunuz yanıtlandı') and out[-1]['summary'] == 'Soru yanıtlandı')
            )
        ):
            if summary.startswith('Sorunuz yanıtlandı'):
                out[-1]['summary'] = summary
            continue
        # Collapse consecutive identical entries on the same day cleanly.
        if out and out[-1]['summary'] == summary and out[-1]['date'] == day_label and out[-1]['level'] == level:
            out[-1]['count'] += int(event.get('count') or 1)
            continue
        out.append({
            'time': hhmm,
            'date': day_label,
            'fullTime': full_time,
            'summary': summary,
            'category': category,
            'level': level,
            'count': int(event.get('count') or 1),
        })
    for row in out:
        if row['count'] > 1:
            row['summary'] = f"{row['summary']} (×{row['count']})"
    return out


def technical_events(raw_events, *, tz_name=None):
    """Preserve all sanitized technical events with local formatted timestamps."""
    out = []
    for event in raw_events or ():
        raw_time = event.get('time', '')
        kind = str(event.get('kind') or '')
        level = str(event.get('level') or ('Hata' if kind == 'hata' else 'Uyarı' if kind in ('uyarı', 'güvenlik') else 'Bilgi'))
        detail = sanitize(str(event.get('detail') or ''))
        out.append({
            'time': format_local_time(raw_time, tz_name=tz_name),
            'fullTime': format_local_datetime(raw_time, tz_name=tz_name),
            'kind': kind,
            'level': level,
            'detail': detail,
            'count': int(event.get('count') or 1),
            'firstTime': format_local_datetime(event.get('first_time') or raw_time, tz_name=tz_name),
        })
    return out

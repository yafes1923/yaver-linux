"""UI control plane: a direct gesture approves; text/model/web can only propose."""
import json,shlex,sqlite3,uuid,time
from pathlib import Path
from PySide6.QtCore import QObject,Signal,Property,Slot,QTimer
from ..jobs import JsonWorker
from ..security import Mode,PolicyError
from .catalog import CATALOG,Approvals,execution_check,make_plan,parameters,recognize,read_allowed
from .desktop import DesktopRegistry,foreground_session,launch,WindowControl
from .store import TaskStore, ACTIVE_STATES, HISTORY_UI_LIMIT, MAX_HISTORY_RECORDS
from ..plain_turkish import humanize_error, strip_technical_jargon
from ..system_info import software_info
from ..time_format import MONTHS_TR, format_duration_ms, format_local_datetime, parse_local
import re
from datetime import datetime, timedelta

_TASK_STATE_DISPLAY = {
    'Tamamlandı': ('Başarılı', 'success'),
    'Kısmen tamamlandı': ('Kısmen tamamlandı', 'partial'),
    'Reddedildi': ('Reddedildi', 'rejected'),
    'Hazırlanıyor': ('Hazırlanıyor', 'running'),
    'Doğrulanıyor': ('Doğrulanıyor', 'running'),
    'Başarısız': ('Başarısız', 'error'),
    'İptal edildi': ('İptal edildi', 'cancelled'),
    'Onay bekliyor': ('Onay bekliyor', 'pending'),
    'Yedek onayı bekliyor': ('Yedek onayı bekliyor', 'pending'),
    'Yetkilendirme bekleniyor': ('Yetkilendirme bekleniyor', 'authorization'),
    'Planlandı': ('Bekliyor', 'queued'),
    'Seçim bekliyor': ('Seçim bekliyor', 'queued'),
    'Çalışıyor': ('Çalışıyor', 'running'),
}

_OPERATION_FILTER_KINDS = {
    'success': ('success',),
    'partial': ('partial',),
    'failed': ('error',),
    'rejected': ('rejected',),
    'cancelled': ('cancelled',),
    'pending': ('pending',),
    'authorization': ('authorization',),
    'running': ('running',),
    'queued': ('queued',),
    'unknown': ('neutral',),
}


def operation_filter_kinds(key):
    return _OPERATION_FILTER_KINDS.get(key)


_READONLY_TELEMETRY_ACTIONS = {
    'system.local', 'system.info', 'system.metrics', 'hardware.metrics',
    'disk.usage', 'network.check', 'desktop.windows', 'desktop.list',
    'steam.installed', 'steam.status', 'steam.games', 'reminder.list',
}


def is_readonly_telemetry_entry(entry):
    """True for lightweight read-only local telemetry queries that should not clutter İşlem Geçmişi."""
    action = str(entry.get('action') or '')
    if action in _READONLY_TELEMETRY_ACTIONS:
        return True
    title = str(entry.get('title') or '').lower()
    return title in ('yerel sistem ve telemetri bilgisi', 'disk kullanımı', 'donanım ölçümleri', 'sistem ölçümleri')


_TYPE_BY_PREFIX = (
    ('agent.turn', 'chat', 'Sohbet görevi'),
    ('packages.', 'packages', 'Paket ve güncelleme'),
    ('system.update', 'packages', 'Paket ve güncelleme'),
    ('admin.', 'packages', 'Paket ve güncelleme'),
    ('desktop.', 'desktop', 'Uygulama ve masaüstü'),
    ('steam.', 'desktop', 'Uygulama ve masaüstü'),
    ('path.open', 'desktop', 'Uygulama ve masaüstü'),
    ('files.', 'files', 'Dosya'),
    ('folder.', 'files', 'Dosya'),
    ('reminder.', 'reminders', 'Hatırlatıcı'),
    ('system.', 'system', 'Sistem bilgisi'),
    ('disk.', 'system', 'Sistem bilgisi'),
    ('network.', 'system', 'Sistem bilgisi'),
)
_MD_LINK_RE = re.compile(r'\[([^\]]+)\]\([^)]*\)')


def plain_text(text):
    """Drop markdown markers (headings, emphasis, code ticks, bullets, links) from a short line."""
    out = []
    for line in str(text or '').splitlines():
        line = _MD_LINK_RE.sub(r'\1', line)
        line = re.sub(r'^\s*(#{1,6}\s+|[-*•]\s+|>\s*)', '', line)
        line = line.replace('**', '').replace('__', '').replace('`', '')
        if line.strip():
            out.append(' '.join(line.split()))
    return ' · '.join(out)


# Rows written before the cut points marked themselves were cut without a mark at exactly
# 140 (turn monitor) or 180 (TaskStore) characters.
_LEGACY_OUTCOME_CUTS = (140, 180)


def _outcome_line(value, limit):
    raw = str(value or '')
    text = _first_line(raw, limit)
    if not text or text.endswith('…'):
        return text
    first = next((plain_text(l) for l in raw.splitlines() if plain_text(l)), '')
    if len(first) > limit or len(raw) in _LEGACY_OUTCOME_CUTS:
        text = text.rstrip() + '…'
    return text


def _first_line(text, limit=180):
    for line in str(text or '').splitlines():
        clean = plain_text(line)
        if clean:
            return clean[:limit]
    return ''


def _date_label(dt, now):
    if dt is None:
        return 'Tarihi bilinmeyen'
    if dt.date() == now.date():
        return 'Bugün'
    if dt.date() == (now - timedelta(days=1)).date():
        return 'Dün'
    return f'{dt.day} {MONTHS_TR[dt.month - 1]} {dt.year}'


def _agent_turn_result(row, state):
    """Real outcome of a chat task from its recorded metadata (the stored result repeats the request)."""
    request = str(row.get('description') or row.get('title') or '').strip()
    error = str(row.get('error') or '').strip()
    if state in ('Başarısız', 'Kısmen tamamlandı') and error:
        return humanize_error(_first_line(error), fallback='İşlem tamamlanamadı; ayrıntılar teknik kayıtlarda.')
    artifacts = [str(a) for a in (row.get('artifacts') or []) if str(a).strip()]
    if artifacts:
        names = [a.rstrip('/').rsplit('/', 1)[-1] for a in artifacts]
        return f"{len(names)} dosya: " + ', '.join(names[:3]) + (' …' if len(names) > 3 else '')
    result = str(row.get('result') or '').strip()
    if result and plain_text(result)[:120] != plain_text(request)[:120]:
        return _first_line(result)
    verified = [v for v in (row.get('verified_outcomes') or []) if str(v).strip()]
    if verified:
        note = _outcome_line(verified[-1], 150).rstrip(':')
        return 'Son doğrulanan adım: ' + note
    if state in ('İptal edildi', 'Reddedildi'):
        return ''
    count = int(row.get('action_count') or len(row.get('actions') or []) or 0)
    return f'{count} adım çalıştırıldı.' if count else ''


def _action_steps(actions):
    steps = []
    for item in actions or []:
        if not isinstance(item, dict):
            continue
        capability = str(item.get('capability') or '')
        if not capability:
            continue
        ok = bool(item.get('ok', True))
        verified = item.get('verified')
        status = ('Başarısız' if not ok else
                  'Doğrulandı' if verified is True else
                  'Çalıştı, doğrulanmadı' if verified is False else 'Çalıştı')
        ms = item.get('elapsed_ms')
        steps.append({
            'title': capability,
            'state': status,
            'duration': format_duration_ms(ms) if ms else '',
            'note': '',
        })
    return steps


def _technical_text(row):
    lines = []
    for v in (row.get('verified_outcomes') or [])[:6]:
        text = _outcome_line(v, 200)
        lines.append('✓ ' + text)
    for key, label in (('provider', 'Sağlayıcı'), ('model', 'Model'), ('mode', 'Mod'), ('error', 'Hata')):
        if row.get(key):
            lines.append(f'{label}: {row.get(key)}')
    for a in row.get('artifacts') or []:
        lines.append(f'Dosya: {a}')
    result = str(row.get('result') or '').strip()
    if result and row.get('action') != 'agent.turn':
        lines.append('Sonuç:\n' + result)
    return '\n'.join(lines)


def format_task_entry(entry, *, tz_name=None):
    """Return a non-mutating copy of a stored task row with clean user-facing Turkish fields."""
    row = dict(entry)
    state = str(row.get('state') or '')
    title = str(row.get('title') or '').strip()
    action = str(row.get('action') or '')
    result = str(row.get('result') or '').strip()
    display_state, status_kind = _TASK_STATE_DISPLAY.get(state, (state or 'Bilinmiyor', 'neutral'))
    display_time = format_local_datetime(row.get('time', ''), tz_name=tz_name)
    display_title = title or 'Sistem işlemi'
    display_note = ''

    # Derive natural Turkish action summary without technical risk codes or redundant boilerplate.
    if state == 'Tamamlandı':
        m_open = re.match(r'^(.+?)\s+açıldı\b', result)
        m_already = re.match(r'^(.+?)\s+zaten açık\b', result)
        m_req = re.match(r'^([^:]+):\s*Başlatma isteği gönderildi', result)
        if m_open:
            display_title = f'{m_open[1].strip()} açıldı'
        elif m_already:
            display_title = f'{m_already[1].strip()} öne getirildi'
        elif m_req:
            display_title = f'{m_req[1].strip()} başlatıldı'
            if 'doğrulanmadı' in result.lower():
                display_note = 'Pencere açılışı ayrıca doğrulanamadı.'
        elif action == 'packages.check':
            display_title = 'Güncelleme kontrolü tamamlandı'
        elif action == 'system.update':
            display_title = 'Sistem güncellemesi tamamlandı'
        elif action == 'disk.usage':
            display_title = 'Disk kullanımı denetlendi'
        elif result and result != 'Salt okunur işlem tamamlandı; sonuç aşağıda. Sistem değişikliği yapılmadı.':
            display_note = result.split('\n')[0][:180]
    elif state == 'İptal edildi':
        if action == 'path.open' or 'dosya yöneticisinde' in title.lower():
            display_title = 'Dosya yöneticisini açma işlemi iptal edildi'
        elif action == 'desktop.open':
            cmd = str(row.get('command') or '')
            m_desk = re.search(r'([A-Za-z0-9_.-]+)\.desktop', cmd)
            app_name = m_desk[1].capitalize() if m_desk and not m_desk[1].startswith('brave-') else 'Uygulama'
            display_title = f'{app_name} açma işlemi iptal edildi'
        else:
            display_title = f'{display_title} iptal edildi' if not display_title.lower().endswith('iptal edildi') else display_title
        if 'Çalışma modu değişti' in result:
            display_note = 'Çalışma modu değiştiği için iptal edildi.'
        elif 'yeniden açıldı' in result:
            display_note = 'Uygulama kapandığı için tamamlanmadı.'
        elif result:
            display_note = result.split('\n')[0][:180]
    elif state in ('Başarısız', 'Kısmen tamamlandı'):
        if result:
            lines_r = [ln.strip() for ln in result.splitlines() if ln.strip()]
            cause = next((ln for ln in lines_r if ln.startswith('Neden:') or ln.startswith('Uyarı • ')), '')
            raw_note = (cause.removeprefix('Uyarı • ') if cause else (lines_r[1] if len(lines_r) > 1 else lines_r[0]))[:180]
            display_note = humanize_error(raw_note, fallback='İşlem tamamlanamadı; ayrıntılar teknik kayıtlarda.')
    else:
        if result:
            display_note = result.split('\n')[0][:180]

    if action == 'agent.turn':
        display_title = ' '.join(str(row.get('description') or title or 'Sohbet görevi').split())
        display_note = _agent_turn_result(row, state)
    dt = parse_local(row.get('completed_at') or row.get('time', ''), tz_name=tz_name)
    now = datetime.now(dt.tzinfo) if dt is not None else datetime.now()
    type_key, type_label = next(((k, lbl) for prefix, k, lbl in _TYPE_BY_PREFIX if action.startswith(prefix)), ('other', 'Diğer'))
    duration = row.get('duration_ms')
    steps = _action_steps(row.get('actions'))
    technical_meta = _technical_text(row)
    technical_steps = '\n'.join(f"• {step['title']} — {step['state']}" +
                                (f" ({step['duration']})" if step['duration'] else '') for step in steps)
    row.update(
        displayTitle=display_title,
        displayTime=display_time,
        displayClock=dt.strftime('%H:%M') if dt is not None else '',
        dateKey=dt.strftime('%Y-%m-%d') if dt is not None else '',
        dateLabel=_date_label(dt, now),
        ageDays=(now.date() - dt.date()).days if dt is not None else 9999,
        displayState=display_state,
        displayStatusKind=status_kind,
        displayNote=plain_text(display_note),
        displayDuration=format_duration_ms(duration) if duration not in (None, '') else '',
        displayTypeKey=type_key,
        displayType=type_label,
        displaySteps=steps,
        technicalMetaText=technical_meta,
        technicalText='\n'.join(part for part in (technical_steps, technical_meta) if part),
        canDeleteOperation=bool(row.get('id')) and state not in ACTIVE_STATES,
        isReadonlyTelemetry=is_readonly_telemetry_entry(row),
    )
    return row

_SCREEN_TOOL_MARKERS = ('screenshot', 'screen_capture', 'visual', 'observe_screen', 'capture_frame')


def format_live_turn(live):
    """User-facing row for the task that is running right now, built only from measured values."""
    records = list(live.get('records') or ())
    subagents = list(live.get('subagents') or ())
    tools = len(records)
    shots = sum(1 for r in records if any(m in str(r.get('capability') or '').lower() for m in _SCREEN_TOOL_MARKERS))
    failures = sum(1 for r in records if not r.get('ok', True))
    verified = sum(1 for r in records if r.get('verified') is True)
    provider_turns = int(live.get('provider_turns', 1) or 0)
    elapsed_ms = max(0, int(live.get('elapsed_ms') or 0))
    waiting = str(live.get('waiting') or '').strip()
    last = records[-1] if records else None
    if subagents:
        parts = []
        for sa in subagents[:4]:
            lbl = str(sa.get('role') or sa.get('agent_label') or sa.get('id') or 'Alt ajan').strip()
            st = str(sa.get('state') or 'çalışıyor').strip()
            det = _first_line(sa.get('detail_tr') or '', 60)
            parts.append(f"[{lbl}] {st}" + (f": {det}" if det and st == 'çalışıyor' else ''))
        note = "Çoklu ajan: " + " · ".join(parts)
    elif last is not None:
        mark = 'başarısız' if not last.get('ok', True) else ('doğrulandı' if last.get('verified') is True else 'tamamlandı')
        who = str(last.get('agent_name') or '').strip()
        prefix = f"[{who}] " if who else ""
        note = f"Son adım: {prefix}{last.get('capability')} — {mark}"
        if not last.get('ok', True) and last.get('summary'):
            note += f" ({_first_line(last.get('summary'), 120)})"
    else:
        note = 'Sağlayıcının ilk yanıtı bekleniyor.'
    if live.get('network_task'):
        note = _first_line(waiting, 140) or 'Veri bekleniyor.'
    elif waiting:
        note = f'{note} · Durum: {_first_line(waiting, 140)}'
    tech = [f'Geçen süre: {format_duration_ms(elapsed_ms)}', f'Sağlayıcı turu: {provider_turns}',
            f'Araç çağrısı: {tools} (başarısız: {failures}, doğrulanan: {verified})',
            f'Ekran görüntüsü/görsel gözlem çağrısı: {shots}']
    if subagents:
        tech.append(f"Aktif / kayıtlı alt ajan sayısı: {len(subagents)}")
        for sa in subagents[:6]:
            lbl = str(sa.get('agent_label') or sa.get('role') or sa.get('id') or 'Alt ajan')
            st = str(sa.get('state') or '')
            det = _first_line(sa.get('detail_tr') or '', 120)
            tech.append(f"  ↳ {lbl} [{st}]" + (f" — {det}" if det else ""))
    if live.get('provider'):
        tech.append(f"Sağlayıcı: {live.get('provider')}" + (f" · Model: {live.get('model')}" if live.get('model') else ''))
    if live.get('quota'):
        tech.append(f"Sağlayıcının bildirdiği kota durumu: {live.get('quota')}")
    meta = '\n'.join(tech)
    for r in records[-12:]:
        mark = 'başarılı' if r.get('ok', True) else 'başarısız'
        if r.get('verified') is True:
            mark += ', doğrulandı'
        ms = r.get('elapsed_ms')
        who = str(r.get('agent_name') or '').strip() or 'Ana ajan'
        tech.append(f"• [{who}] {r.get('capability')} — {mark}" + (f' ({ms} ms)' if ms else ''))
    state = str(live.get('state') or 'Çalışıyor')
    if state not in ACTIVE_STATES:
        state = 'Çalışıyor'
    row = format_task_entry({'id': live.get('id'), 'action': 'agent.turn', 'state': state,
                             'description': live.get('title') or 'Sohbet görevi', 'title': live.get('title') or '',
                             'time': live.get('started_at') or ''})
    row.update(displayNote=plain_text(note), displayDuration=format_duration_ms(elapsed_ms),
               displaySteps=_action_steps(records), technicalMetaText=meta, technicalText='\n'.join(tech),
               isLive=True, liveToolCalls=tools, liveScreenshots=shots, liveProviderTurns=provider_turns,
               liveFailures=failures, liveVerified=verified, liveWaiting=waiting,
               liveQuota=_first_line(str(live.get('quota') or ''), 100))
    return row


def group_operation_entries(raw_rows, *, live=None):
    """Return one history row per user task and its explicitly linked child rows."""
    rows = []
    children = {}
    seen = set()
    if live:
        rows.append(format_live_turn(live))
        if live.get('id'):
            seen.add(live['id'])
    for raw in raw_rows:
        identity = raw.get('id')
        if identity and identity in seen:
            continue
        if identity:
            seen.add(identity)
        parent = raw.get('parent_task_id')
        if parent and parent != identity:
            children.setdefault(parent, []).append(raw)
        elif not is_readonly_telemetry_entry(raw):
            rows.append(format_task_entry(raw))

    for row in rows:
        grouped = children.get(row.get('id'), ())
        if not grouped:
            continue
        steps = list(row['displaySteps'])
        for raw in reversed(grouped):
            child = format_task_entry(raw)
            steps.append({
                'title': child['displayTitle'],
                'state': child['displayState'],
                'duration': child['displayDuration'],
                'note': child['displayNote'],
            })
        row['displaySteps'] = steps
        row['linkedOperations'] = list(grouped)
        row['canDeleteOperation'] &= all(raw.get('state') not in ACTIVE_STATES for raw in grouped)
    return rows


class ActionService(QObject):
 changed=Signal()
 started=Signal(str,str,str)
 finished=Signal(str)
 diagnostic=Signal(str)
 reminderTriggered=Signal(str,str)
 notFoundForModel=Signal(str,str)
 packageSuggestionAccepted=Signal(str,str)
 def __init__(self,directory,parent=None,worker=None,registry=None,launcher=None,presence=None):
  super().__init__(parent)
  self.worker=worker or JsonWorker('yaver_linux.actions.worker',self,limit=100_000,idle_ms=60_000)
  self.worker.result.connect(self._result);self.worker.failed.connect(self._worker_error)
  self.deadline=QTimer(self);self.deadline.setSingleShot(True)
  self.deadline.timeout.connect(lambda:(self.worker.cancel(),self._error('İşlem zaman aşımına uğradı; durduruldu.')))
  self._resolve_async=registry is None;self._pending_discovery=None;self._request_id='';self._origin_id='';self._choices=[];self._choice_deadline=0
  self._assumed_note=''
  self._package_suggestion={}
  self.window_control=WindowControl()
  self.registry=registry or DesktopRegistry();self.launcher=launcher or launch;self.presence=presence or foreground_session
  self.ban_check=None
  self.gate=Approvals();self.plan=None;self._mode=Mode.ADVICE;self._busy=False;self._desktop=False;self._auto_open=True;self._launching=False
  self._request_source='';self._tainted=False
  self.central_check=None  # merkezi yetki motoru: (işlem, parametreler) -> onaysız yapılabilir mi
  self._status='Açık kullanıcı isteğinden bir plan oluştur. Öneri modu yalnız güvenli salt okunur işlemleri çalıştırır.';self._state='Planlandı';self._history=[]
  self._output='';self.resultData={};self._exec_started=0.0
  # The running chat/agent task, shown live at the top of İşlem Kayıtları. Memory only: never persisted,
  # never removed by "Tümünü sil"; the stored row replaces it when the turn ends.
  self._live_turn=None
  self._game_watch=None;self._game_timer=QTimer(self);self._game_timer.setInterval(500);self._game_timer.timeout.connect(self._observe_game)
  from .steam import SteamLibrary
  self.games=SteamLibrary()
  self.updates=None
  self._reminders=[]
  self.store=None
  try:self.store=TaskStore(Path(directory)/'tasks.sqlite3');self._history=self.store.recent(HISTORY_UI_LIMIT)
  except (ValueError,OSError,sqlite3.Error):self._status='Görev kaydı açılamadı; güvenlik için işlem yürütme kapalı. Veri silinmedi.'
 @Property(bool,notify=changed)
 def active(self):return self._busy or bool(self._choices) or bool(self.plan and self._state in ACTIVE_STATES)
 @Property('QVariantMap',notify=changed)
 def preview(self):
  if not self.plan:return {}
  value=self.plan.public()
  if self.plan.target and self.plan.action not in ('system.update','folder.create','reminder.schedule','reminder.cancel'):
   target=json.loads(self.plan.target)
   from .steam import launch_args
   prog=target.get('program') or (target.get('exec') or [None])[0] or target.get('desktop_id') or ''
   if prog:
    extra=target.get('args',[]) if 'program' in target else (target.get('exec') or [])[1:]
    value['command']=shlex.join([prog]+list(extra or [])+launch_args(self.plan.action,self.plan.params))
  if self.plan.action=='desktop.close':value['note']='Yalnız doğrulanmış pencere normal kapatma isteği alabilir. İzinli Wayland pencere köprüsü yoksa kapatma yapılmaz.'
  if self.plan.action=='desktop.focus':value['note']='Yalnız açık ve doğrulanmış Wayland penceresi öne getirilebilir.'
  if self.plan.action=='steam.close':value['note']='Steam normal kapatma isteği alacak; açık oyun ve kaydedilmemiş ilerleme etkilenebilir. Zorla süreç öldürülmez.'
  if self.plan.action=='steam.start':value['note']='Yalnız yerel hazır CS2 hedeflenir. Steam başlatırken yeni güncelleme isteyebilir; indirme gerekirse kullanıcı denetimi gerekir. Süreç görülmeden oyun açıldı denmez.'
  return dict(value,state=self._state)
 @Property(int,constant=True)
 def maxHistoryRecords(self):return MAX_HISTORY_RECORDS
 @Property('QVariantList',notify=changed)
 def history(self):return [format_task_entry(item) for item in self._history]
 @Property('QVariantList',notify=changed)
 def operationHistory(self):
  return group_operation_entries(self._history, live=self._live_turn)
 @Property('QVariantList',notify=changed)
 def telemetryHistory(self):
  """Read-only telemetry queries kept accessible under Teknik ayrıntılar."""
  root_ids={item.get('id') for item in self._history if not item.get('parent_task_id')}
  if self._live_turn:
   root_ids.add(self._live_turn.get('id'))
  return [format_task_entry(item) for item in self._history
          if (item.get('parent_task_id') not in root_ids if item.get('parent_task_id')
              else is_readonly_telemetry_entry(item))]
 @Property('QVariantList',notify=changed)
 def applicationChoices(self):return list(self._choices)
 @Property('QVariantMap',notify=changed)
 def packageSuggestion(self):return dict(self._package_suggestion)
 @Property(bool,notify=changed)
 def hasPackageSuggestion(self):return bool(self._package_suggestion.get('package'))
 def set_package_suggestion(self,action,original,suggested):
  verb='kur' if action=='package.install' else 'kaldır'
  self._package_suggestion={
   'action':str(action),
   'original':str(original),
   'package':str(suggested),
   'verb':verb,
   'text':f'Şunu mu demek istedin: {suggested}?',
   'buttonText':f'Evet, {suggested} {verb}',
  }
  self.changed.emit()
 @Slot()
 def acceptPackageSuggestion(self):
  s=self._package_suggestion
  if not s or not s.get('package'):return
  action,pkg=s['action'],s['package']
  self._package_suggestion={}
  self.changed.emit()
  self.packageSuggestionAccepted.emit(action,pkg)
 @Slot()
 def dismissPackageSuggestion(self):
  if not self._package_suggestion:return
  self._package_suggestion={}
  self.changed.emit()
 @Property(str,notify=changed)
 def choiceKind(self):return 'oyun' if getattr(self,'_choice_action','')=='steam.play' else 'uygulama'
 @property
 def request_id(self):return self._request_id or (self.plan.id if self.plan else '')
 @property
 def origin_id(self):return self._origin_id or self.request_id
 @Property(str,notify=changed)
 def status(self):return self._status
 @Property(str,notify=changed)
 def output(self):return self._output
 @Property(bool,notify=changed)
 def busy(self):return self._busy
 @Property(str,notify=changed)
 def state(self):return self._state
 @Property(bool,notify=changed)
 def desktopAllowed(self):return self._mode!=Mode.ADVICE and self._desktop
 @Property(bool,notify=changed)
 def autoOpenAllowed(self):return self._mode!=Mode.ADVICE and self._auto_open
 @Property(bool,notify=changed)
 def canExecute(self):return bool(self.store and self.plan and not self._busy and self._state in ('Planlandı','Onay bekliyor') and (self._mode!=Mode.ADVICE or read_allowed(self._mode,self.plan.action)) and CATALOG[self.plan.action][3])
 @Property(bool,notify=changed)
 def requiresSecondConsent(self):
  from .catalog import is_critical_action_review
  return is_critical_action_review(
   self.preview,
   self._mode.value,
   source=getattr(self,'_request_source',''),
   tainted=bool(getattr(self,'_tainted',False)),
  )
 @Property(bool,notify=changed)
 def requiresSecondDialog(self):
  from .catalog import requires_second_dialog_review
  return requires_second_dialog_review(
   self.preview,
   self._mode.value,
   source=getattr(self,'_request_source',''),
  )
 def set_mode(self,mode):
  if self._busy:self.cancel()
  self.gate.clear();self._choices=[];self._mode=mode
  if mode==Mode.ADVICE:self._desktop=False
  elif self._auto_open:self._desktop=bool(self.presence())
  if self.plan:
   if self._state in ('Planlandı','Onay bekliyor'):self.cancel()
   self.plan=None
  self.changed.emit()
 @Slot(bool)
 def setDesktopAllowed(self,enabled):
  self.gate.clear();self._desktop=bool(enabled and self._mode!=Mode.ADVICE and self.presence())
  self._status='Bu oturumda başlatma izni açık; her uygulama için ayrıca ekran onayı gerekir.' if self._desktop else 'Uygulama açma kapalı; izin yalnız etkin yerel Yaver penceresinde verilebilir.'
  self.changed.emit()
 @Slot(bool)
 def setAutoOpenAllowed(self,enabled):
  self._auto_open=bool(enabled)
  if self._auto_open and self._mode!=Mode.ADVICE:
   self._desktop=bool(self.presence())
  elif not self._auto_open:
   self._desktop=False
  self.changed.emit()
 def _check_ban(self,action,params,*,only_hard=False):
  if callable(self.ban_check):
   return self.ban_check(action,params or {},only_hard=only_hard)
  return ('','')
 def try_auto_open(self):
  from .catalog import SAFE_AUTO_OPEN_ACTIONS
  if getattr(self,'_review_required',False):return False  # "Plan oluştur" asks for the plan, not for the action
  if not (self.autoOpenAllowed and self._mode!=Mode.ADVICE and self.canExecute and
          self.plan.action in SAFE_AUTO_OPEN_ACTIONS and self.presence()):return False
  ban_kind,ban_why=self._check_ban(self.plan.action,self.plan.params)
  if ban_kind:
   if ban_kind=='hard':
    self.plan=None;self._status=ban_why;self.changed.emit()
   return False
  # Merkezi yetki motoru onay isterse plan, kullanıcının işlem kartındaki kararını bekler.
  if self.central_check is not None and not self.central_check(self.plan.action,dict(self.plan.params)):return False
  self._desktop=True
  self.approve()
  return True
 def invalidate_presence(self):
  self.gate.clear()
  if self._launching or self._busy:
   self.changed.emit()
   return
  # Presence is re-checked strictly inside approve(); losing window focus
  # (for example when a launched app or notification activates) must never
  # rewrite an active or waiting app plan into a spurious cancellation.
  self.changed.emit()
 @Slot()
 def copyCommand(self):
  from PySide6.QtGui import QGuiApplication
  app=QGuiApplication.instance()
  from ..presentation import command_preview_allowed
  if isinstance(app,QGuiApplication) and self.plan:
   command=self.preview['command']
   if command_preview_allowed(command):app.clipboard().setText(command)
 def _target(self,action,params):
  if action=='system.update' and self.updates is not None:
   from dataclasses import asdict
   return json.dumps({'packages':[asdict(p) for p in self.updates.packages]},sort_keys=True)
  if action in ('folder.create','reminder.schedule','reminder.cancel'):
   return json.dumps(parameters(action,params),sort_keys=True)
  if action not in ('desktop.open','desktop.close','desktop.focus','path.open','browser.youtube','browser.open','steam.start','steam.play','steam.library','steam.close'):return ''
  app='steam' if action.startswith('steam.') else 'brave' if action in ('browser.youtube','browser.open') else params.get('app','files')
  target=json.loads(self.registry.resolve(app))
  if action=='desktop.close' and self._mode!=Mode.ADVICE:
   if not self.window_control.available:raise PolicyError('Wayland penceresini doğrulayacak izinli kontrol köprüsü hazır değil; uygulama kapatılmadı.')
   target['window_proof']=self.window_control.snapshot(target)
  if action=='steam.start':target['game']=self.games.installed()
  if action=='steam.play':target['game']=self.games.resolve(params['game'])
  if action=='path.open':
   checked=parameters(action,params)
   if checked!=params:raise PolicyError('Konum değişti; yeni plan gerekli.')
   info=Path(params['path']).stat();target['location']=[info.st_dev,info.st_ino]
  return json.dumps(target,sort_keys=True)
 @Slot(str,result=bool)
 def propose(self,text,review_required=False,*,source='user',tainted=False):
  if not isinstance(text,str) or len(text)>12000:return False
  intent=recognize(text)
  if intent is None:return False
  return self.propose_intent(intent,review_required=review_required,source=source,tainted=tainted)
 def propose_intent(self,intent,review_required=False,*,source='',tainted=False):
  # Shared typed/semantic entry. Parameter validation and approval policy below
  # are identical; no generated shell or executable is accepted here.
  if self._busy:self._status='Önce çalışan işlemi durdur.';self.changed.emit();return True
  if not isinstance(intent,tuple) or len(intent)!=2:return False
  self._review_required=bool(review_required)
  self._tainted=bool(tainted)
  self._request_source='tainted' if self._tainted else str(source or '').strip().lower()
  self.gate.clear()
  if self._busy:self.cancel()
  elif self.plan and self._state in ('Planlandı','Onay bekliyor'):
   self._state='Planlandı'
  self.plan=None
  self._output='';self.resultData={};self._exec_started=0.0;self._choices=[];self._request_id='';self._origin_id=''
  try:
   action,params=intent
   checked=parameters(action,params)
   ban_kind,ban_why=self._check_ban(action,checked)
   if ban_kind=='hard':raise PolicyError(ban_why)
   if self._resolve_async and action in ('desktop.open','desktop.close','desktop.focus','steam.start','steam.play'):
    self._request_id=uuid.uuid4().hex;self._pending_discovery=(action,checked,self._mode);self._busy=True
    self._status='Kurulu uygulamalar denetleniyor…';self.deadline.start(15000);self.changed.emit()
    steam=action in ('steam.start','steam.play')
    if self.worker.submit({'id':self._request_id,'action':'steam.resolve' if steam else 'desktop.resolve','params':{'game':checked.get('game','730')} if steam else checked},timeout=12000) is False:self._error('Uygulama arama işçisi meşgul; yeniden deneyebilirsin.')
    return True
   target=self._target(action,checked)
   try:manager=software_info(which=lambda name:str(Path('/usr/bin')/name) if (Path('/usr/bin')/name).is_file() else None)['packageManager']
   except OSError:manager=''
   self.plan=make_plan(action,checked,self._mode,target,manager)
   self._request_id=self.plan.id
   needs_consent=bool(CATALOG[action][1] and self._mode!=Mode.ADVICE and self.requiresSecondConsent)
   state='Onay bekliyor' if needs_consent else 'Planlandı'
   self._status='Plan hazır. '+self.plan.public()['note'];self._save(state,self._status)
  except (ValueError,OSError) as exc:
   self._status=str(exc) if isinstance(exc,PolicyError) else 'İşlem hedefi doğrulanamadı; hiçbir komut çalıştırılmadı.'
  self.changed.emit();return True
 def describe(self):
  if not self.plan or self._busy:return self._status
  value=self.preview
  from .catalog import SAFE_AUTO_OPEN_ACTIONS
  if self.plan.action in ('desktop.open','desktop.close','desktop.focus'):
   target=json.loads(self.plan.target);name=target.get('name',self.plan.params['app'])
   if self._mode==Mode.ADVICE:return name+' için işlem planı hazır. Öneri modunda açma/kapatma/odaklama yapılmaz; ayrıntılar sohbetteki işlem kartında.'
   if self.plan.action in SAFE_AUTO_OPEN_ACTIONS and not self.autoOpenAllowed:
    return (f"{name} için işlem planı hazır. Root modunda güvenli uygulamaların (Dolphin, Brave, Steam vb.) her seferinde ayrı onay vermeden doğrudan açılması için izin verebilirsin. "
            f"İzin vermek için 'Uygulamaları doğrudan açmaya izin ver' diyebilirsin.")
   return name+' için plan hazır. Sohbetteki işlem kartından oturum iznini ve yalnız bu işleme ait onayı ver.'
  if self.plan.action in SAFE_AUTO_OPEN_ACTIONS:
   title=value['title']
   if self.plan.target:
    try:
     target=json.loads(self.plan.target)
     if target.get('game',{}).get('name'):title=target['game']['name']
    except (ValueError,TypeError):pass
   if self._mode==Mode.ADVICE:return title+' için işlem planı hazır. Öneri modunda otomatik başlatma yapılmaz; ayrıntılar sohbetteki işlem kartında.'
   if not self.autoOpenAllowed:
    return (f"{title} için işlem planı hazır. Root modunda güvenli uygulamaların ve kurulu oyunların her seferinde ayrı onay vermeden doğrudan açılması için izin verebilirsin. "
            f"İzin vermek için 'Uygulamaları doğrudan açmaya izin ver' diyebilirsin.")
   return title+' için plan hazır. Sohbetteki işlem kartından oturum iznini ve yalnız bu işleme ait onayı ver.'
  from ..presentation import command_preview_allowed
  command=value['command']
  command_display=(
   '\n```sh\n'+command+'\n```\n' if command and '```' not in command and command_preview_allowed(command)
   else '\nKomut önizlemesini işlem kartında incele.\n'
  )
  return (
   f"{value['title']} · {value['risk']}\n{value['note']}\nKomut/uygulama önizlemesi:"
   f"{command_display}İzin: {value['permission']}\nSohbetteki işlem kartından incele. Henüz çalıştırılmadı."
  )
 @Slot()
 def execute(self):
  if not self.canExecute:
   self._status='Bu plan/mod için yürütme kapalı; yeni plan oluştur veya Öneri modunda açıklamayı kullan.';self.changed.emit();return
  plan=self.plan
  try:
   if CATALOG[plan.action][1]>0:raise PolicyError('Uygulama/konum açmak için ayrı Onayla düğmesini kullan.')
   execution_check(plan,self._mode)
   ban_kind,ban_why=self._check_ban(plan.action,plan.params,only_hard=True)
   if ban_kind=='hard':raise PolicyError(ban_why)
   if plan.action=='reminder.list':
    started=time.monotonic()
    now=started
    self._reminders=[r for r in self._reminders if r['timer'].isActive() and r['deadline']>now]
    if not self._reminders:
     text='Aktif kullanıcı hatırlatıcısı bulunmuyor.'
    else:
     lines=[f"• {r['note']} (kalan: yaklaşık {max(1,round((r['deadline']-now)/60))} dk)" for r in self._reminders]
     text='Aktif kullanıcı hatırlatıcıları ('+str(len(lines))+'):\n'+'\n'.join(lines)+'\nNot: Bilgisayar veya Yaver oturumu kapatılırsa hatırlatıcılar çalışmaz.'
    self._output=text;self._status='Salt okunur işlem tamamlandı; sonuç aşağıda. Sistem değişikliği yapılmadı.'
    dur_ms=max(0,int(round((time.monotonic()-started)*1000)))
    if self._save('Tamamlandı',self._output,duration_ms=dur_ms):self.finished.emit(self._output)
    self.changed.emit();return
   self._exec_started=time.monotonic()
   self._busy=True;self._status='Salt okunur işlem çalışıyor…'
   if not self._save('Çalışıyor',self._status):self._busy=False;self.finished.emit(self._status);return
   self.deadline.start(15000)
   if self.worker.submit({'id':plan.id,'action':plan.action,'params':plan.params},timeout=12000) is False:self._error('İşlem işçisi meşgul; çalıştırılmadı.')
   else:self.started.emit(plan.id,plan.action,str(plan.public().get('title') or 'Sistem işlemi'))
  except PolicyError as exc:self._error(str(exc))
  self.changed.emit()
 def _fire_reminder(self,rem_id,note):
  self._reminders=[r for r in self._reminders if r['id']!=rem_id]
  try:
   from ..desktop_notifications import send_desktop_notification
   send_desktop_notification('Hatırlatıcı', note, urgency='normal', category='yaver.automation', route_page='automation', detail_id=str(rem_id))
  except Exception:pass
  self.diagnostic.emit('Hatırlatıcı tetiklendi: '+note)
  self.reminderTriggered.emit(str(rem_id), str(note))
  self.changed.emit()
 def _open_application(self,plan):
  from .desktop import KdeWindowBridge,application_process
  target=json.loads(plan.target);bridge=getattr(self.window_control,'bridge',None)
  app_name=target.get('name') or target.get('id') or 'Uygulama'
  def verified():
   import psutil
   matches=[]
   for row in bridge._matches(target['id']):
    try:
     process=bridge.process(row['pid'])
     if application_process(process,target['program']):matches.append(row)
    except (psutil.Error,OSError,ValueError):continue
   return matches
  def process_running():
   import os,psutil
   uid=os.getuid()
   for proc in psutil.process_iter(['pid','uids']):
    try:
     uids=proc.info.get('uids')
     if uids is None or uids.real!=uid:continue
     if application_process(proc,target['program']):return True
    except (psutil.Error,OSError,ValueError):continue
   return False
  self._launching=True
  try:
   native=isinstance(bridge,KdeWindowBridge) and bridge._ensure_model() is not None
   matches=verified() if native else []
   if matches:
    if bridge.focus(target['id']) or bridge.activate_pid(matches[0]['pid']):return app_name+' zaten açık; pencere öne getirildi.'
    return app_name+' zaten açık.'
   result=self.launcher(plan.target,[])
   if native:
    deadline=time.monotonic()+3.0
    while time.monotonic()<deadline:
     if verified():return app_name+' açıldı.'
     bridge._wait(50)
    if process_running():return app_name+' başlatıldı; pencere açılması bekleniyor.'
   return result
  finally:
   self._launching=False
 def _observe_game(self):
  import psutil
  if not self._game_watch:return
  plan,until=self._game_watch
  if self.plan is not plan or self.request_id!=plan.id:
   self._game_timer.stop();self._game_watch=None;return
  target=json.loads(plan.target);game=target['game'];matches=self.games.running(game)
  if not matches:
   from .desktop import KdeWindowBridge,application_process
   bridge=getattr(self.window_control,'bridge',None)
   if isinstance(bridge,KdeWindowBridge) and bridge._ensure_model() is not None:
    for row in bridge._matches('steam_app_'+game['appid']):
     try:
      if application_process(bridge.process(row['pid']),target['program']):matches.append(row)
     except (psutil.Error,OSError,ValueError):pass
  if not matches and time.monotonic()<until:return
  self._game_timer.stop();self._game_watch=None
  name=game.get('name','Oyun')
  self._status=name+' çalışıyor; oyun süreci veya Steam oyun penceresi doğrulandı.' if matches else name+' için başlatma isteği Steam’e iletildi; oyunun çalıştığı henüz doğrulanamadı. Steam ekranında güncelleme veya hata olup olmadığını kontrol edebilirsin.'
  self._busy=False
  self._save('Tamamlandı' if matches else 'Kısmen tamamlandı',self._status);self.finished.emit(self._status);self.changed.emit()
 @Slot()
 def approve(self):
  if not self.canExecute:self._status='Bu işlem şu anda çalıştırılamıyor; yalnızca plan olarak incelenebilir.';self.changed.emit();return
  plan=self.plan
  try:
   if CATALOG[plan.action][1]!=1:raise PolicyError('Salt okunur plan için Çalıştır düğmesini kullan.')
   if time.monotonic()-plan.created>120:raise PolicyError('Bekleyen işlem planının süresi doldu; güvenlik için isteği yeniden oluştur.')
   if not self.desktopAllowed or not self.presence():raise PolicyError('Etkin yerel oturum ve bu oturum için başlatma izni gerekli.')
   execution_check(plan,self._mode)
   ban_kind,ban_why=self._check_ban(plan.action,plan.params,only_hard=True)
   if ban_kind=='hard':raise PolicyError(ban_why)
   if self._resolve_async and plan.action in ('desktop.open','desktop.close','desktop.focus','steam.start','steam.play'):
    self.registry.verify(plan.target)
    if 'game' in json.loads(plan.target):self.games.verify(json.loads(plan.target)['game'])
   elif self._target(plan.action,plan.params)!=plan.target:raise PolicyError('Uygulama veya konum değişti; yeniden plan/onay gerekli.')
   token=self.gate.issue(plan,self._mode);self.gate.consume(token,plan,self._mode)
   if not self._save('Çalışıyor','Ekran onayı alındı; yalnız bu hedef başlatılacak.'):return
   self._exec_started=time.monotonic()
   self._busy=True
   from .steam import launch_args
   if plan.action=='desktop.close':
    result=self.window_control.close(json.loads(plan.target))
   elif plan.action=='desktop.focus':
    target=json.loads(plan.target)
    bridge=getattr(self.window_control,'bridge',None)
    if bridge is None or not bridge.focus(target['id']):
     raise PolicyError(target.get('name',target['id'])+' için açık bir Wayland penceresi bulunamadı veya odaklanamadı.')
    result=target.get('name',target['id'])+' penceresi öne getirildi ve odak doğrulandı.'
   elif plan.action=='folder.create':
    checked=parameters('folder.create',plan.params)
    new_dir=Path(checked['newpath'])
    new_dir.mkdir(parents=False,exist_ok=False)
    result=f"Yeni klasör oluşturuldu: ~/{new_dir.relative_to(Path.home().resolve())}"
   elif plan.action=='reminder.schedule':
    mins=int(plan.params['minutes']);note=plan.params['note'];rem_id=uuid.uuid4().hex
    timer=QTimer(self);timer.setSingleShot(True)
    timer.timeout.connect(lambda rid=rem_id,n=note:self._fire_reminder(rid,n))
    timer.start(mins*60*1000)
    self._reminders.append({'id':rem_id,'minutes':mins,'note':note,'deadline':time.monotonic()+mins*60,'timer':timer})
    result=f"{mins} dakika sonrası için hatırlatıcı kuruldu ('{note}'). Not: Bilgisayar veya Yaver oturumu kapatılırsa zamanlayıcı çalışmaz."
   elif plan.action=='reminder.cancel':
    count=len(self._reminders)
    for r in self._reminders:r['timer'].stop()
    self._reminders.clear()
    result=f"{count} aktif hatırlatıcı iptal edildi." if count else "İptal edilecek aktif hatırlatıcı bulunmuyor."
   else:
    target=json.loads(plan.target)
    if plan.action in ('steam.start','steam.play') and self.games.running(target['game']):result=target['game'].get('name','Oyun')+' zaten çalışıyor; oyun süreci doğrulandı.'
    elif plan.action=='desktop.open':result=self._open_application(plan)
    else:result=self.launcher(plan.target,launch_args(plan.action,plan.params))
   if plan.action in ('steam.start','steam.play') and 'zaten çalışıyor' not in result:result+=' Steam’e oyun başlatma isteği iletildi. Oyun süreci ayrıca kontrol edilmeli; başlatma isteği oyun açıldı kanıtı değildir.'
   if self.plan is not plan:
    dur_ms=max(0,int(round((time.monotonic()-self._exec_started)*1000))) if self._exec_started else None
    if self.store:
     if dur_ms is not None:self.store.save(plan,'Tamamlandı',result,duration_ms=dur_ms)
     else:self.store.save(plan,'Tamamlandı',result)
     self._history=self.store.recent(HISTORY_UI_LIMIT)
    if self.request_id==plan.id:self._status=result;self.finished.emit(result)
    return
   self._status=result
   if self._assumed_note and self._assumed_note not in self._status:
    self._status=self._assumed_note+'. '+self._status
    self._assumed_note=''
   if plan.action in ('steam.start','steam.play') and 'zaten çalışıyor' not in result:
    self._busy=True;self._save('Doğrulanıyor',result)
    self._game_watch=(plan,time.monotonic()+10);self._game_timer.start()
   else:
    dur_ms=max(0,int(round((time.monotonic()-self._exec_started)*1000))) if self._exec_started else None
    self._exec_started=0.0
    self._busy=False
    self._save('Tamamlandı',self._status,duration_ms=dur_ms)
    self.finished.emit(self._status)
  except (ValueError,OSError) as exc:self._error(str(exc) if isinstance(exc,PolicyError) else 'Uygulama isteği tamamlanamadı; izin veya hedef değişmiş olabilir. Yeniden planla.')
  self.changed.emit()
 @Slot(int)
 def chooseApplication(self,index):
  if type(index)!=int or not 0<=index<len(self._choices) or time.monotonic()>self._choice_deadline:
   self._choices=[];self._status='Uygulama seçimi geçersiz veya süresi doldu; yeniden iste.';self.changed.emit();return
  selected=self._choices[index];self._choices=[];origin=self.origin_id
  if self._choice_action=='steam.play':
   self._request_id=uuid.uuid4().hex;self._origin_id=origin;self._pending_discovery=('steam.play',{'game':selected['id']},self._mode);self._busy=True
   self._result({'id':self._request_id,'target':selected['target']});return
  # A selection only creates a plan. Execution still needs its own GUI approval.
  verb=' kapat' if self._choice_action=='desktop.close' else ' penceresini öne getir' if self._choice_action=='desktop.focus' else ' aç'
  self.propose(selected['id']+verb);self._origin_id=origin
 @Slot()
 def reject(self):
  if self._busy:self.cancel();return
  if not self.plan or self._state not in ACTIVE_STATES:return
  self.gate.clear()
  self._status='Kullanıcı planı reddetti; işlem çalıştırılmadı.'
  self._save('Reddedildi',self._status)
  self.changed.emit();self.finished.emit(self._status)
 @Slot()
 def cancel(self):
  active=self.active
  dispatched=self._game_watch is not None
  self._game_timer.stop();self._game_watch=None
  self.gate.clear();self._pending_discovery=None;self._choices=[];self.deadline.stop();self._busy=False;self.worker.cancel()
  if not active:return
  self._status=('Oyun sonucu doğrulama işlemi iptal edildi. Steam’e gönderilen başlatma isteği geri alınmadı.'
                if dispatched else 'İşlem iptal edildi; otomatik yeniden başlatılmaz.')
  if self.plan:self._save('İptal edildi',self._status)
  else:self._state='İptal edildi'
  self.changed.emit();self.finished.emit(self._status)
 def _result(self,value):
  if self._pending_discovery and self._busy:
   if value.get('id')!=self._request_id:return
   action,params,mode=self._pending_discovery;self._pending_discovery=None;self._busy=False;self.deadline.stop()
   if mode!=self._mode:return
   try:
    if value.get('not_found'):
     self._choices=[];self._assumed_note='';self._state='Planlandı'
     self._status=str(value.get('error') or 'Bu adla kurulu uygulama bulamadım.')
     self.changed.emit()
     self.notFoundForModel.emit(str(self._request_id),str(value.get('query') or params.get('app','')))
     return
    if value.get('choices'):
     self._assumed_note=''
     choice_action='steam.play' if value.get('game_choices') else action
     filtered=[]
     for item in value['choices']:
      c_params={'game':item.get('id','')} if value.get('game_choices') else {'app':item.get('id') or item.get('name','')}
      ban_kind,_ban_why=self._check_ban(choice_action,c_params)
      if ban_kind!='hard':
       filtered.append(item)
     if not filtered:
      ban_kind,ban_why=self._check_ban(choice_action,{'game':value['choices'][0].get('id','')} if value.get('game_choices') else {'app':value['choices'][0].get('id') or value['choices'][0].get('name','')})
      raise PolicyError(ban_why or 'Kullanıcı yasağı nedeniyle uygulama seçimi engellendi.')
     self._choices=filtered[:3];self._choice_action=choice_action;self._choice_deadline=time.monotonic()+60
     self._status=str(value.get('prompt') or ('Birden fazla oyun var. Sohbetteki işlem kartından oyun adını ve AppID değerini seç; henüz başlatılmadı.' if value.get('game_choices') else 'Birden fazla veya benzer uygulama var. Sohbetteki işlem kartından doğru uygulamayı seç; henüz açılmadı.'))
    else:
     self._assumed_note=str(value.get('assumed_note') or '')
     target=json.loads(value['target'])
     if target.get('game'):
      action='steam.play';params={'game':target['game']['appid']}
     resolved_params=params if action=='steam.play' else {'app':target['id']}
     ban_kind,ban_why=self._check_ban(action,resolved_params)
     if ban_kind=='hard':raise PolicyError(ban_why)
     if action=='desktop.close' and mode!=Mode.ADVICE:target['window_proof']=self.window_control.snapshot(target)
     self.plan=make_plan(action,resolved_params,mode,json.dumps(target,sort_keys=True))
     from dataclasses import replace
     self.plan=replace(self.plan,id=self._request_id)
     state='Planlandı' if mode==Mode.ADVICE else 'Onay bekliyor'
     self._status=(self._assumed_note+'. ' if self._assumed_note else '')+'Uygulama bulundu; tek işlem onayı bekleniyor.'
     if not self._save(state,self._status):self.finished.emit(self._status);return
     if self.try_auto_open():return
    self.changed.emit();self.finished.emit(self.describe())
   except (ValueError,KeyError,TypeError) as exc:self._error(str(exc) if isinstance(exc,PolicyError) else 'Uygulama kaydı doğrulanamadı; işlem yapılmadı.')
   return
  if not self._busy or not self.plan or value.get('id')!=self.plan.id:return
  self.deadline.stop()
  self.resultData={key:value[key] for key in ('disks','spoken_text','disk_warnings','details','software') if key in value}
  from ..diagnostics import sanitize
  self._busy=False;self._output=sanitize(str(value.get('text','Sonuç alınamadı.')))[:20000]
  if self.plan.action=='desktop.windows':
   bridge=getattr(self.window_control,'bridge',None)
   if bridge is not None:
    try:
     rows=bridge._rows()
     if rows:
      win_lines=[f"• {r['app_name'] or r['app_id']} (PID {r['pid']}{', odak' if r['active'] else ''})" for r in rows[:20]]
      self._output='Açık KDE Wayland pencereleri ('+str(len(rows))+'):\n'+'\n'.join(win_lines)+'\n\n'+self._output
    except Exception:pass
  if self.plan.action=='packages.check':
   from .management import parse_updates
   self.updates=parse_updates(self._output)
  self._status='Salt okunur işlem tamamlandı; sonuç aşağıda. Sistem değişikliği yapılmadı.'
  dur_ms=max(0,int(round((time.monotonic()-self._exec_started)*1000))) if self._exec_started else None
  self._exec_started=0.0
  self._save('Tamamlandı',self._output,duration_ms=dur_ms);self.finished.emit(self._output);self.changed.emit()
 def _worker_error(self,message):
  if self._busy:self._error(message)
 def _error(self,message):
  if not self.active and (self.plan or not self._request_id):return
  self._pending_discovery=None;self._choices=[]
  dur_ms=max(0,int(round((time.monotonic()-self._exec_started)*1000))) if self._exec_started else None
  self._exec_started=0.0
  self.deadline.stop();self._busy=False;self._state='Başarısız';self._status=message
  if self.plan:self._save('Başarısız',message,duration_ms=dur_ms,error=message)
  self.finished.emit(message);self.changed.emit()
 def _save(self,state,result,*,duration_ms=None,error=''):
  if not self.store:
   self._status='Görev kaydı kapalı; işlem çalıştırılmadı.';self.changed.emit();return False
  try:
   if duration_ms is not None or error:
    self.store.save(self.plan,state,result,duration_ms=duration_ms,error=error)
   else:
    self.store.save(self.plan,state,result)
   self._state=state;self._history=self.store.recent(HISTORY_UI_LIMIT);return True
  except (ValueError,OSError,sqlite3.Error):
   self._state='Başarısız';self._status='Görev durumu kaydedilemedi; yeni işlem yürütülmez. Veri silinmedi.';self.gate.clear()
   self.worker.cancel();self._busy=False;self.store.close();self.store=None;self.changed.emit();return False
 def set_live_turn(self,row):
  self._live_turn=dict(row) if row else None
  self.changed.emit()
 @Slot(str,result=bool)
 def deleteOperation(self,identity):
  key=str(identity or '').strip()
  if not key or not self.store:return False
  if self.plan and self.plan.id==key and self._state in ACTIVE_STATES:return False
  try:
   deleted=self.store.delete_entry(key)
   if deleted:
    self._history=self.store.recent(HISTORY_UI_LIMIT)
    self.changed.emit()
   return bool(deleted)
  except (ValueError,OSError,sqlite3.Error):
   return False
 @Slot(result=int)
 def clearOperationHistory(self):
  if not self.store:return 0
  try:
   removed=self.store.clear_history()
   self._history=self.store.recent(HISTORY_UI_LIMIT)
   self.changed.emit()
   return int(removed)
  except (ValueError,OSError,sqlite3.Error):
   return 0
 def close(self):
  self._game_timer.stop();self._game_watch=None
  for r in getattr(self,'_reminders',()):r['timer'].stop()
  if hasattr(self,'_reminders'):self._reminders.clear()
  self.cancel()
  if hasattr(self.worker, 'close'): self.worker.close()
  if self.store:self.store.close();self.store=None

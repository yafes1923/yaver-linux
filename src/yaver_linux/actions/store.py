"""Separate task metadata, no executable plans/approvals or raw requests persisted."""
import json,os,sqlite3,stat
from datetime import datetime,timezone
from pathlib import Path
from ..diagnostics import sanitize
from ..time_format import turkey_day_bounds

ACTIVE_STATES=(
 'Planlandı','Onay bekliyor','Yedek onayı bekliyor','Yetkilendirme bekleniyor',
 'Hazırlanıyor','Çalışıyor','Doğrulanıyor','Seçim bekliyor',
)
FINAL_STATES=('Tamamlandı','Kısmen tamamlandı','Başarısız','İptal edildi','Reddedildi')
STATES=ACTIVE_STATES+FINAL_STATES
# Maximum operation history records retained in tasks.sqlite3 (FIFO pruning on write).
MAX_HISTORY_RECORDS=200
HISTORY_UI_LIMIT=MAX_HISTORY_RECORDS


def _clip_marked(text,limit):
  """Cut to limit characters, ending with … when something was cut."""
  return text if len(text)<=limit else text[:limit-1].rstrip()+'…'

class TaskStore:
 def __init__(self,path):
  self.path=Path(path);self.db=None
  self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
  if self.path.parent.is_symlink():raise ValueError('Görev dizini sembolik bağlantı olamaz.')
  fd=os.open(self.path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
  try:
   info=os.fstat(fd)
   if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_nlink!=1 or stat.S_IMODE(info.st_mode)!=0o600:
    raise ValueError('Görev dosyasının güvenli sahiplik/izinleri doğrulanamadı.')
  finally:os.close(fd)
  db=sqlite3.connect(str(self.path),timeout=2.0)
  try:
   ver=db.execute('PRAGMA user_version').fetchone()[0]
   if ver not in (0,1):raise ValueError('Görev verisi daha yeni sürümde; dosya değiştirilmedi.')
   db.execute('PRAGMA journal_mode=WAL')
   db.execute('PRAGMA synchronous=NORMAL')
   db.execute('CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, stamp TEXT, state TEXT, metadata TEXT, result TEXT)')
   if ver==0:db.execute('PRAGMA user_version=1')
   db.execute('CREATE TABLE IF NOT EXISTS effect_fences (id TEXT PRIMARY KEY)')
   db.execute("UPDATE tasks SET state='Başarısız', result='Uygulama yeniden açıldı; önceki sürecin sonucu doğrulanamadı. Sistem durumunu denetle.' WHERE state IN ('Çalışıyor','Doğrulanıyor') AND json_extract(metadata,'$.action')='packages.transaction'")
   active_ph=','.join('?' for _ in ACTIVE_STATES)
   db.execute(
    f"UPDATE tasks SET state='İptal edildi', result='Uygulama yeniden açıldı; yarım kalan işlem sürdürülmedi, eski onay geçersiz.' WHERE state IN ({active_ph})",
    ACTIVE_STATES,
   )
   self.db=db
   with self.db:self._prune_locked()
  except Exception:self.db=None;db.close();raise
 def save(self,plan,state,result='',*,duration_ms=None,error='',parent_task_id=''):
  if state not in STATES:raise ValueError('Geçersiz görev durumu.')
  public=plan.public()
  metadata={k:sanitize(str(public[k]))[:1000] for k in ('id','title','action','mode','risk','command','note','permission','files','services')}
  if duration_ms is not None:
   try:metadata['duration_ms']=max(0,int(round(float(duration_ms))))
   except (TypeError,ValueError):pass
  if error:
   metadata['error']=sanitize(str(error))[:2000]
  self._write(plan.id,metadata,state,result,parent_task_id=parent_task_id)
 def save_package(self,identity,title,state,result,*,mode='',risk='',duration_ms=None,error='',parent_task_id=''):
  if state not in STATES:raise ValueError('Geçersiz paket işlemi durumu.')
  metadata={'id':identity,'title':sanitize(title)[:160],'action':'packages.transaction'}
  if mode:metadata['mode']=sanitize(str(mode))[:80]
  if risk not in ('',None):metadata['risk']=sanitize(str(risk))[:120]
  if duration_ms is not None:
   try:metadata['duration_ms']=max(0,int(round(float(duration_ms))))
   except (TypeError,ValueError):pass
  if error:metadata['error']=sanitize(str(error))[:2000]
  self._write(identity,metadata,state,result,limit=350000,parent_task_id=parent_task_id)
 def record_agent_turn(
  self,
  identity,
  *,
  description,
  state,
  started_at='',
  completed_at='',
  duration_ms=None,
  action_count=None,
  actions=None,
  artifacts=None,
  verified_outcomes=None,
  failure_reason='',
  provider='',
  model='',
  usage='',
  mode='',
  rollback_available=False,
  rollback_hint='',
  result='',
 ):
  """Persist bounded, privacy-safe audit metadata for an autonomous agent task turn.

  Never persists raw screenshots, secrets, or full clipboard contents.
  """
  if state not in STATES:
   raise ValueError('Geçersiz görev durumu.')
  clean_desc=sanitize(str(description or 'Ajan görevi'))[:220]
  safe_actions=[]
  for item in (actions or [])[:25]:
   if isinstance(item,dict):
    safe_actions.append({
     'capability':sanitize(str(item.get('capability') or ''))[:80],
     'ok':bool(item.get('ok',True)),
     'elapsed_ms':int(item.get('elapsed_ms') or 0),
    })
    if isinstance(item.get('verified'),bool):
     safe_actions[-1]['verified']=item['verified']
   elif isinstance(item,str) and item.strip():
    safe_actions.append({'capability':item.strip()[:80],'ok':True})
  # Preserve verifiable local file paths without leaking credentials/tokens
  from ..diagnostics import sanitize_technical_log
  safe_artifacts=[]
  for fp in (artifacts or [])[:20]:
   s=str(fp or '').strip()
   if s and s not in safe_artifacts:
    safe_artifacts.append(s[:300])
  safe_verified=[_clip_marked(sanitize_technical_log(str(v)),180) for v in (verified_outcomes or [])[:12] if str(v or '').strip()]
  metadata={
   'id':str(identity)[:80],
   'title':clean_desc[:140],
   'description':clean_desc,
   'action':'agent.turn',
   'mode':sanitize(str(mode))[:40],
   'started_at':str(started_at or '')[:40],
   'completed_at':str(completed_at or datetime.now(timezone.utc).isoformat())[:40],
   'actions':safe_actions,
   'action_count':len(actions or []) if action_count is None else int(action_count),
   'artifacts':safe_artifacts,
   'verified_outcomes':safe_verified,
   'provider':str(provider or '')[:40],
   'model':str(model or '')[:80],
   'usage':sanitize(str(usage or ''))[:200],
   'rollback_available':bool(rollback_available),
   'rollback_hint':sanitize(str(rollback_hint or ''))[:200] if rollback_available else '',
  }
  if duration_ms is not None:
   try:metadata['duration_ms']=max(0,int(round(float(duration_ms))))
   except (TypeError,ValueError):pass
  if failure_reason:
   metadata['error']=sanitize(str(failure_reason))[:400]
  self._write(str(identity)[:80],metadata,state,result or clean_desc)
 def task_feedback(self, identity):
  if self.db is None:return {}
  row=self.db.execute("SELECT json_extract(metadata,'$.feedback') FROM tasks WHERE id=?", (identity,)).fetchone()
  return json.loads(row[0]) if row and row[0] else {}
 def enable_task_feedback(self, identity, *, episode_id='', can_retry=False):
  if self.db is None:return False
  data={'episode_id': str(episode_id or '')[:80], 'can_retry': bool(can_retry)}
  with self.db:
   cur=self.db.execute(
    "UPDATE tasks SET metadata=json_set(metadata,'$.feedback',json(?)) "
    "WHERE id=? AND json_extract(metadata,'$.action')='agent.turn' "
    "AND json_type(metadata,'$.feedback') IS NULL",
    (json.dumps(data), identity))
  return cur.rowcount > 0
 def record_task_feedback(self, identity, choice, *, note=""):
  if self.db is None or choice not in ('wrong','satisfied','retry'):return False
  if choice=='retry':
   with self.db:
    cur=self.db.execute(
     "UPDATE tasks SET metadata=json_set(metadata,'$.feedback.retry_at',?) WHERE id=? "
     "AND json_extract(metadata,'$.feedback.can_retry')=1",
     (datetime.now(timezone.utc).isoformat(), identity))
  else:
   with self.db:
    cur=self.db.execute(
     "UPDATE tasks SET metadata=json_set(metadata,'$.feedback.rating',?,'$.feedback.note',?), "
     "state=CASE WHEN ?='wrong' AND state='Tamamlandı' THEN 'Kısmen tamamlandı' ELSE state END "
     "WHERE id=? AND json_type(metadata,'$.feedback')='object' AND json_type(metadata,'$.feedback.rating') IS NULL",
     (choice, sanitize(str(note))[:240] if choice=="wrong" else "", choice, identity))
  return cur.rowcount > 0
 def query_history(self,*,period='today',only_artifacts=False,limit=25,now=None):
  """Return bounded task history filtered by Türkiye calendar day and optional artifacts.

  Uses a short-lived read-only SQLite connection so worker threads (e.g. `tasks.history` tool)
  can query safely without violating SQLite thread affinity on the GUI-thread connection.
  """
  out=[]
  if not self.path.is_file():
   return out
  offsets={'today':0,'yesterday':-1,'tomorrow':1}
  bounds=turkey_day_bounds(offsets[period],now=now) if period in offsets else None
  sql='SELECT stamp,state,metadata,result FROM tasks ORDER BY julianday(stamp) DESC,rowid DESC'
  conn=sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro',uri=True,timeout=1.5)
  try:
   for stamp,state,metadata,result in conn.execute(sql):
    try:
     row=dict(json.loads(metadata),time=stamp,state=state,result=result)
     if bounds:
      when=datetime.fromisoformat(row.get('completed_at') or stamp)
      if when.tzinfo is None:when=when.replace(tzinfo=timezone.utc)
      if not bounds[0]<=when<bounds[1]:continue
    except (ValueError,TypeError):
     continue
    if only_artifacts and not row.get('artifacts') and not str(row.get('files') or '').strip():
     continue
    out.append(row)
    if len(out)>=max(1,min(100,int(limit or 25))):
     break
  finally:
   conn.close()
  return out
 def _write(self,identity,metadata,state,result,limit=4000,*,parent_task_id=''):
  if self.db is None:
   return
  stamp=datetime.now(timezone.utc).isoformat()
  clean_result=sanitize(result)[:limit]
  parent=str(parent_task_id or '').strip()[:80]
  with self.db:
   if not parent:
    previous=self.db.execute(
     "SELECT json_extract(metadata,'$.parent_task_id') FROM tasks WHERE id=?",
     (identity,),
    ).fetchone()
    parent=previous[0] if previous else ''
   if parent and parent!=identity:
    metadata['parent_task_id']=parent
   self.db.execute('INSERT INTO tasks VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET stamp=excluded.stamp,state=excluded.state,metadata=excluded.metadata,result=excluded.result',
    (identity,stamp,state,json.dumps(metadata,ensure_ascii=False),clean_result))
   self._prune_locked()
 def _prune_locked(self,limit=None):
  """Must be called inside an active transaction. Retains newest `limit` records, protecting active tasks."""
  cap=MAX_HISTORY_RECORDS if limit is None else max(1,int(limit))
  active_ph=','.join('?' for _ in ACTIVE_STATES)
  active_count=self.db.execute(f'SELECT COUNT(*) FROM tasks WHERE state IN ({active_ph})',ACTIVE_STATES).fetchone()[0]
  keep_final=max(0,cap-int(active_count))
  if keep_final==0:
   self.db.execute(f'DELETE FROM tasks WHERE state NOT IN ({active_ph})',ACTIVE_STATES)
  else:
   self.db.execute(
    f'DELETE FROM tasks WHERE state NOT IN ({active_ph}) AND rowid NOT IN ('
    f'SELECT rowid FROM tasks WHERE state NOT IN ({active_ph}) ORDER BY rowid DESC LIMIT ?)',
    (*ACTIVE_STATES,*ACTIVE_STATES,keep_final),
   )
 def delete_entry(self,identity):
  key=str(identity or '').strip()
  if not key or self.db is None:return False
  active_ph=','.join('?' for _ in ACTIVE_STATES)
  with self.db:
   group="(id=? OR json_extract(metadata,'$.parent_task_id')=?)"
   cur=self.db.execute(
    f'DELETE FROM tasks WHERE {group} AND NOT EXISTS '
    f'(SELECT 1 FROM tasks WHERE {group} AND state IN ({active_ph}))',
    (key,key,key,key,*ACTIVE_STATES),
   )
   return bool(cur.rowcount)
 def clear_history(self):
  if self.db is None:return 0
  active_ph=','.join('?' for _ in ACTIVE_STATES)
  with self.db:
   group_id="COALESCE(NULLIF(json_extract(metadata,'$.parent_task_id'),''),id)"
   cur=self.db.execute(
    f'DELETE FROM tasks WHERE {group_id} NOT IN '
    f'(SELECT {group_id} FROM tasks WHERE state IN ({active_ph}))',
    ACTIVE_STATES,
   )
   return int(cur.rowcount or 0)
 def recent(self,limit=100):
  n=max(1,min(2000,int(limit or 100)))
  return [dict(json.loads(metadata),time=stamp,state=state,result=result) for stamp,state,metadata,result in self.db.execute('SELECT stamp,state,metadata,result FROM tasks ORDER BY rowid DESC LIMIT ?',(n,))]
 def all_entries(self):
  return [dict(json.loads(metadata),time=stamp,state=state,result=result) for stamp,state,metadata,result in self.db.execute('SELECT stamp,state,metadata,result FROM tasks ORDER BY rowid DESC')]
 def close(self):
  if self.db is not None:self.db.close();self.db=None
 def fence(self,identity):
  try:
   with self.db:self.db.execute('INSERT INTO effect_fences VALUES (?)',(identity,))
   return True
  except sqlite3.Error:return False

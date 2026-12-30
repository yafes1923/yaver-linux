"""Bounded step machine; verified application adapters, never LLM command execution."""
from dataclasses import dataclass,asdict
import hashlib,json,time,uuid
from PySide6.QtCore import QObject,Signal,QTimer
from .store import FINAL_STATES
from ..security import Mode,PolicyError

KINDS={'preflight','launch','observe','select','draft','send','verify','close','update','schedule'}
EFFECTS={'send','update','schedule'}
@dataclass(frozen=True)
class Step:
 kind:str
 title:str
 args_json:str='{}'
 @property
 def args(self):return json.loads(self.args_json)

@dataclass(frozen=True)
class WorkflowPlan:
 id:str
 title:str
 target:str
 steps:tuple
 mode:str
 @property
 def digest(self):return hashlib.sha256(json.dumps(asdict(self),sort_keys=True).encode()).hexdigest()
 def public(self):
  return dict(id=self.id,title=self.title,action='workflow',mode=self.mode,risk='R1 · Masaüstü / ayrı etki onayı',
    command='Doğrulanmış uygulama adaptörü; serbest komut yok',note='Adımlar ve onaylar bu oturuma özeldir; gönderim veya değişiklik otomatik tekrarlanmaz.',
    permission='Masaüstü izni; alıcı/metin veya değişiklik için ayrı ekran onayı',files='Kullanıcı uygulaması',services='Yüksek yetki yürütmesi kapalı')

def make_workflow(title,target,steps,mode):
 if not isinstance(mode,Mode) or not 1<=len(steps)<=12 or any(s.kind not in KINDS for s in steps):raise PolicyError('Geçersiz veya çok uzun görev planı.')
 for step in steps:
  args=step.args
  if not isinstance(args,dict) or len(step.args_json)>8000:raise PolicyError('Geçersiz adım parametresi.')
 return WorkflowPlan(uuid.uuid4().hex,title,target,tuple(steps),mode.value)

class UnsupportedAdapter:
 simulated=False
 def supported(self,plan):return False
 def context(self):return None
 def perform(self,step,plan,callback):callback({'error':'Doğrulanmış uygulama/erişilebilirlik köprüsü hazır değil; hiçbir giriş gönderilmedi.'})
 def cancel(self):pass

class WorkflowEngine(QObject):
 changed=Signal();finished=Signal(str)
 def __init__(self,adapter=None,store=None,presence=None,parent=None,clock=time.monotonic,ban_checker=None):
  super().__init__(parent);self.adapter=adapter or UnsupportedAdapter();self.store=store;self.presence=presence or (lambda:False);self.clock=clock;self.ban_checker=ban_checker
  self.plan=None;self.index=0;self.state='Planlandı';self.status='Görev hazırlanmadı.';self.expected=None;self.results=[];self.step_statuses=[];self.generation=0;self.approval=None;self.choices=[];self.review={}
  self.timer=QTimer(self);self.timer.setSingleShot(True);self.timer.timeout.connect(self._timeout)
 def prepare(self,plan):
  self.cancel();self.plan=plan;self.index=0;self.expected=None;self.results=[];self.step_statuses=['kalan']*len(plan.steps);self.review={};self.choices=[]
  self.state='Planlandı';self.status='Plan hazır; henüz çalıştırılmadı.';self._save();self.changed.emit()
 def _check_ban(self):
  if not callable(self.ban_checker) or not self.plan:return None
  try:
   hit=self.ban_checker(self.plan,self.index)
  except TypeError:
   hit=self.ban_checker(self.plan)
  except PolicyError as exc:
   return str(exc)
  except Exception:
   return 'Yasak veya güvenlik politikası denetimi başarısız; görev durduruldu.'
  if hit:
   return str(hit) if isinstance(hit,str) else 'Yeni kullanıcı yasağı veya politika ihlali nedeniyle görev durduruldu.'
  return None
 def start(self,mode,desktop_allowed=False):
  if not self.plan or self.state!='Planlandı' or mode==Mode.ADVICE or self.plan.mode!=mode.value:raise PolicyError('Bu mod veya durum görevi çalıştıramaz.')
  if not desktop_allowed or not self.presence():raise PolicyError('Etkin kullanıcı ve masaüstü izni gerekli.')
  if (ban:=self._check_ban()):self.fail(ban);return
  try:supported=self.adapter.supported(self.plan)
  except Exception:supported=False
  if not supported:self.fail('Gerekli uygulama/odak köprüsü hazır değil; görev başlatılmadı.');return
  self.state='Çalışıyor';self.deadline=self.clock()+120;self._advance()
 def _focus_guard(self):
  try:current=self.adapter.context()
  except Exception:raise PolicyError('Pencere odağı okunamadı; görev durdu.') from None
  if self.expected is None or current!=self.expected:raise PolicyError('Pencere/sohbet odağı değişti; görev durdu.')
 def _advance(self):
  if self.state!='Çalışıyor':return
  if not self.presence():self.fail('Etkin kullanıcı oturumu doğrulanamadı; görev durdu.');return
  if (ban:=self._check_ban()):self.fail(ban);return
  if self.clock()>self.deadline:self.fail('Görev süresi aşıldı.');return
  if self.index>=len(self.plan.steps):
   if len(self.results)!=len(self.plan.steps) or any(st!='bitti' for st in self.step_statuses):
    self.fail('Tüm adımlar doğrulanmadığı için görev tamamlanmış sayılmadı.');return
   self.state='Tamamlandı';self.status='Görev sonucu adaptör tarafından doğrulandı.';self.timer.stop();self._save();self.changed.emit();self.finished.emit(self.status);return
  step=self.plan.steps[self.index]
  if step.kind in ('draft','send','select','close','update','schedule'):
   try:self._focus_guard()
   except PolicyError as exc:self.fail(str(exc));return
  if step.kind in EFFECTS and self.approval is None:
   self.state='Onay bekliyor';self.approval=(self.plan.digest,self.index,json.dumps(self.expected,sort_keys=True),json.dumps(self.review,sort_keys=True),self.clock()+60)
   self.status='Alıcı/metin veya değişiklik panelini incele; ayrı ekran onayı bekleniyor.';self.timer.start(60000);self._save();self.changed.emit();return
  self._perform(step)
 def approve(self,plan_id,mode):
  if self.state!='Onay bekliyor' or not self.approval or not self.plan:return
  approval,self.approval=self.approval,None
  try:
   if (ban:=self._check_ban()):raise PolicyError(ban)
   self._focus_guard()
   if not self.presence() or mode==Mode.ADVICE or self.plan.mode!=mode.value or plan_id!=self.plan.id or approval[:4]!=(self.plan.digest,self.index,json.dumps(self.expected,sort_keys=True),json.dumps(self.review,sort_keys=True)) or self.clock()>approval[4]:raise PolicyError('Onay veya hedef değişti; yeni plan gerekli.')
   if not self.adapter.simulated:raise PolicyError('Gerçek mesaj/güncelleme/kapatma yürütmesi bu sürümde kapalı.')
   if not self.store or not self.store.fence(self.plan.id+':'+str(self.index)):raise PolicyError('Etki daha önce denendi veya kayıt yazılamadı; tekrar edilmedi.')
   self.state='Çalışıyor';self._perform(self.plan.steps[self.index])
  except (ValueError,OSError) as exc:self.fail(str(exc))
 def choose(self,index):
  if self.state!='Seçim bekliyor' or type(index)!=int or not 0<=index<len(self.choices):raise PolicyError('Geçerli kullanıcı seçimi gerekli.')
  selected=self.choices[index];self.choices=[]
  try:self._focus_guard();self.adapter.choose(selected)
  except Exception:self.fail('Alıcı seçimi veya pencere odağı doğrulanamadı; görev durdu.');return
  self.state='Çalışıyor';self._advance()
 def _perform(self,step):
  if self.clock()>self.deadline:self.fail('Görev süresi aşıldı; etki yürütülmedi.');return
  if not self.presence():self.fail('Etkin kullanıcı oturumu doğrulanamadı; görev durdu.');return
  if (ban:=self._check_ban()):self.fail(ban);return
  generation=self.generation;index=self.index;self.status=step.title;self.timer.start(15000);self._save();self.changed.emit()
  if self.state!='Çalışıyor':return
  try:self.adapter.perform(step,self.plan,lambda result:self._result(generation,index,result))
  except Exception:self.fail('Uygulama adımı tamamlanamadı; sonraki adımlar çalıştırılmadı.')
 def _result(self,generation,index,result):
  if generation!=self.generation or index!=self.index or self.state!='Çalışıyor':return
  self.timer.stop()
  if self.clock()>self.deadline:self.fail('Görev süresi aşıldı; geç sonuç başarı sayılmadı.');return
  if not isinstance(result,dict) or result.get('error'):
   self.fail('Adım sonucu doğrulanamadı; otomatik tekrar yapılmadı.');return
  if result.get('choices'):
   choices=result['choices']
   if not isinstance(choices,list) or not 1<=len(choices)<=20:self.fail('Alıcı listesi doğrulanamadı.');return
   self.choices=choices;self.state='Seçim bekliyor';self.status='Birden fazla eşleşme var; alıcıyı ekrandan seç.';self.timer.start(60000);self._save();self.changed.emit();return
  if step_kind(self.plan,self.index) in ('observe','select'):
   context=result.get('context')
   if not isinstance(context,dict) or not all(context.get(k) for k in ('application','window','revision')) or context.get('application')!=self.plan.target:
    self.fail('Doğru uygulama penceresi doğrulanamadı.');return
   self.expected=context
  if result.get('review'):
   self.review=dict(result['review'])
   if step_kind(self.plan,self.index)=='draft' and (self.review.get('recipient_id')!=self.expected.get('recipient') or self.review.get('text')!=self.plan.steps[self.index].args.get('text')):
    self.fail('Mesaj taslağı veya alıcı doğrulanamadı; gönderim yapılmadı.');return
  if step_kind(self.plan,self.index)=='verify' and result.get('verified') is not True:
   if 0<=self.index<len(self.step_statuses):self.step_statuses[self.index]='belirsiz'
   self.fail('Sonuç doğrulanamadı; başarı bildirilmedi.');return
  if 0<=self.index<len(self.step_statuses):self.step_statuses[self.index]='bitti'
  self.results.append({'step':self.index,'kind':step_kind(self.plan,self.index),'verified':bool(result.get('verified'))})
  self.index+=1;self._advance()
 def _save(self):
  if self.store and self.plan:
   state=self.state if self.state!='Seçim bekliyor' else 'Onay bekliyor'
   try:
    summary=f'{self.status} Tamamlanan adım: {self.index}/{len(self.plan.steps)}.'
    self.store.save(self.plan,state,summary)
   except Exception:self.state='Başarısız';self.status='Görev kaydı yazılamadı; yürütme durdu.';self._cancel_adapter();self.timer.stop();self.approval=None;self.generation+=1
 def _cancel_adapter(self):
  try:self.adapter.cancel()
  except Exception:pass  # Cleanup failure must never leave an approval or timer alive.
 def _timeout(self):
  if self.plan and 0<=self.index<len(self.step_statuses) and self.step_statuses[self.index]!='bitti':
   self.step_statuses[self.index]='belirsiz'
  self.fail('Adım/onay süresi aşıldı; sonuç belirsizse etki tekrarlanmadı.')
 def fail(self,message):
  if not self.plan or self.state in FINAL_STATES:return
  self.generation+=1;self.timer.stop();self._cancel_adapter();self.approval=None;self.choices=[];self.review={};self.state='Başarısız';self.status=message;self._save();self.changed.emit();self.finished.emit(message)
 def cancel(self):
  self.generation+=1;self.timer.stop();self._cancel_adapter();self.approval=None;self.choices=[];self.review={}
  stopped=bool(self.plan and self.state not in FINAL_STATES)
  if stopped:
   self.state='İptal edildi';self.status='Görev iptal edildi; otomatik sürdürülmez.';self._save()
  if stopped:self.finished.emit(self.status)
  if self.plan and self.plan.target=='whatsapp':self.plan=None
  self.changed.emit()

def step_kind(plan,index):return plan.steps[index].kind

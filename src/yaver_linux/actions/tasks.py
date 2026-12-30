"""Multi-step UI surface. Sensitive drafts stay in RAM; default app adapter is closed."""
import json,re
from PySide6.QtCore import QObject,Property,Slot,Signal
from ..security import Mode,PolicyError
from .desktop import foreground_session
from .portal import PortalSession
from .store import ACTIVE_STATES,HISTORY_UI_LIMIT
from .workflow import WorkflowEngine,Step,make_workflow
from .messaging import message_intent,message_plan

def desktop_intent(text):
 message=message_intent(text)
 if message:return ('message',message)
 if re.search(r"whatsapp.*(?:yaz|gönder)|['’]tan .+diye yaz",text,re.I):return ('clarify',{})
 cleaned=re.sub(r'^(?:yaver[, ]+|lütfen\s+)','',text.strip().strip('.!? '),flags=re.I)
 lower=cleaned.casefold().replace('i̇','i').replace('’',"'")
 match=re.fullmatch(r"discord'da\s+(.+?)\s+kanal[ıi]na git",lower)
 if match:
  if not 1<=len(match[1])<=80:raise PolicyError('Kanal adı net değil.')
  return ('clarify',{}) if match[1] in ('şu','bu','o') else ('channel',{'channel':cleaned.split()[1] if len(cleaned.split())>2 else match[1]})
 if re.fullmatch(r"steam(?:'i)?\s+aç[, ]+(?:oyun\s+)?indirmeyi\s+başlat\s+ve\s+tamamlanınca\s+(?:bana\s+)?haber\s+ver",lower):
  return ('steam_download',{})
 install_launch=re.fullmatch(r"(.+?)\s+kur\s+ve\s+(?:ardından\s+|sonra\s+)?(?:onu\s+)?(?:aç|başlat|çalıştır)",lower)
 if install_launch:
  from .catalog import _clean_package_token
  pkg=_clean_package_token(install_launch[1])
  if not pkg or not re.fullmatch(r'[a-z0-9][a-z0-9@._+\-]{0,79}',pkg):return ('clarify',{})
  return ('install_and_launch',{'package':pkg})
 open_focus=re.fullmatch(r"(.+?)\s+(?:aç|başlat)\s+ve\s+(?:penceresini\s+|pencereyi\s+)?(?:öne\s+getir|odaklan)",lower)
 if open_focus and not lower.startswith('brave'):
  from .desktop import normalize_name,DENIED
  target=re.sub(r'\s+uygulamasını$','',open_focus[1],flags=re.I).strip()
  target=normalize_name(re.sub(r"['’](?:i|ı|u|ü|yi|yı|yu|yü|ni|nı|nu|nü)$",'',target))
  if not target or target in ('şu','bu','o') or target in DENIED:return ('clarify',{})
  return ('open_and_focus',{'app':target})
 if re.fullmatch(r"(?:sistem\s+)?güncellemeleri(?:ni)?\s+kontrol\s+et\s+ve\s+(?:ardından\s+)?(?:yedek\s+al|snapshot\s+oluştur)",lower):
  return ('check_and_snapshot',{})
 return None

class DesktopTasks(QObject):
 changed=Signal()
 def __init__(self,actions,mode,parent=None,adapter=None,presence=None,portal=None):
  super().__init__(parent);self.actions=actions;self.mode=mode;self.presence=presence or foreground_session
  self.portal=portal or PortalSession(self,presence=self.presence)
  self.engine=WorkflowEngine(adapter,actions.store,self.presence,self)
  self.engine.changed.connect(self._changed);self.portal.changed.connect(self.changed)
  self.actions.changed.connect(self.changed)
  self.portal.stopped.connect(self._portal_stop)
  self._status='Çok adımlı görevler için doğrulanmış uygulama köprüsü gerekir. Canlı WhatsApp gönderimi kapalı.'
  self._request_source=''
  self._tainted=False
  self.screen_allowed=lambda:True
  self.ban_check=None;self._ban_items=[]
 @Property(str,notify=changed)
 def status(self):return self.engine.status if self.engine.plan else self._status
 @Property(str,notify=changed)
 def portalStatus(self):return self.portal.status
 @Property(bool,notify=changed)
 def portalActive(self):return self.portal.active
 @Property(bool,notify=changed)
 def active(self):return bool(self.engine.plan and self.engine.state in ACTIVE_STATES)
 @Property('QVariantMap',notify=changed)
 def plan(self):return self.engine.plan.public() if self.engine.plan else {}
 @Property('QVariantList',notify=changed)
 def steps(self):return [{'title':s.title,'kind':s.kind,'state':'Tamamlandı' if i<self.engine.index else self.engine.state if i==self.engine.index else 'Bekliyor'} for i,s in enumerate(self.engine.plan.steps)] if self.engine.plan else []
 @Property('QVariantList',notify=changed)
 def choices(self):return list(self.engine.choices)
 @Property('QVariantMap',notify=changed)
 def review(self):return dict(self.engine.review)
 @Property('QVariantMap',notify=changed)
 def requestedReview(self):
  if not self.engine.plan:return {}
  if self.engine.review:return dict(self.engine.review)
  result={}
  for step in self.engine.plan.steps:
   if step.kind=='select':result['recipient']=step.args.get('recipient',step.args.get('channel',''))+' · Kimlik henüz doğrulanmadı'
   if step.kind=='draft':result['text']=step.args.get('text','')
  return result
 @Property(str,notify=changed)
 def state(self):return self.engine.state
 @Property(bool,notify=changed)
 def busy(self):return self.engine.state in ('Çalışıyor','Onay bekliyor','Seçim bekliyor')
 @Property(bool,notify=changed)
 def canStart(self):return bool(self.engine.plan and self.engine.state=='Planlandı' and self.mode()!=Mode.ADVICE and self.actions.desktopAllowed)
 @Property(bool,notify=changed)
 def requiresSecondConsent(self):
  from .catalog import is_critical_action_review
  data=dict(self.plan) if self.plan else {}
  if data:
   data['review']=self.review
   data['steps']=self.steps
  return is_critical_action_review(
   data,
   self.mode().value,
   source=getattr(self,'_request_source',''),
   tainted=bool(getattr(self,'_tainted',False)),
  )
 @Property(bool,notify=changed)
 def requiresSecondDialog(self):
  from .catalog import requires_second_dialog_review
  data=dict(self.plan) if self.plan else {}
  if data:
   data['review']=self.review
   data['steps']=self.steps
  return requires_second_dialog_review(
   data,
   self.mode().value,
   source=getattr(self,'_request_source',''),
  )
 def _verify_bans(self,items,*,only_hard=False):
  if not callable(self.ban_check):return
  for action,params in items:
   ban_kind,ban_why=self.ban_check(action,params,only_hard=only_hard)
   if ban_kind=='hard':raise PolicyError(ban_why)
 @Slot(str,result=bool)
 def prepare(self,text,*,source='',tainted=False):
  try:
   intent=desktop_intent(text)
   if not intent:return False
   if intent[0]=='clarify':raise PolicyError('Uygulama/alıcı/kanal net değil. Tam uygulama ve hedef adını yeniden söyle; işlem yapılmadı.')
   self._tainted=bool(tainted)
   self._request_source='tainted' if self._tainted else str(source or '').strip().lower()
   ban_items=[]
   if intent[0]=='steam_download':ban_items=[('desktop.open',{'app':'steam'})]
   elif intent[0]=='install_and_launch':
    pkg=intent[1]['package']
    ban_items=[('package.install',{'package':pkg}),('desktop.open',{'app':pkg})]
   elif intent[0]=='open_and_focus':ban_items=[('desktop.open',{'app':intent[1]['app']})]
   elif intent[0]=='check_and_snapshot':ban_items=[('system.update',{})]
   elif intent[0]=='message':
    app=str(intent[1].get('app') or '')
    if app:ban_items=[('desktop.open',{'app':app})]
   else:ban_items=[('desktop.open',{'app':'discord'})]
   self._verify_bans(ban_items)
   self._ban_items=ban_items
   self.engine.store=self.actions.store
   if intent[0]=='message':plan=message_plan(intent[1],self.mode())
   elif intent[0]=='steam_download':
    plan=make_workflow('Steam indirme ve tamamlanma bildirimi','steam',[
     Step('launch','Steam istemcisini başlat'),
     Step('observe','Steam penceresini ve indirme kuyruğunu doğrula'),
     Step('schedule','Oyun indirme izlemesini ve bildirim koşulunu onayla',json.dumps({'event':'steam_download'})),
     Step('verify','İndirme tamamlandığında KDE masaüstü bildirimi gönder')],self.mode())
   elif intent[0]=='install_and_launch':
    pkg=intent[1]['package']
    plan=make_workflow(f'{pkg} kurulum ve başlatma planı',pkg,[
     Step('preflight',f'{pkg} paket kaydını ve depo durumunu doğrula',json.dumps({'package':pkg})),
     Step('update',f'{pkg} paket kurulumunu onayla (sudo pacman -S -- {pkg})',json.dumps({'package':pkg})),
     Step('launch',f'{pkg} masaüstü uygulamasını başlat',json.dumps({'app':pkg})),
     Step('verify',f'{pkg} uygulama penceresinin açıldığını doğrula')],self.mode())
   elif intent[0]=='open_and_focus':
    app=intent[1]['app']
    plan=make_workflow(f'{app} başlatma ve pencere odaklama planı',app,[
     Step('launch',f'{app} uygulamasını başlat',json.dumps({'app':app})),
     Step('observe',f'{app} Wayland penceresini doğrula ve öne getir',json.dumps({'app':app})),
     Step('verify',f'{app} pencere odağının etkin olduğunu doğrula')],self.mode())
   elif intent[0]=='check_and_snapshot':
    plan=make_workflow('Güncelleme kontrolü ve Snapper yedek planı','system',[
     Step('preflight','Bekleyen paket güncellemelerini kontrol et (pacman -Qu)'),
     Step('update','Güncelleme öncesi Btrfs/Snapper kök snapshot oluşturmayı onayla'),
     Step('verify','Yeni snapshot kaydının oluştuğunu doğrula')],self.mode())
   else:plan=make_workflow('Discord kanal seçimi','discord',[Step('launch','Discord aç'),Step('observe','Discord penceresini doğrula'),Step('select','Kanal kimliğini doğrula',json.dumps(intent[1])),Step('verify','Kanalın açıldığını doğrula')],self.mode())
   self.engine.prepare(plan)
   if not self.requiresSecondConsent and self.mode()==Mode.ROOT and self.canStart:
    self.start()
   return True
  except PolicyError as exc:self.engine.cancel();self.engine.plan=None;self._status=str(exc);self.changed.emit();return True
 def describe(self):
  if not self.engine.plan:return self._status
  return self.engine.plan.title+': adımlar sohbetteki işlem kartında. Gerçek uygulama köprüsü doğrulanmadan çalıştırılmaz; gerçek mesaj gönderimi kapalı. Alıcı/metin yalnız RAM’dedir.'
 @Slot()
 def start(self):
  try:
   self._verify_bans(self._ban_items,only_hard=True)
   self.engine.start(self.mode(),self.actions.desktopAllowed)
  except PolicyError as exc:self.engine.cancel();self.engine.plan=None;self._status=str(exc);self.engine.status=str(exc);self.changed.emit()
 @Slot(str)
 def approve(self,identity):
  try:
   self._verify_bans(self._ban_items,only_hard=True)
   self.engine.approve(identity,self.mode())
  except PolicyError as exc:self.engine.cancel();self.engine.plan=None;self._status=str(exc);self.engine.status=str(exc);self.changed.emit()
 @Slot(int)
 def choose(self,index):
  try:self.engine.choose(index)
  except PolicyError as exc:self.engine.fail(str(exc))
 @Slot()
 def cancel(self):self.engine.cancel();self.portal.stop()
 @Slot()
 def requestPortal(self, monitor_name=''):
  try:
   if not self.screen_allowed():raise PolicyError('Ekran paylaşımı gizlilik ayarlarında kapalı.')
   try:self.portal.request(self.mode(),True,monitor_name=monitor_name)
   except TypeError:self.portal.request(self.mode(),True)
  except PolicyError as exc:self.portal.status=str(exc);self.changed.emit()
 def mode_changed(self):
  self.engine.cancel();self.engine.plan=None
  if self.mode()==Mode.ADVICE and hasattr(self.portal,'disable_control'):
   # Immediately disable physical control while preserving observation-only screen share if active
   try:self.portal.disable_control('Mod Sadece Öneri oldu',user_initiated=False)
   except TypeError:self.portal.disable_control('Mod Sadece Öneri oldu')
  self.changed.emit()
 def _portal_stop(self):
  if self.busy:self.engine.cancel()
 def _changed(self):
  if self.actions.store:
   try:self.actions._history=self.actions.store.recent(HISTORY_UI_LIMIT);self.actions.changed.emit()
   except Exception:self.engine.status='Görev kaydı okunamadı; yeniden başlatmadan önce denetle.'
  self.changed.emit()
 def close(self):self.cancel()

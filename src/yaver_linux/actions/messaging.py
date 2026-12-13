"""WhatsApp task contract. No cookies, HTTP send endpoint, login scraping or live sender."""
import hashlib,json,re
from ..memory_store import credential
from ..security import PolicyError
from .workflow import Step,make_workflow

def message_intent(text):
 match=re.fullmatch(r"(?:yaver[, ]+)?whatsapp(?:['’]tan| üzerinden)\s+(.+?)['’](?:e|a|ye|ya)\s+(.+?)\s+(?:diye yaz|mesaj gönder|yaz)[.!?]*",text.strip(),re.I)
 if not match:return None
 recipient,body=match[1].strip(),match[2].strip().strip('"')
 if body.casefold() in ('mesaj','bir mesaj'):raise PolicyError('Mesaj metni net değil. Ahmet’e ne yazmamı istersin? Henüz mesaj hazırlanmadı.')
 if not 1<=len(recipient)<=80 or not 1<=len(body)<=2000 or credential(body) or credential(recipient) or any(ord(c)<32 for c in recipient+body):raise PolicyError('Alıcı/metin net değil veya gizli bilgi içeriyor; gönderim planlanmadı.')
 return {'recipient':recipient,'text':body}

def message_plan(params,mode):
 return make_workflow('WhatsApp mesaj taslağı','whatsapp',[
  Step('preflight','WhatsApp adaptörünü ve mevcut oturumu denetle'),Step('launch','WhatsApp oturumunu aç'),
  Step('observe','WhatsApp penceresini doğrula'),Step('select','Alıcıyı bul ve sohbet kimliğini doğrula',json.dumps({'recipient':params['recipient']})),
  Step('draft','Mesajı hazırla; henüz gönderme',json.dumps({'text':params['text']})),Step('send','Yalnız onaylanan alıcıya/metni gönder'),Step('verify','Gönderim makbuzunu doğrula')],mode)

class MessagingAdapter:
 """Trusted accessibility/app-API bridge is injected. Default app has none."""
 def __init__(self,backend,simulated=False):self.backend=backend;self.simulated=simulated;self.selected=None;self.receipt=None;self.candidates=[];self.body=''
 def supported(self,plan):return plan.target=='whatsapp' and bool(self.backend.available)
 def context(self):return self.backend.proof()
 def choose(self,value):
  if value not in self.candidates:raise PolicyError('Alıcı listesi değişti; yeniden ara.')
  self.selected=value
 def cancel(self):self.body='';self.receipt=None;self.selected=None;self.candidates=[];self.backend.cancel()
 def perform(self,step,plan,callback):
  try:
   if step.kind=='preflight':
    if not self.backend.signed_in():raise PolicyError('Mevcut WhatsApp oturumu yok; otomatik giriş yapılmadı.')
    callback({'ok':True})
   elif step.kind=='launch':self.backend.open();callback({'ok':True})
   elif step.kind=='observe':callback({'context':self.context()})
   elif step.kind=='select':
    matches=self.backend.contacts(step.args['recipient'])
    if not isinstance(matches,list) or not matches:raise PolicyError('Alıcı bulunamadı.')
    if any(not isinstance(m,dict) or set(m)!={'id','label'} or not all(isinstance(v,str) and 0<len(v)<=100 for v in m.values()) for m in matches):raise PolicyError('Alıcı kimliği doğrulanamadı.')
    if len({m['id'] for m in matches})!=len(matches):raise PolicyError('Alıcı kimlikleri yineleniyor; seçim durduruldu.')
    if self.selected is None and len(matches)>1:self.candidates=matches;callback({'choices':matches});return
    selected=self.selected or matches[0]
    if selected not in matches:raise PolicyError('Alıcı artık eşleşmiyor.')
    self.backend.select(selected['id'])
    if self.context().get('recipient')!=selected['id']:raise PolicyError('Yanlış sohbet açıldı.')
    self.selected=selected;callback({'context':self.context()})
   elif step.kind=='draft':
    self.body=step.args['text'];self.backend.draft(self.body)
    if self.backend.draft_text()!=self.body:raise PolicyError('Taslak metni eşleşmiyor.')
    callback({'review':{'recipient_id':self.selected['id'],'recipient':self.selected['label'],'text':self.body}})
   elif step.kind=='send':
    if not self.simulated:raise PolicyError('Gerçek WhatsApp göndericisi etkin değil.')
    if self.context().get('recipient')!=self.selected['id'] or self.backend.draft_text()!=self.body:raise PolicyError('Gönderim hedefi/metni değişti.')
    self.receipt=self.backend.send(plan.id)
    callback({'ok':True})
   elif step.kind=='verify':
    expected=hashlib.sha256(self.body.encode()).hexdigest()
    callback({'verified':bool(self.receipt and self.receipt.get('recipient')==self.selected['id'] and self.receipt.get('text_sha256')==expected and self.receipt.get('state')=='sent')})
   else:raise PolicyError('Desteklenmeyen mesaj adımı.')
  except Exception:callback({'error':True})

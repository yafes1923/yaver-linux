"""Reviewable system plans and isolated executor contracts. No live mutation backend."""
from dataclasses import dataclass,asdict
import hashlib,json,re,time
from pathlib import Path
from ..security import Mode,PolicyError

from .package_policy import critical
@dataclass(frozen=True)
class PackageChange:
 name:str
 old:str
 new:str

@dataclass(frozen=True)
class UpdateSnapshot:
 packages:tuple
 manager:str='pacman'
 @property
 def critical(self):return critical([{'name':p.name} for p in self.packages])
 @property
 def digest(self):return hashlib.sha256(json.dumps(asdict(self),sort_keys=True).encode()).hexdigest()
 def validate(self):
  if self.manager not in ('pacman','flatpak') or len(self.packages)>2000:raise PolicyError('Paket planı doğrulanamadı.')
  for item in self.packages:
   if not isinstance(item,PackageChange) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+@-]{0,159}',item.name) or not all(isinstance(v,str) and 0<len(v)<=100 and not any(c.isspace() for c in v) for v in (item.old,item.new)):
    raise PolicyError('Paket/versiyon parametresi geçersiz.')
  return self
 def review(self):
  self.validate()
  return {'risk':3 if self.critical else 2,'required_mode':'Root' if self.critical else 'Root',
   'packages':[asdict(p) for p in self.packages],'digest':self.digest,'command':'sudo pacman -Syu' if self.manager=='pacman' else 'flatpak update',
   'note':'Yerel veritabanına göre; depo yenilenmedi. Kritik kernel/boot/sürücü paketleri Root planına ayrılır. Bu sürüm gerçek güncelleme yapmaz.'}

def parse_updates(text):
 result=[]
 for line in text.splitlines():
  match=re.fullmatch(r'([A-Za-z0-9][A-Za-z0-9._+@-]{0,159})\s+(\S{1,100})\s+->\s+(\S{1,100})',line.strip())
  if match:result.append(PackageChange(*match.groups()))
 return UpdateSnapshot(tuple(result)).validate()

class IsolatedUpdateExecutor:
 def __init__(self,backend=None,lock=Path('/var/lib/pacman/db.lck')):self.backend=backend;self.lock=Path(lock);self.attempts=set()
 def execute(self,snapshot,mode,approval_digest):
  snapshot.validate()
  if mode==Mode.ADVICE or snapshot.critical and mode!=Mode.ROOT:raise PolicyError('Mod bu güncelleme için yeterli değil.')
  if approval_digest!=snapshot.digest:raise PolicyError('Paket listesi değişti; yeniden onay gerekli.')
  if self.lock.exists():raise PolicyError('Paket yöneticisi kilitli; kilit silinmedi.')
  if not self.backend or not self.backend.simulated:raise PolicyError('Gerçek güncelleme yürütücüsü kapalı; sistem değişmedi.')
  if self.backend.current().digest!=snapshot.digest:raise PolicyError('Ön kontrol değişti; yeniden onay gerekli.')
  if snapshot.digest in self.attempts:raise PolicyError('Bu deneme tekrar yürütülmedi; sonucu doğrula.')
  self.attempts.add(snapshot.digest)
  try:
   self.backend.apply(snapshot)
   if self.backend.verify(snapshot) is not True:raise PolicyError('Güncelleme sonucu doğrulanamadı; rollback/tekrar yapılmadı.')
  except Exception:raise PolicyError('Güncelleme sonucu başarısız/belirsiz; otomatik rollback veya tekrar yok.') from None
  return 'İzole güncelleme sonucu doğrulandı.'

class ShutdownSchedule:
 def __init__(self,backend=None,clock=time.monotonic):self.backend=backend;self.clock=clock;self.due=None;self.attempted=False
 def plan(self,minutes):
  if type(minutes)!=int or not 1<=minutes<=1440:raise PolicyError('Kapatma süresi 1–1440 dakika olmalı.')
  return {'minutes':minutes,'risk':2,'command':f'systemd-run --user --on-active={minutes}m systemctl poweroff',
          'note':'Kaydedilmemiş işler etkilenebilir. Gerçek zamanlayıcı bu fazda kapalı; yeni onay gerekir.'}
 def confirm(self,minutes,mode,confirmed=False):
  self.plan(minutes)
  if mode==Mode.ADVICE or not confirmed:raise PolicyError('Kapatma için ayrı ekran onayı gerekli.')
  if not self.backend or not self.backend.simulated:raise PolicyError('Gerçek kapatma zamanlayıcısı kapalı.')
  self.due=self.clock()+minutes*60;self.attempted=False
 def cancel(self):self.due=None
 def tick(self):
  if self.due is not None and self.clock()>=self.due and not self.attempted:
   self.attempted=True;self.due=None;self.backend.poweroff()

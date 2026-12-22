"""Recovery/disk planning from explicit inventory. No restore/mount/format executor."""
from dataclasses import dataclass
import re
from ..security import PolicyError

@dataclass(frozen=True)
class Mount:
 point:str
 device:str
 filesystem:str
 identity:str

def restore_preflight(snapshot,known_snapshots,mounts,config='root'):
 if type(snapshot)!=int or snapshot<=0 or snapshot not in known_snapshots or config not in ('root','home'):raise PolicyError('Snapshot kimliği/yapılandırması doğrulanmadı; hedef seçilmedi.')
 if len({m.point for m in mounts})!=len(mounts):raise PolicyError('Bağlama kapsamı belirsiz.')
 lookup={m.point:m for m in mounts};target='/' if config=='root' else '/home'
 if target not in lookup or lookup[target].filesystem!='btrfs':raise PolicyError('Btrfs snapshot kapsamı doğrulanmadı.')
 boot=lookup.get('/boot');home=lookup.get('/home')
 warnings=['Gerçek rollback ve yeniden başlatma bu fazda kapalı; VM ve yeni işlem onayı gerekli.']
 if boot and boot.device!=lookup[target].device:
  warnings.append('/boot ayrı '+boot.filesystem+' bölümü; Btrfs kök snapshot bunu doğrudan içermez. Çekirdek/initramfs eşlemesi limine-snapper-sync ile doğrulanmalıdır; uyumsuzluk siyah ekrana yol açabilir.')
 if config=='root' and home and home.identity!=lookup[target].identity:warnings.append('/home ayrı kapsamda; kök snapshot ev verisini geri yüklemez.')
 return {'snapshot':snapshot,'config':config,'risk':3,'allowed_to_execute':False,'warnings':warnings,
  'boot_vs_rollback':'Limine Snapshots menüsünden snapshot ile açılış geçici kurtarma/inceleme sağlar; kalıcı geri yükleme (rollback) kök alt birimini ve eşleşen çekirdek dosyalarını değiştirir ve ayrıca açık kullanıcı onayı gerektirir.',
  'recovery':['Açılış sorunu yaşanırsa önce Limine Snapshots menüsünden ilgili snapshot ile geçici açılış yap.','Kalıcı rollback yapmadan önce /home ve /boot kapsamını ayrı doğrula.',
              'Kernel/initramfs/Limine eşleşmesinin limine-snapper-sync tarafından korunduğunu kontrol et.','Kalıcı geri yükleme için hedef snapshot kimliğine bağlı ayrı açık kullanıcı onayı gerekir.',
              'Yeniden başlatma sonrası boot ve mount durumunu salt okunur denetimle doğrula.']}

def disk_plan(operation,device,inventory,mountpoint=''):
 if operation not in ('mount','unmount','format','partition'):raise PolicyError('Disk işlemi katalog dışı.')
 rows=[row for row in inventory if row.get('path')==device]
 if len(rows)!=1:raise PolicyError('Tek ve doğrulanmış disk hedefi gerekli; varsayılan disk seçilmez.')
 row=rows[0]
 if not re.fullmatch(r'/dev/(?:sd[a-z]+\d*|(?:nvme\d+n|mmcblk)\d+(?:p\d+)?)',device) or not re.fullmatch(r'\d+:\d+',row.get('identity','')):raise PolicyError('Disk kimliği geçersiz.')
 if operation=='mount' and (not mountpoint.startswith(('/mnt/','/media/')) or '..' in mountpoint.split('/')):raise PolicyError('Bağlama noktası güvenli plan alanında değil.')
 return {'operation':operation,'device':device,'identity':row['identity'],'mountpoint':mountpoint,'risk':3,
         'allowed_to_execute':False,'warning':'Veri kaybı/açılış riski. Kapsam, yedek, VM ve ayrı güçlü onay olmadan yürütülmez.'}

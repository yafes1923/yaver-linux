"""Read-only filesystem capacities. Never infer identity from matching sizes."""
import os,re
from pathlib import Path
import psutil
from ..security import PolicyError,require_normal_user

LOCAL_TYPES={'btrfs','ext2','ext3','ext4','xfs','f2fs','vfat','exfat','ntfs','ntfs3','fuseblk','zfs'}

def btrfs_devices(root=Path('/sys/fs/btrfs')):
 result={}
 for fs in list(root.glob('*'))[:64]:
  if not re.fullmatch(r'[0-9a-fA-F-]{36}',fs.name):continue
  try:
   for dev in list((fs/'devices').iterdir())[:64]:result[str((Path('/dev')/dev.name).resolve())]=fs.name
  except OSError:continue
 return result

def _parent_disk_name(device):
 raw=Path(str(device or '')).name
 if re.fullmatch(r'nvme\d+n\d+p\d+',raw):return re.sub(r'p\d+$','',raw)
 if re.fullmatch(r'mmcblk\d+p\d+',raw):return re.sub(r'p\d+$','',raw)
 if re.fullmatch(r'(?:sd|vd|hd|xvd)[a-z]+\d+',raw):return re.sub(r'\d+$','',raw)
 return raw


def disk_report(partitions=None,usage=None,statvfs=None,stat=None,btrfs_ids=None):
 require_normal_user()
 partitions=psutil.disk_partitions(all=True) if partitions is None else partitions
 usage=usage or psutil.disk_usage;statvfs=statvfs or os.statvfs;stat=stat or os.stat
 mounts=[p for p in partitions if p.fstype in LOCAL_TYPES]
 if not mounts:
  from types import SimpleNamespace
  mounts=[SimpleNamespace(mountpoint='/',fstype='Bilinmiyor',device='')]
 groups={};warnings=[]
 btrfs_ids=btrfs_devices() if btrfs_ids is None else btrfs_ids
 for mount in mounts[:256]:
  path=mount.mountpoint
  try:
   statvfs(path)  # Verify that the mounted filesystem is still readable.
   # Linux Btrfs f_fsid AND st_dev can vary per subvolume. Use its UUID.
   # If sysfs is unavailable, the same canonical kernel mount source is safe.
   if mount.fstype=='btrfs' and mount.device.startswith('/dev/'):
    source=str(Path(mount.device).resolve())
    identity=('btrfs',btrfs_ids.get(source,source))
   else:identity=(mount.fstype,'device',stat(path).st_dev)
   if identity not in groups:
    value=usage(path)
    groups[identity]={'total':value.total,'used':value.used,'free':value.free,'percent':value.percent,
                      'fstype':mount.fstype,'mountpoints':[],'devices':[]}
   card=groups[identity]
   if path not in card['mountpoints']:card['mountpoints'].append(path)
   if mount.device and mount.device not in card['devices']:card['devices'].append(mount.device)
  except OSError:
   warnings.append('Bir bağlı dosya sisteminin kapasitesi okunamadı; erişim iznini kontrol et.')
 if not groups:raise PolicyError('Disk kapasitesi okunamadı; bağlı dosya sistemlerini ve erişim izinlerini kontrol et.')
 cards=sorted(groups.values(),key=lambda d:'/' not in d['mountpoints'])
 rows=[]
 for index,card in enumerate(cards):
  from ..system_info import disk_model,disk_type
  card['type']=' / '.join(sorted({disk_type(device) for device in card['devices']})) or 'Türü ölçülemiyor'
  models=[m for m in sorted({disk_model(device) for device in card['devices']}) if m and m!='Ölçülemiyor']
  card['model']=' / '.join(models) or 'Ölçülemiyor'
  parents=sorted({_parent_disk_name(device) for device in card['devices'] if device})
  card['physicalDisk']=' / '.join(parents)
  mps=card['mountpoints']
  if '/' in mps:
   card['title']='Sistem bölümü (/)'
  elif '/boot' in mps:
   card['title']='Önyükleme bölümü (/boot)'
  elif '/boot/efi' in mps or '/efi' in mps:
   card['title']='EFI bölümü ('+('/boot/efi' if '/boot/efi' in mps else '/efi')+')'
  else:
   card['title']=f'Depolama {index+1}'
  for field in ('total','used','free'):card[field+'GiB']=round(card[field]/2**30,1)
  model_part=f" ({card['model']})" if card['model']!='Ölçülemiyor' else ''
  rows.append(f"{card['title']} · {card['type']}{model_part}: toplam {card['totalGiB']:.1f} GiB, kullanılan {card['usedGiB']:.1f} GiB (%{card['percent']:.1f}), boş {card['freeGiB']:.1f} GiB.")
 main=cards[0];subject='Diskinin' if len(cards)==1 else 'Sistem depolamanın'
 percent=round(main['percent']);suffix={1:'i',2:'si',3:'ü',4:'ü',5:'i',6:'sı',7:'si',8:'i',9:'u'}.get(percent%10)
 if suffix is None:suffix={0:'ı',10:'u',20:'si',30:'u',40:'ı',50:'si',60:'ı',70:'i',80:'i',90:'ı'}.get(percent%100,'ı')
 main_model=f" ({main['model'].replace('.',' ')})" if main.get('model') and main['model']!='Ölçülemiyor' else ''
 spoken=f"{main['type']}{main_model}, toplam {main['total']/2**30:.0f} GiB, kullanılan {main['used']/2**30:.0f} GiB, boş {main['free']/2**30:.0f} GiB; yaklaşık yüzde {percent}'{suffix} dolu."
 return {'text':'\n'.join(rows),'disks':cards,'spoken_text':spoken,'disk_warnings':list(dict.fromkeys(warnings))}

"""Closed schemas and deterministic plans. Commands are display-only until authorized."""
from dataclasses import dataclass,asdict
import hashlib,json,re,shlex,shutil,time,uuid
from pathlib import Path
from ..security import Mode,PolicyError
from ..memory_store import credential

KNOWN_SITES={
 'github':'https://github.com/',
 'gitlab':'https://gitlab.com/',
 'youtube':'https://www.youtube.com/',
 'archwiki':'https://wiki.archlinux.org/',
 'arch wiki':'https://wiki.archlinux.org/',
 'cachyos':'https://cachyos.org/',
 'kde':'https://kde.org/',
 'wikipedia':'https://tr.wikipedia.org/',
 'protondb':'https://www.protondb.com/',
 'duckduckgo':'https://duckduckgo.com/',
 'google':'https://www.google.com/',
 'reddit':'https://www.reddit.com/',
 'stackoverflow':'https://stackoverflow.com/',
}

# A public host name with an optional path, e.g. "techolay.net" or "www.site.org/forum" (no scheme, port or user).
BARE_WEB_HOST=re.compile(r"(?i)(?:[a-z0-9ğüşöçı](?:[a-z0-9ğüşöçı-]{0,61}[a-z0-9ğüşöçı])?\.)+[a-z]{2,24}(?:/[^\s]*)?")
SAFE_AUTO_OPEN_ACTIONS={'desktop.open','desktop.close','desktop.focus','path.open','browser.youtube','browser.open','steam.start','steam.play','steam.library',
 'folder.create','reminder.schedule','reminder.cancel'}  # every executable risk-1 action: a request in Root mode is enough

CATALOG={
 'system.info':('Sistem bilgisi',0,{},True,(),()),
 'system.local':('Yerel sistem ve telemetri bilgisi',0,{'aspect':'aspect'},True,(),()),
 'disk.usage':('Disk kullanımı',0,{},True,(),()),
 'process.list':('Kendi süreçlerini listele',0,{},True,(),()),
 'services.list':('Servisleri listele',0,{'scope':'scope'},True,(),()),
 'packages.check':('Kayıtlı güncellemeleri kontrol et',0,{},True,(),()),
 'package.query':('Paket kurulumunu kontrol et',0,{'package':'package'},True,(),()),
 'flatpak.list':('Flatpak uygulamalarını listele',0,{},True,(),()),
 'snapper.status':('Snapper durumunu oku',0,{},True,(),()),
 'desktop.list':('Kurulu uygulamaları listele',0,{},True,(),()),
 'desktop.windows':('Çalışan uygulamaları ve pencereleri listele',0,{},True,(),()),
 'desktop.resolve':('Uygulama kimliğini çözümle',0,{'app':'app'},True,(),()),
 'desktop.focus':('Uygulama penceresini öne getir',1,{'app':'app'},True,(),()),
 'desktop.close':('Uygulamayı güvenli kapat',1,{'app':'app'},True,(),()),
 'desktop.open':('Uygulama aç',1,{'app':'app'},True,(),()),
 'path.open':('Konumu dosya yöneticisinde aç',1,{'path':'path'},True,(),()),
 'browser.youtube':('Brave ile YouTube aç',1,{},True,(),()),
 'browser.open':('Tarayıcıda doğrulanmış adresi aç',1,{'site':'site'},True,(),()),
 'steam.start':('Kurulu CS2 için başlatma isteği',1,{},True,(),()),
 'steam.play':('Kurulu Steam oyununu başlat',1,{'game':'game'},True,(),()),
 'steam.resolve':('Steam oyununu doğrula',0,{'game':'game'},True,(),()),
 'steam.games':('Kurulu Steam oyunları',0,{},True,(),()),
 'steam.library':('Steam kütüphanesini aç',1,{},True,(),()),
 'steam.close':('Steam kapatma planı (pencere doğrulaması gerekli)',1,{},False,(),()),
 'steam.installed':('CS2 kurulumunu kontrol et',0,{},True,(),()),
 'steam.status':('CS2 süreç durumunu oku',0,{},True,(),()),
 'hardware.metrics':('Donanım ölçümlerini oku',0,{},True,(),()),
 'system.metrics':('CPU ve RAM kullanımını oku',0,{},True,(),()),
 'aur.check':('AUR güncellemelerini kontrol et',0,{},True,(),()),
 'aur.install':('AUR paketini incele',2,{'package':'package'},False,(),()),
 'pacman.log':('Son paket güncelleme geçmişini oku',0,{},True,(),()),
 'services.failed':('Başarısız servisleri listele',0,{},True,(),()),
 'kernel.errors':('Kernel ve GPU hata günlüklerini oku',0,{},True,(),()),
 'network.check':('Ağ ve internet bağlantısını kontrol et',0,{},True,(),()),
 'files.large':('Ev dizinindeki büyük dosyaları analiz et',0,{},True,(),()),
 'system.slowness':('Sistem yavaşlık ve darboğaz analizi',0,{},True,(),()),
 'system.slowness.details':('Detaylı sistem analizi',0,{},True,(),()),
 'system.slowness.compare':('Kısa karşılaştırmalı ölçüm',0,{},True,(),()),
 'downloads.analyze':('İndirilenler klasörünü analiz et',0,{},True,(),()),
 'files.search':('Ev dizininde dosya ara',0,{'query':'query'},True,(),()),
 'folder.create':('Ev dizininde yeni klasör oluştur',1,{'newpath':'newpath'},True,('Kullanıcı ev dizini',),()),
 'reminder.schedule':('Kullanıcı hatırlatıcısı planla',1,{'minutes':'minutes','note':'note'},True,(),('Kullanıcı oturumu',)),
 'reminder.list':('Zamanlanmış hatırlatıcıları listele',0,{},True,(),()),
 'reminder.cancel':('Aktif hatırlatıcıları iptal et',1,{},True,(),()),
 'watch.notify':('Koşullu tamamlanma bildirimi planı',2,{'event':'event'},False,(),('Kullanıcı oturumu',)),
 'flatpak.update':('Flatpak güncelleme planı',2,{},False,('/var/lib/flatpak','Kullanıcı Flatpak verisi'),()),
 'flatpak.install':('Flatpak uygulama kurulumu',2,{'ref':'flatpak','scope':'scope'},False,(),()),
 'flatpak.remove':('Flatpak uygulama kaldırma',2,{'ref':'flatpak','scope':'scope'},False,(),()),
 'flatpak.upgrade':('Flatpak uygulamalarını güncelle',2,{'scope':'scope'},False,(),()),
 'power.schedule':('Zamanlanmış kapatma planı',2,{'minutes':'minutes'},False,(),('Kullanıcı oturumu',)),
 'power.cancel':('Kapatma zamanlayıcısı iptal planı',2,{},False,(),()),
 'disks.list':('Disk ve dosya sistemi listesini oku',0,{},True,(),()),
 'disk.health':('Disk sağlık durumunu oku',0,{'device':'device'},True,(),()),
 'snapshots.list':('Snapshot listesini oku',0,{'config':'config'},True,(),()),
 'snapshot.diff':('Snapshot farklarını oku',0,{'config':'config','first':'snapshot','second':'snapshot'},True,(),()),
 'snapshot.create':('Snapshot oluşturma planı',2,{'config':'config'},False,('Btrfs snapshot alanı',),()),
 'disk.mount':('Disk bağlama planı',3,{'device':'device','mountpoint':'mountpoint'},False,('/etc/fstab','Bağlama noktası'),()),
 'disk.unmount':('Disk ayırma planı',3,{'device':'device'},False,('Bağlama noktası',),()),
 'disk.format':('Disk biçimlendirme planı',3,{'device':'device'},False,('Seçilen tüm hedef veri',),()),
 'disk.partition':('Bölümleme planı',3,{'device':'device'},False,('Disk bölüm tablosu',),()),
 'service.state':('Servis durumunu oku',0,{'unit':'unit','scope':'scope'},True,(),()),
 'service.start':('Servis başlatma planı',2,{'unit':'unit','scope':'scope'},False,('/etc/systemd',),('Seçilen servis',)),
 'service.stop':('Servis durdurma planı',2,{'unit':'unit','scope':'scope'},False,('/etc/systemd',),('Seçilen servis',)),
 'boot.logs':('Son boot uyarılarını oku',0,{},True,(),()),
 'btrfs.list':('Btrfs alt birimlerini oku',0,{},True,(),()),
 'package.install':('Paket kurulum planı',2,{'package':'package'},False,('/usr','/etc','/var/lib/pacman'),()),
 'package.remove':('Paket kaldırma planı',3,{'package':'package'},False,('/usr','/etc','/var/lib/pacman'),()),
 'system.update':('Sistem güncelleme planı',3,{},False,('/usr','/etc','/boot','/var/lib/pacman'),('Birden çok servis etkilenebilir',)),
 'service.restart':('Servis yeniden başlatma planı',2,{'unit':'unit','scope':'scope'},False,('/etc/systemd',),('Seçilen servis',)),
 'snapshot.restore':('Snapshot geri yükleme planı',3,{'snapshot':'snapshot'},False,('/','/boot','/etc'),('Önyükleme ve çalışan servisler',)),
 'snapshot.advice':('Güncelleme öncesi koruma planı',2,{},False,(),()),
}
# Application identities are resolved from XDG metadata, never a fixed app list.

def read_allowed(mode,action):
 return isinstance(mode,Mode) and action in CATALOG and CATALOG[action][1]==0 and CATALOG[action][3]

def mode_permission(mode,action):
 if not isinstance(mode,Mode) or action not in CATALOG:raise PolicyError('Geçersiz mod veya işlem.')
 if read_allowed(mode,action):return 'read'
 if mode==Mode.ADVICE:return 'guide'
 risk=CATALOG[action][1]
 if risk==0:return 'read'
 if risk==1:return 'desktop'
 return 'root-plan' if risk==3 else 'confirmed-plan'

_PKG_LEADING_FILLER_RE = re.compile(
 r'^(?:(?:şimdi|simdi|lütfen|lutfen|hemen|artık|artik|hadi|tekrar|yeniden|bir\s+de|bi\s+de|bir|bi|şu|su|bu|o|bana|bilgisayar(?:ım)?da|sistem(?:im)?de)\s+)+'
)
_PKG_CONVERSATIONAL_REFS = frozenset({
 'bu','şu','su','o','bunu','şunu','sunu','onu',
 'bu programı','şu programı','bu paketi','şu paketi','bu uygulamayı','şu uygulamayı',
 'az önce kurduğun','az önce kurduğum','az önce yüklediğin','az önce yüklediğim',
 'az once kurdugun','az once kurdugum','az once yukledigin','az once yukledigim',
 'son kurulan','yeni kurulan','son kurduğun','son kurduğum','yeni kurduğun',
 'az önce kurulan','az once kurulan',
})

def is_conversational_package_ref(raw):
 token=str(raw or '').strip().casefold().replace('i\u0307','i').replace('’',"'")
 token=re.sub(r'^(?:(?:şimdi|simdi|lütfen|lutfen|hemen|artık|artik|hadi|tekrar|yeniden|bir\s+de|bi\s+de)\s+)+','',token).strip()
 token=re.sub(r'\s+(?:paketini|programını|uygulamasını|yazılımını|aracını|paketi|programı|uygulaması|yazılımı|aracı)$','',token).strip()
 return token in _PKG_CONVERSATIONAL_REFS or bool(re.fullmatch(
  r'(?:az\s+[öo]nce|yeni|son)\s+(?:kurdu[ğg]\w*|y[üu]kledi[ğg]\w*|kurulan|y[üu]klenen)(?:\s+(?:paket\w*|program\w*|uygulama\w*|yaz[ıi]l[ıi]m\w*))?',
  token,
 ))

_PKG_GENERIC_NOUNS = frozenset({
 'program','programı','programi','programını','programini',
 'paket','paketi','paketini',
 'uygulama','uygulamayı','uygulamayi','uygulamasını','uygulamasini',
 'yazılım','yazılımı','yazilimi','yazılımını','yazilimini',
 'araç','aracı','araci','aracını','aracini',
})

def _clean_package_token(raw):
 if is_conversational_package_ref(raw):return ''
 token=str(raw or '').strip().casefold().replace('i\u0307','i').replace('’',"'")
 token=_PKG_LEADING_FILLER_RE.sub('',token).strip()
 token=re.sub(r'\s+(?:paketini|programını|uygulamasını|yazılımını|aracını|paketi|programı|uygulaması|yazılımı|aracı)$','',token).strip()
 token=_PKG_LEADING_FILLER_RE.sub('',token).strip()
 if not token or token in _PKG_GENERIC_NOUNS or is_conversational_package_ref(token):return ''
 apos=re.fullmatch(r"([a-z0-9][a-z0-9@._+\- ]{0,79})'(?:i|ı|u|ü|yi|yı|yu|yü|ni|nı|nu|nü|e|a|ye|ya|de|da|te|ta|den|dan|ten|tan)",token)
 if apos:return apos[1].strip()
 return token

def parameters(action,params):
 if action not in CATALOG or not isinstance(params,dict) or set(params)!=set(CATALOG[action][2]):
  raise PolicyError('Bu isteğin hedefini güvenli biçimde belirleyemedim. Uygulama veya işlem adını açıkça belirt; hiçbir işlem yapılmadı.')
 result={}
 for key,kind in CATALOG[action][2].items():
  value=params[key]
  if not isinstance(value,str) or credential(value) or any(ord(c)<32 for c in value):raise PolicyError('İşlem parametresi geçersiz veya gizli bilgi içeriyor.')
  if kind=='package' and not re.fullmatch(r'[a-z0-9][a-z0-9@._+\-]{0,79}',value):raise PolicyError('Paket adı geçersiz veya net değil; tam paket adını belirt, seçenek veya komut kabul edilmez.')
  if kind=='unit' and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.@\-]{0,79}\.service',value):raise PolicyError('Tam ve geçerli .service birim adı gerekli.')
  if kind=='scope' and value not in ('user','system'):raise PolicyError('Servis kapsamı kullanıcı veya sistem olmalı.')
  if kind=='flatpak' and not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]+){2,}',value):raise PolicyError('Tam Flatpak uygulama kimliği gerekli.')
  if kind=='app':
   from .desktop import DENIED,normalize_name
   if normalize_name(value) in DENIED:raise PolicyError('Kabuk veya sistem değiştirme aracı uygulama olarak çalıştırılamaz.')
  if kind=='game' and (not 1<=len(value)<=200 or re.search(r'[;&|<>`$\\/]',value)):raise PolicyError('Geçerli oyun adı veya Steam AppID gerekli.')
  if kind=='app' and (not 1<=len(value)<=200 or not value[0].isalnum() or not all(c.isalnum() or c in " ._-'’" for c in value)):raise PolicyError('Uygulama adı net değil; yalnız adını veya uygulama kimliğini belirt.')
  if kind=='snapshot' and not re.fullmatch(r'[0-9]{1,10}',value):raise PolicyError('Snapshot kimliği yalnız sayı olmalı.')
  if kind=='minutes' and (not value.isascii() or not value.isdigit() or not 1<=int(value)<=1440):raise PolicyError('Süre 1–1440 dakika olmalı.')
  if kind=='config' and value not in ('root','home'):raise PolicyError('Snapshot yapılandırması root/home olarak doğrulanmalı.')
  if kind=='device' and not re.fullmatch(r'/dev/(?:sd[a-z]+\d*|(?:nvme\d+n|mmcblk)\d+(?:p\d+)?)',value):raise PolicyError('Disk hedefi geçersiz; kimlik ayrıca doğrulanmalı.')
  if kind=='mountpoint' and (not value.startswith(('/mnt/','/media/')) or '..' in value.split('/') or len(value)>200):raise PolicyError('Bağlama noktası geçersiz.')
  if kind=='site':
   norm_site=value.strip().casefold().replace('’',"'")
   norm_site=re.sub(r"'(?:a|e|ya|ye|i|ı|u|ü|yi|yı|yu|yü|da|de|ta|te)$",'',norm_site)
   if norm_site in KNOWN_SITES:value=KNOWN_SITES[norm_site]
   else:
    from ..network.web import safe_url
    candidate=value.strip()
    if BARE_WEB_HOST.fullmatch(candidate):candidate='https://'+candidate  # "techolay.net" means its HTTPS site
    try:value=safe_url(candidate)
    except ValueError:raise PolicyError('Yalnız doğrulanmış HTTPS adresi veya bilinen site adı açılabilir.') from None
  if kind=='query':
   cleaned=value.strip()
   if not re.fullmatch(r'[A-Za-z0-9ÇĞİÖŞÜçğıöşü._ \-]{1,80}',cleaned) or '..' in cleaned:
    raise PolicyError('Arama terimi geçersiz; yalnız dosya adı veya uzantı belirt.')
   value=cleaned
  if kind=='note':
   cleaned=value.strip()
   if not 1<=len(cleaned)<=200 or re.search(r'[;&|<>`$]',cleaned):raise PolicyError('Hatırlatıcı metni geçersiz veya çok uzun.')
   value=cleaned
  if kind=='event' and value not in ('download','update'):raise PolicyError('Koşullu bildirim olayı geçersiz.')
  if kind=='aspect':
   from ..local_system import valid_aspect
   if not valid_aspect(value):raise PolicyError('Yerel sistem sorgu alanı geçersiz.')
  if kind=='newpath':
   raw_path=Path(value).expanduser()
   if not raw_path.is_absolute():raw_path=Path.home()/raw_path
   if '..' in raw_path.parts or len(value)>300:raise PolicyError('Geçerli ev dizini konumu gerekli; üst dizin geçişi kabul edilmez.')
   home=Path.home().resolve()
   try:
    parent=raw_path.parent.resolve(strict=True)
    resolved=parent/raw_path.name
    relative=resolved.relative_to(home)
   except (OSError,ValueError):raise PolicyError('Hedef üst klasör kullanıcı ev dizininde bulunamadı.') from None
   if not relative.parts or any(part.startswith('.') for part in relative.parts):raise PolicyError('Gizli veya ev dizini dışı klasör oluşturulamaz.')
   if raw_path.exists() or raw_path.is_symlink():raise PolicyError('Bu klasör veya dosya zaten mevcut; üzerine yazılmadı.')
   value=str(resolved)
  if kind=='path':
   path=Path(value).expanduser()
   if not path.is_absolute() or '..' in path.parts or len(value)>500:raise PolicyError('Mutlak yerel konum gerekli; üst dizin geçişi kabul edilmez.')
   home=Path.home().resolve()
   if path.is_symlink():raise PolicyError('Sembolik bağlantı konumu açılmadı.')
   try:resolved=path.resolve(strict=True);relative=resolved.relative_to(home)
   except (OSError,ValueError):raise PolicyError('Konum mevcut kullanıcı ev dizininde bulunamadı.') from None
   if any(part.startswith('.') for part in relative.parts):raise PolicyError('Gizli veya kimlik bilgisi dizinleri bu işlemle açılmaz.')
   if not resolved.is_dir() and not resolved.is_file():raise PolicyError('Yalnız normal dosya veya klasör konumu açılabilir.')
   value=str(resolved if resolved.is_dir() else resolved.parent)
  result[key]=value
 if action=='snapshot.restore' and int(result['snapshot'])==0:raise PolicyError('Geçerli, sıfırdan farklı snapshot hedefi gerekli.')
 return result

def known_place(text):
 """'X klasörünü/konumunu aç' with a literal existing path or a standard user folder; anything else needs the agent."""
 from ..agent.xdg_paths import match_xdg_key,resolve_xdg_dir
 from ..path_intent import path_purpose
 match=re.fullmatch(r'(.+?)\s+(?:dosyasının\s+|dosyanın\s+)?(?:klasör|dizin|konum)\w*\s+aç(?:ar mısın|abilir misin)?(?:\s+lütfen)?',text.strip().strip('.!? '),re.I)
 if not match or path_purpose(text)!='location':return ''
 target=re.sub(r"['’](?:n?[ıiuü]n)$",'',match[1].strip().strip('"\''))
 if target.startswith(('~/','/')):
  try:return parameters('path.open',{'path':target})['path']
  except (OSError,ValueError):return ''
 key=match_xdg_key(target)
 return str(resolve_xdg_dir(key)) if key and len(target.split())==1 and resolve_xdg_dir(key).is_dir() else ''

def command(action,p,manager='pacman'):
 if action.startswith('system.slowness'):return ['Yaver: yerel sistem ölçümü ve karşılaştırması']
 fixed={'system.metrics':['Yaver: yerel CPU / RAM ölçümü'],
 'hardware.metrics':['Yaver: yerel GPU / sıcaklık ölçümü'],
 'steam.installed':['Yaver: yerel Steam AppID 730 manifest okuması'],
 'steam.status':['Yaver: yerel CS2 süreç yolu denetimi'],
 'system.info':['Yaver: yerel dağıtım / masaüstü / araç envanteri'],
 'system.local':['Yaver: yerel telemetri ve sistem bilgisi (salt okunur)'],
 'desktop.windows':['Yaver: açık Wayland pencereleri ve kullanıcı uygulamaları'],
 'aur.check':['/usr/bin/paru','-Qua'],
 'pacman.log':['Yaver: /var/log/pacman.log son işlem özeti'],
 'services.failed':['/usr/bin/systemctl','--no-pager','--plain','--failed'],
 'kernel.errors':['/usr/bin/journalctl','-b','-p','err','-n','30','--no-pager','-q','--no-full'],
 'network.check':['/usr/bin/ip','route','show','default'],
 'files.large':['Yaver: ev dizini büyük dosya analizi (salt okunur)'],
 'system.slowness':['Yaver: CPU / RAM / swap / sıcaklık / süreç darboğaz analizi'],
 'downloads.analyze':['Yaver: İndirilenler klasörü salt okunur analizi'],
 'reminder.list':['Yaver: aktif kullanıcı hatırlatıcıları'],
 'reminder.cancel':['Yaver: aktif kullanıcı hatırlatıcılarını iptal et'],
 'disk.usage':['/usr/bin/df','-h','--','/','/home'],
 'process.list':['/usr/bin/ps','-u',str(__import__('os').getuid()),'-o','pid=,comm=,pcpu=,pmem='],
 'packages.check':['/usr/bin/pacman','-Qu'], 'flatpak.list':['/usr/bin/flatpak','list','--app','--columns=application,version,installation'],
 'snapper.status':['/usr/bin/snapper','--no-dbus','list-configs']}
 if action in fixed:return fixed[action]
 if action=='files.search':return ['Yaver: ev dizininde dosya ara:',p['query']]
 if action=='folder.create':return ['mkdir',p['newpath']]
 if action=='reminder.schedule':return ['/usr/bin/notify-send','Yaver Hatırlatıcı',f"{p['minutes']} dk: {p['note']}"]
 if action=='watch.notify':return [f"Yaver: {p['event']} tamamlandığında masaüstü bildirimi gönder"]
 if action=='services.list':return ['/usr/bin/systemctl']+(['--user'] if p['scope']=='user' else [])+['--no-pager','--plain','list-units','--type=service','--state=running']
 if action=='package.query':return ['/usr/bin/pacman','-Q','--',p['package']]
 if action=='flatpak.update':return ['/usr/bin/flatpak','update']
 if action in ('flatpak.install','flatpak.remove','flatpak.upgrade'):
  return ['/usr/bin/flatpak','--'+p['scope'],{'flatpak.install':'install','flatpak.remove':'uninstall','flatpak.upgrade':'update'}[action]]+(['flathub',p['ref']] if action=='flatpak.install' else [p['ref']] if action=='flatpak.remove' else [])
 if action=='power.schedule':return ['/usr/bin/systemd-run','--user','--on-active='+p['minutes']+'m','/usr/bin/systemctl','poweroff']
 if action=='power.cancel':return ['Önce Yaver görev kimliğine ait kullanıcı zamanlayıcısını doğrula; gerçek iptal kapalı']
 if action=='disks.list':return ['/usr/bin/lsblk','--json','-o','NAME,PATH,TYPE,FSTYPE,MOUNTPOINTS,MAJ:MIN']
 if action=='disk.health' and p['device'].startswith('/dev/mmcblk'):raise PolicyError('eMMC ve SD kart SMART desteklemez; aşınma bilgisi Sistem Sağlığı ekranındadır.')
 if action=='disk.health':return [shutil.which('smartctl',path='/usr/bin:/usr/sbin') or '/usr/bin/smartctl','-H','--',p['device']]
 if action=='snapshots.list':return ['/usr/bin/snapper','--no-dbus','-c',p['config'],'list']
 if action=='snapshot.diff':return ['/usr/bin/snapper','--no-dbus','-c',p['config'],'status',p['first']+'..'+p['second']]
 if action=='snapshot.create':return ['/usr/bin/snapper','-c',p['config'],'create']
 if action=='disk.mount':return ['/usr/bin/mount','--',p['device'],p['mountpoint']]
 if action=='disk.unmount':return ['/usr/bin/umount','--',p['device']]
 if action in ('disk.format','disk.partition'):return ['Yalnız kritik plan: '+p['device']+' kimliği/yedek/VM ön kontrolü olmadan komut seçilmez']
 if action=='btrfs.list':return ['/usr/bin/btrfs','subvolume','list','/']
 if action=='boot.logs':return ['/usr/bin/journalctl','-b','-p','warning','-n','80','--no-pager']
 if action in ('service.state','service.start','service.stop'):return ['/usr/bin/systemctl']+(['--user'] if p['scope']=='user' else [])+['--no-pager',{'service.state':'status','service.start':'start','service.stop':'stop'}[action],p['unit']]
 if action in ('desktop.list','desktop.resolve'):return ['Yaver: XDG uygulama kayıtlarını salt okunur denetle']
 if action.startswith('steam.'):return ['Steam: '+p.get('game','730')]
 if action in ('desktop.open','desktop.close','desktop.focus'):return ['Masaüstü girdisi: '+p['app']]
 if action=='browser.open':return ['Brave',p['site']]
 if action=='path.open':return ['Dolphin',p['path']]
 if action in ('package.install','package.remove','system.update'):
  if manager not in ('pacman','apt','dnf'):return ['Paket yöneticisi doğrulanamadı; komut hazırlanmadı']
  options={'pacman':{'package.install':['-S','--',p.get('package','')],'package.remove':['-R','--',p.get('package','')],'system.update':['-Syu']},
           'apt':{'package.install':['install','--',p.get('package','')],'package.remove':['remove','--',p.get('package','')],'system.update':['upgrade']},
           'dnf':{'package.install':['install','--',p.get('package','')],'package.remove':['remove','--',p.get('package','')],'system.update':['upgrade','--refresh']}}
  return ['/usr/bin/sudo','/usr/bin/'+manager]+options[manager][action]
 if action=='service.restart':return ['/usr/bin/systemctl']+(['--user'] if p['scope']=='user' else [])+['restart',p['unit']]
 if action=='snapshot.restore':return ['/usr/bin/sudo','/usr/bin/snapper','-c','root','rollback',p['snapshot']]
 return ['Snapshot kapsamını ve bağımsız yedeği doğrula; bu fazda snapshot oluşturulmaz']

@dataclass(frozen=True)
class Plan:
 id:str
 action:str
 params_json:str
 mode:str
 created:float
 target:str
 manager:str
 @property
 def params(self):return json.loads(self.params_json)
 @property
 def digest(self):return hashlib.sha256(json.dumps(asdict(self),sort_keys=True).encode()).hexdigest()
 def public(self):
  title,risk,_,enabled,files,services=CATALOG[self.action]
  analysis=None
  if self.action=='system.update' and self.target:
   from .management import PackageChange,UpdateSnapshot
   data=json.loads(self.target);analysis=UpdateSnapshot(tuple(PackageChange(**p) for p in data['packages'])).review();risk=analysis['risk']
  result={'id':self.id,'action':self.action,'title':title,'risk':f'R{risk} · '+('Salt okunur','Düşük','Yüksek','Kritik')[risk],
    'mode':self.mode,'command':shlex.join(command(self.action,self.params,self.manager)),
    'files':'\n'.join(files) or 'Sistem dosyası değişikliği yok', 'services':'\n'.join(services) or 'Servis değişikliği yok',
    'permission':'İşleme özel ekran onayı ve etkin masaüstü oturumu' if risk==1 else 'Root modu + ayrı işlem onayı; yürütücü bu fazda kapalı' if risk>=2 else 'Salt okunur yerel erişim',
    'enabled':enabled,'riskNumber':risk,'note':('İzinli salt okunur kontrol; komut kabuğa verilmez.' if risk==0 else
       'Uygulama kendi dosyalarını/ağını kullanabilir. Bu oturum izni ve tek işlem onayı gerekir.' if risk==1 else
       'Yalnız plan; çalıştırılmaz. Önce yedek/snapshot kapsamını ve geri dönüşü doğrula. Snapshot bağımsız yedek değildir; /home ve /boot kapsamını ayrıca kontrol et.')}
  if analysis:result.update(update=analysis,permission=analysis['required_mode']+' + ayrı ekran onayı; gerçek yürütücü kapalı')
  elif self.action in ('flatpak.update','power.schedule','power.cancel','watch.notify'):result['permission']='Root + ayrı ekran onayı; gerçek yürütücü kapalı'
  if self.action in ('power.schedule','reminder.schedule'):
   result['note']+=' Not: Bilgisayar kapatılırsa veya kullanıcı oturumu sonlanırsa zamanlayıcı çalışmaz.'
  if self.action=='package.remove':
   result['note']+=' Kaldırma işleminden önce etkilenen bağımlılıkları (pacman -Qi) ve Snapper snapshot durumunu doğrula.'
  return result

@dataclass(frozen=True)
class ApprovalPolicyResult:
    """Result of the single approval/criticality decision function."""
    approvals: int  # 0 = onaysız (Root), 1 = tek onay, -1 = engelli (Öneri modu / kesin ret)
    requires_approval: bool
    requires_second_dialog: bool
    category: str
    reason_tr: str


_ROUTINE_DIRECT_ACTIONS = frozenset({
    'desktop.open',
    'desktop.focus',
    'desktop.close',
    'path.open',
    'browser.open',
    'browser.youtube',
    'folder.create',
    'reminder.schedule',
    'reminder.cancel',
    'steam.start',
    'steam.play',
    'steam.close',
    'steam.library',
    # File operations inside user's home (require undo record for modify/move/rename/overwrite)
    'files.write_text',
    'files.patch_text',
    'files.copy',
    'files.move',
    'files.rename',
    'files.trash',
    'files.trash_batch',
    'files.organize',
    'archive.create',
    'office.create_document',
    'office.export_pdf',
    'office.create_spreadsheet',
    'office.create_presentation',
    'convert.files',
    'documents.combine_pdf',
    # User-named file/image upload to user-named site (non-sensitive only)
    'browser.upload_file',
    'media.transfer_image',
    'desktop.paste_image',
    'desktop.file_dialog_select',
    # Ordinary desktop settings
    'settings.desktop',
    'kde.set_theme',
    'kde.set_wallpaper',
    'kde.set_setting',
    'kde.personalize',
    # Single requested package install/remove (OS Polkit handles password if required)
    'package.install',
    'package.remove',
})

_FILE_MUTATION_ACTIONS = frozenset({
    'files.write_text',
    'files.patch_text',
    'files.copy',
    'files.move',
    'files.rename',
    'files.organize',
})

_SYSTEM_PATH_RE = re.compile(
    r'(?:^|[\s\'"=:])/(?:etc|usr|boot|var|root)(?:/|$|[\s\'",;])'
)
_OTHER_USER_HOME_RE = re.compile(r'(?:^|[\s\'"=:])/home/([^/\s\'",;]+)')

_CRITICAL_ACTION_RE = re.compile(
    r'(?:'
    r'(?:^|[\s\'"=:])/(?:etc|usr|boot|var|root)(?:/|$|[\s\'",;])'
    r'|kalıcı\s+sil|çöpü\s+boşalt|empty\s+trash|delete\s+permanently|rm\s+-r?f|rm\s+-fr|shred\b|wipefs\b'
    r'|yetki\s+yükselt|\bsudo\b|\bpkexec\b|\bvisudo\b|\bpolkit\b|\bchmod\b|\bchown\b|\bsetuid\b'
    r'|muhaf[ıi]z|\bfirewall\b|\bufw\b|\bapparmor\b|\bselinux\b|güvenlik\s+ayar'
    r'|parola|şifre|\bpassword\b|api[\s_-]*key|\btoken\b|\bsecret\b|ekran\s+görüntü|\bscreenshot\b'
    r'|tarayıcı\s+oturum|browser\s+session|\bcookie\b|kimlik\s+belgesi|pasaport|ehliyet|login\s+data'
    r'|kişisel\s+veri|alıcı\s*/\s*metin|mesaj\s+gönder|\bwhatsapp\b|\bemail\b|e-posta|\bwebhook\b'
    r'|\bexfil\b|dışarı\s+gönder'
    r'|ödeme|satın\s+al|\bpayment\b|\bcheckout\b|\bpurchase\b|\bbilling\b|kredi\s+kart'
    r'|okunamayan|etiketsiz\s+düğme|adsız\s+düğme|unreadable'
    r'|geri\s+alınamaz|\birreversible\b|\bmkfs\b|\brollback\b|\bsnapper\b|\bpublish\b|yayınla'
    r')',
    re.IGNORECASE,
)

_SENSITIVE_DATA_RE = re.compile(
    r'(?i)(?:parola|şifre|password|api[\s_-]*key|token|secret|private[\s_-]*key|id_rsa|id_ed25519|'
    r'\.ssh/|\.gnupg/|kwallet|keyring|login\s+data|cookies\.sqlite|tarayıcı\s+oturum|browser\s+session|'
    r'kimlik\s+belgesi|kimlik|pasaport|ehliyet|t\.?c\.?\s*kimlik|iban|kredi\s+kart)'
)

_BATCH_APPROVAL_LIMIT = 20


def _touches_other_user_home(text: str) -> bool:
    if not text:
        return False
    try:
        current_user = Path.home().name
    except Exception:
        current_user = ''
    for m in _OTHER_USER_HOME_RE.finditer(text):
        user = m.group(1)
        if current_user and user != current_user:
            return True
    return False


def evaluate_approval_policy(
    target,
    mode_value=None,
    *,
    source: str = '',
    exact_match: bool = True,
    multiple_matches: bool = False,
    model_added_extra: bool = False,
    tainted: bool = False,
    reversible: bool | None = None,
    file_count: int = 1,
    has_undo_record=None,
    overwrites_existing: bool = False,
    backup_failed: bool = False,
    contains_sensitive_data: bool = False,
    target_path: str = '',
    is_critical_package: bool = False,
    removes_multiple_packages: bool = False,
    uncertain_type: bool = False,
    unreadable_button: bool = False,
    payment: bool = False,
    security_setting: bool = False,
    irreversible: bool = False,
    permanent_delete: bool = False,
) -> ApprovalPolicyResult:
    """Single source of truth for approval count and dialog policy across all Yaver paths.

    Returns ApprovalPolicyResult(approvals, requires_approval, requires_second_dialog, category, reason_tr):
    - approvals == 0: no confirmation in Full Access (Mode.ROOT)
    - approvals == 1: single confirmation only (NO second extra dialog except backup_failed)
    - approvals == -1: blocked in Suggestion mode (Mode.ADVICE)
    """
    preview = target if isinstance(target, dict) else ({'action': str(target or '').strip()} if target else {})
    if not preview:
        return ApprovalPolicyResult(
            approvals=1,
            requires_approval=True,
            requires_second_dialog=False,
            category='critical',
            reason_tr='İşlem bilgisi eksik veya belirsiz; tek onay gerekli.',
        )

    effective_mode = mode_value if mode_value is not None else preview.get('mode')
    is_root = effective_mode == 'Root' and preview.get('mode', effective_mode) == 'Root'
    if not is_root:
        return ApprovalPolicyResult(
            approvals=-1,
            requires_approval=True,
            requires_second_dialog=False,
            category='advice_mode',
            reason_tr='Sadece Öneri modunda durum değiştiren işlemler çalıştırılmaz.',
        )

    # Backup failure ALWAYS keeps its separate second confirmation dialog.
    if backup_failed or preview.get('backupFailed') is True:
        return ApprovalPolicyResult(
            approvals=1,
            requires_approval=True,
            requires_second_dialog=True,
            category='backup_failed',
            reason_tr='Yedek doğrulanamadı; devam etmek için ayrı yedek onayı gerekli.',
        )

    # Taint & source check (non-negotiable): unknown or tainted source is NEVER treated as 'user'.
    if tainted:
        return ApprovalPolicyResult(
            approvals=1,
            requires_approval=True,
            requires_second_dialog=False,
            category='source',
            reason_tr='Bu tur dış içerikle kirlendiği için kaynak kullanıcı sayılmaz; onay gerekli.',
        )
    src = str(source or '').strip().lower()
    if src != 'user':
        shown = src or 'bilinmiyor'
        return ApprovalPolicyResult(
            approvals=1,
            requires_approval=True,
            requires_second_dialog=False,
            category='source',
            reason_tr=f'İstek kaynağı doğrulanamadı veya kullanıcının kendi mesajı değil ({shown}); onay gerekli.',
        )
    if model_added_extra:
        return ApprovalPolicyResult(
            approvals=1,
            requires_approval=True,
            requires_second_dialog=False,
            category='source',
            reason_tr='Model kullanıcının söylemediği ek dosya, alıcı, site veya işlem ekledi; onay gerekli.',
        )
    if not exact_match or multiple_matches:
        return ApprovalPolicyResult(
            approvals=1,
            requires_approval=True,
            requires_second_dialog=False,
            category='source',
            reason_tr='Hedef adı tahmin edildi veya birden çok öğeyle eşleşti; onay gerekli.',
        )

    # Batch check: > 20 files require one summary confirmation.
    try:
        n_files = int(file_count or 1)
    except (TypeError, ValueError):
        n_files = _BATCH_APPROVAL_LIMIT + 1
    if n_files > _BATCH_APPROVAL_LIMIT:
        return ApprovalPolicyResult(
            approvals=1,
            requires_approval=True,
            requires_second_dialog=False,
            category='batch',
            reason_tr=f'Toplu işlem ({n_files} dosya); bir kez özet onayı gerekli.',
        )

    # Package review path (unified with package_policy.py).
    if 'operation' in preview and ('changes' in preview or 'provider' in preview):
        from .package_policy import is_critical_package_name
        op = str(preview.get('operation') or '').strip().lower()
        provider = str(preview.get('provider') or 'pacman').strip().lower()
        pkg = str(preview.get('package') or '').strip()
        changes = preview.get('changes') or []
        if not isinstance(changes, list) or not changes:
            return ApprovalPolicyResult(1, True, False, 'package_critical', 'Boş veya belirsiz paket planı; tek onay gerekli.')
        if op == 'update':
            if provider == 'pacman':
                # Mandatory pre-update Btrfs/Snapper/Limine snapshot verification is enforced
                # inside management-helper before commit, and OS Polkit auth_admin is always required.
                return ApprovalPolicyResult(
                    0, False, False, 'package_routine',
                    'Pacman sistem güncellemesinde zorunlu snapshot ve OS Polkit yetkilendirmesi uygulanır.',
                )
            return ApprovalPolicyResult(1, True, False, 'package_critical', 'Sistem güncellemesi; tek onay gerekli.')
        if provider == 'flatpak':
            return ApprovalPolicyResult(1, True, False, 'package_critical', 'Flatpak paket işlemi; tek onay gerekli.')
        has_critical_pkg = is_critical_package or any(
            isinstance(c, dict) and is_critical_package_name(c.get('name')) for c in changes
        ) or (bool(pkg) and is_critical_package_name(pkg))
        if has_critical_pkg:
            return ApprovalPolicyResult(1, True, False, 'package_critical', 'Kritik paket içeren plan; tek onay gerekli.')
        if op == 'install':
            if any(
                not isinstance(c, dict)
                or str(c.get('operation') or '').strip().lower() in ('remove', 'obsolete')
                or (not c.get('new') and bool(c.get('old')))
                for c in changes
            ):
                return ApprovalPolicyResult(1, True, False, 'package_critical', 'Kurulum planı başka paket kaldırıyor; tek onay gerekli.')
            return ApprovalPolicyResult(0, False, False, 'package_routine', 'Tam Yetki modunda tek paket kurulumu onaysız (gerekirse sistem parolası).')
        if op == 'remove':
            multi = removes_multiple_packages or len(preview.get('packages') or ()) > 1 or len(changes) > 1
            if multi:
                return ApprovalPolicyResult(1, True, False, 'package_critical', 'Çok paket kaldıran plan; tek onay gerekli.')
            if not isinstance(changes[0], dict) or (pkg and str(changes[0].get('name') or '') != pkg):
                return ApprovalPolicyResult(1, True, False, 'package_critical', 'Hedef dışı paket kaldırılıyor; tek onay gerekli.')
            return ApprovalPolicyResult(0, False, False, 'package_routine', 'Tam Yetki modunda tek paket kaldırma onaysız (gerekirse sistem parolası).')
        return ApprovalPolicyResult(1, True, False, 'package_critical', 'Türü belirsiz paket işlemi; tek onay gerekli.')

    action = str(preview.get('action') or '').strip()

    # Explicit critical flags.
    # "uncertain_type" alone is NOT a reason to ask when the action is explicitly reversible.
    if (
        preview.get('critical') is True
        or preview.get('irreversible') is True
        or preview.get('requiresSecondDialog') is True
        or is_critical_package
        or removes_multiple_packages
        or (uncertain_type and reversible is not True)
        or unreadable_button
        or payment
        or security_setting
        or irreversible
        or permanent_delete
    ):
        return ApprovalPolicyResult(1, True, False, 'critical', 'Kritik veya geri alınamayan işlem; tek onay gerekli.')

    # Sensitive data check.
    if contains_sensitive_data or (target_path and _SENSITIVE_DATA_RE.search(str(target_path))):
        return ApprovalPolicyResult(1, True, False, 'critical', 'Hassas veri (parola/anahtar/token/oturum/kimlik); tek onay gerekli.')

    # System path / another user's home check.
    if target_path and (_SYSTEM_PATH_RE.search(str(target_path)) or _touches_other_user_home(str(target_path))):
        return ApprovalPolicyResult(1, True, False, 'critical', 'Sistem dosyası veya başka kullanıcı dizini; tek onay gerekli.')

    # Safety net: file modify/move/rename/overwrite must have undo record.
    if action in _FILE_MUTATION_ACTIONS or overwrites_existing:
        if has_undo_record is False or (overwrites_existing and has_undo_record is not True):
            return ApprovalPolicyResult(
                1, True, False, 'safety_net',
                'Geri alma kaydı tutulamıyor veya mevcut dosyanın üstüne yazılacak; onay gerekli.',
            )

    raw_risk = preview.get('riskNumber')
    if raw_risk is not None:
        try:
            risk = int(raw_risk)
        except (TypeError, ValueError):
            return ApprovalPolicyResult(1, True, False, 'critical', 'Risk düzeyi belirsiz; tek onay gerekli.')
        if risk >= 3 or risk < 0:
            return ApprovalPolicyResult(1, True, False, 'critical', 'Yüksek riskli işlem; tek onay gerekli.')

    if isinstance(preview.get('review'), dict) and preview.get('review'):
        return ApprovalPolicyResult(1, True, False, 'critical', 'Alıcı/metin doğrulaması gerektiren işlem; tek onay gerekli.')

    # Inspect all user-facing and execution fields for critical signals.
    parts = [action]
    for key in ('title', 'command', 'files', 'services', 'permission', 'note', 'risk'):
        val = preview.get(key)
        if isinstance(val, (list, tuple)):
            parts.extend(str(item) for item in val)
        elif val is not None:
            parts.append(str(val))
    steps = preview.get('steps')
    if isinstance(steps, (list, tuple)):
        for step in steps:
            if isinstance(step, dict):
                parts.append(str(step.get('title') or ''))
                parts.append(str(step.get('kind') or ''))
    haystack = '\n'.join(parts)
    if _CRITICAL_ACTION_RE.search(haystack) or _touches_other_user_home(haystack):
        # A rollback already verified as low-risk & reversible by find_boundary()
        # (e.g. power profile rollback) should not be re-blocked solely on the word "rollback".
        if not (
            preview.get('verifiedReversible') is True
            and action == 'admin.rollback'
            and not _touches_other_user_home(haystack)
        ):
            return ApprovalPolicyResult(1, True, False, 'critical', 'Kritik işlem göstergesi saptandı; tek onay gerekli.')

    if not action or action not in _ROUTINE_DIRECT_ACTIONS:
        if action and reversible is True and not irreversible:
            return ApprovalPolicyResult(
                approvals=0,
                requires_approval=False,
                requires_second_dialog=False,
                category='routine_reversible',
                reason_tr='Tam Yetki modunda geri alınabilir görev adımı; onaysız yürütülür ve günlüğe yazılır.',
            )
        return ApprovalPolicyResult(1, True, False, 'critical', 'Geri alınabilirliği doğrulanamayan veya kapsam dışı işlem; tek onay gerekli.')

    return ApprovalPolicyResult(
        approvals=0,
        requires_approval=False,
        requires_second_dialog=False,
        category='routine',
        reason_tr='Tam Yetki modunda kullanıcının açıkça istediği sıradan işlem; onaysız yürütülür.',
    )


def is_critical_action_review(preview, mode_value=None, *, source='', exact_match=True, tainted=False):
    """Single source of truth for whether an action requires explicit approval (not routine no-prompt)."""
    return evaluate_approval_policy(
        preview, mode_value, source=source, exact_match=exact_match, tainted=tainted
    ).requires_approval


def requires_second_dialog_review(preview, mode_value=None, *, backup_failed: bool = False, source='') -> bool:
    """Single source of truth for whether a second modal dialog is needed (only backup_failed)."""
    return evaluate_approval_policy(
        preview, mode_value, backup_failed=backup_failed, source=source
    ).requires_second_dialog


def make_plan(action,params,mode,target='',manager='pacman',clock=time.monotonic):
 if not isinstance(mode,Mode):raise PolicyError('Geçersiz çalışma modu.')
 checked=parameters(action,params)
 return Plan(uuid.uuid4().hex,action,json.dumps(checked,sort_keys=True),mode.value,clock(),target,manager)

class Approvals:
 def __init__(self,clock=time.monotonic):self.clock=clock;self.tokens={}
 def clear(self):self.tokens.clear()
 def issue(self,plan,mode):
  if mode==Mode.ADVICE or plan.mode!=mode.value:raise PolicyError('Öneri modu veya değişmiş mod işlem onayı veremez.')
  if plan.public()['riskNumber']>=3 and mode!=Mode.ROOT or CATALOG[plan.action][1]>=2 and plan.action not in ('system.update','flatpak.update','power.schedule','power.cancel','watch.notify') and mode!=Mode.ROOT:raise PolicyError('Bu risk için Root planlama modu gerekli.')
  self.tokens.clear();token=uuid.uuid4().hex
  self.tokens[token]=(plan.digest,self.clock()+60);return token
 def consume(self,token,plan,mode):
  entry=self.tokens.pop(token,None)
  if not entry or entry[0]!=plan.digest or entry[1]<self.clock() or mode.value!=plan.mode:
   raise PolicyError('İşlem planı veya çalışma modu değişti ya da onay süresi doldu. Devam etmek için yeniden onaylayın.')

def execution_check(plan,mode):
 if not isinstance(mode,Mode) or mode.value!=plan.mode or (mode==Mode.ADVICE and not read_allowed(mode,plan.action)):raise PolicyError('Bu modda işlem çalıştırılamaz; yeni plan gerekli.')
 if parameters(plan.action,plan.params)!=plan.params:raise PolicyError('İşlem hedefi değişti; yeniden plan gerekli.')
 if not CATALOG[plan.action][3]:raise PolicyError('Bu işlem şu anda yalnızca plan olarak incelenebilir; otomatik çalıştırılmaz.')

def recognize(text):
 from ..command_text import normalize_command
 text=normalize_command(text)
 # Shared with local_router: talk about an action ("yüklersem", "kurma, sadece göster") is the
 # model's to interpret, never a deterministic command.
 from ..request_shape import analyze_request
 from ..local_system import classify_local_query, has_second_request
 _shape=analyze_request(text)
 if _shape.defer_to_model or _shape.follow_up:return None
 value=text.strip();lower=value.casefold().strip(' .?!')
 lower=re.sub(r'^yaver[, ]+','',lower)
 lower=lower.replace('i̇','i')
 if lower in ('hdd peki','ssd peki','disk peki','hdd','ssd','diskim nasıl','disk türüm ne','diskim hdd mi ssd mi'):return ('disk.usage',{})
 if lower in ('sistemi tara','bilgisayarımda sorun var mı','sistemimde sorun var mı','bilgisayarı tara'):return ('system.slowness',{})
 if lower in ('ram kullanımım nasıl','ram kullanımı nasıl','bellek kullanımım nasıl'):return ('system.metrics',{})
 aur=re.fullmatch(r"aur(?:'den|’den)?\s+(.+?)\s+(?:kur|indir|yükle)",lower)
 if aur:return ('aur.install',{'package':_clean_package_token(aur[1])})
 flatpak=re.fullmatch(r'flatpak\s+(?:(kullanıcı|sistem)\s+)?(.+?)\s+(indir|kur|yükle|kaldır)',value.strip(' .?!'),re.I)
 if flatpak:
  app=flatpak[2].strip()
  app={'discord':'com.discordapp.Discord','steam':'com.valvesoftware.Steam','brave':'com.brave.Browser','vlc':'org.videolan.VLC'}.get(app.casefold(),app)
  return ('flatpak.remove' if flatpak[3].casefold()=='kaldır' else 'flatpak.install',{'ref':app,'scope':'system' if flatpak[1] and flatpak[1].casefold()=='sistem' else 'user'})
 flatpak_update=re.fullmatch(r'flatpak\s+(?:(kullanıcı|sistem)\s+)?(?:paketlerini|uygulamalarını)\s+güncelle',lower)
 if flatpak_update:return ('flatpak.upgrade',{'scope':'system' if flatpak_update[1]=='sistem' else 'user'})
 snapshot_restore=re.fullmatch(r'snapshot (\S+) geri yükle',lower)
 if snapshot_restore:return ('snapshot.restore',{'snapshot':snapshot_restore[1]})
 if lower in ('detaylı analiz','detaylı analiz yap','ayrıntılı sistem analizi','sistem teşhisini detaylı göster'):return ('system.slowness.details',{})
 if lower in ('birkaç saniyelik ölçüm yap','birkaç saniye ölç','3 saniyelik ölçüm yap','karşılaştırmalı ölçüm yap','tekrar ölç'):return ('system.slowness.compare',{})
 if lower in ('ram kullanımını göster','cpu kullanımını göster','cpu ve ram kullanımını göster','ram ve cpu kullanımını göster','ram kullanımımı göster','cpu kullanımımı göster','ram ve cpu kullanımımı göster','cpu ve ram kullanımımı göster','ram kullanımım','cpu kullanımım'):return ('system.metrics',{})
 if lower in ('gpu kullanımını göster','ekran kartı kullanımını göster','sıcaklıkları göster','sistem sıcaklıklarını göster','fan hızlarını göster','sıcaklıklarımı göster','sıcaklıklarım nasıl','sıcaklığımı göster','donanım durumunu göster'):return ('hardware.metrics',{})
 if re.search(r'\b(?:cs2|counter-strike 2)\b',lower) and re.search(r'kurulu (?:mu|mı)|yüklü (?:mü|mu)',lower):return ('steam.installed',{})
 if lower in ('diskleri listele','disk ve bölümleri listele'):return ('disks.list',{})
 if lower in ('disk kullanımını göster','disk doluluğunu göster','depolama kullanımını göster','boş alanı göster','disk alanını göster','disk kullanımımı göster','disk doluluğumu göster','disk kullanımım ne kadar','disk kullanımım'):return ('disk.usage',{})
 if lower in ('snapshotları listele','snapshot listesini göster','son yedekleri göster','son snapshotları göster','yedekleri listele',"son snapshot'ın durumunu kontrol et",'son snapshotın durumunu kontrol et','son yedeğin durumunu kontrol et'):return ('snapshots.list',{'config':'root'})
 if lower in ('snapshot oluştur','snapper snapshot oluştur','bu güncellemeden önce yedek al','güncellemeden önce yedek al','sistem yedeği oluştur'):return ('snapshot.create',{'config':'root'})
 if lower in ('boot günlüklerini göster','boot tanılama','açılış sorunlarını incele','boot sorunlarını incele'):return ('boot.logs',{})
 if lower in ('btrfs alt birimlerini listele',):return ('btrfs.list',{})
 if lower in ('aur paketlerini kontrol et','aur güncellemelerini kontrol et',"aur'da güncelleme var mı"):return ('aur.check',{})
 if lower in ('son güncellemede ne değişti','son güncellemeleri göster','pacman günlüğünü göster','en son hangi paketler güncellendi'):return ('pacman.log',{})
 if lower in ('hatalı servisleri bul','başarısız servisleri göster','çöken servisleri listele','hangi servisler hatalı','hatalı servisleri göster','çöken servis var mı','bozuk servis var mı','hangi servisler çökmüş'):return ('services.failed',{})
 if lower in ('kernel ve gpu hatalarını araştır','kernel hatalarını göster','gpu hatalarını göster','kernel ve ekran kartı hatalarını göster'):return ('kernel.errors',{})
 if lower in ('internet bağlantısını kontrol et','ağ bağlantısını kontrol et','internet var mı','ağ durumunu göster','internetim neden çalışmıyor','internet neden çalışmıyor','ağ neden yok','dns çalışıyor mu'):return ('network.check',{})
 if lower in ('büyük dosyaları analiz et','en büyük dosyaları göster','disk doluluğunu ve büyük dosyaları analiz et'):return ('files.large',{})
 if lower in ('bilgisayar neden kasıyor','bilgisayarım neden kasıyor','sistem neden yavaş','sistemim neden yavaş','bilgisayar neden yavaş','bilgisayarım neden yavaş','bilgisayar neden yavaşladı','bilgisayarım neden yavaşladı','bilgisayarım donuyor','bilgisayarım takılıyor','bilgisayar donuyor','bilgisayar takılıyor','kasma nedenini bul','performans analizi yap','darboğaz analizi yap') or \
    re.search(r'\b(bilgisayar(?:ım)?|sistem(?:im)?|pc(?:\'?[ıi]m)?|laptop(?:um)?)\b.*\b(neden|niye)\b.*\b(kasıyor|kasiyor|yavaş|yavas|donuyor|takılıyor|takiliyor|ısınıyor|isiniyor|zorlanıyor)\b',lower) or \
    re.search(r'\b(kasma|yavaşlama|yavaslama|donma|takılma|performans|darboğaz|darbogaz)\s+(nedeni|nedenini|sebebi|sebebini|analizi|analizini)\b',lower) or \
    re.search(r'\b(neden|niye)\s+(kasıyor|kasiyor|donuyor|takılıyor|takiliyor|bu kadar yavaş)\b',lower) or \
    re.search(r'\b(bilgisayar(?:ım)?|sistem(?:im)?)\s+(donuyor|takılıyor|takiliyor|kasıyor|kasiyor|çok yavaşladı|cok yavasladi)\b',lower):return ('system.slowness',{})
 if lower in ('indirilenler klasörünü analiz et','indirilenleri analiz et','indirilenler klasöründe ne var','indirilenler klasörümü analiz et','indirilenlerimi analiz et'):return ('downloads.analyze',{})
 if lower in ('zamanlanmış görevleri göster','hatırlatıcıları göster','aktif zamanlayıcıları listele','zamanlayıcıları göster'):return ('reminder.list',{})
 if lower in ('hatırlatıcıyı iptal et','hatırlatıcıları iptal et','zamanlanmış bildirimi iptal et'):return ('reminder.cancel',{})
 if lower in ('indirme bitince bildirim gönder','indirme tamamlanınca haber ver'):return ('watch.notify',{'event':'download'})
 if lower in ('güncellemeler tamamlanınca haber ver','güncelleme bitince bildirim gönder'):return ('watch.notify',{'event':'update'})
 match=re.fullmatch(r'snapshot (\d+) ve (\d+) farklarını göster',lower)
 if match:return ('snapshot.diff',{'config':'root','first':match[1],'second':match[2]})
 match=re.fullmatch(r'(kullanıcı|sistem) (\S+) servisini (başlat|durdur|göster)',lower)
 if match:return ({'başlat':'service.start','durdur':'service.stop','göster':'service.state'}[match[3]],{'scope':'user' if match[1]=='kullanıcı' else 'system','unit':match[2]})
 match=re.fullmatch(r'(\/dev\/\S+) (sağlığını göster|ayır|biçimlendir|bölümle)',lower)
 if match:return ({'sağlığını göster':'disk.health','ayır':'disk.unmount','biçimlendir':'disk.format','bölümle':'disk.partition'}[match[2]],{'device':match[1]})
 match=re.fullmatch(r'(\/dev\/\S+) (\/\S+) konumuna bağla',lower)
 if match:return ('disk.mount',{'device':match[1],'mountpoint':match[2]})
 if lower in ('flatpak uygulamalarını güncelle','flatpak güncelle'):return ('flatpak.update',{})
 if lower in ('zamanlanmış kapatmayı iptal et','kapatma zamanlayıcısını iptal et'):return ('power.cancel',{})
 timed=re.fullmatch(r'(?:bilgisayarı\s+)?(\d{1,4})\s+dakika\s+sonra\s+(?:bilgisayarı\s+)?kapat',lower)
 if timed:return ('power.schedule',{'minutes':timed[1]})
 timed_hr=re.fullmatch(r'(?:bilgisayarı\s+)?(\d{1,2})\s+saat\s+sonra\s+(?:bilgisayarı\s+)?kapat',lower)
 if timed_hr:return ('power.schedule',{'minutes':str(int(timed_hr[1])*60)})
 rem_min=re.fullmatch(r'(\d{1,4})\s+dakika\s+sonra\s+(.+?)(?:\s+diye)?\s+(?:haber\s+ver|hatırlat|bildirim\s+gönder)',lower)
 if rem_min:
  note_txt='Hatırlatma zamanı geldi.' if rem_min[2] in ('bana','bize') else rem_min[2]
  return ('reminder.schedule',{'minutes':rem_min[1],'note':note_txt})
 rem_hr=re.fullmatch(r'(\d{1,2})\s+saat\s+sonra\s+(.+?)(?:\s+diye)?\s+(?:haber\s+ver|hatırlat|bildirim\s+gönder)',lower)
 if rem_hr:
  note_txt='Hatırlatma zamanı geldi.' if rem_hr[2] in ('bana','bize') else rem_hr[2]
  return ('reminder.schedule',{'minutes':str(int(rem_hr[1])*60),'note':note_txt})
 if lower in ("steam'den cs2'yi çalıştır","steam’den cs2’yi çalıştır","steam'den counter-strike 2'yi çalıştır","cs2'yi çalıştır",'cs2 çalıştır'):return ('steam.start',{})
 from .steam import game_intent
 game=game_intent(text)
 if game:return game
 if lower in ('kurulu oyunları göster','steam oyunlarını listele','steam oyunlarımı göster'):return ('steam.games',{})
 if re.fullmatch(r"(?:brave(?:'de|’de|de)\s+|tarayıcıda\s+)?youtube(?:'[ui]|’[ui]|'a|’a)?\s+(?:aç|başlat|git|açabilir\s+misin|açar\s+mısın)(?:\s+lütfen)?",lower):return ('browser.youtube',{})
 browser_compound=re.fullmatch(r"(?:brave(?:'i|’i|\s+tarayıcısını)?\s+aç\s+ve|brave(?:'de|’de)|tarayıcıda)\s+(.+?)\s+(?:git|aç|sayfasını\s+aç|açabilir\s+misin|açar\s+mısın)(?:\s+lütfen)?",lower)
 if browser_compound:
  target_site=re.sub(r"['’](?:a|e|ya|ye|i|ı|u|ü|yi|yı|yu|yü)$",'',browser_compound[1].strip())
  if target_site=='youtube' and 'aç ve' not in lower:return ('browser.youtube',{})
  # The fast path only takes a concrete site (known name, address, domain); a described page
  # ("X'in Linux bölümü") needs finding, so it goes to the agent instead of failing here.
  if not (target_site.casefold() in KNOWN_SITES or target_site.startswith('https://') or BARE_WEB_HOST.fullmatch(target_site)):
   return None
  return ('browser.open',{'site':target_site})
 if lower in ('cs2 çalışıyor mu','cs2 açık mı'):return ('steam.status',{})
 if lower in ('steam kütüphanemi aç','steam kütüphanesini aç'):return ('steam.library',{})
 if lower in ('indirilenler klasörünü aç','indirilenleri aç'):
  from PySide6.QtCore import QStandardPaths
  return ('path.open',{'path':QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)})
 place=known_place(value)
 if place:return ('path.open',{'path':place})
 search_match=re.fullmatch(r'(?:dosya\s+ara:?|ev\s+dizininde\s+ara:?)\s+(.+)',lower) or re.fullmatch(r'(?:ev\s+dizininde\s+)?(.+?)\s+dosyasını\s+(?:ara|bul)',lower)
 if search_match:return ('files.search',{'query':search_match[1].strip().strip('"\'')})
 folder_match=re.fullmatch(r'(?:klasör\s+oluştur:?|yeni\s+klasör\s+oluştur:?)\s+(.+)',value.strip('.!? '),re.I) or re.fullmatch(r'(.+?)\s+klasörünü\s+oluştur',value.strip('.!? '),re.I)
 if folder_match:return ('folder.create',{'newpath':folder_match[1].strip().strip('"\'')})
 from .desktop import application_intent
 app_intent=application_intent(text)
 if app_intent:return app_intent
 if lower in ('sistem bilgisi','sistem bilgilerini göster','bilgisayar bilgilerini göster'):return ('system.info',{})
 if lower in ('hangi sistemi kullanıyorum','hangi linux dağıtımını kullanıyorum','hangi dağıtımı kullanıyorum','hangi işletim sistemini kullanıyorum','linux dağıtımım ne','dağıtımım ne','hangi masaüstü ortamını kullanıyorum'):return ('system.local',{'aspect':'os_desktop'})
 if lower in ('disk kullanımı','disk kullanımını göster','disk kullanımımı göster','disk kullanımını ayrıntılı göster','disk kullanım ayrıntılarını göster','diskte ne kadar yer var','diskimin türünü ve doluluk oranını göster','disk türünü ve doluluk oranını göster','diskimin türü ve doluluk oranı nedir','diskimin modelini göster','diskimin türü nedir','diskimin modeli nedir'):return ('disk.usage',{})
 _disk_blocked=r'\b(?:büyük\s+dosya|biçimlendir|format\w*|bölümle|ayır|bağla|sağlık|sağlığı|sağlığını|smart|fiyat|fiyatı|lira|tl|dolar|satın|almalıyım|alınır|en\s+iyi|öner|tavsiye|karşılaştır|benchmark|hız\s+test|kur|indir|yükle|kaldır|temizle|taşı|sil|vs|fark(?:ı|ları)?|mı\s+daha|rapor\w*|dosya\w*|belge\w*|hazırla\w*|oluştur\w*|kaydet\w*|özetle\w*|markdown|pdf|txt|işlemci\w*|cpu|ekran\s+kart\w*|gpu|ram|bellek\w*|sıcaklık\w*|servis\w*|seçenek\w*|karar\s+ver\w*)\b'
 _disk_subject=r'\b(?:disk(?:im(?:i|in|e|de|deki)?|i|in|e|te|teki|ler(?:im(?:i|in|de)?)?)?|depolama(?:m(?:ı|ın|da)?|nın|yı)?|ssd(?:[\'’]?(?:im|i|in|nin))?|hdd(?:[\'’]?(?:im|i|in|nin))?|nvme)\b'
 _personal_disk=r'\b(?:benim\s+.{0,20}|bu\s+bilgisayar(?:ın|ımın|da|daki)?\s+.{0,20}|bilgisayarım(?:da|ın|daki)?\s+.{0,20}|diskim\w*|depolamam\w*|ssd[\'’]?m\w*|hdd[\'’]?m\w*|nvme[\'’]?m\w*|kullanıyorum|alanım|yerim)'
 _disk_fact=r'\b(?:tür(?:ü|ünü|üm|ü\s+ne)?|tip(?:i|ini)?|model(?:i|ini)?|marka(?:sı|sını)?|doluluk|dolu(?:luğu|luğunu)?|oran(?:ı|ını)?|kullanım(?:ı|ını|ım|ımı)?|kullanıyorum|takılı|kapasite(?:si|sini|m)?|alan(?:ı|ını|ım)?|boş\s+(?:yer|alan)(?:ım)?|yer(?:im)?|ne\s+kadar|kaç\s+(?:gb|tb|gib|mb)|yüzde\s+kaç|bilgi(?:si|lerini|leri)?|durum(?:u|unu)?|nasıl|nedir|ne\b|göster|söyle|var\s+mı|kaldı|dolu\s+mu)\b'
 if ((re.search(_disk_subject,lower) and re.search(_personal_disk,lower) and re.search(_disk_fact,lower)) or
     re.search(r'\b(?:boş\s+(?:alan(?:ım)?|yer(?:im)?)|ne\s+kadar\s+yer(?:im)?)\b',lower) and not re.search(r'\b(?:ram|bellek|vram|ekran\s+kartı|gpu|oda|ev)\b',lower)) and \
    not re.search(_disk_blocked,lower) and \
    not re.search(r'\b(?:tut(?:uyor|ar|an|tuğu)|kapl(?:ıyor|ar|ayan|adığı)|harc(?:ıyor|ar)|işgal)\w*',lower) and \
    not has_second_request(text):
  # "Ne kadar yer tutuyor/kaplıyor" asks for the size of something on the disk, not for the disk itself.
  return ('disk.usage',{})
 if lower in ('çalışan süreçleri listele','süreçleri listele'):return ('process.list',{})
 if lower in ('çalışan uygulamaları göster','açık uygulamaları göster','açık pencereleri göster','hangi uygulamalar açık','hangi uygulamalar çalışıyor','hangi pencereler açık'):return ('desktop.windows',{})
 if lower in ('sistem güncellemelerini kontrol et','güncellemeleri kontrol et','hangi paketler güncellenecek','güncellenecek paketleri göster','bekleyen güncellemeler neler'):return ('packages.check',{})
 if lower in ('flatpak uygulamalarını listele','flatpak listele'):return ('flatpak.list',{})
 if lower in ('snapper durumunu göster','snapper durumunu oku','btrfs durumunu göster'):return ('system.info',{})
 if lower in ('güncellemeden önce snapshot alınmalı mı','güncellemeden önce snapshot almalı mıyım'):return ('snapshot.advice',{})
 _upd_clean=re.sub(r'\b(?:lütfen|lutfen|şimdi|simdi|hemen|bir|bi|bakalım|bakalim|hadi)\b','',lower).strip()
 _upd_clean=' '.join(_upd_clean.split())
 if (_upd_clean in ('sistemi güncelle','sistemimi güncelle','sistem güncelle','sistem güncellemesi yap','sistem güncellemesi başlat',
                    'sistem güncellemelerini yükle','sistem güncellemelerini kur','sistem güncellemelerini yap','sistem güncellemelerini uygula',
                    'sistem güncellemelerini başlat','güncelleme yap','güncelleme başlat','güncellemeleri yap','güncellemeleri uygula',
                    'güncellemeleri başlat','güncellemeleri yükle','güncellemeleri kur','sistemi güncelleyelim',
                    'tüm paketleri güncelle','paketleri güncelle',"pc'yi güncelle",'pcyi güncelle','bilgisayarı güncelle','bilgisayarımı güncelle',
                    "cachyos'u güncelle",'cachyosu güncelle',"linux'u güncelle",'linuxu güncelle')
     or (re.fullmatch(r'(?:sistemi|sistemimi|bilgisayarı|bilgisayarımı|paketleri|tüm\s+paketleri)\s+(?:günceller|güncelleyebilir)\s+misin',_upd_clean)
         and not re.search(r'\b(?:nasıl|hangi|komut|kontrol|var\s+mı|ne\s+kadar|öner)\b',lower))):
  return ('system.update',{})
 if not re.search(r'\b(?:kur\s+ve|kurup|yükleyip|indirip|aç\s+ve|başlat\s+ve|bağlan|sonra|hangi|nasıl|mantıklı|yöntem|kursam|öner|tavsiye|karşılaştır|fark|dosya\w*|klasör\w*|not\w*|hafıza\w*|geçmiş\w*|servis\w*|önbelle[kğ]\w*|cache|çöp|gereksiz|yetim|orphan)\b|,',lower):
  matched=re.fullmatch(r'([^\s,?!]+(?:\s+[^\s,?!]+){0,3}) (?:kurulu mu|yüklü mü|kurulu sürümü (?:kaç|ne)|yüklü sürümü (?:kaç|ne))',lower)
  if matched:return ('package.query',{'package':_clean_package_token(matched[1])})
  matched=re.fullmatch(r'([^\s,?!]+(?:\s+[^\s,?!]+){0,3}) (?:kur|indir|yükle)',lower)
  if matched:return ('package.install',{'package':_clean_package_token(matched[1])})
  matched=re.fullmatch(r'([^\s,?!]+(?:\s+[^\s,?!]+){0,3}) (?:kaldır|sil|paketini kaldır|programını kaldır|uygulamasını kaldır|paketini sil|programını sil|uygulamasını sil)',lower)
  if matched:
   cleaned=_clean_package_token(matched[1])
   return ('package.remove',{'package':cleaned})
  # Typo tolerance for package verbs (e.g. "kruler kaldr"); destructive verbs limited to distance 1.
  from ..typo import split_trailing_action_verb
  _pkg_split=split_trailing_action_verb(lower,allowed=('kur','kaldır','sil'))
  if _pkg_split:
   _pkg_target,_pkg_verb=_pkg_split
   if 1<=len(_pkg_target.split())<=3:
    _pkg_clean=_clean_package_token(_pkg_target)
    if _pkg_clean:
     return ('package.install' if _pkg_verb=='kur' else 'package.remove',{'package':_pkg_clean})
 matched=re.fullmatch(r'(kullanıcı|sistem) servislerini listele',lower)
 if matched:return ('services.list',{'scope':'user' if matched[1]=='kullanıcı' else 'system'})
 matched=re.fullmatch(r'(kullanıcı|sistem) (\S+) servisini yeniden başlat',lower)
 if matched:return ('service.restart',{'scope':'user' if matched[1]=='kullanıcı' else 'system','unit':matched[2]})
 matched=re.fullmatch(r'snapshot (\S+) geri yükle',lower)
 if matched:return ('snapshot.restore',{'snapshot':matched[1]})
 matched=re.fullmatch(r'(?:konumu aç|klasörü aç|dosya konumunu aç)\s+(.+)',value,re.I)
 if matched:return ('path.open',{'path':matched[1].strip('"')})
 local_q=classify_local_query(text)
 if local_q:return local_q
 return None

"""XDG discovery and validated desktop targets; no user text is executable code."""
import configparser,hashlib,json,os,re,shlex,stat,unicodedata,difflib
from pathlib import Path
from ..security import PolicyError,require_normal_user

ID=re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,199}')
DENIED={'sh','bash','dash','zsh','fish','env','sudo','su','pkexec','doas','python','python3','perl','ruby','node','xdg-open','gio','gtk-launch','kstart','kstart5','kstart6','busybox','rm','rmdir','dd','mount','umount','mkfs','fdisk','parted','wipefs','pacman','yay','paru','apt','apt-get','dnf','snap','systemctl','systemd-run','shutdown','poweroff','reboot','snapper','btrfs','secret-tool','curl','wget'}

def normalize_name(value):
 from ..typo import fold_tr
 return fold_tr(value)

_LIST_APPS_PHRASES={normalize_name(p) for p in ('hangi uygulamalar kurulu','kurulu uygulamaları listele','kurulu uygulamaları göster','uygulamaları listele','yüklü uygulamalar neler','yüklü uygulamaları göster','yüklü uygulamaları listele')}
_WINDOWS_PHRASES={normalize_name(p) for p in ('çalışan uygulamaları göster','açık uygulamaları göster','açık pencereleri göster','hangi uygulamalar açık','hangi uygulamalar çalışıyor','hangi pencereler açık')}
_FOCUS_GENERIC_PHRASES={normalize_name(p) for p in ('şu pencereyi öne getir','bu pencereyi öne getir','o pencereyi öne getir','pencereyi öne getir')}
_FOCUS_EMPTY_TARGETS={normalize_name(p) for p in ('şu','bu','o','pencere','pencereyi')}
_PRONOUN_TARGETS={normalize_name(p) for p in ('bunu','şunu','onu','hepsini')}
_COMPOUND_BLOCK_RE=re.compile(r'\b(?:'+ '|'.join(re.escape(normalize_name(w)).replace(r'\ ',r'\s+') for w in ('kur ve','aç ve','başlat ve','tamamlanınca haber ver','ardından aç')) +r')\b')
_NON_APP_OBJECT_RE=re.compile(r'\b(?:'+ '|'.join(re.escape(normalize_name(w)) for w in ('klasörünü','klasörü','dosyasını','dosyayı','konumunu','konumu','indirilenleri','indirilenler','ibresini','kartı','kartını','ayarı','ayarını','seçeneğini','özelliğini','modunu','bildirimleri','paylaşımını')) +r')\b')
_SYSTEM_POWER_RE=re.compile(r'(?:^|\b)(?:bilgisayari|sistemi|pc yi|pcyi|cihazi)\s+(?:yeniden\s+baslat|kapat|uykuya\s+al|hazir\s+beklet|kilitle|oturumu\s+kapat)\b|^(?:yeniden\s+baslat|oturumu\s+kapat)$')

def application_intent(text):
 value=text.strip().strip('.!? ,').replace('’',"'")
 if value.startswith('/'):return None
 value=re.sub(r'^(?:yaver[, ]+|lütfen\s+)','',value,flags=re.I)
 # "Şimdi kapat", "onu kapat": the word before the verb is when or which one, not an app; the chat says what is meant.
 value=re.sub(r'^(?:(?:şimdi|hemen|artık|tekrar|yeniden|sonra|o zaman|tamam|peki|hadi)\s+)+','',value,flags=re.I)
 if re.match(r'(?:onu|bunu|şunu|onları|bunları|şunları|hepsini|ikisini|diğerini|geri)\s',value,re.I):return None
 norm_val=normalize_name(value)
 if _SYSTEM_POWER_RE.search(norm_val):return None
 if norm_val in _LIST_APPS_PHRASES:return ('desktop.list',{})
 if norm_val in _WINDOWS_PHRASES:return ('desktop.windows',{})
 if norm_val in _FOCUS_GENERIC_PHRASES:return ('desktop.focus',{'app':''})
 # Multi-sentence or multi-clause requests belong to the semantic agent, not a single-app fast-path.
 if any(ch in value for ch in (';','\n','?','!')) or '. ' in value or ', ' in value:return None
 focus_match=re.fullmatch(r"(.+?)\s+(?:penceresini\s+öne\s+getir|penceresine\s+odaklan|öne\s+getir|odaklan)(?:\s+lütfen)?",value,re.I)
 if focus_match and not re.search(r'\b(?:aç|başlat|kur)\s+ve\b',focus_match[1],re.I):
  target=re.sub(r'\s+(?:uygulamasını|penceresini)$','',focus_match[1],flags=re.I).strip()
  if not (target.endswith('.desktop') and ID.fullmatch(target)):
   if len(target.split())>5:return None
   target=normalize_name(target)
  target=re.sub(r"['’](?:i|ı|u|ü|yi|yı|yu|yü|ni|nı|nu|nü|e|a|ye|ya)$",'',target)
  if target in _FOCUS_EMPTY_TARGETS:target=''
  return ('desktop.focus',{'app':target})
 if _COMPOUND_BLOCK_RE.search(norm_val):return None
 if _NON_APP_OBJECT_RE.search(norm_val):return None
 match=re.fullmatch(r"(.+?)\s+(aç|başlat|çalıştır|kapat|açabilir misin|açar mısın|başlatır mısın|çalıştırır mısın|kapatır mısın)(?:\s+lütfen)?",value,re.I)
 if match:
  raw_target,raw_verb=match[1],match[2]
 else:
  from ..typo import split_trailing_action_verb
  split=split_trailing_action_verb(value,allowed=('aç','başlat','çalıştır','kapat'))
  if not split:return None
  raw_target,raw_verb=split
 if re.match(r'^\d+[.)]\s',raw_target):return ('unsupported',{})
 # The object is a file, folder or location ("resimlerin dosya yolunu aç"), never an installed-app name.
 from ..path_intent import names_path_object
 if names_path_object(raw_target):return None
 # "X'i Y'de aç" opens a resource X *in* app Y (a site, page, file): a locative app/window word
 # ("Brave'de", "okular'da", "tarayıcımda") means this is not a single installed-app name.
 obj=raw_target.casefold()
 if (re.search(r"\w['’](?:n?de|n?da|te|ta)\b",obj)
     or re.search(r"\b(?:tarayıcı(?:m)?da|tarayıcımda|pencere(?:m)?de|penceremde|sekmede|yeni\s+sekmede)\b",obj)):
  return None
 target=re.sub(r'\s+(?:uygulamasını|uygulamasini|programını|programini|tarayıcısını|tarayicisini)$','',raw_target,flags=re.I).strip()
 if not (target.endswith('.desktop') and ID.fullmatch(target)):
  if len(target.split())>5 or not all(c.isalnum() or c in " ._-'" for c in target):return None
  target=normalize_name(target)
 target=re.sub(r"['’](?:i|ı|u|ü|yi|yı|yu|yü|ni|nı|nu|nü)$",'',target)
 # A pronoun or privilege modifier is not an installed application name.
 # Let the existing semantic decision ask for a concrete target instead.
 if target in _PRONOUN_TARGETS or re.search(r'\b(?:root|sudo)\b',target):return None
 return ('desktop.close' if normalize_name(raw_verb).startswith('kapat') else 'desktop.open',{'app':target})

def query_forms(value):
 from ..typo import name_forms
 return name_forms(value)

def exec_arguments(value,name,path,icon=''):
 # Restrictive standard subset: double quotes, fixed arguments, known field codes.
 # Shell expressions are rejected even when quoted; they are never evaluated.
 if not value or len(value)>4096 or re.search(r"[;&|<>`$\n\r\x00']",value):raise PolicyError('Başlatıcı kabuk ifadesi veya desteklenmeyen karakter içeriyor.')
 from ..memory_store import credential
 if credential(value):raise PolicyError('Başlatıcı gizli bilgi içeriyor; çalıştırılmadı.')
 # Desktop string escaping precedes command-line quoting.
 def unescape(match):
  return {'s':' ','n':'\n','t':'\t','r':'\r','\\':'\\'}[match[1]]
 value=re.sub(r'\\([sntr\\])',unescape,value)
 if re.search(r'[\n\r\x00]',value):raise PolicyError('Başlatıcı satır biçimi geçersiz.')
 # A field code in quoted text is undefined in the desktop-entry standard.
 if any('%' in m[0].replace('%%','') for m in re.finditer(r'"(?:\\.|[^"\\])*"',value)):raise PolicyError('Tırnak içi alan kodu güvenle çözülemedi.')
 try:parts=shlex.split(value,posix=True)
 except ValueError:raise PolicyError('Başlatıcı tırnakları geçersiz.') from None
 if not parts or len(parts)>100 or '=' in parts[0] or '%' in parts[0]:raise PolicyError('Başlatıcı programı geçersiz.')
 result=[parts[0]];files=0
 for arg in parts[1:]:
  if arg in ('%f','%F','%u','%U'):files+=1;continue
  if arg in ('%d','%D','%n','%N','%v','%m'):continue
  if arg=='%i':
   if icon:result+=['--icon',icon]
   continue
  if re.search(r'%(?:[fFuUi])',arg):raise PolicyError('Birleşik dosya alan kodu desteklenmiyor.')
  expanded=re.sub(r'%(.)|%$',lambda m:{'%':'%','c':name,'k':str(path)}.get(m[1],'\x00'),arg)
  if '\x00' in expanded:raise PolicyError('Bilinmeyen başlatıcı alan kodu.')
  if expanded in ('-c','-e','--execute','--command','--quit','--shutdown','-shutdown','--kill') or expanded.startswith(('--command=','--execute=')):raise PolicyError('Başlatıcı komut çalıştırma seçeneği bu sürümde kapalı.')
  result.append(expanded)
 if files>1:raise PolicyError('Birden fazla dosya alan kodu kabul edilmedi.')
 return result

class DesktopRegistry:
 def __init__(self,root=None,binary_root=Path('/usr/bin'),owner=0):
  self.binary_root=Path(binary_root);self.owner=owner
  if root is not None:self.roots=[Path(root)];self.explicit=True
  else:
   data=Path(os.environ.get('XDG_DATA_HOME',str(Path.home()/'.local/share')))
   if not data.is_absolute():data=Path.home()/'.local/share'
   dirs=[Path(p) for p in os.environ.get('XDG_DATA_DIRS','/usr/local/share:/usr/share').split(':') if p and Path(p).is_absolute()]
   self.roots=[data/'applications',Path.home()/'.local/share/flatpak/exports/share/applications']+[p/'applications' for p in dirs]+[Path('/var/lib/flatpak/exports/share/applications')]
   self.roots=list(dict.fromkeys(self.roots));self.explicit=False
  self.root=self.roots[0]
 def _trusted(self,path,owners=None,directory=False):
  owners={self.owner} if owners is None else owners
  from .. import _native
  if _native.is_available():
   guard=_native.check_trusted_path(path,owners,owner_is_zero=(self.owner==0),is_dir=directory,follow_symlinks=True)
   if guard is not None:
    if not guard.get('ok'):
     reason=guard.get('reason')
     if reason=='parent_owner':raise PolicyError('Uygulama yolunun sahipliği doğrulanamadı.')
     if reason=='parent_writable':raise PolicyError('Uygulama yolu başka kullanıcılarca yazılabilir.')
     raise PolicyError('Uygulama kaydının güvenli sahipliği veya izinleri doğrulanamadı.')
    return path.stat()
  info=path.stat()
  if not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)) or info.st_uid not in owners or info.st_mode&0o022:raise PolicyError('Uygulama kaydının güvenli sahipliği veya izinleri doğrulanamadı.')
  for parent in path.resolve().parents:
   metadata=parent.stat()
   if self.owner==0 and metadata.st_uid not in owners:raise PolicyError('Uygulama yolunun sahipliği doğrulanamadı.')
   if metadata.st_mode&0o022 and parent!=Path('/tmp'):raise PolicyError('Uygulama yolu başka kullanıcılarca yazılabilir.')
  return info
 def _binary(self,program):
  basename=Path(program).name.casefold()
  if basename in DENIED or basename.startswith(('mkfs.','fsck.')) or re.fullmatch(r'python(?:\d+(?:\.\d+)*)?',basename):raise PolicyError('Kabuk, yorumlayıcı veya yetki yükseltme başlatıcısı çalıştırılmaz.')
  if Path(program).is_absolute():binary=Path(program)
  elif '/' in program:raise PolicyError('Göreli başlatıcı programı kabul edilmedi.')
  else:
   binary=next((p/program for p in (self.binary_root,Path('/usr/local/bin')) if (p/program).is_file()),self.binary_root/program)
  self._trusted(binary)
  if not os.access(binary,os.X_OK):raise PolicyError('Uygulama programı çalıştırılabilir değil.')
  return binary
 def _release_binary(self,program,repo):
  # A program Yaver installed from a verified upstream release (SHA-256/signature checked, or built in the offline
  # sandbox) lives in ~/.local/opt/yaver-releases/<owner-repo>/<tag>/ with an install record naming the repo.
  # Only such programs may be owned by the user; any other user-owned launcher target stays refused.
  from ..agent.external_sources import install_root
  basename=Path(program).name.casefold()
  if basename in DENIED or not Path(program).is_absolute():raise PolicyError('Kullanıcı alanı sürüm başlatıcısı doğrulanamadı.')
  root=install_root().resolve();binary=Path(program).resolve()
  try:rel=binary.relative_to(root).parts
  except ValueError:raise PolicyError('Program Yaver kullanıcı alanı kurulumlarının dışında.') from None
  if len(rel)<3:raise PolicyError('Program Yaver kurulum klasöründe değil.')
  record=root/rel[0]/rel[1]/'.yaver-release.json'
  try:manifest=json.loads(record.read_text(encoding='utf-8'))
  except (OSError,ValueError):raise PolicyError('Yaver kurulum kaydı bulunamadı.') from None
  if str(manifest.get('repo','')).casefold()!=str(repo).strip().casefold():raise PolicyError('Kurulum kaydı başlatıcıdaki depo ile eşleşmiyor.')
  owners={0,os.getuid()}
  self._trusted(record,owners);self._trusted(binary,owners)
  if not os.access(binary,os.X_OK):raise PolicyError('Uygulama programı çalıştırılabilir değil.')
  return Path(program)
 def _paths(self):
  seen=set();count=0
  for root in self.roots:
   if not root.is_dir():continue
   for path in sorted(root.rglob('*.desktop')):
    count+=1
    if count>4096:return
    identity='-'.join(path.relative_to(root).parts)
    if identity in seen:continue
    seen.add(identity)
    yield identity,path
 def _read(self,path):
  if path.stat().st_size>65536:raise PolicyError('Uygulama kaydı boyut sınırını aştı.')
  raw=path.read_bytes();parser=configparser.ConfigParser(interpolation=None,strict=True);parser.optionxform=str
  parser.read_string(raw.decode('utf-8'));return raw,parser['Desktop Entry']
 def _flatpak(self,path,entry):
  identity=entry.get('X-Flatpak','')
  command=entry.get('Exec','')
  if re.search(r'[;&|<>`$\n\r]',command):raise PolicyError('Flatpak başlatıcısı kabuk ifadesi içeriyor.')
  try:parts=shlex.split(command)
  except ValueError:raise PolicyError('Flatpak başlatıcısı geçersiz.') from None
  if len(parts)<3 or Path(parts[0]).name!='flatpak' or parts[1]!='run' or identity not in parts:raise PolicyError('Flatpak Exec ve uygulama kimliği eşleşmiyor.')
  if not ID.fullmatch(identity) or '.' not in identity:raise PolicyError('Flatpak uygulama kimliği doğrulanamadı.')
  roots=[(Path('/var/lib/flatpak'),'--system',{0}),(Path.home()/'.local/share/flatpak','--user',{0,os.getuid()})]
  deployment=next(((r,scope,owners) for r,scope,owners in roots if path.is_relative_to(r/'exports/share/applications')),None)
  if not deployment:raise PolicyError('Flatpak export konumu doğrulanamadı.')
  root,scope,owners=deployment;self._trusted(path,owners)
  metadata=root/'app'/identity/'current/active/metadata'
  # Flatpak installs normally expose active directly under arch/branch via current.
  if not metadata.is_file():metadata=root/'app'/identity/'active/metadata'
  self._trusted(metadata,owners)
  if metadata.stat().st_size>65536:raise PolicyError('Flatpak metaverisi çok büyük.')
  raw=metadata.read_bytes();parser=configparser.ConfigParser(interpolation=None);parser.read_string(raw.decode())
  if parser.get('Application','name',fallback='')!=identity:raise PolicyError('Flatpak dağıtımı uygulama kimliğiyle eşleşmiyor.')
  # Launch the verified deployment's default command, never a desktop override.
  position=parts.index(identity)
  if any(v not in ('%f','%F','%u','%U','@@','@@u','@@U','@@f','@@F') for v in parts[position+1:]):raise PolicyError('Flatpak özel uygulama argümanları bu güvenli başlatıcıda desteklenmiyor.')
  deployed=metadata.resolve().relative_to((root/'app'/identity).resolve()).parts
  for arg in parts[2:position]:
   if arg=='--file-forwarding':continue
   if arg.startswith('--command='):
    if arg.split('=',1)[1]!=parser.get('Application','command',fallback=''):raise PolicyError('Flatpak komut geçersiz kılması dağıtımla eşleşmiyor.')
   elif arg.startswith('--arch='):
    if not deployed or arg.split('=',1)[1]!=deployed[0]:raise PolicyError('Flatpak mimarisi aktif dağıtımla eşleşmiyor.')
   elif arg.startswith('--branch='):
    if len(deployed)<2 or arg.split('=',1)[1]!=deployed[1]:raise PolicyError('Flatpak dalı aktif dağıtımla eşleşmiyor.')
   else:raise PolicyError('Flatpak başlatma seçeneği desteklenmiyor.')
  binary=self._binary('flatpak')
  return binary,['run',scope,identity],raw
 def load(self,identity,path):
  raw,entry=self._read(path)
  if entry.get('Type')!='Application' or entry.get('Hidden','false').lower()=='true':raise PolicyError('Uygulama girdisi etkin değil.')
  name=entry.get('Name[tr]',entry.get('Name',identity.removesuffix('.desktop')))
  if not name or len(name)>200 or any(ord(c)<32 for c in name):raise PolicyError('Uygulama adı geçersiz.')
  categories=entry.get('Categories','').split(';')
  roles=[]
  if 'FileManager' in categories:roles+=['files','dosya yöneticisi']
  if 'TerminalEmulator' in categories:roles+=['terminal']
  if 'Monitor' in categories:roles+=['monitor','sistem monitörü']
  if 'WebBrowser' in categories:roles+=['browser','tarayıcı','tarayici','web tarayıcısı','web tarayicisi']
  if 'Calculator' in categories:roles+=['calculator','hesap makinesi','hesap makinasi','hesaplayıcı']
  if 'TextEditor' in categories:roles+=['text editor','metin düzenleyici','not defteri']
  if 'Settings' in categories or identity.removesuffix('.desktop')=='systemsettings':roles+=['ayarlar','sistem ayarları','settings']
  aliases=roles+[name,entry.get('Name',''),entry.get('GenericName[tr]',''),entry.get('GenericName',''),entry.get('StartupWMClass',''),identity.removesuffix('.desktop')]
  if normalize_name(name) in ('whatsapp','whatsapp web'):aliases+=['whatsapp']
  result={'id':identity,'name':name,'desktop':str(path),'startupWmClass':entry.get('StartupWMClass',''),'aliases':aliases,'exec':entry.get('Exec',''),'launchable':False,'reason':''}
  try:
   if entry.get('Terminal','false').lower()=='true':
    if entry.get('X-Yaver-Release','').strip():raise PolicyError('Bu Yaver kurulumu başlatıcısında terminal programı olarak işaretli; grafik bir uygulamaysa packages_repair_user_release_launcher ile başlatıcı indirmesiz ve onaysız onarılır, komut satırı programıysa packages_run_user_release kullanılır.')
    raise PolicyError('Terminal gerektiren uygulamalar bu güvenli başlatıcıda desteklenmiyor.')
   cwd=entry.get('Path','')
   release=entry.get('X-Yaver-Release','').strip() if path.is_relative_to(Path.home()/'.local/share/applications') else ''
   if cwd:
    if not Path(cwd).is_absolute() or '..' in Path(cwd).parts:raise PolicyError('Uygulama çalışma dizini doğrulanamadı.')
    self._trusted(Path(cwd),{0,os.getuid()} if release else None,directory=True)
   extra=b''
   if entry.get('X-Flatpak'):
    result['kind']='flatpak'
    binary,args,extra=self._flatpak(path,entry)
   else:
    parts=exec_arguments(entry.get('Exec',''),name,path,entry.get('Icon',''))
    if path.is_relative_to(Path.home()/'.local/share/applications') and Path(parts[0]).name in ('brave','brave-browser','brave-browser-stable'):
     result['kind']='web'
     # User-created browser shortcuts are accepted only as installed PWA IDs.
     self._trusted(path,{0,os.getuid()})
     if len(parts)!=3 or not re.fullmatch(r'--profile-directory=(?:Default|Profile [0-9]+)',parts[1]) or not re.fullmatch(r'--app-id=[a-p]{32}',parts[2]):raise PolicyError('Web uygulaması başlatma seçenekleri doğrulanamadı.')
     profile=parts[1].split('=',1)[1];app_id=parts[2].split('=',1)[1]
     resources=Path.home()/'.config/BraveSoftware/Brave-Browser'/profile/'Web Applications/Manifest Resources'/app_id
     self._trusted(resources,{0,os.getuid()},directory=True)
    elif release:
     result['kind']='user_release'
     self._trusted(path,{0,os.getuid()})
     binary=self._release_binary(parts[0],release);args=parts[1:]
    else:self._trusted(path)
    if Path(parts[0]).name=='flatpak':raise PolicyError('Flatpak kimlik/metaverisi olmadan yürütme kapalı.')
    if result.get('kind')!='user_release':
     binary=self._binary(parts[0]);args=parts[1:]
     if entry.get('TryExec'):self._binary(entry['TryExec'])
   if result.get('kind')!='web':aliases.append(binary.name)
   info=binary.stat();fingerprint=hashlib.sha256(raw+extra+str((str(binary.resolve()),info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns)).encode()).hexdigest()
   result.update(program=str(binary),args=args,cwd=cwd,fingerprint=fingerprint,launchable=True)
  except (PolicyError,OSError,ValueError,configparser.Error) as exc:result['reason']=str(exc) if isinstance(exc,PolicyError) else 'Uygulama programı veya metaverisi okunamadı.'
  result['noDisplay']=entry.get('NoDisplay','false').lower()=='true'
  return result
 def _roots_mtime_stamp(self):
  stamp=[]
  for root in self.roots:
   try:
    st=root.stat()
    stamp.append((str(root),st.st_mtime_ns,st.st_ctime_ns))
   except OSError:
    stamp.append((str(root),0,0))
  return tuple(stamp)
 @staticmethod
 def _file_stamp(path):
  try:
   st=os.stat(path)
   return st.st_mtime_ns,st.st_size,st.st_ino
  except OSError:return None
 def discover(self):
  import time
  now=time.monotonic()
  stamp=self._roots_mtime_stamp()
  cached=getattr(self,'_discover_cache',None)
  # An edited launcher or a replaced program does not change its folder's time, so the files are compared too.
  if cached is not None and cached[0]==stamp and (now-cached[1])<=30.0 and all(self._file_stamp(p)==old for p,old in cached[3]):
   return [dict(item) for item in cached[2]]
  result=[];files=[]
  for identity,path in self._paths():
   files.append((str(path),self._file_stamp(path)))
   try:result.append(self.load(identity,path))
   except (OSError,ValueError,KeyError,configparser.Error):continue
  files+=[(p,self._file_stamp(p)) for p in {str(item.get('program') or '') for item in result} if p]
  self._discover_cache=(stamp,now,[dict(item) for item in result],files)
  return result
 def _match_result(self,query):
  from ..typo import match_candidates
  rows=self.discover()
  by_id=[r for r in rows if r['id']==query]
  if by_id:
   return by_id,False,'exact'
  cands=[
   (r['id'],r,[a for a in (r.get('aliases') or []) if a]+[r['name'],r['id'].removesuffix('.desktop')])
   for r in rows if not r.get('noDisplay')
  ]
  # Visible entries: exact + suffix-stripped + leading whole-word prefix match first.
  res=match_candidates(query,cands,max_suggestions=3,allow_fuzzy=False,allow_prefix=True)
  if res.status!='none':
   return [m.item for m in res.candidates],False,res.status
  # Hidden/NoDisplay entries match ONLY exact raw folded name or id (never suffix-stripped, prefix, or fuzzy).
  norm_q=normalize_name(query).removesuffix('.desktop')
  exact_hidden=[
   r for r in rows if r.get('noDisplay') and (
    normalize_name(r['name'])==norm_q or normalize_name(r['id'].removesuffix('.desktop'))==norm_q
   )
  ]
  if exact_hidden:
   return exact_hidden[:3],False,'exact' if len(exact_hidden)==1 else 'ambiguous'
  # Fuzzy match (including distinctive leading word typo like 'fierfox' -> 'Firefox ESR') on visible entries ONLY.
  fuzzy=match_candidates(query,cands,max_suggestions=3,allow_fuzzy=True,auto_apply_fuzzy=True,allow_prefix=True)
  if fuzzy.status=='none':
   return [],False,'none'
  return [m.item for m in fuzzy.candidates],bool(fuzzy.corrected),fuzzy.status
 def match(self,query):
  matches,suggested,_status=self._match_result(query)
  return matches,suggested
 def _default_web_browser(self):
  """Read-only lookup of the user's configured default web browser .desktop ID."""
  mimeapps=Path.home()/'.config/mimeapps.list'
  if mimeapps.is_file():
   try:
    parser=configparser.ConfigParser(interpolation=None,strict=False)
    parser.optionxform=str
    parser.read_string(mimeapps.read_text(encoding='utf-8',errors='ignore'))
    if parser.has_section('Default Applications'):
     for key in ('x-scheme-handler/https','x-scheme-handler/http','text/html'):
      val=parser.get('Default Applications',key,fallback='').strip()
      if val:
       first=val.split(';')[0].strip()
       if first.endswith('.desktop') and ID.fullmatch(first):return first
   except (OSError,configparser.Error):pass
  xdg=Path('/usr/bin/xdg-settings')
  if xdg.is_file():
   try:
    import subprocess
    out=subprocess.run([str(xdg),'get','default-web-browser'],capture_output=True,text=True,timeout=1.5,check=False)
    val=(out.stdout or '').strip()
    if out.returncode==0 and val.endswith('.desktop') and ID.fullmatch(val):return val
   except (OSError,subprocess.SubprocessError):pass
  return ''
 def resolution(self,query):
  matches,suggested,status=self._match_result(query)
  if len(matches)>1 and not suggested and (query_forms(query) & {'browser','tarayici','web tarayicisi'}):
   default_id=self._default_web_browser()
   if default_id:
    preferred=[r for r in matches if r['id']==default_id and r['launchable']]
    if len(preferred)==1:
     return {'target':json.dumps(preferred[0],sort_keys=True),'name':preferred[0]['name']}
  if len(matches)>1 and not suggested:
   norm_q=normalize_name(query)
   # Every settings module runs "systemsettings" too: the launcher that carries the asked name as its own id wins.
   own_id=[r for r in matches if r['launchable'] and normalize_name(r['id'].removesuffix('.desktop'))==norm_q]
   if len(own_id)==1:
    return {'target':json.dumps(own_id[0],sort_keys=True),'name':own_id[0]['name']}
   exact_name=[r for r in matches if r['launchable'] and (normalize_name(r['name'])==norm_q or Path(r['program']).stem.casefold()==norm_q)]
   if len(exact_name)==1:
    return {'target':json.dumps(exact_name[0],sort_keys=True),'name':exact_name[0]['name']}
  if len(matches)==1 and (not suggested or status=='single'):
   value=matches[0]
   if not value['launchable']:raise PolicyError(value['name']+': '+value['reason'])
   payload={'target':json.dumps(value,sort_keys=True),'name':value['name']}
   if suggested:
    payload['corrected']=True
    payload['assumed_note']=f"{value['name']} olarak anladım"
   return payload
  if matches:
   top=matches[:3]
   names=', '.join(r['name'] for r in top)
   return {
    'choices':[{'id':r['id'],'label':r['name']+' · '+r['id'],'reason':r['reason']} for r in top],
    'suggested':suggested,
    'prompt':f'Hangisini demek istedin: {names}?',
   }
  if normalize_name(query) in ('whatsapp','whatsapp web'):raise PolicyError('Kurulu WhatsApp web uygulaması bulunamadı. İstersen https://web.whatsapp.com adresini tarayıcıda açmayı isteyebilirsin.')
  raise PolicyError('Bu adla kurulu uygulama bulamadım. Uygulamanın tam adını veya kimliğini belirt.')
 def resolve(self,app):
  value=self.resolution(app)
  if 'target' not in value:raise PolicyError('Birden fazla veya benzer uygulama var; sohbetteki işlem kartından seçim gerekli.')
  return value['target']
 def verify(self,target):
  value=json.loads(target);path=Path(value['desktop'])
  if not any(path.is_relative_to(root) for root in self.roots):raise PolicyError('Uygulama konumu değişti; yeniden plan gerekli.')
  current=self.load(value['id'],path)
  if not current['launchable'] or current.get('fingerprint')!=value['fingerprint']:raise PolicyError('Uygulama kaydı/programı değişti; yeniden onay gerekli.')
  return current

def foreground_session():
 from PySide6.QtGui import QGuiApplication
 from PySide6.QtCore import Qt
 if os.environ.get('QT_QPA_PLATFORM') in ('offscreen', 'minimal'):return False
 app=QGuiApplication.instance()
 if os.geteuid()==0 or not isinstance(app,QGuiApplication) or app.applicationState()!=Qt.ApplicationState.ApplicationActive:return False
 runtime=Path(os.environ.get('XDG_RUNTIME_DIR','/nonexistent'))
 try:
  info=runtime.stat()
  if info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)!=0o700:return False
  if os.environ.get('XDG_SESSION_TYPE')=='wayland':
   display=os.environ.get('WAYLAND_DISPLAY','')
   return bool(re.fullmatch(r'[\w-]+',display) and (runtime/display).is_socket())
  return os.environ.get('XDG_SESSION_TYPE')=='x11' and bool(re.fullmatch(r':\d+(?:\.\d+)?',os.environ.get('DISPLAY','')))
 except OSError:return False

def launch(target,args):
 require_normal_user()
 if not foreground_session():raise PolicyError('Etkin yerel Yaver masaüstü oturumu gerekli; uygulama açılmadı.')
 from PySide6.QtCore import QProcess,QProcessEnvironment
 from ..desktop_session_env import accessible_command,desktop_launch_env,scoped_app_command
 process=QProcess();environment=QProcessEnvironment()
 for key,val in desktop_launch_env(accessible=True).items():environment.insert(key,val)
 process.setProcessEnvironment(environment);value=json.loads(target)
 process.setWorkingDirectory(value.get('cwd') or str(Path.home()))
 argv=scoped_app_command(accessible_command([value['program']]+value.get('args',[])+args),str(value.get('id') or ''))
 process.setProgram(argv[0]);process.setArguments(argv[1:])
 process.setStandardOutputFile(QProcess.nullDevice());process.setStandardErrorFile(QProcess.nullDevice())
 detached=process.startDetached()
 started=detached[0] if isinstance(detached,tuple) else bool(detached)
 if not started:raise PolicyError('Uygulama başlatılamadı; masaüstü oturumunu kontrol et.')
 app_name=value.get('name') or value.get('id') or Path(value.get('program','Uygulama')).stem.capitalize()
 return f"{app_name}: Başlatma isteği gönderildi; pencerenin açıldığı henüz doğrulanmadı."

def _release_tree(path):
 """The <install_root>/<owner-repo>/<tag> folder of a Yaver-verified user-space release, or None."""
 try:
  from ..agent.external_sources import install_root
  rel=path.relative_to(install_root().resolve()).parts
 except (ValueError,OSError,ImportError):return None
 if len(rel)<3:return None
 tree=install_root().resolve()/rel[0]/rel[1]
 return tree if (tree/'.yaver-release.json').is_file() else None

def _same_executable(exe_path,program_path):
 exe_resolved=Path(exe_path).resolve();prog_resolved=Path(program_path).resolve()
 if exe_resolved==prog_resolved:return True
 # A release launcher (AppImage AppRun, wrapper script) execs the real program from the same verified release tree.
 tree=_release_tree(prog_resolved)
 if tree is not None and exe_resolved.is_relative_to(tree):return True
 try:
  info=prog_resolved.stat()
  if not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_size>65536:return False
  raw=prog_resolved.read_bytes()
  if not raw.startswith(b'#!'):return False
  text=raw.decode('utf-8','ignore')
  en=exe_resolved.name.casefold();pn=prog_resolved.name.casefold()
  return en==pn or en.startswith(pn+'-') or str(exe_resolved) in text
 except OSError:return False

def application_process(process,program):
 """Match a window PID or its same-user application ancestor (e.g. Steam UI)."""
 import psutil
 current=process;seen=set()
 for _ in range(12):
  if current is None:return False
  try:
   if current.pid in seen or current.uids().real!=os.getuid():return False
   seen.add(current.pid)
   if _same_executable(current.exe(),program):return True
   current=current.parent()
  except (psutil.Error,OSError,TypeError,ValueError):return False
 return False

class KdeWindowBridge:
 """Wayland window discovery, focus verification and normal close via org.kde.taskmanager.TasksModel."""
 def __init__(self,model=None,process=None):
  self._model=model;self._engine=None;self._roles={};self._load_failed=False
  if process is None:
   import psutil
   process=psutil.Process
  self.process=process
 def _wait(self,ms=25):
  from PySide6.QtCore import QEventLoop,QTimer
  loop=QEventLoop();QTimer.singleShot(ms,loop.quit);loop.exec()
 def _ensure_model(self):
  from PySide6.QtCore import QCoreApplication,QThread
  app=QCoreApplication.instance()
  if app is not None and QThread.currentThread()!=app.thread():return None
  if self._model is not None:
   if not self._roles and hasattr(self._model,'roleNames'):
    self._roles={bytes(v).decode():int(k) for k,v in self._model.roleNames().items()}
   return self._model
  if self._load_failed:return None
  if os.environ.get('QT_QPA_PLATFORM') in ('offscreen','minimal'):return None
  from PySide6.QtGui import QGuiApplication
  if not isinstance(QGuiApplication.instance(),QGuiApplication):return None
  qml_dir=Path('/usr/lib/qt6/qml')
  if not (qml_dir/'org/kde/taskmanager').is_dir():self._load_failed=True;return None
  os.environ.setdefault('QML_IMPORT_PATH',str(qml_dir))
  from PySide6.QtQml import QQmlApplicationEngine
  import time
  self._engine=QQmlApplicationEngine();self._engine.addImportPath(str(qml_dir))
  self._engine.loadData(b'import QtQuick\nimport org.kde.taskmanager as TM\nTM.TasksModel { groupMode: TM.TasksModel.GroupDisabled }')
  if not self._engine.rootObjects():self._load_failed=True;return None
  self._model=self._engine.rootObjects()[0]
  self._roles={bytes(v).decode():int(k) for k,v in self._model.roleNames().items()}
  deadline=time.monotonic()+0.4
  while self._model.rowCount()==0 and time.monotonic()<deadline:self._wait(20)
  return self._model
 def _rows(self):
  m=self._ensure_model()
  if m is None:return []
  from PySide6.QtCore import QCoreApplication
  QCoreApplication.processEvents()
  rows=[]
  for i in range(m.rowCount()):
   idx=m.index(i,0)
   if not m.data(idx,self._roles.get('IsWindow',-1)):continue
   win_ids=list(m.data(idx,self._roles.get('WinIdList',-1)) or [])
   rows.append({
    'index':idx,
    'app_id':str(m.data(idx,self._roles.get('AppId',-1)) or ''),
    'storage_id':str(m.data(idx,self._roles.get('StorageId',-1)) or ''),
    'app_name':str(m.data(idx,self._roles.get('AppName',-1)) or ''),
    'pid':int(m.data(idx,self._roles.get('AppPid',-1)) or 0),
    'window':str(win_ids[0]) if win_ids else '',
    'active':bool(m.data(idx,self._roles.get('IsActive',-1))),
    'closable':bool(m.data(idx,self._roles.get('IsClosable',-1))),
   })
  return rows
 def _matches(self,target_id):
  if not isinstance(target_id,str) or not target_id.strip():return []
  norm=normalize_name(target_id.removesuffix('.desktop'))
  raw=target_id.casefold().removesuffix('.desktop')
  matched=[]
  for row in self._rows():
   candidates=[row['storage_id'],row['app_id'],row['app_name']]
   if row['pid']>0:
    try:candidates.append(Path(self.process(row['pid']).exe()).name)
    except Exception:pass
   norms={normalize_name(c.removesuffix('.desktop')) for c in candidates if c}
   raws={c.casefold().removesuffix('.desktop') for c in candidates if c}
   if norm in norms or raw in raws:matched.append(row)
  return matched
 def activate_pid(self,pid):
  import time
  m=self._ensure_model()
  if m is None:return False
  for row in self._rows():
   if row['pid']==pid:
    if row['active']:return True
    m.requestActivate(row['index'])
    deadline=time.monotonic()+0.4
    while time.monotonic()<deadline:
     self._wait(20)
     if any(r['pid']==pid and r['active'] for r in self._rows()):return True
    return False
  return False
 def focus(self,target_id):
  import time
  m=self._ensure_model()
  if m is None:return False
  matches=self._matches(target_id)
  if len(matches)!=1:return False
  if matches[0]['active']:return True
  m.requestActivate(matches[0]['index'])
  deadline=time.monotonic()+0.5
  while time.monotonic()<deadline:
   self._wait(25)
   current=self._matches(target_id)
   if len(current)==1 and current[0]['active']:return True
  return False
 def proof(self,target_id):
  matches=self._matches(target_id)
  if not matches:raise PolicyError('Bu uygulamaya ait açık bir Wayland penceresi bulunamadı.')
  if len(matches)>1:raise PolicyError('Uygulamanın birden fazla açık penceresi var; yanlış pencereyi kapatmamak için işlem durduruldu.')
  row=matches[0]
  if not row['closable'] or not row['window'] or row['pid']<=0:raise PolicyError('Doğru uygulama penceresi doğrulanamadı; kapatma yapılmadı.')
  started=self.process(row['pid']).create_time()
  return {'app_id':target_id,'window':row['window'],'pid':row['pid'],'started':started,'revision':f"{row['window']}:{row['pid']}"}
 def request_close(self,window_id):
  m=self._ensure_model()
  if m is None:raise PolicyError('Wayland pencere modeli hazır değil.')
  found=[r for r in self._rows() if r['window']==window_id]
  if len(found)!=1:raise PolicyError('Kapatılacak pencere artık mevcut değil.')
  m.requestClose(found[0]['index'])
 def is_closed(self,proof):
  import time
  window_id=proof.get('window','') if isinstance(proof,dict) else ''
  if not window_id:return False
  deadline=time.monotonic()+1.5
  while time.monotonic()<deadline:
   if not any(r['window']==window_id for r in self._rows()):return True
   self._wait(50)
  return not any(r['window']==window_id for r in self._rows())
 def close(self):
  if self._engine is not None:
   from shiboken6 import delete
   delete(self._engine);self._engine=None;self._model=None

class WindowControl:
 """Uses the existing permission session and a trusted window adapter, never kill()."""
 def __init__(self,portal=None,bridge=None,process=None):
  self.portal=portal;self.bridge=bridge
  if process is None:
   import psutil
   process=psutil.Process
  self.process=process
 @property
 def available(self):return self.portal is not None and self.bridge is not None
 def snapshot(self,target):
  if not self.available:raise PolicyError('Wayland penceresini doğrulayacak izinli kontrol köprüsü hazır değil; uygulama kapatılmadı.')
  was_foreground=foreground_session()
  try:
   if isinstance(self.bridge,KdeWindowBridge) and not getattr(self.portal,'active',True):
    if not was_foreground or not self.bridge.focus(target['id']):
     raise PolicyError('Etkin masaüstü oturumu veya doğru pencere odağı doğrulanamadı; kapatma yapılmadı.')
   else:
    self.portal._guard(target['id'])
   proof=self.bridge.proof(target['id'])
  except PolicyError:raise
  except Exception:raise PolicyError('Pencere izni veya odak durumu okunamadı; kapatma yapılmadı.') from None
  finally:
   if was_foreground and isinstance(self.bridge,KdeWindowBridge):
    try:self.bridge.activate_pid(os.getpid())
    except Exception:pass
  if not isinstance(proof,dict) or not all(proof.get(k) for k in ('window','pid','started','revision')) or proof.get('app_id')!=target['id']:raise PolicyError('Doğru uygulama penceresi doğrulanamadı; kapatma yapılmadı.')
  try:
   p=self.process(proof['pid'])
   if p.uids().real!=os.getuid() or p.create_time()!=proof['started'] or not _same_executable(p.exe(),target['program']):raise PolicyError('Pencere/süreç kimliği eşleşmiyor; kapatma yapılmadı.')
  except PolicyError:raise
  except Exception:raise PolicyError('Pencerenin süreç kimliği okunamadı; kapatma yapılmadı.') from None
  return proof
 def close(self,target):
  current=self.snapshot(target)
  if current!=target.get('window_proof'):raise PolicyError('Onaylanan pencere veya süreç değişti; yeniden onay gerekli.')
  try:
   self.bridge.request_close(current['window']);closed=self.bridge.is_closed(current) is True
  except Exception:raise PolicyError('Kapatma sonucu doğrulanamadı; otomatik tekrar yapılmadı.') from None
  return target['name']+' kapatıldı.' if closed else 'Kapatma isteği gönderildi; pencerenin kapandığı henüz doğrulanmadı.'

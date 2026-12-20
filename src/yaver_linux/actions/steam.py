"""Bounded local Steam metadata. No login data, install, download or process killing."""
import hashlib,json,os,re,stat
import unicodedata
from pathlib import Path
from ..security import PolicyError

class NotInstalled(PolicyError):pass

def readable_file(path):
 try:return stat.S_ISREG(path.stat().st_mode)
 except FileNotFoundError:return False

def vdf(path):
 if path.stat().st_size>524288:raise PolicyError('Steam metaverisi boyut sınırını aştı.')
 text=path.read_text(encoding='utf-8-sig');tokens=[];position=0
 lexer=re.compile(r'\s+|//[^\n]*|"(?:[^"\\]|\\.)*"|[{}]')
 while position<len(text):
  match=lexer.match(text,position)
  if not match:raise PolicyError('Steam metaverisinde geçersiz içerik var.')
  token=match[0];position=match.end()
  if not token.isspace() and not token.startswith('//'):tokens.append(token)
 if len(tokens)>30000:raise PolicyError('Steam metaverisi çok karmaşık.')
 index=0
 def mapping(depth=0):
  nonlocal index
  if depth>8:raise PolicyError('Steam metaverisi çok iç içe.')
  result={}
  while index<len(tokens):
   key=tokens[index];index+=1
   if key=='}':
    if depth==0:raise PolicyError('Steam metaverisi parantezleri geçersiz.')
    return result
   if not key.startswith('"') or index>=len(tokens):raise PolicyError('Steam metaverisi geçersiz.')
   key=json.loads(key);value=tokens[index];index+=1
   if key in result:raise PolicyError('Steam metaverisi yinelenen alan içeriyor.')
   result[key]=mapping(depth+1) if value=='{' else json.loads(value)
  if depth:raise PolicyError('Steam metaverisi eksik.')
  return result
 return mapping()

def game_name(value):
 value=unicodedata.normalize('NFKC',value).translate(str.maketrans({'I':'ı','İ':'i'})).casefold().replace('ı','i')
 value=unicodedata.normalize('NFKD',value)
 return ' '.join(re.sub(r'[^a-z0-9]+','',part) for part in value.split()).strip()

def game_intent(text):
 value=re.sub(r'^yaver[, ]+','',text.strip().replace('İ','i').casefold().replace('i\u0307','i').replace('’',"'").strip(' .?!'))
 if re.search(r'[;&|<>`$\n\r]',value) or re.match(r'^\d+[.)]\s',value):return None
 match=re.fullmatch(r"(?:steam\s+(?:üzerinden|ile)|steam'den)?\s*(\d{1,10})(?:'?(?:yi|yı|yu|yü|i|ı|u|ü))?\s*(?:numaralı\s+oyunu|appid(?:\s+numaralı\s+oyunu)?)?\s+(?:aç|başlat|çalıştır|açabilir\s+misin|açar\s+mısın|başlatır\s+mısın|çalıştırır\s+mısın)(?:\s+lütfen)?",value)
 if match:return ('steam.play',{'game':match[1]})
 match=re.fullmatch(r"(?:steam\s+(?:üzerinden|ile)\s+|steam'den\s+)?(.+?)(?:'(?:yi|yı|yu|yü|ni|nı|nu|nü|i|ı|u|ü))?\s+(?:oyununu\s+)?(?:aç|başlat|çalıştır|açabilir\s+misin|açar\s+mısın|başlatır\s+mısın|çalıştırır\s+mısın)(?:\s+lütfen)?",value)
 if match:
  name=match[1].strip();normalized=game_name(name)
  if normalized.replace(' ','') in ('cs2','counterstrike2','counterstrikeglobaloffensive','csgo'):return ('steam.play',{'game':'730'})
  if value.startswith(('steam üzerinden ','steam ile ',"steam'den ")) or ' oyununu ' in value:return ('steam.play',{'game':name})
 return None

class SteamLibrary:
 def __init__(self,roots=None):
  self.roots=[Path(p) for p in roots] if roots is not None else [Path.home()/'.local/share/Steam',Path.home()/'.steam/steam',Path.home()/'.steam/root',Path.home()/'.var/app/com.valvesoftware.Steam/.local/share/Steam',Path.home()/'.var/app/com.valvesoftware.Steam/.steam/steam']
  self.checked=[];self.problems=[]
 def libraries(self):
  libraries=[];self.problems=[]
  for root in self.roots:
   libraries.append(root.resolve())
   for config in (root/'steamapps/libraryfolders.vdf',root/'config/libraryfolders.vdf'):
    try:
     if not readable_file(config):continue
     entries=vdf(config).get('libraryfolders',{})
     if not isinstance(entries,dict):raise PolicyError('Steam kütüphane kaydı geçersiz.')
     for key,value in entries.items():
      if key.isdigit():
       path=value.get('path') if isinstance(value,dict) else value
       if isinstance(path,str) and Path(path).is_absolute() and '..' not in Path(path).parts:libraries.append(Path(path).resolve())
       if len(libraries)>128:raise PolicyError('Steam kütüphane sayısı sınırı aşıldı.')
    except (OSError,ValueError,TypeError):self.problems.append(str(config))
  self.checked=list(dict.fromkeys(libraries))[:128]
  return self.checked
 def discover(self):
  games=[]
  for root in self.libraries():
   try:manifests=sorted((root/'steamapps').glob('appmanifest_*.acf'))[:4096]
   except OSError:self.problems.append(str(root));continue
   for manifest in manifests:
    try:
     appid=manifest.stem.removeprefix('appmanifest_')
     if not re.fullmatch(r'[1-9][0-9]{0,9}',appid) or manifest.is_symlink():raise PolicyError('Oyun kimliği geçersiz.')
     metadata=manifest.stat()
     if metadata.st_uid not in (0,os.getuid()) or metadata.st_mode&0o022:raise PolicyError('Steam kaydının güvenli sahipliği doğrulanamadı.')
     data=vdf(manifest).get('AppState',{});directory=data.get('installdir','')
     if data.get('appid')!=appid or not isinstance(directory,str) or not directory or any(c in directory for c in '/\\') or directory in ('.','..'):raise PolicyError('Oyun hedefi doğrulanamadı.')
     if data.get('StateFlags')!='4':raise PolicyError('Oyun tam kurulu ve hazır değil.')
     common=(root/'steamapps/common').resolve();install=common/directory
     if install.is_symlink() or not install.is_dir() or not install.resolve().is_relative_to(common) or not any(install.iterdir()):raise PolicyError('Oyun dosyaları bulunamadı.')
     executable=install/'game/bin/linuxsteamrt64/cs2' if appid=='730' else None
     if executable is not None and (not readable_file(executable) or not os.access(executable,os.X_OK) or not executable.resolve().is_relative_to(install.resolve())):raise PolicyError('CS2 oyun dosyası doğrulanamadı.')
     name=data.get('name') or ('Counter-Strike 2' if appid=='730' else directory)
     if not isinstance(name,str) or len(name)>200 or any(ord(c)<32 for c in name):raise PolicyError('Oyun adı geçersiz.')
     info=install.stat();identity=(install.resolve(),info.st_dev,info.st_ino)
     if executable:
      exe_info=executable.stat();identity+=((exe_info.st_dev,exe_info.st_ino,exe_info.st_size,exe_info.st_mtime_ns),)
     size=str(data.get('SizeOnDisk') or '')
     fingerprint=hashlib.sha256(manifest.read_bytes()+str(identity).encode()).hexdigest()
     games.append({'appid':appid,'name':name,'library':str(root),'directory':str(install.resolve()),'executable':str(executable.resolve()) if executable else '', 'fingerprint':fingerprint,'size_bytes':int(size) if size.isdigit() and len(size)<16 else 0})
    except (OSError,ValueError,TypeError,AttributeError):self.problems.append(str(manifest))
  return games
 def matches(self,query):
  from .desktop import query_forms
  forms={game_name(form) for form in query_forms(query)}
  forms.add(game_name(query))
  if any(f.replace(' ','') in ('cs2','counterstrike2','counterstrikeglobaloffensive','csgo') for f in forms):forms.add('730')
  return [game for game in self.discover() if game['appid'] in forms or game_name(game['name']) in forms]
 def resolve(self,query):
  games=self.matches(query)
  if not games:
   checked=', '.join(str(path).replace(str(Path.home()),'~',1) for path in self.checked)
   raise NotInstalled(f'{query} kurulu ve hazır bulunamadı. Kontrol edilen Steam kütüphaneleri: {checked}. '+('Bazı kütüphane kayıtları okunamadı veya hazır değildi. ' if self.problems else '')+'Kurulum/indirme yapılmadı.')
  if len(games)>1:raise PolicyError('Aynı ad veya kimlikte birden fazla oyun var; kütüphanesiyle birlikte seçim gerekli.')
  return games[0]
 def verify(self,game):
  matches=[row for row in self.discover() if row['appid']==game['appid'] and row['library']==game['library']]
  if len(matches)!=1 or matches[0]!=game:raise PolicyError('Oyun dosyaları veya Steam kaydı değişti; yeniden iste.')
  return matches[0]
 def installed(self):
  try:return self.resolve('730')
  except NotInstalled:
   if self.problems:raise PolicyError('CS2 kurulumunu doğrulayamadım; Steam kaydı okunamadı veya oyun hazır değil. İndirme yapılmadı.') from None
   raise
 def installation_status(self):
  try:self.installed();return 'CS2 (Steam AppID 730) bu bilgisayarda kurulu ve yerel oyun dosyası doğrulandı.'
  except NotInstalled:return 'CS2 (Steam AppID 730) kontrol edilen yerel Steam kütüphanelerinde kurulu bulunamadı.'
  except (OSError,ValueError,KeyError,TypeError):return 'CS2 kurulumunu doğrulayamadım; Steam kütüphane kaydı veya oyun dosyaları okunamadı ya da hazır değil. İndirme yapılmadı.'
 def running(self,metadata=None):
  import psutil
  metadata=metadata or self.installed();matches=[]
  for process in psutil.process_iter(['pid','uids','exe','create_time']):
   try:
    data=process.info
    executable=data.get('exe')
    owned=bool(executable and (executable==metadata['executable'] or metadata.get('directory') and Path(executable).is_relative_to(metadata['directory'])))
    if data['uids'].real==os.getuid() and owned:matches.append({'pid':data['pid'],'started':data['create_time']})
   except (psutil.Error,AttributeError):continue
  return matches

def launch_args(action,params):
 if action=='browser.youtube':return ['https://www.youtube.com/']
 if action=='browser.open':return [params['site']]
 if action=='steam.start':return ['-applaunch','730']
 if action=='steam.play':
  appid=params['game']
  if not re.fullmatch(r'[1-9][0-9]{0,9}',appid):raise PolicyError('Steam AppID doğrulanamadı.')
  return ['-applaunch',appid]
 if action=='steam.library':return ['steam://nav/games']
 if action=='steam.close':return ['-shutdown']
 if action=='path.open':return [params['path']]
 return []

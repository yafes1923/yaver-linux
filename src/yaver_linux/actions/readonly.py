"""Local-only inventory and bounded, fixed-argv readers. No package database refresh."""
import os,selectors,stat,subprocess,time
from pathlib import Path
from ..diagnostics import sanitize
from ..security import PolicyError,require_normal_user
from ..system_info import software_info
from .catalog import parameters,command,CATALOG

def capabilities():
 info=software_info(which=lambda name:str(Path('/usr/bin')/name) if (Path('/usr/bin')/name).is_file() else None)
 info['tools']={name:(Path('/usr/bin')/name).is_file() for name in ('pacman','flatpak','yay','paru','systemctl','snapper','btrfs','limine')}
 try:
  import psutil
  info['btrfs_mounts']=[m.mountpoint for m in psutil.disk_partitions(all=True) if m.fstype=='btrfs'][:12]
 except OSError:info['btrfs_mounts']=[]
 info['limine_files']=any(Path(p).is_file() for p in ('/boot/limine.conf','/boot/limine/limine.conf','/etc/limine.conf'))
 return info


def recent_graphics_faults(runner):
 """Count readable compositor allocation failures without inferring a cause."""
 try:
  code, output = runner(['/usr/bin/journalctl', '--user', '-b', '--no-pager', '-q', '-n', '30',
                         '--output=cat', '--grep=Failed to allocate a graphics buffer|swapchain.*(fail|error)'],
                        timeout=2, limit=12_000)
  if code == 0:
   return sum(1 for line in output.splitlines() if line.strip())
 except (ValueError, OSError):
  pass
 return None

def run_argv(argv,timeout=8,limit=65536,trusted_owner=0):
 binary=Path(argv[0])
 if not binary.is_file():raise PolicyError('Gerekli sistem aracı bulunamadı: '+binary.name+'. Kurulum yapılmadı.')
 info=binary.stat()
 if not binary.is_absolute() or binary.parent!=Path('/usr/bin') or info.st_uid!=trusted_owner or info.st_mode&0o022:
  raise PolicyError('İzinli sistem programı doğrulanamadı.')
 env={k:os.environ[k] for k in ('HOME','XDG_RUNTIME_DIR','DBUS_SESSION_BUS_ADDRESS','XDG_DATA_HOME') if k in os.environ}
 env.update(PATH='/usr/bin:/bin',LC_ALL='C.UTF-8',SYSTEMD_PAGER='',PAGER='cat')
 process=subprocess.Popen(argv,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,env=env,cwd='/',shell=False)
 data=bytearray();deadline=time.monotonic()+timeout;selector=selectors.DefaultSelector()
 try:
  selector.register(process.stdout,selectors.EVENT_READ)
  while True:
   remaining=deadline-time.monotonic()
   if remaining<=0:raise PolicyError('Salt okunur işlem zaman aşımına uğradı; süreç durduruldu.')
   ready=selector.select(min(.1,remaining))
   if ready:
    chunk=os.read(process.stdout.fileno(),8192)
    if not chunk:break
    data.extend(chunk)
    if len(data)>limit:raise PolicyError('İşlem çıktı sınırına ulaştı; süreç durduruldu.')
   elif process.poll() is not None:break
  code=process.wait(timeout=max(.01,deadline-time.monotonic()))
  return code,bytes(data).decode('utf-8',errors='replace')
 except subprocess.TimeoutExpired:raise PolicyError('İşlem zaman aşımına uğradı.') from None
 finally:
  selector.close()
  if process.poll() is None:process.kill();process.wait(timeout=2)
  process.stdout.close()

def execute(action,params,runner=run_argv,structured=False):
 require_normal_user()
 checked=parameters(action,params)
 if CATALOG[action][1]!=0:raise PolicyError('Bu işçi yalnız salt okunur katalog işlemlerini kabul eder.')
 if action in ('desktop.list','desktop.resolve'):
  from .desktop import DesktopRegistry
  registry=DesktopRegistry()
  if action=='desktop.resolve':
   matches,suggested=registry.match(checked['app'])
   if not matches or suggested:
    from .steam import SteamLibrary
    if SteamLibrary().matches(checked['app']):return execute('steam.resolve',{'game':checked['app']},runner,structured)
   try:
    return registry.resolution(checked['app'])
   except PolicyError as exc:
    return {'not_found':True,'query':checked['app'],'error':str(exc)}
  apps=[{'id':r['id'],'name':r['name'],'launchable':r['launchable'],'reason':r['reason']} for r in registry.discover() if not r['noDisplay']]
  text='Kurulu masaüstü uygulamaları ('+str(len(apps))+'):\n'+'\n'.join(r['name']+(' · '+r['reason'] if not r['launchable'] else '') for r in apps[:200])
  if len(apps)>200:text+='\nİlk 200 kayıt gösterildi; uygulama adıyla arayabilirsin.'
  return {'text':text,'applications':apps[:200],'spoken_text':str(len(apps))+' masaüstü uygulaması buldum; liste ekranda.'} if structured else text
 if action in ('steam.resolve','steam.games'):
  import json
  from .steam import SteamLibrary
  from .desktop import DesktopRegistry
  library=SteamLibrary()
  if action=='steam.games':
   games=library.discover()
   return 'Kurulu ve hazır Steam oyunları:\n'+'\n'.join(f"• {game['name']} (AppID {game['appid']})" for game in games) if games else 'Kontrol edilen Steam kütüphanelerinde kurulu ve hazır oyun bulunamadı.'
  games=library.matches(checked['game'])
  if not games:library.resolve(checked['game'])
  if len(games)>1 and len({game['appid'] for game in games})==1:raise PolicyError('Aynı AppID birden fazla kütüphanede kayıtlı. Steam hangi kopyayı kullanacağını doğrulamadığı için oyun başlatılmadı; Steam kütüphane kaydını kontrol et.')
  steam=json.loads(DesktopRegistry().resolve('steam'))
  if len(games)>1:return {'choices':[{'id':game['appid'],'label':f"{game['name']} · {game['appid']} · {game['library']}",'target':json.dumps(dict(steam,game=game),sort_keys=True)} for game in games[:20]],'game_choices':True}
  return {'target':json.dumps(dict(steam,game=games[0]),sort_keys=True)}
 if action=='system.local':
  from ..local_system import execute_local_query
  return execute_local_query(checked['aspect'])
 if action=='system.info':
  import json
  info=capabilities()
  from ..system_info import plasma_version
  info['plasmaVersion']=plasma_version()
  text='Yerel sistem bilgisi (ortam değişkenleri oturum bildirimi, önyükleyici işaretleri kesin etkinlik kanıtı değildir):\n'+json.dumps(info,ensure_ascii=False,indent=2)
  return {'text':text,'software':info} if structured else text
 if action=='disk.usage':
  from .disks import disk_report
  report=disk_report()
  return report if structured else report['text']
 if action=='hardware.metrics':
  import psutil
  from ..telemetry import TelemetryReader
  data=TelemetryReader().sample();gpu=data.get('gpu',{})
  cpu_pct=psutil.cpu_percent(interval=.1);vm=psutil.virtual_memory()
  du=psutil.disk_usage('/')
  value=gpu.get('usage')
  vram_u=round(gpu['vramUsed']/(1024**3),1) if isinstance(gpu.get('vramUsed'),(int,float)) else None
  vram_t=round(gpu['vramTotal']/(1024**3),1) if isinstance(gpu.get('vramTotal'),(int,float)) else None
  vram_txt=f' · VRAM {vram_u}/{vram_t} GiB' if vram_u is not None and vram_t is not None else ''
  lines=[
   f"CPU: {data.get('cpuName','CPU')} · %{cpu_pct:.1f}.",
   f"GPU: {gpu.get('name','GPU')} · " + (f'%{value:g}' if value is not None else 'Ölçülemiyor') + f"{vram_txt}.",
   f"RAM: %{vm.percent:.1f} ({vm.used/(1024**3):.1f}/{vm.total/(1024**3):.1f} GiB) · Disk (/): %{du.percent:.1f} ({du.free/(1024**3):.1f} GiB boş).",
  ]
  friendly=data.get('allTemperatures') or data.get('friendlyTemperatures',[])
  if friendly:
   lines += [f"{s['title']}: {s['value']} °C." for s in friendly]
  else:
   lines.append('Desteklenen sıcaklık sensörü ölçümü alınamadı.')
  fans=data.get('fans') or []
  if fans:
   for f in fans:
    fname=f"{f.get('name','fan')}/{f.get('label','fan')}"
    lines.append(f"Fan ({fname}): {int(f['value'])} RPM." if isinstance(f.get('value'),(int,float)) and f['value']>0 else f"Fan ({fname}): {f.get('status') or 'Ölçülemiyor'}.")
  else:
   lines.append('Fan sensörü: Okunabilir sensör bulunamadı.')
  return '\n'.join(lines)
 if action=='steam.installed':
  from .steam import SteamLibrary
  return SteamLibrary().installation_status()
 if action=='steam.status':
  from .steam import SteamLibrary
  library=SteamLibrary();processes=library.running()
  return 'CS2 süreci doğrulandı.' if processes else 'Hazır yerel CS2 bulundu; çalışan oyun süreci görülmedi.'
 if action=='system.metrics':
  import psutil
  return f'İşlemci %{psutil.cpu_percent(interval=.1):.1f}; RAM %{psutil.virtual_memory().percent:.1f}. Yerel ölçüm.'
 if action=='desktop.windows':
  import psutil
  from .desktop import DesktopRegistry
  by_bin={}
  try:
   for r in DesktopRegistry().discover():
    if r.get('program') and not r.get('noDisplay'):by_bin[Path(r['program']).name.casefold()]=r['name']
  except Exception:pass
  uid=os.getuid();app_groups={};procs=[]
  for proc in psutil.process_iter(['pid','name','exe','uids','cpu_percent','memory_percent']):
   try:
    info=proc.info
    if not info.get('uids') or info['uids'].real!=uid:continue
    exe_name=Path(info.get('exe') or info.get('name') or '').name.casefold()
    if not exe_name:continue
    mem=float(info.get('memory_percent') or 0.0)
    procs.append((mem,info['pid'],info.get('name') or exe_name))
    if exe_name in by_bin:
     aname=by_bin[exe_name]
     grp=app_groups.setdefault(aname,{'pid':info['pid'],'count':0,'mem':0.0})
     grp['pid']=min(grp['pid'],info['pid']);grp['count']+=1;grp['mem']+=mem
   except (psutil.Error,OSError,ValueError):continue
  apps=[f"{name} (PID {g['pid']}"+(f", {g['count']} süreç" if g['count']>1 else "")+f", RAM %{g['mem']:.1f})" for name,g in sorted(app_groups.items(),key=lambda x:x[1]['mem'],reverse=True)]
  procs.sort(reverse=True)
  top_procs=[f"{name} (PID {pid}, RAM %{mem:.1f})" for mem,pid,name in procs[:10]]
  lines=['Çalışan masaüstü uygulamaları ('+str(len(apps))+'): '+(', '.join(apps[:15]) if apps else 'Eşleşen masaüstü uygulaması görülmedi.')]
  if top_procs:lines.append('En çok bellek kullanan kullanıcı süreçleri:\n'+'\n'.join(top_procs))
  return '\n'.join(lines)
 if action=='aur.check':
  tools=capabilities().get('tools',{})
  helper='/usr/bin/paru' if tools.get('paru') else '/usr/bin/yay' if tools.get('yay') else None
  if not helper:return 'Sistemde paru veya yay AUR yardımcısı kurulu görünmüyor; AUR güncelleme kontrolü yapılamadı.'
  code,output=runner([helper,'-Qua'])
  if code==1 and not output.strip():return 'Kayıtlı yerel bilgide bekleyen AUR güncellemesi görünmüyor.'
  if code==0:return ('Bekleyen AUR güncellemeleri:\n'+sanitize(output)[:12000]) if output.strip() else 'Bekleyen AUR güncellemesi görünmüyor.'
  raise PolicyError('AUR kontrol aracı başarısız oldu (kod '+str(code)+').')
 if action=='pacman.log':
  log_path=Path('/var/log/pacman.log')
  if not log_path.is_file():return '/var/log/pacman.log dosyası bulunamadı.'
  try:
   with open(log_path,'rb') as fp:
    fp.seek(0,os.SEEK_END)
    size=fp.tell()
    fp.seek(max(0,size-65536))
    tail=fp.read().decode('utf-8',errors='replace').splitlines()
  except OSError:raise PolicyError('Pacman günlüğü okunamadı; izinleri kontrol et.') from None
  events=[line for line in tail if '[ALPM] ' in line and any(k in line for k in ('upgraded ','installed ','removed ','reinstalled '))][-15:]
  if not events:return 'Pacman günlüğünün son bölümünde paket kurulum/güncelleme/kaldırma kaydı görülmedi.'
  return 'Son paket işlemleri (/var/log/pacman.log):\n'+sanitize('\n'.join(events))[:12000]
 if action=='services.failed':
  code,output=runner(command(action,checked))
  cleaned=sanitize(output).strip()
  if code==0 and (not cleaned or '0 loaded units listed' in cleaned):
   return 'Sistemde başarısız (failed) durumda systemd servisi görünmüyor.'
  if code==0:return 'Başarısız (failed) systemd servisleri:\n'+cleaned[:12000]
  raise PolicyError('Servis durumu okunamadı (kod '+str(code)+').')
 if action=='kernel.errors':
  code,output=runner(command(action,checked))
  if code!=0:raise PolicyError('Sistem günlüğü (journalctl) okunamadı (kod '+str(code)+').')
  lines=[line for line in sanitize(output).splitlines() if line.strip() and not line.startswith('-- No entries --')]
  if not lines:return 'Mevcut açılışta (boot) hata düzeyinde (err) kernel veya sistem günlüğü kaydı görülmedi.'
  gpu_kernel=[l for l in lines if any(k in l.casefold() for k in ('kernel','drm','amdgpu','nvidia','i915','radeon','kwin','wayland','gpu','nvme','btrfs'))]
  summary=f"Mevcut açılışta {len(lines)} hata satırı bulundu (GPU/kernel/depolama ilişkili: {len(gpu_kernel)}).\n"
  sample=gpu_kernel[-15:] if gpu_kernel else lines[-15:]
  return summary+'\n'.join(sample)[:12000]
 if action=='network.check':
  import psutil
  active_if=[];addrs=psutil.net_if_addrs();stats=psutil.net_if_stats()
  for iface,st in stats.items():
   if iface=='lo' or not st.isup:continue
   ips=[a.address for a in addrs.get(iface,[]) if getattr(a.family,'name','') in ('AF_INET','AF_INET6') and not a.address.startswith('fe80:')]
   active_if.append(f"{iface} (açık, IP: {', '.join(ips[:2]) if ips else 'yok'})")
  route_info='Varsayılan ağ geçidi bulunamadı.'
  try:
   code,out=runner(['/usr/bin/ip','route','show','default'])
   if code==0 and out.strip():route_info='Varsayılan rota: '+sanitize(out.strip().splitlines()[0])
  except Exception:pass
  dns_ok=Path('/etc/resolv.conf').is_file() and bool(Path('/etc/resolv.conf').read_text(errors='ignore').strip())
  status='Ağ arayüzü ve varsayılan geçit hazır.' if active_if and 'default' in route_info else 'Aktif ağ bağlantısı veya varsayılan geçit eksik görünüyor.'
  return f"{status}\nAktif arayüzler: {', '.join(active_if) if active_if else 'Yok'}\n{route_info}\nDNS yapılandırması (/etc/resolv.conf): {'Mevcut' if dns_ok else 'Eksik'}"
 if action=='files.large':
  home=Path.home().resolve();items=[];scanned=0
  for root_dir,dirs,files in os.walk(home,followlinks=False):
   dirs[:]=[d for d in dirs if not d.startswith('.')]
   for fname in files:
    if fname.startswith('.'):continue
    scanned+=1
    if scanned>4000:break
    fpath=Path(root_dir)/fname
    try:
     if fpath.is_symlink():continue
     st=fpath.stat()
     if stat.S_ISREG(st.st_mode):
      rel=str(fpath.relative_to(home))
      items.append((st.st_size,rel))
    except OSError:continue
   if scanned>4000:break
  items.sort(reverse=True)
  if not items:return 'Ev dizininde analiz edilecek görünür dosya bulunamadı.'
  top=[f"~/{rel} · {sz/(1024*1024):.1f} MiB" for sz,rel in items[:10]]
  return f"Ev dizinindeki en büyük dosyalar ({scanned} dosya tarandı):\n"+'\n'.join(top)
 if action=='system.slowness.compare':
  import json,psutil
  from ..telemetry import TelemetryReader
  reader=TelemetryReader();samples=[]
  for _ in range(3):
   cpu=psutil.cpu_percent(interval=1.0);tele=reader.sample()
   temperatures=[sensor['value'] for sensor in tele.get('friendlyTemperatures',[]) if isinstance(sensor.get('value'),(int,float))]
   samples.append({'cpu':cpu,'ram':psutil.virtual_memory().percent,'gpu':(tele.get('gpu') or {}).get('usage'),'temperature':max(temperatures) if temperatures else None})
  gpu=[sample['gpu'] for sample in samples if sample['gpu'] is not None];temperatures=[sample['temperature'] for sample in samples if sample['temperature'] is not None]
  text=(f"Yaklaşık 3 saniyelik ölçüm:\n• İşlemci: ortalama %{sum(s['cpu'] for s in samples)/3:.0f}, en yüksek %{max(s['cpu'] for s in samples):.0f}\n"
        f"• RAM: %{samples[0]['ram']:.0f} → %{samples[-1]['ram']:.0f}\n• Ekran kartı: "+(f"ortalama %{sum(gpu)/len(gpu):.0f}" if gpu else 'Ölçülemiyor')+
        '\n• Sıcaklık: '+(f"en yüksek {max(temperatures):.0f}°C" if temperatures else 'Ölçülemiyor')+
        '\n\nBu kısa ölçüm aralığı sürekli kasmanın nedenini tek başına kanıtlamaz. Kasma hangi uygulamada oluyor?')
  return {'text':text,'details':json.dumps(samples,ensure_ascii=False,indent=2)} if structured else text
 if action in ('system.slowness','system.slowness.details'):
  import json,psutil
  from ..telemetry import TelemetryReader
  cpu=psutil.cpu_percent(interval=.1);vm=psutil.virtual_memory();sw=psutil.swap_memory();du=psutil.disk_usage('/')
  try:load1,load5,_=os.getloadavg()
  except OSError:load1=load5=0.0
  tele=TelemetryReader().sample()
  gpu_data=tele.get('gpu') or {}
  gpu_usage=gpu_data.get('usage')
  gpu_name=gpu_data.get('name') or 'GPU'
  temps=[s['value'] for s in tele.get('friendlyTemperatures',[]) if isinstance(s.get('value'),(int,float))]
  max_temp=max(temps) if temps else None
  fans=tele.get('fans') or []
  fan_val=next((fan['value'] for fan in fans if isinstance(fan.get('value'),(int,float))),None)
  failed_services=None
  try:
   code,output=runner(['/usr/bin/systemctl','--system','--no-pager','--plain','--failed','--type=service','--no-legend'],timeout=2)
   if code==0:
    failed_services=[]
    for line in output.splitlines():
     parts=line.split()
     if parts and parts[0].endswith('.service'):failed_services.append(parts[0])
  except (ValueError,OSError):pass
  journal_err_count=None
  try:
   code,output=runner(['/usr/bin/journalctl','-b','-p','err','-n','30','--no-pager','-q','-o','json','--output-fields=__CURSOR'],timeout=2)
   if code==0:
    entries=[json.loads(line) for line in output.splitlines() if line.strip()]
    if all(isinstance(entry,dict) and '__CURSOR' in entry for entry in entries):journal_err_count=len(entries)
  except (ValueError,OSError):pass
  uid=os.getuid();top=[]
  for p in psutil.process_iter(['pid','name','uids','cpu_percent','memory_percent']):
   try:
    inf=p.info
    if inf.get('uids') and inf['uids'].real==uid:
     top.append((float(inf.get('memory_percent') or 0.0)+float(inf.get('cpu_percent') or 0.0),inf['pid'],inf.get('name') or '?',float(inf.get('cpu_percent') or 0.0),float(inf.get('memory_percent') or 0.0)))
   except (psutil.Error,OSError):continue
  top.sort(reverse=True)
  reasons=[];advice=[]
  if cpu>=80.0:reasons.append(f'Yüksek işlemci kullanımı (%{cpu:.1f})');advice.append('En çok CPU tüketen kullanıcı süreçlerini kontrol et.')
  if vm.percent>=85.0:reasons.append(f'Yüksek RAM doluluğu (%{vm.percent:.1f})');advice.append('Açık tarayıcı sekmelerini veya yüksek bellek kullanan uygulamaları kapatmayı değerlendir.')
  if sw.percent>=50.0 and sw.used>512*1024*1024:reasons.append(f'Yoğun takas alanı (swap) kullanımı (%{sw.percent:.1f})');advice.append('Swap baskısı disk gecikmesine yol açabilir.')
  if du.percent>=90.0:reasons.append(f'Kök dosya sistemi doluluğu yüksek (%{du.percent:.1f})');advice.append('Büyük dosyaları ve paket önbelleğini incele.')
  if gpu_usage is not None and gpu_usage>=90.0:reasons.append(f'Yüksek GPU kullanımı (%{gpu_usage:.1f})');advice.append('Grafik veya 3D render işlemlerini kontrol et.')
  if max_temp is not None and max_temp>=85.0:reasons.append(f'Yüksek sıcaklık ({max_temp:.0f} °C — termal kısıtlama riski)');advice.append('Soğutma ve fan durumunu kontrol et.')
  summary='Belirgin darboğaz belirtileri: '+'; '.join(reasons)+'.' if reasons else 'Alınabilen anlık donanım ölçümlerinde kritik bir darboğaz görülmedi.'
  if failed_services:advice.append('Başarısız servislerin günlüklerini incele; bu kayıtlar tek başına yavaşlığın nedenini kanıtlamaz.')
  gpu_str=f"%{gpu_usage:.1f}" if gpu_usage is not None else "Ölçülemiyor"
  temp_str=f"Maks {max_temp:.0f} °C" if max_temp is not None else "Desteklenen sensör ölçümü alınamadı"
  fan_str=f"{fan_val} RPM" if fan_val is not None else "Ölçülemiyor"
  err_str='Servis durumu ölçülemiyor' if failed_services is None else (f"{len(failed_services)} hatalı servis ({', '.join(failed_services[:3])})" if failed_services else "Başarısız servis yok")
  err_str+=(f", bu açılışta erişilebilen son en fazla 30 hata kaydı: {journal_err_count}" if journal_err_count is not None else ", sistem hata günlüğü okunamadı")
  metrics_lines=[
   f"• Ölçümler: CPU %{cpu:.1f} (1dk / 5dk yük ortalaması: {load1:.2f} / {load5:.2f})",
   f"• GPU: {gpu_str} ({gpu_name[:40]})",
   f"• RAM: %{vm.percent:.1f} ({vm.used/(1024**3):.1f} / {vm.total/(1024**3):.1f} GiB)",
   f"• Swap: %{sw.percent:.1f} ({sw.used/(1024**2):.0f} MiB kullanılıyor)",
   f"• Disk (/): %{du.percent:.1f} ({du.free/(1024**3):.1f} GiB boş)",
   f"• Sıcaklık: {temp_str} | Fan: {fan_str}",
   f"• Sistem Hataları: {err_str}",
  ]
  unmeasured=[]
  if gpu_usage is None:unmeasured.append('GPU kullanımı')
  if max_temp is None:unmeasured.append('Sıcaklık sensörleri')
  if fan_val is None:unmeasured.append('Fan hızı')
  if failed_services is None:unmeasured.append('Servis durumu')
  if journal_err_count is None:unmeasured.append('Sistem hata günlüğü')
  proc_lines=[f"  - {name} (PID {pid}): CPU %{c:.1f}, RAM %{m:.1f}" for _,pid,name,c,m in top[:5]]
  rec_line='\nÖneri: '+' '.join(advice) if advice else '\nÖneri: Bu kısa ölçüm geçici takılmaların nedenini dışlamaz. "Kernel ve GPU hatalarını araştır" komutuyla sürücü günlüklerini inceleyebilirsin.'
  unm_line=f"\nNot (Ölçülemeyen alanlar): {', '.join(unmeasured)}." if unmeasured else ""
  details=(summary+'\nGerçek Sistem Ölçümleri:\n'+'\n'.join(metrics_lines)+
          ('\n\nEn çok kaynak tüketen süreçler:\n'+'\n'.join(proc_lines) if proc_lines else '')+
          unm_line+rec_line)
  if action=='system.slowness.details':
   try:
    code,logs=runner(['/usr/bin/journalctl','-b','-p','err','-n','8','--no-pager','-q','--no-full'],timeout=2)
    if code==0 and logs.strip():details+='\n\nSon hata kayıtları:\n'+sanitize(logs)[:8000]
   except (ValueError,OSError):pass
   return details
  title='Anlık ölçümlerde dikkat gerektiren belirtiler var.' if reasons else 'Anlık ölçümlerde belirgin bir darboğaz görünmüyor.'
  def usage(label,value,threshold):
   return f'• {label}: '+('Ölçülemiyor' if value is None else f'%{value:.0f} — '+('Yüksek' if value>=threshold else 'Normal'))
  short=[title,'', *(['; '.join(reasons)+'.',''] if reasons else []),
         usage('İşlemci',cpu,80),usage('Ekran kartı',gpu_usage,90),usage('RAM',vm.percent,85),
         f'• Disk: %{du.percent:.0f} dolu — '+('Alan azalıyor' if du.percent>=90 else 'Yeterli alan var'),
         '• Sıcaklık: '+('Ölçülemiyor' if max_temp is None else f'{max_temp:.0f}°C — '+('Yüksek' if max_temp>=85 else 'Normal'))]
  if failed_services:short+=['',f'{len(failed_services)} servis hatası tespit edildi. Kasma ile ilişkisi henüz doğrulanmadı.']
  elif failed_services is None:short+=['','Servis durumu okunamadı.']
  if journal_err_count:
   short+=['',f'Bu açılıştaki erişilebilen son hata kayıtları: {journal_err_count} (en fazla 30 kayıt). Kasma ile bağlantısı incelenebilir.']
  elif journal_err_count is None:short+=['','Sistem hata günlüğü okunamadı.']
  graphics_faults = recent_graphics_faults(runner)
  if graphics_faults:
   short += ['', f'Bu açılışta grafik tamponu ayırma hatası kaydedilmiş ({graphics_faults}, en fazla 30 kayıt). '
                 'Anlık ölçüm bu hatanın nedenini veya kasmayla ilişkisini göstermez.']
  if gpu_usage is None or max_temp is None:short+=['','Yerel ölçüm bileşeni '+('GPU ve sıcaklık' if gpu_usage is None and max_temp is None else 'GPU' if gpu_usage is None else 'sıcaklık')+' verisi döndürmedi; bu alanların durumu doğrulanamadı.']
  short+=['','Bu anlık bir ölçüm. Kasma devam ediyorsa hangi uygulamada yaşanıyor? İstersen birkaç saniyelik karşılaştırmalı ölçüm yapabiliriz.']
  text='\n'.join(short)
  return {'text':text,'details':details} if structured else text
 if action=='downloads.analyze':
  from ..agent.xdg_paths import resolve_xdg_dir
  dl=resolve_xdg_dir('DOWNLOAD')
  if not dl.is_dir():return 'İndirilenler klasörü bulunamadı.'
  categories={'Arşiv':0,'Kurulum/Disk':0,'Görsel':0,'Video/Ses':0,'Belge':0,'Diğer':0}
  ext_map={'.zip':'Arşiv','.tar':'Arşiv','.gz':'Arşiv','.xz':'Arşiv','.zst':'Arşiv','.7z':'Arşiv','.rar':'Arşiv',
           '.iso':'Kurulum/Disk','.AppImage':'Kurulum/Disk','.flatpakref':'Kurulum/Disk','.pkg':'Kurulum/Disk','.deb':'Kurulum/Disk','.rpm':'Kurulum/Disk',
           '.png':'Görsel','.jpg':'Görsel','.jpeg':'Görsel','.webp':'Görsel','.gif':'Görsel','.svg':'Görsel',
           '.mp4':'Video/Ses','.mkv':'Video/Ses','.webm':'Video/Ses','.mp3':'Video/Ses','.flac':'Video/Ses','.wav':'Video/Ses',
           '.pdf':'Belge','.txt':'Belge','.md':'Belge','.doc':'Belge','.docx':'Belge','.csv':'Belge'}
  total_bytes=0;count=0;files_list=[]
  for entry in list(dl.iterdir())[:1000]:
   try:
    if entry.name.startswith('.') or entry.is_symlink():continue
    st=entry.stat()
    if not stat.S_ISREG(st.st_mode):continue
    count+=1;total_bytes+=st.st_size
    cat=ext_map.get(entry.suffix.lower(),'Diğer')
    categories[cat]+=1
    files_list.append((st.st_size,entry.name))
   except OSError:continue
  files_list.sort(reverse=True)
  cat_str=', '.join(f"{k}: {v}" for k,v in categories.items() if v>0) or 'Dosya yok'
  top_str='\n'.join(f"{name} ({sz/(1024*1024):.1f} MiB)" for sz,name in files_list[:5])
  return f"İndirilenler klasörü analizi: toplam {count} dosya, {total_bytes/(1024*1024):.1f} MiB.\nTür dağılımı: {cat_str}."+(f"\nEn büyük dosyalar:\n{top_str}" if top_str else "")
 if action=='files.search':
  home=Path.home().resolve();needle=checked['query'].casefold();matches=[];scanned=0
  for root_dir,dirs,files in os.walk(home,followlinks=False):
   dirs[:]=[d for d in dirs if not d.startswith('.')]
   for name in dirs+files:
    if name.startswith('.'):continue
    scanned+=1
    if scanned>4000:break
    if needle in name.casefold():
     try:
      rel=str((Path(root_dir)/name).relative_to(home))
      matches.append('~/'+rel)
      if len(matches)>=15:break
     except ValueError:continue
   if scanned>4000 or len(matches)>=15:break
  if not matches:return f"Ev dizininde '{checked['query']}' ile eşleşen görünür dosya veya klasör bulunamadı."
  return f"Ev dizininde '{checked['query']}' araması sonuçları ({len(matches)} eşleşme):\n"+'\n'.join(matches)
 if action=='reminder.list':
  return 'Aktif zamanlayıcı/hatırlatıcı bulunmuyor.'
 if action in ('packages.check','package.query') and capabilities()['packageManager']!='pacman':
  raise PolicyError('Bu kurulumda pacman/Arch eşleşmesi doğrulanmadı; paket sorgusu yapılmadı.')
 code,output=runner(command(action,checked))
 if action=='packages.check':
  if code==1 and not output.strip():return 'Kayıtlı paket veritabanında bekleyen güncelleme görünmüyor. Uzak depolar yenilenmedi; güncel olduğu garanti edilmez.'
  if code==0:return 'Yerel veritabanına göre güncellemeler (depolar yenilenmedi, kurulum yapılmadı):\n'+sanitize(output)[:20000]
 if action=='package.query' and code==1:return 'Paketin kurulu olduğu yerel pacman kaydından doğrulanamadı; kayıt bulunamadı veya okunamadı.'
 if code!=0:raise PolicyError('Salt okunur araç başarısız oldu (kod '+str(code)+'). Araç/erişim/kullanıcı oturumu kontrol edilmeli; değişiklik yapılmadı.')
 return ('Kullanıcı servisi kapsamı:\n' if action=='services.list' and checked['scope']=='user' else 'Sistem servisi kapsamı:\n' if action=='services.list' else '')+sanitize(output)[:20000]

"""Permission-bound Wayland sessions. No X11 fallback or implicit screen/model upload."""
import base64,ctypes,math,os,re,subprocess,threading,time,uuid,struct,selectors
from contextlib import contextmanager
from pathlib import Path
from PySide6.QtCore import QObject,Signal,Slot,QTimer,SLOT,Property,ClassInfo,QMetaType
from .. import dbus_wait
from ..security import Mode,PolicyError,require_normal_user
from .screen_language import vision_intent

_SCREEN_START = (
 'ekran paylaş', 'ekran paylaşımını aç', 'ekran paylaşımını başlat', 'ekranı paylaş',
 'ekranımı paylaş', 'ekran paylaşımı başlat', 'ekran paylaşımı aç',
)

def _screen_start_words(text):
 from .screen_language import _META, _NEGATIVE, _normalized
 value=_normalized(text)
 if _META.search(value) or _NEGATIVE.search(value):
  return '', ''
 starts='|'.join(re.escape(_normalized(command)) for command in sorted(_SCREEN_START,key=len,reverse=True))
 return value,starts

def screen_share_requested(text):
 if not isinstance(text,str):return False
 value,starts=_screen_start_words(text)
 if not starts:return False
 if re.search(r'(?:^|[.!?] |\b(?:ve|sonra|ardindan)\s+)(?:lutfen\s+)?(?:'+starts+r')\b',value):return True
 # Invite the agent to offer the existing permission flow for a paraphrase.
 # Only the explicit commands above can directly start a portal request.
 return bool(re.search(r'\b(?:ekran|monitor|pencere)\w*\b',value)
             and re.search(r'\bpaylas(?:ir|abilir|alim|im(?:i|ini)?|maya)?\b',value))

def screen_share_remainder(text):
 value,starts=_screen_start_words(text)
 if not starts:return ''
 match=re.match(r'^(?:yaver\s+)?(?:lutfen\s+)?(?:'+starts+r')\b[\s.!?]+',value)
 return value[match.end():].strip() if match else ''

def screen_control_intent(text):
 if not isinstance(text,str):return None
 lower=text.casefold().replace('i̇','i').strip(' .?!,')
 lower=re.sub(r'^yaver[, ]+','',lower)
 if lower in _SCREEN_START:
  return 'start'
 if screen_share_remainder(text):
  return 'start_compound'
 if lower in ('paylaşımı durdur','paylaşımı kapat','ekran paylaşımını durdur','ekran paylaşımını kapat','ekran paylaşımını bitir','ekran paylaşımı kapat','ekran paylaşımı durdur'):
  return 'stop'
 if lower in ('kontrolü durdur','fiziksel kontrolü durdur','masaüstü kontrolünü durdur','masaüstü kontrol iznini kapat','portal kontrolünü durdur','fare klavye kontrolünü durdur'):
  return 'stop_control'
 if lower in ('iptal et','vazgeç','görüntü analizini iptal et','görsel analizi iptal et','ekran analizini durdur'):
  return 'cancel'
 return None

def prepare_vision_png(frame,max_side=1280,max_bytes=900_000):
 raw_in=bytes(frame) if isinstance(frame,(bytes,bytearray)) else b''
 is_png=raw_in.startswith(b'\x89PNG\r\n\x1a\n') and raw_in.endswith(b'IEND\xaeB`\x82')
 is_jpg=raw_in.startswith(b'\xff\xd8') and raw_in.endswith(b'\xff\xd9')
 if not (is_png or is_jpg) or len(raw_in)>12_000_000:
  raise PolicyError('Ekran karesi geçersiz veya boyut sınırı aşıldı.')
 from PySide6.QtCore import QBuffer,QIODevice,Qt
 from PySide6.QtGui import QImage
 if is_png:
  width,height=struct.unpack('>II',raw_in[16:24]) if len(raw_in)>=24 else (0,0)
  if not 0<width<=8192 or not 0<height<=8192 or width*height>16_777_216:raise PolicyError('Ekran karesinin piksel sınırı aşıldı.')
 image=QImage()
 if not image.loadFromData(raw_in,'PNG' if is_png else 'JPG') or image.isNull():raise PolicyError('Ekran görüntüsü bellekte çözümlenemedi.')
 orig_w,orig_h=image.width(),image.height()
 width,height=orig_w,orig_h
 if not 0<width<=8192 or not 0<height<=8192 or width*height>16_777_216:raise PolicyError('Ekran karesinin piksel sınırı aşıldı.')
 # Re-encode pixels even for a small frame: arbitrary PNG metadata never leaves
 # the capture boundary. QImage's text chunks are not copied to a fresh canvas.
 from PySide6.QtGui import QPainter
 clean=QImage(width,height,QImage.Format.Format_RGB32);clean.fill(0)
 painter=QPainter(clean);painter.drawImage(0,0,image);painter.end();image=clean
 buf=QBuffer();buf.open(QIODevice.OpenModeFlag.WriteOnly)
 if not image.save(buf,'PNG'):raise PolicyError('Ekran karesi bellekte kodlanamadı.')
 raw=bytes(buf.data());buf.close()
 if width>max_side or height>max_side or len(raw)>max_bytes:
  scaled=image.scaled(max_side,max_side,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)
  buf=QBuffer();buf.open(QIODevice.OpenModeFlag.WriteOnly)
  if not scaled.save(buf,'PNG'):buf.close();raise PolicyError('Ekran görüntüsü bellekte küçültülemedi.')
  raw=bytes(buf.data());buf.close();width,height=scaled.width(),scaled.height()
  while len(raw)>max_bytes and min(width,height)>320:
   scaled=scaled.scaled(max(320,int(width*0.75)),max(320,int(height*0.75)),Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)
   buf=QBuffer();buf.open(QIODevice.OpenModeFlag.WriteOnly)
   if not scaled.save(buf,'PNG'):buf.close();raise PolicyError('Ekran görüntüsü bellekte küçültülemedi.')
   raw=bytes(buf.data());buf.close();width,height=scaled.width(),scaled.height()
 if len(raw)>max_bytes:raise PolicyError('Ekran görüntüsü güvenli bellek sınırını aşıyor; modele gönderilmedi.')
 return {'data_url':'data:image/png;base64,'+base64.b64encode(raw).decode('ascii'),'width':width,'height':height,'original_width':orig_w,'original_height':orig_h,'bytes':len(raw),'format':'png'}

def prepare_vision_image(frame,*,detail='balanced',max_side=None,max_bytes=1_350_000,allow_jpeg=True):
 """Adaptive full-clarity screen preparation (lossless PNG when compact, high-detail 4:4:4 JPEG when complex)."""
 from ..agent.visual_perception import prepare_overview_image
 return prepare_overview_image(frame,detail=detail,max_side=max_side,max_bytes=max_bytes,allow_jpeg=allow_jpeg)

def validate_vision_url(value):
 if not isinstance(value,str) or len(value)>2_000_000:raise PolicyError('Geçersiz görsel girdi.')
 is_png=value.startswith('data:image/png;base64,')
 is_jpg=value.startswith('data:image/jpeg;base64,')
 if not (is_png or is_jpg):raise PolicyError('Geçersiz görsel girdi.')
 try:raw=base64.b64decode(value.split(',',1)[1],validate=True)
 except (ValueError,TypeError):raise PolicyError('Geçersiz görsel girdi.') from None
 if is_png:
  if not (raw.startswith(b'\x89PNG\r\n\x1a\n') and raw.endswith(b'IEND\xaeB`\x82')) or len(raw)>1_450_000:
   raise PolicyError('Geçersiz görsel girdi.')
 else:
  if not (raw.startswith(b'\xff\xd8') and raw.endswith(b'\xff\xd9')) or len(raw)>1_450_000:
   raise PolicyError('Geçersiz görsel girdi.')
 from PySide6.QtGui import QImage
 img=QImage()
 if not img.loadFromData(raw,'PNG' if is_png else 'JPG') or img.isNull():raise PolicyError('Geçersiz görsel girdi.')
 w,h=img.width(),img.height()
 if not 0<w<=8192 or not 0<h<=8192 or w*h>16_777_216:raise PolicyError('Geçersiz görsel girdi.')

@ClassInfo(**{'D-Bus Interface':'org.yaverlinux.PortalNumbers'})
class PortalNumbers(QObject):
 # Preserve native QVariant UInt through the public Qt property/DBus APIs.
 @Property('uint',constant=True)
 def zero(self):return 0
 @Property('uint',constant=True)
 def one(self):return 1
 @Property('uint',constant=True)
 def two(self):return 2
 @Property('uint',constant=True)
 def three(self):return 3

def unpack_dbus(value):
 from PySide6.QtDBus import QDBusArgument,QDBusVariant,QDBusObjectPath
 if isinstance(value,QDBusVariant):return unpack_dbus(value.variant())
 if isinstance(value,QDBusObjectPath):return value.path()
 if isinstance(value,dict):return {k:unpack_dbus(v) for k,v in value.items()}
 if isinstance(value,(list,tuple)):return type(value)(unpack_dbus(v) for v in value)
 if not isinstance(value,QDBusArgument):return value
 import shiboken6
 lib=ctypes.CDLL('libQt6DBus.so.6');ptr=shiboken6.getCppPointer(value)[0];kind=value.currentType()
 for name in ('_ZNK13QDBusArgument14beginStructureEv','_ZNK13QDBusArgument12endStructureEv','_ZNK13QDBusArgument8endArrayEv','_ZNK13QDBusArgument13beginMapEntryEv','_ZNK13QDBusArgument11endMapEntryEv','_ZNK13QDBusArgument6endMapEv'):
  getattr(lib,name).argtypes=[ctypes.c_void_p]
 if kind in (QDBusArgument.ElementType.BasicType,QDBusArgument.ElementType.VariantType):return unpack_dbus(value.asVariant())
 if kind==QDBusArgument.ElementType.ArrayType:
  items=[];value.beginArray()
  while not value.atEnd():items.append(unpack_dbus(value.asVariant()))
  lib._ZNK13QDBusArgument8endArrayEv(ptr);return items
 if kind==QDBusArgument.ElementType.StructureType:
  items=[];lib._ZNK13QDBusArgument14beginStructureEv(ptr)
  while not value.atEnd():items.append(unpack_dbus(value.asVariant()))
  lib._ZNK13QDBusArgument12endStructureEv(ptr);return tuple(items)
 if kind==QDBusArgument.ElementType.MapType:
  items={};value.beginMap()
  while not value.atEnd():
   lib._ZNK13QDBusArgument13beginMapEntryEv(ptr)
   k=unpack_dbus(value.asVariant());v=unpack_dbus(value.asVariant())
   lib._ZNK13QDBusArgument11endMapEntryEv(ptr);items[k]=v
  lib._ZNK13QDBusArgument6endMapEv(ptr);return items
 return value

class PipeWireFrameReadError(PolicyError):
 """The existing authorized PipeWire stream could not deliver a valid frame."""


class PipeWireFrameReader:
 """Bounded single-frame PNG reader from an authorized portal PipeWire remote fd."""
 def __init__(self,runner=None,binary=Path('/usr/bin/gst-launch-1.0')):
  self.runner=runner;self.binary=Path(binary)
 def read(self,fd,node_id,serial=None,cancel=None):
  require_normal_user()
  if type(fd)!=int or fd<0 or type(node_id)!=int or node_id<=0:raise PolicyError('PipeWire akış kimliği geçersiz.')
  if not self.binary.is_file() or self.binary.stat().st_uid!=0:raise PolicyError('PipeWire kare okuyucu aracı doğrulanamadı.')
  dup_fd=os.dup(fd)
  try:
   os.set_inheritable(dup_fd,True)
   target=f'target-object={serial}' if isinstance(serial,(int,str)) and re.fullmatch(r'[0-9]{1,20}',str(serial)) else f'path={node_id}'
   cmd=[str(self.binary),'-q','-e','pipewiresrc',f'fd={dup_fd}',target,'always-copy=true','keepalive-time=100','resend-last=true','num-buffers=1','!','videoconvert','!','avenc_png','!','fdsink','fd=1']
   env={'PATH':'/usr/bin:/bin','HOME':str(Path.home())}
   for key in ('XDG_RUNTIME_DIR','DBUS_SESSION_BUS_ADDRESS','WAYLAND_DISPLAY'):
    if key in os.environ:env[key]=os.environ[key]
   if self.runner:completed=self.runner(cmd,capture_output=True,timeout=8,check=False,env=env,pass_fds=(dup_fd,))
   else:completed=self._bounded_run(cmd,env,dup_fd,cancel)
  finally:
   try:os.close(dup_fd)
   except OSError:pass
  data=completed.stdout if isinstance(getattr(completed,'stdout',None),bytes) else b''
  start=data.find(b'\x89PNG\r\n\x1a\n')
  if getattr(completed,'returncode',1)!=0 or start<0:raise PipeWireFrameReadError('PipeWire ekran karesi alınamadı.')
  frame=data[start:]
  if not frame.endswith(b'IEND\xaeB`\x82') or len(frame)>8_000_000:raise PolicyError('PipeWire ekran karesi doğrulanamadı.')
  return frame

 @staticmethod
 def _bounded_run(cmd,env,fd,cancel):
  from types import SimpleNamespace
  process=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env,pass_fds=(fd,))
  data=bytearray();deadline=time.monotonic()+8
  try:
   with selectors.DefaultSelector() as selector:
    selector.register(process.stdout,selectors.EVENT_READ)
    while True:
     if cancel and cancel.is_set():raise PolicyError('Ekran karesi isteği iptal edildi.')
     if time.monotonic()>deadline:raise PipeWireFrameReadError('PipeWire ekran karesi zaman aşımına uğradı.')
     if not selector.select(.05):continue
     chunk=os.read(process.stdout.fileno(),65536)
     if not chunk:break
     data.extend(chunk)
     if len(data)>8_000_000:raise PolicyError('PipeWire ekran karesi bellek sınırını aştı.')
   return SimpleNamespace(stdout=bytes(data),returncode=process.wait(timeout=1))
  finally:
   if process.poll() is None:
    process.terminate()
    try:process.wait(timeout=.5)
    except subprocess.TimeoutExpired:
     process.kill()
     try:process.wait(timeout=2)
     except subprocess.TimeoutExpired:pass
   process.stdout.close()


def _detect_high_gpu_or_gaming_load() -> bool:
 """Hafif (<2 ms, sıfır alt süreç) oyun veya yüksek GPU yükü algılayıcısı."""
 try:
  from ..workload_state import is_gaming_active, is_high_gpu_load
  if is_high_gpu_load(threshold=60) or is_gaming_active():
   return True
  return False
 except Exception:
  pass
 try:
  from ..agent.guardian_scan_cache import _detect_gaming_and_heavy_fast, read_gpu_busy_percent
  games, _heavy = _detect_gaming_and_heavy_fast()
  if games:
   return True
  gpu = read_gpu_busy_percent()
  if gpu is not None and gpu >= 60.0:
   return True
 except Exception:
  pass
 return False


class LivePipeWireStream:
 """Continuous local RAM-only PipeWire frame stream for active authorized screen sharing.

 Maintains only the single most-recent JPEG frame in RAM (never written to disk,
 never uploaded automatically). Immediately terminates the GStreamer child and
 wipes the RAM buffer when stop() is called.

 Under active gaming or high GPU load (>=60% GPU busy), automatically suspends the
 continuous 12 FPS + change-channel child so KWin restores direct scanout (near-zero FPS
 impact) and serves explicit frame reads via bounded on-demand single JPEG.

 Single-consumer invariant: never runs two concurrent ``pipewiresrc`` consumers against
 the same authorized ``self._source_fd``. Continuous and on-demand GStreamer children
 are strictly serialized with ``self._consumer_lock``.
 """

 # Change channel: damage-driven, downscaled GRAY8 frames for sub-millisecond change detection.
 # Frames arrive only when the compositor reports damage, so a static screen costs nothing.
 CHANGE_SIZE=(480,270)

 def __init__(self,fd,node,*,serial=None,fps=10,binary='/usr/bin/gst-launch-1.0',process_factory=None,autostart=True,idle_pause_s=10.0,change_channel=True,adaptive_load=True,load_checker=None):
  self._source_fd=int(fd) if isinstance(fd,int) else -1
  self._node=node
  self._serial=serial
  self._fps=max(1,min(int(fps or 10),15))
  self._binary=str(binary or '/usr/bin/gst-launch-1.0')
  self._process_factory=process_factory
  self._idle_pause_s=max(0.0,float(idle_pause_s or 0.0))
  self._adaptive_load=bool(adaptive_load) and process_factory is None
  self._load_checker=load_checker
  self._lock=threading.Lock()
  self._cond=threading.Condition(self._lock)
  self._stop_event=threading.Event()
  self._frame=b''
  self._frame_ts=0.0
  self._last_read_mono=time.monotonic()
  self._idle_paused=False
  self._adaptive_ondemand=False
  self._ondemand_active=False
  self._active_consumer=''
  self._pause_requested=False
  self._load_cache_ts=0.0
  self._load_cache_val=False
  self._proc_scan_ts=0.0
  self._proc_scan_val=False
  self._consumer_lock=threading.Lock()
  self._ondemand_lock=self._consumer_lock
  self._seq=0
  self._running=False
  self._process=None
  self._dup_fd=-1
  self._thread=None
  self._change_enabled=bool(change_channel) and process_factory is None
  self._change=b''
  self._change_ts=0.0
  self._change_seq=0
  self._change_gap=0.0
  if autostart:
   self.start()

 def _high_load_active(self, *, force: bool = False) -> bool:
  """Gerçek oyun modu veya >=%60 GPU yükü etkin mi? Normal kaydırma/tarayıcı etkileşimi bunu tetiklemez."""
  if not self._adaptive_load:
   return False
  now = time.monotonic()
  if callable(self._load_checker):
   if not force and (now - self._load_cache_ts) < 2.0:
    return self._load_cache_val
   try:
    val = bool(self._load_checker())
   except Exception:
    val = False
   self._load_cache_ts = now
   self._load_cache_val = val
   return val
  # GPU busy sysfs okuması <0.03 ms sürer; ani 3B/oyun yükünü 0.35 sn içinde yakala.
  if not force and (now - self._load_cache_ts) < 0.35:
   return self._load_cache_val
  val = False
  try:
   from ..workload_state import is_gaming_active, is_high_gpu_load
   if is_high_gpu_load(threshold=60, force=force):
    val = True
   elif force or (now - self._proc_scan_ts) >= 2.0:
    self._proc_scan_ts = now
    self._proc_scan_val = bool(is_gaming_active(force=force))
    val = self._proc_scan_val
   else:
    val = self._proc_scan_val
  except Exception:
   try:
    from ..agent.guardian_scan_cache import _detect_gaming_and_heavy_fast, read_gpu_busy_percent
    gpu = read_gpu_busy_percent()
    if gpu is not None and gpu >= 60.0:
     val = True
    elif force or (now - self._proc_scan_ts) >= 2.0:
     games, _heavy = _detect_gaming_and_heavy_fast()
     self._proc_scan_ts = now
     self._proc_scan_val = bool(games)
     val = self._proc_scan_val
    else:
     val = self._proc_scan_val
   except Exception:
    val = False
  self._load_cache_ts = now
  self._load_cache_val = val
  return val

 def _acquire_consumer_slot(self, owner: str, *, timeout: float = 2.0, adaptive_ondemand: bool = False) -> bool:
  """Deadlock-free tekil PipeWire tüketici sahipliği al; çalışan sürekli tüketici varsa kesin sonlandır."""
  deadline = time.monotonic() + max(0.2, float(timeout))
  with self._lock:
   self._pause_requested = True
   self._idle_paused = True
   if adaptive_ondemand:
    self._adaptive_ondemand = True
   self._running = False
   self._change = b''
   self._change_ts = 0.0
   proc = self._process
   self._cond.notify_all()
  if proc is not None:
   self._terminate_proc(proc)
  while True:
   proc_to_kill = None
   with self._lock:
    cur_proc = self._process
    proc_alive = False
    if cur_proc is not None:
     try:
      proc_alive = cur_proc.poll() is None
     except Exception:
      proc_alive = True
     if not proc_alive:
      self._process = None
    if self._active_consumer == '' and not proc_alive:
     self._active_consumer = owner
     if owner == 'ondemand':
      self._ondemand_active = True
     self._pause_requested = False
     self._cond.notify_all()
     return True
    if proc_alive and self._active_consumer in ('', 'continuous'):
     proc_to_kill = cur_proc
    rem = deadline - time.monotonic()
    if rem <= 0:
     self._pause_requested = False
     self._cond.notify_all()
     return False
    if proc_to_kill is None:
     self._cond.wait(timeout=min(0.05, rem))
     continue
   self._terminate_proc(proc_to_kill)

 def _release_consumer_slot(self, owner: str) -> None:
  with self._lock:
   if self._active_consumer == owner:
    self._active_consumer = ''
   if owner == 'ondemand':
    self._ondemand_active = False
   self._pause_requested = False
   self._cond.notify_all()

 def _stop_continuous_locked(self, *, timeout: float = 2.0, adaptive_ondemand: bool = False) -> bool:
  """Sürekli çalışan PipeWire alt sürecini deadlock olmadan kesin sonlandırıp serbest bırakır."""
  if not self._acquire_consumer_slot('stop_continuous', timeout=timeout, adaptive_ondemand=adaptive_ondemand):
   return False
  self._release_consumer_slot('stop_continuous')
  thread = self._thread
  if thread is not None and thread.is_alive() and thread is not threading.current_thread():
   thread.join(timeout=min(0.4, max(0.05, float(timeout) * 0.25)))
  with self._lock:
   proc_alive = self._process is not None and (getattr(self._process, 'poll', lambda: 0)() is None)
   if not proc_alive:
    self._process = None
   return not proc_alive and self._active_consumer == ''

 @contextmanager
 def exclusive_consumer(self, *, timeout: float = 2.0):
  """Harici one-shot okuma boyunca aynı PipeWire fd üzerinde başka tüketici açılmasını kesin engeller."""
  acquired = self._acquire_consumer_slot('external', timeout=timeout, adaptive_ondemand=False)
  try:
   yield acquired
  finally:
   if acquired:
    self._release_consumer_slot('external')

 def suspend_continuous(self, *, timeout: float = 2.0) -> bool:
  """Harici one-shot okuma veya kurtarma öncesinde sürekli PipeWire tüketicisini güvenle durdur."""
  return self._stop_continuous_locked(timeout=timeout, adaptive_ondemand=False)

 @property
 def has_active_consumer(self) -> bool:
  """Aynı PipeWire fd üzerinde şu an çalışan sürekli, on-demand veya harici tüketici var mı?"""
  with self._lock:
   if self._active_consumer or self._ondemand_active:
    return True
   proc = self._process
   if proc is not None:
    try:
     if proc.poll() is None:
      return True
    except Exception:
     return True
   thread = self._thread
   if thread is not None and thread.is_alive() and self._running:
    return True
   return False

 def _capture_single_jpeg_ondemand(self, *, cancel=None):
  """Oyun/yüksek GPU yükünde sürekli PipeWire akışı açmadan tek bir JPEG karesi okuyup bağlantıyı anında bırakır."""
  if self._stop_event.is_set() or self._source_fd < 0 or not Path(self._binary).is_file():
   return None
  if cancel is not None and cancel.is_set():
   return None
  # Tek aktif PipeWire tüketicisi değişmezi: on-demand açılmadan önce sürekli alt süreç kesin sonlandırılır.
  if not self._acquire_consumer_slot('ondemand', timeout=2.0, adaptive_ondemand=True):
   return None
  dup_fd = -1
  proc = None
  try:
   if self._stop_event.is_set() or (cancel is not None and cancel.is_set()):
    return None
   dup_fd = os.dup(self._source_fd)
   os.set_inheritable(dup_fd, True)
   target = (
    f'target-object={self._serial}'
    if isinstance(self._serial, (int, str)) and re.fullmatch(r'[0-9]{1,20}', str(self._serial))
    else f'path={self._node}'
   )
   cmd = [
    self._binary, '-q', '-e',
    'pipewiresrc', f'fd={dup_fd}', target, 'always-copy=true',
    'keepalive-time=100', 'resend-last=true', 'num-buffers=1',
    '!', 'videoconvert',
    '!', 'avenc_mjpeg', 'pass=quant', 'quantizer=4',
    '!', 'fdsink', 'fd=1',
   ]
   env = {k: v for k, v in os.environ.items() if k in ('PATH', 'HOME', 'XDG_RUNTIME_DIR', 'PIPEWIRE_REMOTE', 'WAYLAND_DISPLAY', 'DISPLAY')}
   proc = subprocess.Popen(
    cmd,
    stdin=subprocess.DEVNULL,
    stdout=subprocess.PIPE,
    stderr=subprocess.DEVNULL,
    env=env,
    pass_fds=(dup_fd,),
   )
   try:
    os.close(dup_fd)
   except OSError:
    pass
   dup_fd = -1
   buf = bytearray()
   deadline = time.monotonic() + 3.0
   fd_no = proc.stdout.fileno()
   with selectors.DefaultSelector() as selector:
    selector.register(proc.stdout, selectors.EVENT_READ)
    while not self._stop_event.is_set():
     if cancel is not None and cancel.is_set():
      return None
     rem = deadline - time.monotonic()
     if rem <= 0:
      break
     if not selector.select(min(0.05, rem)):
      if proc.poll() is not None:
       break
      continue
     chunk = os.read(fd_no, 65536)
     if not chunk:
      break
     buf.extend(chunk)
     if len(buf) > 8_000_000:
      return None
     soi_idx = buf.find(b'\xff\xd8')
     if soi_idx >= 0 and buf.find(b'\xff\xd9', soi_idx + 2) >= 0:
      deadline = min(deadline, time.monotonic() + 0.04)
   soi = buf.find(b'\xff\xd8')
   eoi = buf.find(b'\xff\xd9', soi + 2) if soi >= 0 else -1
   if soi < 0 or eoi < 0:
    return None
   frame = bytes(buf[soi:eoi + 2])
   if not (128 <= len(frame) <= 8_000_000):
    return None
   now = time.monotonic()
   with self._lock:
    if self._stop_event.is_set():
     return None
    self._frame = frame
    self._frame_ts = now
    self._seq += 1
    self._cond.notify_all()
    return (self._seq, self._frame_ts, self._frame)
  except Exception:
   return None
  finally:
   if dup_fd >= 0:
    try:
     os.close(dup_fd)
    except OSError:
     pass
   self._terminate_proc(proc)
   self._release_consumer_slot('ondemand')

 @property
 def seq(self):
  with self._lock:
   return self._seq

 @property
 def running(self):
  with self._lock:
   return (self._running or self._idle_paused) and not self._stop_event.is_set()

 @property
 def idle_paused(self):
  with self._lock:
   return self._idle_paused and not self._stop_event.is_set()

 def start(self):
  with self._lock:
   if self._thread is not None and self._thread.is_alive():
    return
   if self._stop_event.is_set() or self._pause_requested or self._active_consumer:
    return
   self._idle_paused=False
   self._last_read_mono=time.monotonic()
   self._running=True
  self._thread=threading.Thread(target=self._run,name='yaver-live-pipewire',daemon=True)
  self._thread.start()

 @property
 def change_size(self):
  return self.CHANGE_SIZE if self._change_enabled else None

 def touch(self):
  """Keep the stream warm before an input so the following change wait has a current baseline."""
  with self._lock:
   self._last_read_mono=time.monotonic()
   need_wake=bool(self._idle_paused and not self._stop_event.is_set())
  if need_wake:
   self.start()

 def latest_change(self,*,wait_after_seq=None,wait_timeout_s=0.0,cancel=None):
  """(seq, ts_mono, gray_bytes) of the newest change-channel frame, optionally waiting for a newer one."""
  if not self._change_enabled:
   return None
  self.touch()
  deadline=time.monotonic()+max(0.0,float(wait_timeout_s or 0.0))
  with self._lock:
   while True:
    if self._stop_event.is_set() or (cancel is not None and cancel.is_set()):
     return None
    if self._change and (wait_after_seq is None or self._change_seq>int(wait_after_seq)):
     return (self._change_seq,self._change_ts,self._change)
    rem=deadline-time.monotonic()
    if rem<=0 or not self._running:
     return None
    self._cond.wait(timeout=min(0.05,rem))

 def _read_change(self,fd):
  size=self.CHANGE_SIZE[0]*self.CHANGE_SIZE[1]
  buf=bytearray()
  try:
   while not self._stop_event.is_set():
    chunk=os.read(fd,1<<20)
    if not chunk:
     break
    buf.extend(chunk)
    if len(buf)>=size:
     whole=len(buf)//size*size
     frame=bytes(buf[whole-size:whole])
     del buf[:whole]
     now=time.monotonic()
     with self._lock:
      if not self._stop_event.is_set():
       gap = now - self._change_ts if self._change_ts else 0.0
       self._change=frame
       self._change_gap=gap
       self._change_ts=now
       self._change_seq+=1
       self._cond.notify_all()
  except OSError:
   pass
  finally:
   try:os.close(fd)
   except OSError:pass

 def _build_command(self,dup_fd,*,y444=True,change_fd=None):
  target=(
   f'target-object={self._serial}'
   if isinstance(self._serial,(int,str)) and re.fullmatch(r'[0-9]{1,20}',str(self._serial))
   else f'path={self._node}'
  )
  # Constant quantizer=2 with Y444 (4:4:4, zero chroma smear) keeps small UI text sharp.
  # With the change channel, keepalive-time/resend-last re-sends the newest buffer after 250 ms of no damage:
  # drop-only videorate otherwise discards the final frame of a burst that lands inside one slot, leaving a
  # stale JPEG once the screen settles. Without the change channel the original behaviour is kept;
  # static-screen fallback uses oneshot PipeWireFrameReader(keepalive-time=100, resend-last=true, num-buffers=1).
  enc=['video/x-raw,format=Y444','!','avenc_mjpeg','pass=quant','quantizer=2'] if y444 else ['avenc_mjpeg','pass=quant','quantizer=2']
  jpeg=[
   '!','videorate','drop-only=true',
   '!',f'video/x-raw,framerate={self._fps}/1',
   '!','videoconvert',
   '!',*enc,
   '!','fdsink','fd=1',
  ]
  head=[
   self._binary,'-q','-e',
   'pipewiresrc',f'fd={dup_fd}',target,'always-copy=true','max-buffers=2',
   *(['keepalive-time=250','resend-last=true'] if change_fd is not None else []),
   '!','queue','max-size-buffers=2','leaky=downstream',
  ]
  if change_fd is None:
   return head+jpeg
  w,h=self.CHANGE_SIZE
  return head+['!','tee','name=t',
   't.','!','queue','max-size-buffers=2','leaky=downstream',*jpeg,
   # No videorate here: on a damage-driven stream it holds the newest buffer until the next one
   # arrives (measured 60-500 ms on KWin). The leaky queue and newest-frame reader bound the load.
   't.','!','queue','max-size-buffers=2','leaky=downstream',
   '!','videoscale','method=nearest-neighbour',
   '!','videoconvert',
   '!',f'video/x-raw,format=GRAY8,width={w},height={h}',
   '!','fdsink',f'fd={change_fd}',
  ]

 def _run(self):
  for attempt_y444 in (True, False):
   if self._stop_event.is_set():
    break
   frames_before = self.seq
   self._run_once(y444=attempt_y444)
   if self._stop_event.is_set() or self._process_factory is not None or self.seq > frames_before or self._idle_paused:
    break
  with self._lock:
   self._running=False
   self._cond.notify_all()

 def _run_once(self,*,y444=True):
  proc=None
  dup_fd=-1
  slot_acquired=False
  try:
   if self._process_factory is None and self._high_load_active():
    with self._lock:
     self._idle_paused = True
     self._adaptive_ondemand = True
    return
   with self._lock:
    if self._stop_event.is_set() or self._idle_paused or self._pause_requested or self._active_consumer:
     return
    self._active_consumer='continuous'
    slot_acquired=True
   if self._process_factory is not None:
    proc=self._process_factory(self._source_fd,self._node,self._fps)
   else:
    if self._source_fd<0 or not Path(self._binary).is_file():
     return
    dup_fd=os.dup(self._source_fd)
    os.set_inheritable(dup_fd,True)
    with self._lock:
     self._dup_fd=dup_fd
    env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','XDG_RUNTIME_DIR','PIPEWIRE_REMOTE','WAYLAND_DISPLAY','DISPLAY')}
    change_r=change_w=-1
    if self._change_enabled:
     change_r,change_w=os.pipe()
    cmd=self._build_command(dup_fd,y444=y444,change_fd=change_w if change_w>=0 else None)
    try:
     proc=subprocess.Popen(
      cmd,
      stdin=subprocess.DEVNULL,
      stdout=subprocess.PIPE,
      stderr=subprocess.DEVNULL,
      env=env,
      pass_fds=(dup_fd,)+((change_w,) if change_w>=0 else ()),
     )
    except BaseException:
     if change_r>=0:
      os.close(change_r)
     raise
    finally:
     if change_w>=0:
      os.close(change_w)
    if change_r>=0:
     threading.Thread(target=self._read_change,args=(change_r,),name='yaver-live-change',daemon=True).start()
    # Close parent's inherited duplicate immediately so only the child holds the PipeWire fd
    try:os.close(dup_fd)
    except OSError:pass
    dup_fd=-1
    with self._lock:
     self._dup_fd=-1
   with self._lock:
    if self._stop_event.is_set() or self._idle_paused or self._pause_requested:
     self._terminate_proc(proc)
     proc=None
     return
    self._process=proc
   stdout=getattr(proc,'stdout',None)
   if stdout is None:
    return
   buf=bytearray()
   try:
    fd_no=stdout.fileno() if hasattr(stdout,'fileno') else None
   except Exception:
    fd_no=None
   if fd_no is not None:
    with selectors.DefaultSelector() as selector:
     selector.register(stdout,selectors.EVENT_READ)
     last_load_probe = time.monotonic()
     while not self._stop_event.is_set():
      if self._idle_paused or self._pause_requested:
       break
      now_loop = time.monotonic()
      if self._process_factory is None and (now_loop - last_load_probe) >= 0.5:
       last_load_probe = now_loop
       if self._high_load_active():
        with self._lock:
         self._idle_paused = True
         self._adaptive_ondemand = True
         self._change = b''
         self._change_ts = 0.0
        break
      if self._process_factory is None and self._idle_pause_s > 0.0 and (now_loop - self._last_read_mono) >= self._idle_pause_s:
       with self._lock:
        self._idle_paused = True
        self._frame = b''
        self._frame_ts = 0.0
        self._change = b''
        self._change_ts = 0.0
       break
      if not selector.select(0.1):
       if proc.poll() is not None:
        break
       continue
      chunk=os.read(fd_no,65536)
      if not chunk:
       break
      self._consume_bytes(buf,chunk)
   else:
    while not self._stop_event.is_set() and not self._idle_paused and not self._pause_requested:
     chunk=stdout.read(65536)
     if not chunk:
      break
     self._consume_bytes(buf,chunk)
  except Exception:
   pass
  finally:
   self._terminate_proc(proc)
   if dup_fd>=0:
    try:os.close(dup_fd)
    except OSError:pass
   with self._lock:
    self._process=None
    self._dup_fd=-1
    if slot_acquired and self._active_consumer == 'continuous':
     self._active_consumer=''
    self._cond.notify_all()

 def _consume_bytes(self,buf,chunk):
  buf.extend(chunk)
  if len(buf)>8_000_000:
   # Keep only the tail starting at the last SOI marker to prevent unbounded RAM growth
   last_soi=buf.rfind(b'\xff\xd8')
   if last_soi>=0:
    del buf[:last_soi]
   else:
    buf.clear()
  while True:
   soi=buf.find(b'\xff\xd8')
   if soi<0:
    if len(buf)>2:
     del buf[:-1]
    break
   if soi>0:
    del buf[:soi]
   eoi=buf.find(b'\xff\xd9',2)
   if eoi<0:
    break
   frame=bytes(buf[:eoi+2])
   del buf[:eoi+2]
   if 128<=len(frame)<=8_000_000:
    now=time.monotonic()
    with self._lock:
     if not self._stop_event.is_set():
      self._frame=frame
      self._frame_ts=now
      self._seq+=1
      self._cond.notify_all()

 @staticmethod
 def _terminate_proc(proc):
  if proc is None:
   return
  try:
   if proc.poll() is None:
    # Send SIGINT first so gst-launch-1.0 -e cleanly sends EOS and releases PipeWire buffers to KWin
    import signal
    try:
     proc.send_signal(signal.SIGINT)
     proc.wait(timeout=0.45)
    except (subprocess.TimeoutExpired, OSError, AttributeError):
     if proc.poll() is None:
      proc.terminate()
      try:proc.wait(timeout=0.4)
      except subprocess.TimeoutExpired:
       proc.kill()
       try:proc.wait(timeout=1.5)
       except subprocess.TimeoutExpired:pass
  except Exception:
   pass
  try:
   if getattr(proc,'stdout',None) is not None:
    proc.stdout.close()
  except Exception:
   pass

 def settled_frame(self,*,wait_timeout_s=0.06,cancel=None):
  """The buffered frame when the screen provably has not changed since it was taken, else None.

  Both channels carry the same buffers. On a still screen the compositor is silent and only the
  250 ms keepalive arrives, so a JPEG received after a change-channel buffer that itself followed a
  quiet gap (longer than one videorate slot) shows the current screen; no newer one needs awaiting.
  """
  if not self._change_enabled:
   return None
  quiet=1.2/self._fps
  deadline=time.monotonic()+max(0.0,float(wait_timeout_s or 0.0))
  with self._lock:
   self._last_read_mono=time.monotonic()
   while True:
    now=time.monotonic()
    if (self._stop_event.is_set() or self._idle_paused or not self._running or not self._frame
        or (cancel is not None and cancel.is_set())
        or self._change_gap<quiet or now-self._change_ts>0.4):
     return None
    if self._frame_ts>=self._change_ts:
     return (self._seq,self._frame_ts,self._frame)
    rem=deadline-now
    if rem<=0:
     return None
    self._cond.wait(timeout=rem)

 def latest_frame(self,*,max_age_s=1.0,wait_after_seq=None,wait_timeout_s=0.45,cancel=None):
  if self._process_factory is None and self._adaptive_load and self._high_load_active():
   with self._lock:
    self._last_read_mono = time.monotonic()
    self._adaptive_ondemand = True
    now = time.monotonic()
    cached_ok = (
     bool(self._frame)
     and wait_after_seq is None
     and (now - self._frame_ts) <= min(float(max_age_s if max_age_s is not None else 0.75), 0.75)
    )
    if cached_ok:
     return (self._seq, self._frame_ts, self._frame)
   return self._capture_single_jpeg_ondemand(cancel=cancel)
  with self._lock:
   self._last_read_mono=time.monotonic()
   self._adaptive_ondemand=False
   need_wake=bool(self._idle_paused and not self._stop_event.is_set() and not self._active_consumer and not self._pause_requested)
  if need_wake:
   self.start()
   wait_timeout_s=max(float(wait_timeout_s or 0.45),1.2)
  """Return (seq, ts_mono, raw_bytes) from RAM buffer, optionally waiting for a newer seq."""
  deadline=time.monotonic()+max(0.0,float(wait_timeout_s or 0.0))
  with self._lock:
   while True:
    if self._stop_event.is_set() or (cancel is not None and cancel.is_set()):
     return None
    now=time.monotonic()
    fresh=(
     bool(self._frame)
     and (max_age_s is None or (now-self._frame_ts)<=float(max_age_s))
     and (wait_after_seq is None or self._seq>int(wait_after_seq))
    )
    if fresh:
     return (self._seq,self._frame_ts,self._frame)
    if not self._running:
     return None
    rem=deadline-now
    if rem<=0:
     # If waiting for a newer seq timed out (e.g. static screen where PipeWire emits no new buffer),
     # fall back to the last frame if it is still within max_age_s and wait_after_seq wasn't strictly missing.
     if self._frame and wait_after_seq is None and (max_age_s is None or (now-self._frame_ts)<=float(max_age_s)):
      return (self._seq,self._frame_ts,self._frame)
     return None
    self._cond.wait(timeout=min(0.05,rem))

 def recover(self):
  """Restart a stalled or exited PipeWire child process using the existing authorized Portal fd (with backoff)."""
  if self._stop_event.is_set() or self._source_fd < 0:
   return False
  now_m = time.monotonic()
  last_rec = float(getattr(self, '_last_recover_mono', 0.0) or 0.0)
  attempts = int(getattr(self, '_recover_attempts', 0) or 0)
  if now_m - last_rec > 30.0:
   attempts = 0
  min_gap = min(8.0, 0.5 * (2 ** min(attempts, 4))) if attempts > 0 else 0.0
  if min_gap > 0.0 and (now_m - last_rec) < min_gap:
   return False
  self._last_recover_mono = now_m
  self._recover_attempts = attempts + 1
  try:
   os.fstat(self._source_fd)
  except OSError:
   return False
  if not self._acquire_consumer_slot('recover', timeout=1.5, adaptive_ondemand=False):
   return False
  try:
   with self._lock:
    self._frame = b''
    self._frame_ts = 0.0
    self._change = b''
    self._change_ts = 0.0
    self._idle_paused = False
    self._adaptive_ondemand = False
    self._last_read_mono = time.monotonic()
    self._cond.notify_all()
  finally:
   self._release_consumer_slot('recover')
  self.start()
  return True

 def stop(self):
  self._stop_event.set()
  with self._lock:
   self._pause_requested=True
   proc=self._process
   self._frame=b''
   self._frame_ts=0.0
   self._seq=0
   self._change=b''
   self._change_ts=0.0
   self._running=False
   self._cond.notify_all()
  self._terminate_proc(proc)
  thread=self._thread
  if thread is not None and thread.is_alive() and thread is not threading.current_thread():
   thread.join(timeout=1.5)
  deadline=time.monotonic()+1.5
  with self._lock:
   while self._active_consumer and time.monotonic()<deadline:
    self._cond.wait(timeout=0.05)
   self._frame=b''
   self._frame_ts=0.0
   self._seq=0


def portal_options(bus,options):
 from PySide6.QtDBus import QDBusArgument,QDBusVariant,QDBusMessage,QDBusConnection
 if not any(type(v)==int for v in options.values()):return dict(options)
 obj=PortalNumbers();path='/org/yaverlinux/options_'+uuid.uuid4().hex
 if not bus.registerObject(path,obj,QDBusConnection.RegisterOption.ExportAllProperties):raise PolicyError('Portal sayısal izin seçenekleri hazırlanamadı.')
 try:
  result=QDBusArgument();result.beginMap(QMetaType.Type.QString,QMetaType.fromName(b'QDBusVariant').id())
  for key,value in options.items():
   if type(value)==int:
    name={0:'zero',1:'one',2:'two',3:'three'}.get(value)
    if name is None:raise PolicyError('Desteklenmeyen portal izin değeri.')
    msg=QDBusMessage.createMethodCall(bus.baseService(),path,'org.freedesktop.DBus.Properties','Get');msg.setArguments(['org.yaverlinux.PortalNumbers',name])
    reply=dbus_wait.call(bus,msg,1000)
    if reply.type()==QDBusMessage.MessageType.ErrorMessage or not reply.arguments():raise PolicyError('Portal sayısal izin türü doğrulanamadı.')
    boxed=reply.arguments()[0]
   else:boxed=QDBusVariant(value)
   result.beginMapEntry();result.appendVariant(key);result.appendVariant(boxed);result.endMapEntry()
  result.endMap();return result
 finally:bus.unregisterObject(path)

class PortalSession(QObject):
 changed=Signal();stopped=Signal();frameReady=Signal(bytes)
 def __init__(self,parent=None,transport=None,presence=None,focus=None,frames=None,clock=time.monotonic):
  super().__init__(parent);self.transport=transport;self.presence=presence or (lambda:False)
  self.focus=focus or (lambda target:False);self.frames=PipeWireFrameReader() if frames is None else frames;self.clock=clock
  self.active=False;self.pending=False;self.locked=True;self.handle='';self.streams=[];self.fd=-1;self.generation=0
  self.status='Ekran/kontrol izni verilmedi. Görüntüler modele gönderilmez.'
  self.timer=QTimer(self);self.timer.setSingleShot(True);self.timer.timeout.connect(self.stop)
 def request(self,mode,gesture=False):
  if mode==Mode.ADVICE or not gesture or not self.presence():raise PolicyError('Portal izni yalnız etkin kullanıcı penceresinde Root modunda istenir.')
  self.stop();self.pending=True;self.generation+=1;epoch=self.generation
  self.status='Ekran paylaşımı ve kontrol için sistem izin penceresi bekleniyor…';self.changed.emit();self.timer.start(120000)
  try:
   if self.transport is None:self.transport=QtPortalTransport(self)
   self.transport.begin(lambda data:self._opened(epoch,data),lambda:self.set_locked(True))
  except Exception:self.stop();self.status='Portal taşıyıcısı başlatılamadı; izin/kontrol açılmadı.';self.changed.emit()
 def _opened(self,epoch,data):
  if epoch!=self.generation or not self.pending:return
  if not isinstance(data,dict) or data.get('error'):
   self.stop();self.status='Portal izni reddedildi veya desteklenmedi; ekran/kontrol açılmadı.';self.changed.emit();return
  self.handle=data.get('session','');self.streams=unpack_dbus(data.get('streams',[]));self.fd=data.get('fd',-1)
  valid_streams=isinstance(self.streams,(list,tuple)) and bool(self.streams) and all(isinstance(s,(list,tuple)) and len(s)==2 and type(s[0])==int and s[0]>0 for s in self.streams)
  devices=unpack_dbus(data.get('devices',0))
  if not self.handle or not valid_streams or type(devices)!=int or devices&3!=3 or data.get('locked',True):
   self.stop();self.status='Ekran, klavye/fare veya kilit durumu doğrulanamadı; kontrol kapalı.';self.changed.emit();return
  self.pending=False;self.active=True;self.locked=False;self.timer.start(120000)
  self.status='Portal izni açık (en fazla 2 dakika). Kare okuyucu/uygulama odağı ayrıca doğrulanmalı.';self.changed.emit()
 def set_locked(self,locked):
  self.locked=bool(locked)
  if self.locked:self.stop();self.status='Oturum kilitlendi veya kilit durumu bilinmiyor; kontrol durdu.';self.changed.emit()
 def _guard(self,target,require_focus=True):
  try:focused=True if (target is None and not require_focus) else self.focus(target)
  except Exception:focused=False
  if not self.active or self.locked or not self.timer.isActive() or not focused:
   self.stop();raise PolicyError('Portal izni veya doğru pencere odağı doğrulanamadı; giriş gönderilmedi.')
 def pointer(self,target,x,y):
  self._guard(target)
  if not all(isinstance(n,(int,float)) and math.isfinite(n) and 0<=n<=8192 for n in (x,y)):raise PolicyError('Fare hedefi geçersiz.')
  try:self.transport.pointer(self.handle,self.streams[0][0],float(x),float(y))
  except Exception:self.stop();raise PolicyError('Fare olayı iletilemedi; kontrol durdu.') from None
 def key(self,target,keycode,state):
  self._guard(target)
  if type(keycode)!=int or not 1<=keycode<=255 or state not in (0,1):raise PolicyError('Klavye olayı geçersiz.')
  try:self.transport.key(self.handle,keycode,state)
  except Exception:self.stop();raise PolicyError('Klavye olayı iletilemedi; kontrol durdu.') from None
 def capture(self,target=None):
  self._guard(target,require_focus=target is not None)
  if self.frames is None:raise PolicyError('PipeWire kare okuyucu hazır değil; ekran görüldü varsayılmadı.')
  try:frame=self.frames.read(self.fd,self.streams[0][0])
  except Exception:self.stop();raise PolicyError('Ekran karesi okunamadı; kontrol durdu.') from None
  if not isinstance(frame,bytes) or not 1<=len(frame)<=8_000_000:raise PolicyError('Ekran karesi geçersiz veya boyut sınırı aşıldı.')
  self.frameReady.emit(frame);return frame
 @Slot()
 def recover(self):
  """Verify or refresh the active Portal session's PipeWire fd without requesting new user consent."""
  if not self.active or self.locked or not self.streams:
   return False
  if self.transport is not None and hasattr(self.transport, 'reopen_pipewire_remote') and self.handle:
   try:
    new_fd = int(self.transport.reopen_pipewire_remote(self.handle))
   except Exception:
    new_fd = -1
   if new_fd >= 0:
    try:
     os.fstat(new_fd)
    except OSError:
     try:os.close(new_fd)
     except OSError:pass
     new_fd = -1
   if new_fd >= 0:
    old_fd = self.fd
    self.fd = new_fd
    if hasattr(self.transport, 'fd') and getattr(self.transport, 'fd', -1) == old_fd:
     self.transport.fd = new_fd
    if old_fd >= 0 and old_fd != new_fd:
     try:os.close(old_fd)
     except OSError:pass
    return True
  if self.fd < 0:
   return False
  try:
   os.fstat(self.fd)
   return True
  except OSError:
   return False

 def stop(self):
  self.generation+=1;self.timer.stop();self.active=False;self.pending=False
  if self.transport:
   try:self.transport.close()
   except Exception:pass  # Session is invalidated locally even if the bus disappeared.
  self.fd=-1;self.handle='';self.streams=[];self.status='Masaüstü kontrolü kapalı.'
  self.changed.emit();self.stopped.emit()
 def close(self):self.stop()

class Response(QObject):
 def __init__(self,owner,path,callback):super().__init__(owner);self.owner=owner;self.path=path;self.callback=callback;self.done=False
 @Slot('uint','QVariantMap')
 def response(self,code,values):
  if self.done:return
  self.done=True;self.owner.disconnect_request(self)
  try:self.callback(unpack_dbus(values) if code==0 else {'error':True, 'cancelled':code==1})
  except Exception:
   self.owner.last_error='Portal yanıtı işlenemedi; oturum güvenli biçimde kapatıldı.'
   self.owner._internal_close=True
   try:self.owner.closed()
   finally:self.owner._internal_close=False
  finally:self.deleteLater()

class QtPortalTransport(QObject):
 """Real async DBus handshake; never instantiated until a direct permission gesture."""
 SERVICE='org.freedesktop.portal.Desktop';PATH='/org/freedesktop/portal/desktop'
 REMOTE='org.freedesktop.portal.RemoteDesktop';SCREEN='org.freedesktop.portal.ScreenCast'
 def __init__(self,parent=None):
  super().__init__(parent)
  from PySide6.QtDBus import QDBusConnection
  self.last_error=''
  self.bus=QDBusConnection.sessionBus();self.requests=[];self.watchers=[];self.session='';self.fd=-1;self.epoch=0;self.locked=True;self.lock_callback=None
 def call(self,interface,method,args,callback,path=None):
  from PySide6.QtDBus import QDBusMessage,QDBusPendingCallWatcher
  epoch=self.epoch;message=QDBusMessage.createMethodCall(self.SERVICE,path or self.PATH,interface,method);message.setArguments(args)
  watcher=QDBusPendingCallWatcher(self.bus.asyncCall(message,10000),self);self.watchers.append(watcher)
  def done(*_):
   reply=watcher.reply()
   if watcher in self.watchers:self.watchers.remove(watcher)
   watcher.deleteLater()
   if epoch==self.epoch:
    if reply.type()==QDBusMessage.MessageType.ErrorMessage:
     from ..diagnostics import sanitize
     self.last_error=interface+'.'+method+': '+sanitize(reply.errorName()+' '+reply.errorMessage())
    callback(None if reply.type()==QDBusMessage.MessageType.ErrorMessage else reply.arguments())
  watcher.finished.connect(done)
 def request(self,interface,method,args,options,callback):
  from PySide6.QtDBus import QDBusVariant
  token='yaver_'+uuid.uuid4().hex;sender=self.bus.baseService().lstrip(':').replace('.','_')
  path='/org/freedesktop/portal/desktop/request/'+sender+'/'+token
  receiver=Response(self,path,callback);self.requests.append(receiver)
  connected=self.bus.connect(self.SERVICE,path,'org.freedesktop.portal.Request','Response',receiver,SLOT('response(uint,QVariantMap)'))
  if not connected:callback({'error':True});return
  values=portal_options(self.bus,dict(options,handle_token=token))
  self.call(interface,method,args+[values],lambda result:receiver.response(2,{}) if result is None else None)
 def disconnect_request(self,receiver):
  self.bus.disconnect(self.SERVICE,receiver.path,'org.freedesktop.portal.Request','Response',receiver,SLOT('response(uint,QVariantMap)'))
  if receiver in self.requests:self.requests.remove(receiver)
 def begin(self,callback,locked):
  from PySide6.QtDBus import QDBusMessage,QDBusPendingCallWatcher,QDBusObjectPath
  self.close();self.lock_callback=locked;self.locked=True
  self.bus.connect('org.freedesktop.ScreenSaver','/ScreenSaver','org.freedesktop.ScreenSaver','ActiveChanged',self,SLOT('lock_changed(bool)'))
  msg=QDBusMessage.createMethodCall('org.freedesktop.ScreenSaver','/ScreenSaver','org.freedesktop.ScreenSaver','GetActive')
  watcher=QDBusPendingCallWatcher(self.bus.asyncCall(msg,3000),self);epoch=self.epoch
  def lock_known(*_):
   reply=watcher.reply();watcher.deleteLater()
   if epoch!=self.epoch:return
   if reply.type()==QDBusMessage.MessageType.ErrorMessage or not reply.arguments() or reply.arguments()[0] is not False:callback({'error':True});return
   self.locked=False
   self.request(self.REMOTE,'CreateSession',[],{'session_handle_token':'yaver_'+uuid.uuid4().hex},created)
  def created(data):
   if data.get('error'):callback(data);return
   handle=data.get('session_handle');self.session=handle.path() if hasattr(handle,'path') else str(handle or '')
   if not self.session.startswith('/org/freedesktop/portal/desktop/session/'):callback({'error':True});return
   self.bus.connect(self.SERVICE,self.session,'org.freedesktop.portal.Session','Closed',self,SLOT('closed()'))
   self.request(self.REMOTE,'SelectDevices',[QDBusObjectPath(self.session)],{'types':3,'persist_mode':0},devices)
  def devices(data):
   if data.get('error'):callback(data);return
   self.request(self.SCREEN,'SelectSources',[QDBusObjectPath(self.session)],{'types':2,'multiple':False},sources)
  def sources(data):
   if data.get('error'):callback(data);return
   self.request(self.REMOTE,'Start',[QDBusObjectPath(self.session),''],{},started)
  def started(data):
   if data.get('error'):callback(data);return
   def opened(result):
    if not result or not hasattr(result[0],'fileDescriptor'):callback({'error':True});return
    try:self.fd=os.dup(result[0].fileDescriptor())
    except OSError:callback({'error':True});return
    streams=unpack_dbus(data.get('streams',[]))
    callback({'session':self.session,'streams':streams,'devices':unpack_dbus(data.get('devices',0)),'fd':self.fd,'locked':self.locked})
   self.call(self.SCREEN,'OpenPipeWireRemote',[QDBusObjectPath(self.session),{}],opened)
  watcher.finished.connect(lock_known)
 @Slot(bool)
 def lock_changed(self,value):
  self.locked=value
  if value and self.lock_callback:self.lock_callback()
 @Slot()
 def closed(self):
  if self.lock_callback:self.lock_callback()
 def reopen_pipewire_remote(self,session_handle='',*,timeout_ms=3000):
  """Open a fresh PipeWire remote fd on an already-authorized active Portal session (no user dialog)."""
  from PySide6.QtDBus import QDBusMessage,QDBusObjectPath
  handle=str(session_handle or self.session or '')
  if not handle.startswith('/org/freedesktop/portal/desktop/session/'):
   self.last_error='ScreenCast.OpenPipeWireRemote: geçerli aktif portal oturumu yok.'
   return -1
  msg=QDBusMessage.createMethodCall(self.SERVICE,self.PATH,self.SCREEN,'OpenPipeWireRemote')
  msg.setArguments([QDBusObjectPath(handle),{}])
  reply=dbus_wait.call(self.bus,msg,max(500,int(timeout_ms or 3000)))
  if reply.type()==QDBusMessage.MessageType.ErrorMessage:
   from ..diagnostics import sanitize
   self.last_error=self.SCREEN+'.OpenPipeWireRemote: '+sanitize(reply.errorName()+' '+reply.errorMessage())
   return -1
  args=reply.arguments() if hasattr(reply,'arguments') else []
  if not args or not hasattr(args[0],'fileDescriptor'):
   self.last_error=self.SCREEN+'.OpenPipeWireRemote: geçerli dosya tanıtıcısı dönmedi.'
   return -1
  try:
   new_fd=os.dup(args[0].fileDescriptor())
   os.fstat(new_fd)
   return new_fd
  except OSError as exc:
   self.last_error=self.SCREEN+f'.OpenPipeWireRemote: fd kopyalanamadı ({exc}).'
   return -1
 def pointer(self,handle,node,x,y):
  from PySide6.QtDBus import QDBusObjectPath
  self.call(self.REMOTE,'NotifyPointerMotionAbsolute',[QDBusObjectPath(handle),{},node,x,y],lambda result:self.closed() if result is None else None)
 def key(self,handle,key,state):
  from PySide6.QtDBus import QDBusObjectPath
  self.call(self.REMOTE,'NotifyKeyboardKeycode',[QDBusObjectPath(handle),{},key,state],lambda result:self.closed() if result is None else None)
 def close(self):
  from PySide6.QtDBus import QDBusMessage
  self.epoch+=1
  for receiver in list(self.requests):
   self.bus.asyncCall(QDBusMessage.createMethodCall(self.SERVICE,receiver.path,'org.freedesktop.portal.Request','Close'),1000)
   receiver.done=True;self.disconnect_request(receiver);receiver.deleteLater()
  if self.session:
   self.bus.disconnect(self.SERVICE,self.session,'org.freedesktop.portal.Session','Closed',self,SLOT('closed()'))
   self.bus.asyncCall(QDBusMessage.createMethodCall(self.SERVICE,self.session,'org.freedesktop.portal.Session','Close'),1000)
  self.bus.disconnect('org.freedesktop.ScreenSaver','/ScreenSaver','org.freedesktop.ScreenSaver','ActiveChanged',self,SLOT('lock_changed(bool)'))
  if self.fd>=0:os.close(self.fd)
  self.fd=-1;self.session='';self.lock_callback=None

"""Warm Pocket subprocess + Google Chirp 3 HD worker + independent Piper fallback; stale replies cannot speak."""
from ..paths import project_root as _yaver_root
import json
import os
import time
from pathlib import Path
from PySide6.QtCore import QObject, Signal, QProcess
from ..jobs import JsonWorker
from ..workload_state import light_profile
from ..workload_state import NEEDS_MIB, fits_in_memory
from .chirp3 import CHIRP3_DEFAULT_MONTHLY_LIMIT_CHARS, CHIRP3_DEFAULT_VOICE, sanitize_chirp3_voice_id
from .pocket import assets
from .providers import spoken_text


def voice_threads():
    """Four, but never more than the processor has: extra ones only wait for each other."""
    return min(4, len(os.sched_getaffinity(0)))


class PocketJob(JsonWorker):
    chunkReady = Signal(dict)

    def __init__(self,parent=None,idle_ms=45_000):
        super().__init__('',parent,idle_ms=idle_ms)
        self._default_idle_ms = max(1_000, int(idle_ms))
        self._keep_warm = False
        env = self.process.processEnvironment()
        env.insert('MALLOC_ARENA_MAX', '2')
        env.insert('OMP_NUM_THREADS', str(voice_threads()))
        self.process.setProcessEnvironment(env)
        self.identity=0

    def set_keep_warm(self, warm: bool, *, warm_idle_ms: int = 180_000, default_idle_ms: int = 25_000) -> None:
        """Keep Pocket subprocess warm during active voice sessions; restore short idle retirement afterwards."""
        self._keep_warm = bool(warm)
        self._default_idle_ms = max(1_000, int(default_idle_ms))
        target_ms = max(1_000, int(warm_idle_ms)) if self._keep_warm else self._default_idle_ms
        self.idle_timer.setInterval(target_ms)
        env = self.process.processEnvironment()
        env.insert('YAVER_POCKET_IDLE_UNLOAD_S', str(max(15, target_ms // 1000)))
        self.process.setProcessEnvironment(env)
        if not self._closed and not self.busy and self.process.state() != QProcess.ProcessState.NotRunning:
            self.idle_timer.start(target_ms)

    def submit(self,request,timeout=90000):
        if self.busy: return False
        self.identity+=1
        buffered=self.buffer if self.process.state()!=QProcess.ProcessState.NotRunning else b''
        accepted=super().submit(dict(request,id=self.identity),timeout)
        self.buffer=buffered
        return accepted

    def _arm_idle(self):
        if (not self._closed and not self.busy and self.idle_timer.interval() > 0
                and self.process.state() != QProcess.ProcessState.NotRunning):
            self.idle_timer.start()

    def _retire_idle(self):
        if not self._closed and not self.busy:
            self.shutdown()

    def _read(self):
        self.buffer+=bytes(self.process.readAllStandardOutput())
        if len(self.buffer)>self.limit: self._fail('Pocket TTS çıktı sınırı aşıldı.');return
        while b'\n' in self.buffer:
            line,self.buffer=self.buffer.split(b'\n',1)
            try:
                value=json.loads(line)
                if not isinstance(value,dict): raise ValueError
            except (ValueError,TypeError): self._fail('Pocket TTS yanıtı geçersiz.');return
            if not self.busy or value.get('id')!=self.identity: continue
            if value.get('chunk') is True and not value.get('error'):
                if self.timer.interval() > 0:
                    self.timer.start()
                self.chunkReady.emit(value)
                continue
            self.timer.stop();self.busy=False
            self._arm_idle()
            if value.get('error'): self.failed.emit('Pocket TTS üretimi başarısız; Piper yedeği deneniyor.')
            else: self.result.emit(value)

    def cancel(self):
        if self.busy and self.process.state()==QProcess.ProcessState.Running:
            self.process.write((json.dumps({'op':'cancel','id':self.identity})+'\n').encode())
        self.busy=False;self.cancelled=True;self.request=None;self.timer.stop()
        self._arm_idle()

    def shutdown(self): JsonWorker.cancel(self)

    def _fail(self,message):
        self.shutdown();self.failed.emit(message)


class SpeechSynthesis(QObject):
    result=Signal(dict);chunkReady=Signal(dict);failed=Signal(str);diagnostic=Signal(str,dict)

    def __init__(self,preferences,parent=None,pocket=None,piper=None,chirp3=None,clock=None):
        super().__init__(parent)
        self.preferences=preferences
        self.pocket=pocket or PocketJob(self, idle_ms=25_000)
        self.piper=piper or JsonWorker('yaver_linux.audio.worker',self,idle_ms=30_000)
        self.chirp3=chirp3 or JsonWorker('yaver_linux.audio.chirp3_worker',self,idle_ms=45_000)
        self.pocket.result.connect(self._pocket_result)
        if hasattr(self.pocket, 'chunkReady'):
            self.pocket.chunkReady.connect(self._pocket_chunk)
        self.pocket.failed.connect(self._fallback)
        self.piper.result.connect(self._piper_result)
        self.piper.failed.connect(self._failed)
        self.chirp3.result.connect(self._chirp3_result)
        self.chirp3.failed.connect(self._chirp3_fallback)
        self.busy=False;self.request=None;self.engine='';self._pocket_unavailable=False
        self._chirp3_unavailable=False;self._chirp3_retry_after=0.0;self._chirp3_last_error=''
        self._chirp3_req_id=0
        self.clock=clock or time.monotonic
        self._retry_after=0;self._restart_attempts=0;self._small_voice=False

    def _quota_db_path(self) -> str:
        pref_path = getattr(self.preferences, 'path', None)
        if pref_path is not None:
            return str(Path(pref_path).parent / 'chirp3-usage.sqlite3')
        return str(_yaver_root() / '.runtime' / 'chirp3-usage.sqlite3')

    def submit(self,request,**kwargs):
        if self.busy: return False
        self.busy=True;self.request=dict(request)
        selected=self.preferences.values.get('ttsEngine','pocket')
        if selected=='chirp3' and self._chirp3_unavailable and self.clock()>=self._chirp3_retry_after:
            self._chirp3_unavailable=False
        if selected=='chirp3' and not self._chirp3_unavailable:
            self.engine='chirp3'
            self._chirp3_req_id+=1
            voice_override = request.get('chirp3Voice') or self.preferences.values.get('chirp3Voice', CHIRP3_DEFAULT_VOICE)
            payload = {
                'op': 'tts',
                'id': self._chirp3_req_id,
                'text': spoken_text(request['text']),
                'voice': sanitize_chirp3_voice_id(voice_override),
                'speed': float(request.get('speed', self.preferences.values.get('speechRate', 0.95))),
                'monthlyLimit': int(self.preferences.values.get('chirp3MonthlyLimit', CHIRP3_DEFAULT_MONTHLY_LIMIT_CHARS)),
                'allowPaidOverage': bool(self.preferences.values.get('chirp3AllowPaidOverage', False)),
                'quotaDb': self._quota_db_path(),
            }
            if self.chirp3.submit(payload, timeout=25000) is False:
                self._chirp3_fallback('Google Chirp 3 HD işçisi meşgul; yerel sese geçiliyor.')
            return True
        if selected=='pocket' and self._pocket_unavailable and self._restart_attempts<2 and self.clock()>=self._retry_after:
            self._restart_attempts+=1;self._pocket_unavailable=False
            self.diagnostic.emit('Pocket TTS kontrollü yeniden başlatılıyor',{'attempt':self._restart_attempts})
        if selected=='pocket' and not self._pocket_unavailable and not self._small_voice_speaks():
            self._submit_pocket()
        else:
            self.engine='piper';self._submit_piper()
        return True

    def _small_voice_speaks(self):
        """The natural voice does not fit in the free memory and the small one is installed."""
        if getattr(self.pocket, 'warm', False):
            self._small_voice = False
        elif not (self._small_voice and getattr(self.piper, 'warm', False)):
            self._small_voice = Path(str(self.request.get('model') or '')).is_file() and (light_profile() or not fits_in_memory(NEEDS_MIB['pocket']))
        return self._small_voice

    def _submit_pocket(self):
        self.engine='pocket'
        try:
            python,model=assets(self.preferences.values)
            self.pocket.command=[python,str(Path(__file__).with_name('pocket_worker.py'))]
            payload = dict(
                self.request,
                model=model,
                text=spoken_text(self.request['text']),
                voice=self.preferences.values.get('pocketVoice','male_1'),
            )
            if 'stream' not in payload and hasattr(self.pocket, 'chunkReady'):
                payload['stream'] = True
            if self.pocket.submit(payload) is False:
                self._fallback('Pocket TTS meşgul.')
        except (ValueError,OSError): self._fallback('Pocket TTS yerel ortamı hazır değil.')

    def _chirp3_fallback(self,message):
        if not self.busy or self.engine!='chirp3': return
        self._chirp3_unavailable=True
        self._chirp3_last_error=str(message or 'Google Chirp 3 HD kullanılamadı.')
        self._chirp3_retry_after=self.clock()+60
        self.diagnostic.emit(f'{self._chirp3_last_error} Otomatik yerel sese geçildi.',{'fallback':'local'})
        if not self._pocket_unavailable and not self._small_voice_speaks():
            self._submit_pocket()
        else:
            self.engine='piper';self._submit_piper()

    def _chirp3_result(self,value):
        if not self.busy or self.engine!='chirp3': return
        if value.get('cancelled'):
            self.busy=False;self.request=None
            return
        if value.get('error'):
            self._chirp3_fallback(str(value.get('error')))
            return
        self._chirp3_unavailable=False
        self._chirp3_last_error=''
        self._complete(dict(value,engine='chirp3'))

    def _fallback(self,message):
        if not self.busy or self.engine!='pocket': return
        self._pocket_unavailable=True
        self._retry_after=self.clock()+30
        self.pocket.shutdown()
        self.diagnostic.emit('Pocket TTS kullanılamadı; Piper yedeği seçildi, sınırlı yeniden deneme bekleyecek',{})
        self.engine='piper';self._submit_piper()

    def _submit_piper(self):
        if self.piper.submit(self.request) is False:
            self._failed('Piper yedek motoru meşgul; ses bağlantısını yeniden dene.')

    def _pocket_chunk(self, value):
        if self.busy and self.engine == 'pocket':
            self._restart_attempts = 0
            self.chunkReady.emit(dict(value, engine='pocket'))

    def _pocket_result(self,value):
        if self.busy and self.engine=='pocket':
            self._restart_attempts=0
            self._complete(value)

    def _piper_result(self,value):
        if self.busy and self.engine=='piper': self._complete(dict(value,engine='piper'))

    def _complete(self,value):
        self.busy=False;self.request=None;self.result.emit(value)

    def _failed(self,message):
        if self.busy:
            self.busy=False;self.request=None;self.failed.emit(message)

    def cancel(self):
        self.busy=False;self.request=None
        self.pocket.cancel()
        if getattr(self.piper,'busy',False): self.piper.cancel()
        if getattr(self.chirp3,'busy',False): self.chirp3.cancel()

    def reset(self):
        self.cancel();self._pocket_unavailable=False;self._restart_attempts=0;self._retry_after=0
        self._chirp3_unavailable=False;self._chirp3_retry_after=0.0;self._chirp3_last_error=''

    def set_keep_warm(self, warm: bool, *, warm_idle_ms: int = 180_000, default_idle_ms: int = 25_000) -> None:
        """Keep local TTS workers warm across turns during active voice conversations."""
        if hasattr(self.pocket, 'set_keep_warm'):
            self.pocket.set_keep_warm(warm, warm_idle_ms=warm_idle_ms, default_idle_ms=default_idle_ms)
        target_piper = max(1_000, int(warm_idle_ms)) if warm else 30_000
        if isinstance(self.piper, JsonWorker) and not self.piper._closed:
            self.piper.idle_timer.setInterval(target_piper)
            if not self.piper.busy and self.piper.process.state() != QProcess.ProcessState.NotRunning:
                self.piper.idle_timer.start(target_piper)

    def schedule_idle_unload(self, delay_ms: int = 15_000) -> None:
        """Arm a shorter idle retirement when no active voice session is running."""
        d = max(1_000, int(delay_ms))
        for worker in (self.pocket, self.piper, self.chirp3):
            if (
                isinstance(worker, JsonWorker)
                and not worker._closed
                and not worker.busy
                and worker.process.state() != QProcess.ProcessState.NotRunning
            ):
                worker.idle_timer.start(d)

    def release_idle(self):
        for worker in (self.piper, self.pocket, self.chirp3):
            if isinstance(worker, JsonWorker):
                worker.release_idle()

    def close(self):
        self.cancel();self.pocket.shutdown()
        for worker in (self.piper, self.chirp3):
            if hasattr(worker,'close'): worker.close()
            else: worker.cancel()

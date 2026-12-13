"""Warm Pocket subprocess + independent Piper fallback; stale replies cannot speak."""
import json
import time
from pathlib import Path
from PySide6.QtCore import QObject, Signal, QProcess
from ..jobs import JsonWorker
from .pocket import assets
from .providers import spoken_text


class PocketJob(JsonWorker):
    def __init__(self,parent=None,idle_ms=45_000):
        super().__init__('',parent,idle_ms=idle_ms)
        env = self.process.processEnvironment()
        env.insert('MALLOC_ARENA_MAX', '2')
        env.insert('OMP_NUM_THREADS', '4')
        self.process.setProcessEnvironment(env)
        self.identity=0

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
    result=Signal(dict);failed=Signal(str);diagnostic=Signal(str,dict)

    def __init__(self,preferences,parent=None,pocket=None,piper=None,clock=None):
        super().__init__(parent)
        self.preferences=preferences
        self.pocket=pocket or PocketJob(self, idle_ms=25_000)
        self.piper=piper or JsonWorker('yaver_linux.audio.worker',self,idle_ms=30_000)
        self.pocket.result.connect(self._pocket_result)
        self.pocket.failed.connect(self._fallback)
        self.piper.result.connect(self._piper_result)
        self.piper.failed.connect(self._failed)
        self.busy=False;self.request=None;self.engine='';self._pocket_unavailable=False
        self.clock=clock or time.monotonic
        self._retry_after=0;self._restart_attempts=0

    def submit(self,request,**kwargs):
        if self.busy: return False
        self.busy=True;self.request=dict(request)
        selected=self.preferences.values.get('ttsEngine','pocket')
        if selected=='pocket' and self._pocket_unavailable and self._restart_attempts<2 and self.clock()>=self._retry_after:
            self._restart_attempts+=1;self._pocket_unavailable=False
            self.diagnostic.emit('Pocket TTS kontrollü yeniden başlatılıyor',{'attempt':self._restart_attempts})
        if selected=='pocket' and not self._pocket_unavailable:
            self.engine='pocket'
            try:
                python,model=assets(self.preferences.values)
                self.pocket.command=[python,str(Path(__file__).with_name('pocket_worker.py'))]
                if self.pocket.submit(dict(request,model=model,text=spoken_text(request['text']),
                                        voice=self.preferences.values.get('pocketVoice','male_1'))) is False:
                    self._fallback('Pocket TTS meşgul.')
            except (ValueError,OSError): self._fallback('Pocket TTS yerel ortamı hazır değil.')
        else:
            self.engine='piper';self._submit_piper()
        return True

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

    def reset(self):
        self.cancel();self._pocket_unavailable=False;self._restart_attempts=0;self._retry_after=0

    def schedule_idle_unload(self, delay_ms: int = 15_000) -> None:
        """Arm a shorter idle retirement when no active voice session is running."""
        d = max(1_000, int(delay_ms))
        for worker in (self.pocket, self.piper):
            if (
                isinstance(worker, JsonWorker)
                and not worker._closed
                and not worker.busy
                and worker.process.state() != QProcess.ProcessState.NotRunning
            ):
                worker.idle_timer.start(d)

    def release_idle(self):
        for worker in (self.piper, self.pocket):
            if isinstance(worker, JsonWorker):
                worker.release_idle()

    def close(self):
        self.cancel();self.pocket.shutdown()
        if hasattr(self.piper,'close'): self.piper.close()
        else: self.piper.cancel()

"""Killable Qt audio boundary: broken desktop audio services cannot hang GUI shutdown."""
import atexit
import base64
import json
import sys
import weakref
from PySide6.QtCore import QCoreApplication, QObject, QProcess, QTimer, Signal, QProcessEnvironment
from ..diagnostics import sanitize
from .aec import cleanup_worker_aec

_LIVE_AUDIO_PROCESSES: weakref.WeakSet = weakref.WeakSet()


def _cleanup_live_audio_processes():
    for proc in list(_LIVE_AUDIO_PROCESSES):
        try:
            proc.close()
        except RuntimeError:
            pass


atexit.register(_cleanup_live_audio_processes)


class AudioProcess(QObject):
    utterance=Signal(bytes); earlyUtterance=Signal(bytes); bargeIn=Signal(float); level=Signal(float); outputLevel=Signal(float)
    wakeWordDetected=Signal(float,str,float); wakeWordBurst=Signal(bytes,float,str,float)
    inputActive=Signal(bool); playbackDone=Signal(); failed=Signal(str); devices=Signal(list,list)
    diagnostic=Signal(str,dict)
    supports_full_duplex = True

    def __init__(self, parent=None, command=None, *, idle_ms=15_000):
        super().__init__(parent)
        self.command=command or [sys.executable,'-m','yaver_linux.audio.device_worker']
        self.process=QProcess(self)
        env=QProcessEnvironment.systemEnvironment()
        env.insert('QT_QPA_PLATFORM','offscreen')
        env.insert('MALLOC_ARENA_MAX','2')
        env.insert('PULSE_PROP_application.name','Yaver Linux')
        env.insert('PULSE_PROP_application.icon_name','yaver-linux')
        self.process.setProcessEnvironment(env)
        self.process.started.connect(self._flush)
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.readyReadStandardError.connect(self._stderr)
        self.process.errorOccurred.connect(self._broken)
        self.process.finished.connect(self._broken)
        self.timer=QTimer(self); self.timer.setSingleShot(True); self.timer.setInterval(8000)
        self.timer.timeout.connect(lambda: self._fail('Ses servisi yanıt vermedi. Mikrofon açılmadı veya durduruldu.'))
        self.idle_timer=QTimer(self); self.idle_timer.setSingleShot(True); self.idle_timer.setInterval(max(0,int(idle_ms)))
        self.idle_timer.timeout.connect(self._retire_idle)
        self.buffer=b''; self.queue=[]; self.closing=False; self.sequence=0; self.pending=set()
        self._input_active=False; self._playing=False
        self._capture_used = False
        self._worker_pid = 0
        self._last_utterance_sequence = 0
        self._closed=False
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.close)
        _LIVE_AUDIO_PROCESSES.add(self)
        atexit.unregister(_cleanup_live_audio_processes)
        atexit.register(_cleanup_live_audio_processes)

    def _arm_idle(self):
        if (not self._closed and not self.closing and not self._input_active and not self._playing
                and not self.pending and self.idle_timer.interval() > 0
                and self.process.state() != QProcess.ProcessState.NotRunning):
            self.idle_timer.start()

    def _retire_idle(self):
        if not self._closed and not self._input_active and not self._playing and not self.pending:
            self.close(permanent=False)

    def _send(self, data):
        if self._closed:
            return
        self.closing=False
        self.idle_timer.stop()
        self.sequence+=1
        data=dict(data,id=self.sequence)
        self.pending.add(self.sequence)
        if self.process.state()==QProcess.ProcessState.Running:
            self.process.write((json.dumps(data)+'\n').encode())
        else:
            self.queue.append(data)
            if self.process.state()==QProcess.ProcessState.NotRunning:
                atexit.unregister(_cleanup_live_audio_processes)
                atexit.register(_cleanup_live_audio_processes)
                self.process.start(self.command[0],self.command[1:])
        self.timer.start()

    def _flush(self):
        self._worker_pid = self.process.processId()
        self._last_utterance_sequence = 0
        for data in self.queue: self.process.write((json.dumps(data)+'\n').encode())
        self.queue=[]

    def _read(self):
        self.buffer+=bytes(self.process.readAllStandardOutput())
        if len(self.buffer)>2_000_000: self._fail('Ses aygıtı çıktı sınırını aştı.'); return
        while b'\n' in self.buffer:
            raw,self.buffer=self.buffer.split(b'\n',1)
            try:
                event=json.loads(raw); kind=event['event']
                if kind=='ack':
                    self.pending.discard(event.get('id'))
                    if not self.pending:
                        self.timer.stop()
                        self._arm_idle()
                elif kind == 'utterance':
                    sequence = event.get('sequence')
                    if sequence is not None:
                        if type(sequence) is not int or sequence < 1:
                            raise ValueError('Geçersiz ses kesiti sırası.')
                        if sequence <= self._last_utterance_sequence:
                            continue
                        self._last_utterance_sequence = sequence
                    self.utterance.emit(base64.b64decode(event['pcm'], validate=True))
                elif kind=='early_utterance':
                    self.earlyUtterance.emit(base64.b64decode(event['pcm'], validate=True))
                elif kind=='barge_in':
                    self._playing=False
                    self.bargeIn.emit(float(event.get('cut_ms',0.0)))
                elif kind=='wake_detected':
                    self.wakeWordDetected.emit(float(event.get('score',0.0)),str(event.get('engine','')),float(event.get('latency_ms',0.0)))
                elif kind=='wake_burst':
                    self.wakeWordBurst.emit(base64.b64decode(event['pcm'],validate=True),float(event.get('score',0.0)),str(event.get('engine','')),float(event.get('latency_ms',0.0)))
                elif kind=='level': self.level.emit(float(event['value']))
                elif kind=='outputLevel': self.outputLevel.emit(float(event['value']))
                elif kind=='active':
                    self._input_active=bool(event['value'])
                    if self._input_active: self.idle_timer.stop()
                    else: self._arm_idle()
                    self.inputActive.emit(self._input_active)
                elif kind=='done':
                    self._playing=False
                    self._arm_idle()
                    self.playbackDone.emit()
                elif kind=='devices':
                    self._arm_idle()
                    self.devices.emit(event['inputs'],event['outputs'])
                elif kind=='diagnostic': self.diagnostic.emit(str(event['message'])[:100],event.get('data',{}))
                elif kind=='error': self._fail(str(event['message'])[:300]); return
            except (ValueError,TypeError,KeyError):
                self._fail('Ses aygıtı yanıtı geçersiz.'); return

    def _broken(self, *_):
        if not self.closing: self._fail('Ses aygıtı süreci başlatılamadı veya kapandı.')

    def _stderr(self):
        detail=sanitize(bytes(self.process.readAllStandardError()).decode('utf-8',errors='replace')).strip()
        if detail: self.diagnostic.emit('Ses süreci tanılama çıktısı', {'detail':detail[-400:]})

    def _fail(self, message):
        self.close(permanent=False); self.failed.emit(message)

    def refresh(self): self._send({'op':'refresh'})
    def configure_capture(self, continuous, silence_ms, threshold, output_device=''):
        self._send({'op':'capture_config','continuous':bool(continuous),'silence_ms':silence_ms,'threshold':threshold,'output_device':str(output_device or '')})
    def set_barge_in(self, enabled):
        if self.process.state()!=QProcess.ProcessState.NotRunning:
            self._send({'op':'set_barge_in','enabled':bool(enabled)})
    def configure_wake_word(self, enabled, sensitivity=0.50, model_dir='', *, keep_input=False):
        if enabled and self._capture_used and not self._input_active and not self._playing:
            # Drop native resampler, AEC and conversation VAD allocations before standby.
            self.close(permanent=False)
        if enabled or self.process.state()!=QProcess.ProcessState.NotRunning:
            self._send({
                'op': 'wake_config',
                'enabled': bool(enabled),
                'sensitivity': float(sensitivity),
                'model_dir': str(model_dir or ''),
                'keep_input': bool(keep_input),
            })
    def start_wake_standby(self, device=''):
        self._input_active=True; self.idle_timer.stop()
        self._send({'op':'start_wake','device':str(device or '')})
    def stop_wake_standby(self):
        self._input_active=False
        if self.process.state()!=QProcess.ProcessState.NotRunning:
            self._send({'op':'stop_wake'})
    def start_input(self, device):
        self._capture_used = True
        self._input_active=True; self.idle_timer.stop()
        self._send({'op':'start','device':device})
    def finish_input(self): self._send({'op':'finish'})
    def stop_input(self):
        self._input_active=False
        discarded=[request['id'] for request in self.queue if request['op'] in ('capture_config','set_barge_in','start','finish')]
        self.queue=[request for request in self.queue if request['id'] not in discarded]
        self.pending.difference_update(discarded)
        if not self.pending: self.timer.stop()
        if self.process.state()!=QProcess.ProcessState.NotRunning: self._send({'op':'stop_input'})
    def stop_output(self):
        self._playing=False
        if self.process.state()!=QProcess.ProcessState.NotRunning: self._send({'op':'stop_output'})
    def set_output_volume(self, volume):
        if self._playing and self.process.state()==QProcess.ProcessState.Running:
            self._send({'op':'set_output_volume','volume':max(0.0,min(1.0,float(volume)))})
    def play(self, pcm, rate, device, volume, *, keep_input=False, epoch=0):
        self._playing=True; self.idle_timer.stop()
        self._send({'op':'play','pcm':base64.b64encode(pcm).decode(),'rate':rate,'device':device,'volume':volume,'keep_input':bool(keep_input),'epoch':int(epoch or 0)})

    def close(self, *, permanent=True):
        worker_pid, self._worker_pid = self._worker_pid, 0
        self.closing=True
        self._input_active=False; self._playing=False
        self._capture_used = False
        if permanent:
            self._closed=True
            _LIVE_AUDIO_PROCESSES.discard(self)
            app = QCoreApplication.instance()
            if app is not None:
                try:
                    app.aboutToQuit.disconnect(self.close)
                except (RuntimeError, TypeError):
                    pass
        try:
            from shiboken6 import isValid
            if isValid(self.timer):
                self.timer.stop()
            if isValid(self.idle_timer):
                self.idle_timer.stop()
        except Exception:
            pass
        self.queue=[]; self.buffer=b''; self.pending.clear()
        try:
            from shiboken6 import isValid
            if isValid(self) and isValid(self.process):
                if permanent:
                    for sig in (
                        self.process.started,
                        self.process.readyReadStandardOutput,
                        self.process.readyReadStandardError,
                        self.process.errorOccurred,
                        self.process.finished,
                    ):
                        try:
                            sig.disconnect()
                        except (RuntimeError, TypeError):
                            pass
                if self.process.state()!=QProcess.ProcessState.NotRunning:
                    self.process.closeWriteChannel()
                    if not self.process.waitForFinished(800):
                        self.process.kill()
                        self.process.waitForFinished(1500)
                if self.process.exitStatus() == QProcess.ExitStatus.CrashExit or self.process.exitCode() != 0:
                    cleanup_worker_aec(worker_pid)
        except Exception:
            pass
        try:
            from shiboken6 import isValid
            if isValid(self):
                self.inputActive.emit(False); self.level.emit(0); self.outputLevel.emit(0)
        except Exception:
            pass

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

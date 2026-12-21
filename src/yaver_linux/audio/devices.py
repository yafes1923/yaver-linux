"""Qt audio sidecar owns devices/PCM/VAD; no capture before start_input."""
from array import array
import math
import sys
import subprocess
import time
from PySide6.QtCore import QCoreApplication, QObject, Signal, Slot, QBuffer, QByteArray, QIODevice, QTimer, QEventLoop
from .aec import PipeWireEchoCanceller, decode_qt_device_id
from .vad import rms, VoiceDetector
from .wake_word import WakeWordMonitor


def output_pcm(pcm, source_rate, target_rate, channels):
    """Convert mono int16 PCM to the negotiated sink format, preserving L/R."""
    if channels not in (1,2) or not 8000 <= source_rate <= 48000 or not 8000 <= target_rate <= 48000 or len(pcm)%2:
        raise ValueError('Desteklenmeyen ses çıkış biçimi.')
    if not pcm:
        return b''
    try:
        import numpy as np
    except ImportError:
        np = None
    if np is not None:
        arr = np.frombuffer(pcm, dtype='<i2')
        if source_rate != target_rate and arr.size:
            out_len = round(arr.size * target_rate / source_rate)
            if out_len <= 0:
                arr = np.empty(0, dtype='<i2')
            else:
                positions = np.arange(out_len, dtype=np.float64) * (source_rate / target_rate)
                left = np.minimum(positions.astype(np.int64), arr.size - 1)
                right = np.minimum(left + 1, arr.size - 1)
                frac = positions - left
                interp = arr[left].astype(np.float64) * (1.0 - frac) + arr[right].astype(np.float64) * frac
                arr = np.clip(np.rint(interp), -32768, 32767).astype('<i2')
        if channels == 2 and arr.size:
            arr = np.repeat(arr, 2)
        return arr.tobytes()
    values=array('h',pcm)
    if sys.byteorder!='little': values.byteswap()
    if source_rate!=target_rate and values:
        converted=array('h')
        for index in range(round(len(values)*target_rate/source_rate)):
            position=index*source_rate/target_rate
            left=min(int(position),len(values)-1)
            fraction=position-left
            value=values[left]*(1-fraction)+values[min(left+1,len(values)-1)]*fraction
            converted.append(round(value))
        values=converted
    if channels==2:
        stereo=array('h')
        for value in values: stereo.extend((value,value))
        values=stereo
    if sys.byteorder!='little': values.byteswap()
    return values.tobytes()


def output_format(device, rate):
    from PySide6.QtMultimedia import QAudioFormat
    preferred=device.preferredFormat().sampleRate()
    for channels in (2,1):
        for candidate in dict.fromkeys((rate,preferred)):
            if not 8000<=candidate<=48000: continue
            fmt=QAudioFormat()
            fmt.setSampleRate(candidate)
            fmt.setChannelConfig(QAudioFormat.ChannelConfig.ChannelConfigStereo if channels==2 else QAudioFormat.ChannelConfig.ChannelConfigMono)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            if device.isFormatSupported(fmt): return fmt
    raise ValueError('Çıkış cihazı mono/stereo PCM biçimini desteklemiyor. Başka bir çıkış seç.')


class PcmNormalizer:
    """Streaming mono PCM16 at 16 kHz, with anti-alias filtering when resampling."""
    def __init__(self,rate,channels,kind):
        if not 8000<=rate<=192000 or not 1<=channels<=16 or kind not in ('int16','int32','float','uint8'):
            raise ValueError('Mikrofon PCM biçimi geçersiz.')
        self.rate,self.channels,self.kind=rate,channels,kind
        self.pending=b'';self.resampler=None;self.samples_seen=0
        if rate!=16000:
            from av.audio.resampler import AudioResampler
            self.resampler=AudioResampler(format='s16',layout='mono',rate=16000)

    def convert(self,data):
        width={'int16':2,'int32':4,'float':4,'uint8':1}[self.kind]
        self.pending+=data
        size=len(self.pending)//(width*self.channels)*(width*self.channels)
        raw,self.pending=self.pending[:size],self.pending[size:]
        if self.rate==16000 and self.channels==1 and self.kind=='int16':
            return raw
        values=None
        mono_bytes=None
        try:
            import numpy as np
            np_dtype={'int16':'<i2','int32':'<i4','float':'<f4','uint8':'u1'}[self.kind]
            arr=np.frombuffer(raw,dtype=np_dtype)
            if self.channels>1:
                arr=arr.reshape(-1,self.channels).mean(axis=1,dtype=np.float32)
            else:
                arr=arr.astype(np.float32,copy=False)
            if self.kind=='uint8':
                arr=(arr-128.0)/128.0
            elif self.kind=='int16':
                arr=arr*(1.0/32768.0)
            elif self.kind=='int32':
                arr=arr*(1.0/2147483648.0)
            arr=np.nan_to_num(arr,nan=0.0,posinf=1.0,neginf=-1.0)
            np.clip(arr,-1.0,1.0,out=arr)
            if arr.size==0:
                return b''
            if self.resampler is None:
                return np.rint(arr*32768.0).clip(-32768,32767).astype('<i2').tobytes()
            mono_len=int(arr.size)
            mono_bytes=arr.astype('<f4',copy=False).tobytes()
        except Exception:
            values=array({'int16':'h','int32':'i','float':'f','uint8':'B'}[self.kind],raw)
            if sys.byteorder!='little' and width>1:values.byteswap()
            scale={'int16':32768,'int32':2147483648,'float':1,'uint8':128}[self.kind]
            mono=array('f')
            for i in range(0,len(values),self.channels):
                value=sum(values[i:i+self.channels])/self.channels
                if self.kind=='uint8':value-=128
                mono.append(max(-1,min(1,value/scale)) if math.isfinite(value) else 0)
            if not mono:return b''
            if self.resampler is None:
                output=array('h',(max(-32768,min(32767,round(value*32768))) for value in mono))
                if sys.byteorder!='little':output.byteswap()
                return output.tobytes()
            mono_len=len(mono)
            mono_bytes=mono.tobytes()
        from av import AudioFrame
        from fractions import Fraction
        frame=AudioFrame(format='fltp',layout='mono',samples=mono_len)
        frame.sample_rate=self.rate;frame.time_base=Fraction(1,self.rate);frame.pts=self.samples_seen
        self.samples_seen+=mono_len
        frame.planes[0].update(mono_bytes)
        return b''.join(converted.to_ndarray().astype('<i2').tobytes() for converted in self.resampler.resample(frame))

    def flush(self):
        if self.resampler is None:return b''
        return b''.join(frame.to_ndarray().astype('<i2').tobytes() for frame in self.resampler.resample(None))


class AudioDevices(QObject):
    pcm = Signal(bytes)
    utterance = Signal(bytes)
    earlyUtterance = Signal(bytes)
    bargeIn = Signal(float)
    wakeWordDetected = Signal(float, str, float)
    wakeWordBurst = Signal(bytes, float, str, float)
    level = Signal(float)
    outputLevel = Signal(float)
    inputActive = Signal(bool)
    playbackDone = Signal()
    failed = Signal(str)
    devices = Signal(list, list)
    diagnostic = Signal(str, dict)
    supports_full_duplex = True

    def __init__(self):
        super().__init__()
        self.source = self.sink = self.input_io = self.output_buffer = None
        self._play_request = None
        self._next_route_check = 0
        self.media = None
        self.meter = None
        self.playback_pcm = b''
        self.playback_rate = 22050
        self.playback_channels = 2
        self.output_volume = 1.0
        self.active_input = ''
        self.active_output = ''
        self.preferred_output = ''
        self._full_duplex = False
        self._wake_standby = False
        self.detector = VoiceDetector()
        self.wake_monitor = WakeWordMonitor(use_silero=True)
        self.aec = PipeWireEchoCanceller()
        self._aec_transition_until = 0.0
        self._current_play_epoch = 0
        self._suppressed_epoch = -1
        # Privacy-preserving telemetry counters (never store raw PCM or transcripts)
        self._diag_frames = 0
        self._diag_last_frame_mono = 0.0
        self._diag_max_gap_ms = 0.0
        self._diag_in_rms_peak = 0.0
        self._diag_out_rms_peak = 0.0
        self._diag_vad_prob_peak = 0.0
        self._diag_last_emit_mono = 0.0
        self._wake_diag_at = 0.0
        self._wake_peak = 0.0
        self._wake_frames = 0
        self._last_level_emit_mono = 0.0
        self._last_level_emit_val = -1.0

    def configure_capture(self, continuous, silence_ms, threshold, output_device=''):
        if not 600<=silence_ms<=3000 or not 0.005<=threshold<=0.08:
            raise ValueError('Konuşma algılama ayarları geçersiz.')
        self._full_duplex = bool(continuous)
        if output_device is not None:
            self.preferred_output = str(output_device or '')
        was_barge = getattr(self.detector, 'monitoring_barge_in', False)
        self.detector=VoiceDetector(threshold=threshold,silence_ms=silence_ms,automatic=bool(continuous))
        if self._full_duplex and was_barge:
            self.detector.set_barge_in_monitoring(True)

    @Slot(bool)
    def set_barge_in(self, enabled):
        if enabled:
            # Explicit re-arm clears any prior epoch suppression for a fresh turn
            self._suppressed_epoch = -1
        self.detector.set_barge_in_monitoring(bool(enabled))

    @Slot(bool, float, str)
    def configure_wake_word(self, enabled, sensitivity=0.50, model_dir='', *, keep_input: bool = False):
        self.wake_monitor.configure(
            enabled=bool(enabled),
            sensitivity=float(sensitivity),
            model_dir=str(model_dir or ''),
        )
        if not enabled and self._wake_standby and not keep_input:
            self.stop_wake_standby()

    @Slot(str)
    def start_wake_standby(self, device_id=''):
        """Open single microphone stream in low-CPU Silero-gated wake-word standby mode."""
        if not self.wake_monitor.enabled:
            return
        if self.source and not self._wake_standby:
            # Active conversation / PTT owns the mic stream; never open a competing stream!
            return
        self._wake_standby = True
        self._wake_diag_at = time.monotonic() + 5
        self._wake_peak = 0.0
        self._wake_frames = 0
        self._full_duplex = False
        self.wake_monitor.reset_state()
        if hasattr(self, '_post_wake'):
            self._post_wake.clear()
        if self.source:
            return
        self._open_input_stream(device_id, use_aec=False, standby=True)

    @Slot()
    def clear_post_wake(self):
        """Discard any buffered post-wake ambient audio (e.g. after an unmatched wake burst)."""
        if hasattr(self, '_post_wake') and self._post_wake is not None:
            self._post_wake.clear()

    @Slot()
    def stop_wake_standby(self):
        was_standby = self._wake_standby
        self._wake_standby = False
        self.wake_monitor.reset_state()
        self.clear_post_wake()
        if was_standby and self.source:
            self.stop_input()

    def _current_playback_rms(self) -> float:
        """Estimate live acoustic output energy around current playback position (+80ms echo window)."""
        if not self.sink or not self.playback_pcm:
            return 0.0
        try:
            frame_width = 2 * max(1, int(self.playback_channels))
            pos_samples = int(self.sink.processedUSecs() * self.playback_rate / 1_000_000)
            # Look back 80ms and forward 20ms to cover PipeWire buffer + speaker-to-mic acoustic travel time
            start = max(0, (pos_samples - int(self.playback_rate * 0.08)) * frame_width)
            end = min(len(self.playback_pcm), (pos_samples + int(self.playback_rate * 0.02)) * frame_width)
            window = self.playback_pcm[start:end]
            if not window:
                return 0.0
            # Peak 20ms chunk RMS in the echo window gives conservative protection against speaker bleed
            step = max(frame_width, int(self.playback_rate * 0.02) * frame_width)
            peak = 0.0
            for idx in range(0, len(window), step):
                r = rms(window[idx:idx + step])
                if r > peak:
                    peak = r
            return peak
        except Exception:
            return 0.0

    def _init(self):
        if self.media is not None:
            return
        from PySide6.QtMultimedia import QMediaDevices
        self.media = QMediaDevices(self)
        self.media.audioInputsChanged.connect(self._changed)
        self.media.audioOutputsChanged.connect(self._changed)
        self.meter = QTimer(self)
        self.meter.setInterval(40)
        self.meter.timeout.connect(self._meter)

    @Slot()
    def refresh(self):
        self._init()
        encode = lambda d: {'id': bytes(d.id()).hex(), 'name': d.description()}
        self.devices.emit([encode(d) for d in self.media.audioInputs()], [encode(d) for d in self.media.audioOutputs()])

    _SYSTEM_SINK_TTL_S = 2.0
    _system_sink_cache_mono = 0.0
    _system_sink_cache_val = ""

    @classmethod
    def _invalidate_system_sink_cache(cls):
        cls._system_sink_cache_mono = 0.0

    @classmethod
    def _system_sink(cls, *, force: bool = False):
        now = time.monotonic()
        if not force and cls._system_sink_cache_mono > 0.0 and (now - cls._system_sink_cache_mono) < cls._SYSTEM_SINK_TTL_S:
            return cls._system_sink_cache_val
        try:
            result = subprocess.run(["/usr/bin/pactl", "get-default-sink"], capture_output=True,
                                    text=True, timeout=0.35, check=False)
            val = result.stdout.strip() if result.returncode == 0 else ""
        except (OSError, subprocess.TimeoutExpired):
            val = ""
        cls._system_sink_cache_mono = now
        cls._system_sink_cache_val = val
        return val

    def _route_output(self, device_id, system_sink):
        outputs = self.media.audioOutputs()
        if device_id:
            return next((d for d in outputs if bytes(d.id()).hex() == device_id), None)
        return next((d for d in outputs if system_sink and bytes(d.id()).decode(errors="replace") == system_sink),
                    self.media.defaultAudioOutput())

    def _refresh_output_route(self):
        if not self.sink or not self._play_request or time.monotonic() < self._next_route_check:
            return
        self._next_route_check = time.monotonic() + 8.0
        pcm, rate, device_id, volume, keep_input, epoch = self._play_request
        if device_id:
            return
        current = self._system_sink()
        if not current or (keep_input and self.aec.active and current == self.aec.sink_master):
            return
        target = self._route_output("", current)
        if target is None or target.isNull():
            return
        if bytes(target.id()).hex() == self.active_output:
            return
        offset = max(0, int(self.sink.processedUSecs() * rate / 1_000_000) * 2)
        if offset < len(pcm):
            self.play(pcm[offset:], rate, "", volume, keep_input=keep_input, epoch=epoch)

    def _changed(self):
        self._invalidate_system_sink_cache()
        inputs = {bytes(d.id()).hex() for d in self.media.audioInputs()}
        outputs = {bytes(d.id()).hex() for d in self.media.audioOutputs()}
        self._next_route_check = 0
        self._refresh_output_route()
        in_transition = time.monotonic() < self._aec_transition_until
        if self.source and not in_transition and self.active_input not in inputs:
            # Only report disconnect if Qt's active source actually stopped/errored;
            # transient PipeWire node churn (KDE Portal, Spectacle, AEC) must NOT kill the mic!
            if self.source.state().name != 'ActiveState' or self.source.error().name != 'NoError':
                self.stop_input()
                self.failed.emit('Mikrofon çıkarıldı. Görüşme duraklatıldı; cihazı bağlayıp Yeniden dene.')
        if self.sink and not in_transition and self.active_output not in outputs:
            if self.sink.state().name != 'ActiveState' or self.sink.error().name != 'NoError':
                self.stop_output()
                self.failed.emit('Ses çıkış cihazı çıkarıldı.')
        self.refresh()

    def _find_aec_device(self, devices, node_name: str):
        if not node_name:
            return None
        for d in devices:
            raw_id = bytes(d.id()).decode('utf-8', errors='ignore')
            if raw_id == node_name or node_name in raw_id:
                return d
        return None

    def _activate_aec_for_full_duplex(self, input_device_id: str) -> None:
        if not self._full_duplex:
            self.aec.stop()
            return
        src_master = decode_qt_device_id(input_device_id)
        sink_master = decode_qt_device_id(self.preferred_output) or (self._system_sink() if not self.preferred_output else "")
        self._aec_transition_until = time.monotonic() + 1.0
        if not self.aec.start(source_master=src_master, sink_master=sink_master):
            self.diagnostic.emit('PipeWire AEC devre dışı; yerel uyarlamalı yankı koruması etkin', {
                'aec_active': False,
                'reason': self.aec.last_error or 'unavailable',
            })
            return
        # Wait briefly (<= 350 ms) for QMediaDevices to register the new PipeWire AEC nodes
        deadline = time.monotonic() + 0.35
        while time.monotonic() < deadline:
            if (self._find_aec_device(self.media.audioInputs(), self.aec.source_name) is not None
                    and self._find_aec_device(self.media.audioOutputs(), self.aec.sink_name) is not None):
                self.diagnostic.emit('PipeWire WebRTC yankı iptali (AEC) etkin', {
                    'aec_active': True,
                    'method': self.aec.method,
                })
                return
            loop = QEventLoop()
            QTimer.singleShot(35, loop.quit)
            loop.exec()
        # Virtual nodes did not appear in QtMultimedia in time -> unload cleanly and fall back
        self.aec.stop()
        self.diagnostic.emit('PipeWire AEC düğümü zamanında görünmedi; doğrudan aygıta geçildi', {'aec_active': False})

    @Slot(str)
    def start_input(self, device_id):
        carry = b''
        aec_prepared = False
        if hasattr(self, '_post_wake'):
            if self._wake_standby and self.source and self._full_duplex:
                # AEC düğümlerini bekleme akışı açıkken hazırla: hazırlık süresince okunan ses de
                # tampona girer (eskiden akış kapanıp AEC yüklenirken ~0,4 sn söz kayboluyordu).
                self._activate_aec_for_full_duplex(device_id)
                aec_prepared = True
            if self._wake_standby and self.source and self.input_io:
                # Bekleme akışında henüz okunmamış sesi de al (akış yeniden açılırken kaybolmasın).
                try:
                    self._post_wake.feed(self.normalizer.convert(bytes(self.input_io.readAll())), time.monotonic())
                except Exception:
                    pass
            carry = self._post_wake.take(time.monotonic())
        aec_ready = bool(aec_prepared and self.aec.active)
        self._wake_standby = False
        self.wake_monitor.reset_state()
        self._open_input_stream(device_id, use_aec=self._full_duplex and not aec_ready, standby=False, keep_aec=aec_ready)
        if carry and self.source:
            # Uyandırma sözüyle aynı nefeste söylenen komutun doğrulama sırasında okunan başı
            # kayda eklenir; yoksa "Bugün Erzurum'da hava" gibi ilk kelimeler kaybolur.
            self.diagnostic.emit('Uyandırma sonrası söz kayda eklendi', {'ms': round(len(carry) / 32.0)})
            # Söz ayırıcıya canlı akışla aynı 32 ms'lik parçalar halinde verilir.
            for i in range(0, len(carry), 1024):
                if not self.source:
                    break
                self._feed_capture(carry[i:i + 1024])

    def _open_input_stream(self, device_id, *, use_aec: bool = False, standby: bool = False, keep_aec: bool = False):
        self._init()
        self.stop_input(keep_aec=bool(keep_aec))
        self._wake_standby = bool(standby)
        self.detector.reset()
        self._suppressed_epoch = -1
        self._diag_frames = 0
        self._diag_last_frame_mono = 0.0
        self._diag_max_gap_ms = 0.0
        self._diag_in_rms_peak = 0.0
        self._diag_out_rms_peak = 0.0
        self._diag_vad_prob_peak = 0.0
        self._diag_last_emit_mono = time.monotonic()
        if use_aec:
            self._activate_aec_for_full_duplex(device_id)
        from PySide6.QtMultimedia import QAudioSource, QAudioFormat
        devices = self.media.audioInputs()
        aec_dev = self._find_aec_device(devices, self.aec.source_name) if self.aec.active else None
        device = aec_dev or next((d for d in devices if bytes(d.id()).hex() == device_id), self.media.defaultAudioInput() if not device_id else None)
        if device is None or device.isNull():
            self.aec.stop()
            self.failed.emit('Mikrofon bulunamadı veya seçilen cihaz çıkarılmış.')
            return
        fmt = device.preferredFormat()
        if standby:
            low_rate = QAudioFormat()
            low_rate.setSampleRate(16000)
            low_rate.setChannelConfig(QAudioFormat.ChannelConfig.ChannelConfigMono)
            low_rate.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            if device.isFormatSupported(low_rate):
                fmt = low_rate
        kinds = {QAudioFormat.SampleFormat.Int16: 'int16', QAudioFormat.SampleFormat.Int32: 'int32',
                 QAudioFormat.SampleFormat.Float: 'float', QAudioFormat.SampleFormat.UInt8: 'uint8'}
        if fmt.sampleFormat() not in kinds or not fmt.channelCount() or not fmt.sampleRate():
            self.aec.stop()
            self.failed.emit('Mikrofonun ses biçimi desteklenmiyor.')
            return
        self.normalizer = PcmNormalizer(fmt.sampleRate(), fmt.channelCount(), kinds[fmt.sampleFormat()])
        if QCoreApplication.instance() is not None:
            QCoreApplication.setApplicationName('Yaver Linux — Mikrofon')
        self.source = QAudioSource(device, fmt, self)
        # Qt 6.12 exposes QAudio::State on this signal but PySide cannot always
        # marshal that legacy enum. A zero-argument Qt slot avoids conversion;
        # the typed getter below still returns a valid Python enum.
        self.source.stateChanged.connect(self._input_state)
        self.active_input = bytes(device.id()).hex()
        self.input_io = self.source.start()
        if self.input_io is None:
            self.stop_input()
            self.failed.emit('Mikrofon açılamadı. KDE/PipeWire izinlerini ve aygıt kullanımını kontrol et.')
            return
        self.input_io.readyRead.connect(self._read)
        self.inputActive.emit(True)
        self.diagnostic.emit('Mikrofon kaydı başladı', {
            'rate': fmt.sampleRate(),
            'channels': fmt.channelCount(),
            'aec_active': bool(aec_dev is not None),
            'input_selection': 'explicit' if device_id else 'system',
            'standby': standby,
            'silero_vad': not standby and bool(getattr(getattr(self.detector, '_silero', None), '_ensure_loaded', lambda: False)()),
        })

    @Slot()
    def _input_state(self):
        source=self.sender()
        if source is not None and source is not self.source: return
        if self.source:
            self.diagnostic.emit('Qt mikrofon durumu', {'state':self.source.state().name,'error':self.source.error().name})
        if self.source and self.source.error().name != 'NoError':
            self.stop_input()
            self.failed.emit('Mikrofon kaydı kesildi. Aygıt ve izin durumunu kontrol et.')

    def _read(self):
        if not self.source or not self.input_io:
            return
        pcm = self.normalizer.convert(bytes(self.input_io.readAll()))
        if self._wake_standby:
            if pcm:
                self._wake_frames += len(pcm) // 2
                self._wake_peak = max(self._wake_peak, rms(pcm))
            evt = self.wake_monitor.feed_pcm(pcm, playback_active=bool(self.sink))
            now = time.monotonic()
            if not hasattr(self, '_post_wake'):
                from .wake_word import PostWakeCarry
                self._post_wake = PostWakeCarry()
            self._post_wake.feed(pcm, now)
            if now >= self._wake_diag_at:
                # Keep periodic standby meter strictly in memory (avoid hammering events.sqlite3 every 15s).
                # Only emit a persistent diagnostic event on an actual stall (0 frames over 60s) or engine change.
                snapshot = {
                    'samples_16khz': self._wake_frames, 'peak_rms': round(self._wake_peak, 5),
                    'engine': self.wake_monitor.engine_name, 'last_burst': dict(self.wake_monitor.last_burst),
                    'playback': bool(self.sink),
                }
                self._last_wake_meter = snapshot
                prev_engine = getattr(self, '_last_wake_diag_engine', None)
                if self._wake_frames == 0 or (prev_engine is not None and prev_engine != self.wake_monitor.engine_name):
                    self.diagnostic.emit('Uyandırma mikrofon ölçümü', snapshot)
                self._last_wake_diag_engine = self.wake_monitor.engine_name
                self._wake_diag_at = now + 60
                self._wake_frames = 0
                self._wake_peak = 0.0
            if evt is not None:
                if evt.kind in ('detected', 'verify_burst'):
                    self._post_wake.arm(now)
                if evt.kind == 'detected':
                    self._wake_standby = False
                    self.diagnostic.emit('Uyandırma kelimesi algılandı', {
                        'engine': evt.engine,
                        'score': evt.score,
                        'latency_ms': evt.latency_ms,
                    })
                    self.wakeWordDetected.emit(float(evt.score), str(evt.engine), float(evt.latency_ms))
                elif evt.kind == 'verify_burst' and evt.pcm:
                    self.wakeWordBurst.emit(evt.pcm, float(evt.score), str(evt.engine), float(evt.latency_ms))
            return
        if pcm:
            now = time.monotonic()
            if self._diag_last_frame_mono > 0:
                gap_ms = (now - self._diag_last_frame_mono) * 1000.0
                if gap_ms > self._diag_max_gap_ms:
                    self._diag_max_gap_ms = gap_ms
            self._diag_last_frame_mono = now
            self._diag_frames += 1
            in_r = rms(pcm)
            if in_r > self._diag_in_rms_peak:
                self._diag_in_rms_peak = in_r
            lvl_val = round(min(1.0, in_r * 5.0), 3)
            # Throttle UI level meter IPC to ~15 Hz and suppress redundant silence updates
            if (now - self._last_level_emit_mono) >= 0.066 and (
                abs(lvl_val - self._last_level_emit_val) >= 0.015 or (now - self._last_level_emit_mono) >= 0.35
            ):
                self._last_level_emit_mono = now
                self._last_level_emit_val = lvl_val
                self.level.emit(lvl_val)
            self.pcm.emit(pcm)
            if self.detector.monitoring_barge_in:
                out_rms = self._current_playback_rms() if self.sink else 0.0
                if out_rms > self._diag_out_rms_peak:
                    self._diag_out_rms_peak = out_rms
                aec_on = bool(self.aec.active)
                triggered = self.detector.feed_barge_in(
                    pcm,
                    playback_rms=out_rms,
                    output_volume=self.output_volume,
                    aec_active=aec_on,
                )
                bm = self.detector.last_barge_metrics or {}
                if bm.get('vad_prob', 0.0) > self._diag_vad_prob_peak:
                    self._diag_vad_prob_peak = float(bm['vad_prob'])
                if triggered:
                    t_cut = time.monotonic()
                    if self._current_play_epoch > 0:
                        self._suppressed_epoch = self._current_play_epoch
                    if self.sink:
                        # Immediately discard queued PipeWire output via sink.reset() (< 5ms)
                        self._dispose_output(drain=False)
                    cut_ms = round((time.monotonic() - t_cut) * 1000.0, 2)
                    self.diagnostic.emit('Barge-in algılandı; TTS anında kesildi', {
                        'cut_ms': cut_ms,
                        'out_rms': round(out_rms, 4),
                        'in_rms': bm.get('in_rms', round(in_r, 4)),
                        'vad_prob': bm.get('vad_prob', 0.0),
                        'barge_thresh': bm.get('barge_thresh', 0.0),
                        'echo_ratio': bm.get('echo_ratio', 0.0),
                        'decision': bm.get('decision', ''),
                        'aec_active': aec_on,
                        'frames_seen': self._diag_frames,
                    })
                    self.bargeIn.emit(cut_ms)
                elif self.sink and (now - self._diag_last_emit_mono) >= 2.0:
                    self._diag_last_emit_mono = now
                    self.diagnostic.emit('Ses hattı telemetrisi', {
                        'frames_seen': self._diag_frames,
                        'max_gap_ms': round(self._diag_max_gap_ms, 1),
                        'in_rms_peak': round(self._diag_in_rms_peak, 5),
                        'out_rms_peak': round(self._diag_out_rms_peak, 5),
                        'vad_prob_peak': round(self._diag_vad_prob_peak, 4),
                        'barge_thresh': bm.get('barge_thresh', 0.0),
                        'echo_ratio': bm.get('echo_ratio', 0.0),
                        'aec_active': aec_on,
                    })
                    self._diag_in_rms_peak = 0.0
                    self._diag_out_rms_peak = 0.0
                    self._diag_vad_prob_peak = 0.0
                    self._diag_max_gap_ms = 0.0
                return
            self._feed_capture(pcm)

    def _feed_capture(self, pcm):
        utterance = self.detector.feed(pcm)
        early = getattr(self.detector, 'early', None)
        if early is not None:
            self.detector.early = None
            if not utterance:
                self.earlyUtterance.emit(early)
        if utterance:
            if self._full_duplex:
                # Full-duplex continuous session: keep mic stream hot in barge-in monitoring
                # so user can interrupt during STT, tool execution, or TTS without any button!
                self.detector.set_barge_in_monitoring(True)
            else:
                self.stop_input()
            self.diagnostic.emit('Konuşma kesiti yakalandı', {
                'speech_ms': getattr(self.detector, 'last_utterance_ms', round(len(utterance) / 32.0, 1)),
                'aec_active': bool(self.aec.active),
            })
            self.utterance.emit(utterance)

    @Slot()
    def finish_input(self):
        if self.source:
            tail=self.normalizer.flush()
            if tail:self.detector.feed(tail)
        utterance = self.detector.finish()
        self.stop_input()
        if utterance:
            self.utterance.emit(utterance)
        else:
            self.failed.emit('Anlaşılır konuşma algılanamadı.')

    @Slot()
    def stop_input(self, keep_aec: bool = False):
        self.detector.reset()
        source, self.source = self.source, None
        self.input_io = None
        self.normalizer = None
        if source:
            source.stop()
            source.deleteLater()
            self.diagnostic.emit('Mikrofon kaydı durdu', {})
            self.level.emit(0)
            self.inputActive.emit(False)
        else:
            self.level.emit(0)
        if not keep_aec and not self.sink and self.aec.active:
            self._aec_transition_until = time.monotonic() + 0.6
            self.aec.stop()

    @Slot(bytes, int, str, float)
    def play(self, pcm, rate, device_id, volume, *, keep_input: bool = False, epoch: int = 0):
        self._init()
        if epoch and epoch == self._suppressed_epoch:
            # Stale queued TTS segment from a turn already interrupted by barge-in -> drop!
            self.diagnostic.emit('Kesilen tura ait gecikmiş ses parçası atlandı', {'epoch': int(epoch)})
            return
        system_sink = self._system_sink() if not device_id else ""
        if keep_input and self.aec.active and system_sink and self.aec.sink_master != system_sink:
            keep_input = False
        self._current_play_epoch = int(epoch or 0)
        if keep_input and (self._full_duplex or self._wake_standby):
            # Full-duplex or active wake->command handoff: keep microphone stream alive so
            # barge-in and PostWakeCarry never drop leading user words during playback/chime.
            if self._full_duplex:
                self.detector.set_barge_in_monitoring(True)
        else:
            # Enforce half duplex at the device boundary for PTT / standalone playback / wake-word standby.
            self._wake_standby = False
            self.stop_input()
        self.stop_output()
        self.wake_monitor.notify_tts_activity(playing=True)
        from PySide6.QtMultimedia import QAudioSink, QAudioFormat
        outs = self.media.audioOutputs()
        aec_out = self._find_aec_device(outs, self.aec.sink_name) if (keep_input and self.aec.active) else None
        device = aec_out or self._route_output(device_id, system_sink)
        if device is None or device.isNull():
            self.failed.emit('Ses çıkış cihazı bulunamadı.')
            return
        try:
            fmt=output_format(device,rate)
            original = pcm
            pcm=output_pcm(pcm,rate,fmt.sampleRate(),fmt.channelCount())
        except ValueError as exc:
            self.failed.emit(str(exc))
            return
        self.playback_pcm, self.playback_rate = pcm, fmt.sampleRate()
        self.playback_channels=fmt.channelCount()
        self.playback_deadline=time.monotonic()+len(pcm)/(2*fmt.channelCount()*fmt.sampleRate())+5
        self.output_volume = volume
        self._play_request = (original, rate, device_id, volume, keep_input, epoch)
        self._next_route_check = time.monotonic() + 8.0
        self.output_buffer = QBuffer(self)
        self.output_buffer.setData(QByteArray(pcm))
        self.output_buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        if QCoreApplication.instance() is not None:
            QCoreApplication.setApplicationName('Yaver Linux — Ses Çıkışı')
        self.sink = QAudioSink(device, fmt, self)
        self.active_output = bytes(device.id()).hex()
        self.sink.setVolume(volume)
        self.sink.stateChanged.connect(self._output_state)
        self.diagnostic.emit('Oynatma başladı', {
            'rate': fmt.sampleRate(),
            'channels': fmt.channelCount(),
            'bytes': len(pcm),
            'aec_active': bool(aec_out is not None),
            'routing': 'manual' if device_id else 'system',
            'sink': bytes(device.id()).decode(errors='replace')[:160],
            'system_sink': system_sink[:160],
        })
        self.sink.start(self.output_buffer)
        self.meter.start()

    def _meter(self):
        if self.sink:
            self._refresh_output_route()
            if not self.sink:
                return
            # Also inspect the getter, so a lost backend signal cannot strand
            # playback. Never declare completion merely on elapsed wall time.
            if self.sink.state().name=='IdleState' or self.sink.error().name!='NoError':
                self._inspect_output()
                if not self.sink: return
            if time.monotonic()>self.playback_deadline:
                self.diagnostic.emit('Oynatma tamamlanma süresi aşıldı', self._output_snapshot())
                self.stop_output()
                self.failed.emit('Ses çıkışı tamamlanma bildirmedi. Ses bağlantısını Yeniden dene ile kurtar.'); return
            frame_width=2*self.playback_channels
            offset = int(self.sink.processedUSecs() * self.playback_rate / 1_000_000) * frame_width
            frame = self.playback_pcm[offset:offset + self.playback_rate // 25 * frame_width]
            if self.output_volume <= 0.0001:
                self.outputLevel.emit(0.0)
            else:
                self.outputLevel.emit(min(1, rms(frame) * self.output_volume * 5))

    @Slot(float)
    def set_output_volume(self, volume: float):
        vol = max(0.0, min(1.0, float(volume)))
        self.output_volume = vol
        if self.sink:
            self.sink.setVolume(vol)
        if vol <= 0.0001:
            self.outputLevel.emit(0.0)

    def _output_snapshot(self):
        return {'state':self.sink.state().name if self.sink else 'none',
                'error':self.sink.error().name if self.sink else 'none',
                'position':self.output_buffer.pos() if self.output_buffer else 0,
                'size':self.output_buffer.size() if self.output_buffer else 0,
                'at_end':self.output_buffer.atEnd() if self.output_buffer else False,
                'processed_us':self.sink.processedUSecs() if self.sink else 0}

    @Slot()
    def _output_state(self):
        sink=self.sender()
        if sink is not None and sink is not self.sink: return
        self.diagnostic.emit('Qt çıkış durumu', self._output_snapshot())
        self._inspect_output()

    def _inspect_output(self):
        if not self.sink:
            return
        # Qt 6.12 getters return QtAudio enums, which compare unequal to the
        # legacy QAudio enums even for NoError. Names work on both namespaces.
        if self.sink.error().name != 'NoError':
            self.stop_output()
            self.failed.emit('Ses çıkışı kesildi.')
        elif self.sink.state().name == 'IdleState':
            if not self.output_buffer or not self.output_buffer.atEnd():
                return
            self.diagnostic.emit('Oynatma tamamlandı', self._output_snapshot())
            self._dispose_output(drain=True)
            self.playbackDone.emit()

    @Slot()
    def stop_output(self):
        self._dispose_output()

    def _dispose_output(self,drain=False):
        if self.meter:
            self.meter.stop()
        self._play_request = None
        sink, self.sink = self.sink, None
        if sink:
            # Linux stop() drains queued audio synchronously. An explicit cut
            # must discard it with reset(); only natural completion drains.
            if drain: sink.stop()
            else: sink.reset()
            sink.deleteLater()
        if self.output_buffer:
            self.output_buffer.close()
            self.output_buffer.deleteLater()
            self.output_buffer = None
        self.playback_pcm = b''
        self.outputLevel.emit(0)
        self.wake_monitor.notify_tts_activity(playing=False)

    @Slot()
    def close(self):
        self.stop_input()
        self.stop_output()
        self.aec.stop()

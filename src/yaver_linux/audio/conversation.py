"""Explicit, half-duplex voice sessions; stale work is discarded on stop."""
from ..paths import project_root as _yaver_root
import base64
from collections import deque
import importlib.util
import math
import os
from pathlib import Path
import time
from PySide6.QtCore import QObject, Property, Signal, Slot, Qt, QCoreApplication, QFileSystemWatcher, QMicrophonePermission, QTimer, QUrl
from ..jobs import JsonWorker
from .echo_text import (
    EARLY_WAIT_S, ECHO_TAIL_S, KEPT_QUIET_S, PRE_ROLL_S, READING_GAP_S, SPEAKER_TAIL_S, SYNTHESIS_LEAD_S, is_part_of_speech)
from .mixer_state import (
    OutputMixerState,
    inspect_yaver_output_mixer_state,
    unmute_yaver_output_stream,
    wireplumber_stream_properties_path,
)
from .models import stt_files, tts_files, discover_models, local_model_path


class VoiceConversation(QObject):
    changed = Signal()
    levelsChanged = Signal()
    message = Signal(str)
    bargeInDetected = Signal(float)
    speechPreWarmRequested = Signal()
    wakeWordActivated = Signal(str, float)
    startInput = Signal(str)
    stopInput = Signal()
    releaseInput = Signal()
    playOutput = Signal(bytes, int, str, float)
    stopOutput = Signal()
    enumerateDevices = Signal()
    diagnostic = Signal(str, dict)
    apiConsentRequested = Signal()
    greetingFinished = Signal(bool, str)

    def __init__(self, preferences, parent=None, audio=None, stt=None, tts=None, project_models=None):
        super().__init__(parent)
        self.preferences = preferences
        self._project_models = Path(project_models) if project_models is not None else _yaver_root() / '.models'
        self._setup_status = 'Ses modelleri henüz doğrulanmadı.'
        self._stt_issue=self._tts_issue='Henüz denetlenmedi'
        self._discover_models()
        self.audio = audio
        self._owns_audio = False
        self.stt = stt or JsonWorker('yaver_linux.audio.worker', self, idle_ms=25_000)
        if tts is None:
            from .synthesis import SpeechSynthesis
            tts=SpeechSynthesis(preferences,self)
            tts.diagnostic.connect(self._synthesis_diagnostic)
        self.tts = tts
        self.stt.result.connect(self._stt_result)
        self.tts.result.connect(self._synthesized)
        if hasattr(self.tts, 'chunkReady'):
            self.tts.chunkReady.connect(self._synthesized_chunk)
        self.stt.failed.connect(self._stt_failed)
        self.api_stt=JsonWorker('yaver_linux.audio.worker',self,idle_ms=30_000)
        self.api_stt.result.connect(self._transcribed)
        self.api_stt.failed.connect(self._error)
        self._pending_pcm=b''
        # Transcription started in the end-of-speech silence; its text counts only for the identical final recording.
        self._early_pcm = b''
        self._early_next = b''
        self._early_result = None
        self._early_running = False
        self._early_started_mono = self._early_heard_mono = self._early_next_mono = 0.0
        self._early_commit_timer = QTimer(self)
        self._early_commit_timer.setSingleShot(True)
        self._early_commit_timer.timeout.connect(self._commit_early_utterance)
        self._reply_during_recognition = None
        self._api_requested=False
        self._mute_reply=False
        # Real TTS playback & echo guard state
        self._tts_playing: bool = False
        self._last_tts_end_mono: float = 0.0
        self._last_spoken_text_norm: str = ''
        # Streaming Pocket chunk playback queue (for single-shot _speak calls)
        self._pocket_stream_open: bool = False
        self._pocket_chunk_playing: bool = False
        self._pocket_chunk_played_any: bool = False
        self._pocket_chunk_queue: list[tuple[bytes, int]] = []
        # Bounded retry for transient tts.busy contention during _speak()
        self._deferred_speak: tuple[str, bool, int] | None = None
        self._deferred_speak_timer = QTimer(self)
        self._deferred_speak_timer.setSingleShot(True)
        self._deferred_speak_timer.timeout.connect(self._retry_deferred_speak)
        # Bounded incremental streaming speech state (never accumulates unbounded audio in RAM)
        self._stream_speech_active = False
        self._stream_speech_ended = False
        self._stream_speech_epoch = 0
        self._stream_segmenter = None
        self._stream_text_queue: list[str] = []
        self._stream_pcm_queue: list[tuple[bytes, int]] = []
        self._stream_tts_in_flight = False
        self._stream_playing = False
        self._stream_spoke_any = False
        self._stream_started_mono = 0.0
        self._stream_first_seg_ms: float | None = None
        self._stream_first_tts_ms: float | None = None
        self._stream_first_audible_ms: float | None = None
        self._stream_budget = (0, 0)  # sentences, characters still allowed to be spoken
        self._MAX_STREAM_PCM_BUFFERS = 3
        self.tts.failed.connect(self._error)
        self._state = 'idle'
        self._status = 'Yaver şu anda dinlemiyor'
        self._availability = 'unchecked'
        self._active = self._mic = self._continuous = self._closed = False
        self._input_level = self._output_level = 0.0
        self._transcript = ''
        self._recoveries = 0
        self._play_epoch = 0
        self.last_stop_reason = ''
        self.last_stop_initiator = ''
        self.recovery_timer = QTimer(self)
        self.recovery_timer.setSingleShot(True)
        self.recovery_timer.timeout.connect(self._recover_audio)
        self._inputs, self._outputs = [], []
        self._cached_default_sink_name = ''
        self._default_sink_refresh_mono = 0.0
        self.input_id = preferences.values.get('inputDevice', '')
        self.output_id = preferences.values.get('outputDevice', '') if preferences.values.get('outputRouting') == 'manual' else ''
        self.awaiting_reply = False
        self._ptt_held = False
        self.resume_timer = QTimer(self)
        self.resume_timer.setSingleShot(True)
        self.resume_timer.setInterval(250)
        self.resume_timer.timeout.connect(self._listen)
        self.phase_timer = QTimer(self)
        self.phase_timer.setSingleShot(True)
        self.phase_timer.timeout.connect(self._phase_timeout)
        self._announcement_queue: list[tuple[str, str]] = []
        self._last_user_voice_mono: float = 0.0
        self._last_prewarm_mono: float = 0.0
        self._speaking_announcement: bool = False
        self._speaking_greeting: bool = False
        self._greeting_engine: str = ''
        self._greeting_last_ok: bool | None = None
        self._pending_critical_notices: list[tuple[str, str]] = []
        self._speaking_live_guidance: bool = False
        self._live_guidance_keys: set[str] = set()
        self._live_guidance_history: list[tuple[str, str]] = []
        self._approval_speech_queue: list[dict] = []
        self._spoken_approval_ids: set[str] = set()
        self._active_approval_speech: dict | None = None
        self._speaking_approval_notice: bool = False
        self._approval_speech_timer = QTimer(self)
        self._approval_speech_timer.setSingleShot(True)
        self._approval_speech_timer.setInterval(300)
        self._approval_speech_timer.timeout.connect(self._try_drain_approval_speech)
        self._last_sent_transcript_norm: str = ''
        self._last_sent_transcript_mono: float = 0.0
        self._external_busy_check = None
        self._announcement_timer = QTimer(self)
        self._announcement_timer.setSingleShot(True)
        self._announcement_timer.setInterval(550)
        self._announcement_timer.timeout.connect(self._try_drain_announcements)
        # Opt-in offline "Yaver uyan" wake-word state (DEFAULT OFF in preferences)
        self._wake_listening = False
        self._wake_verify_pending = False
        self._wake_queued_burst: tuple[bytes, float, str, float, float] | None = None
        wake_idle_s = 60
        try:
            if 'YAVER_STT_IDLE_UNLOAD_S' in os.environ:
                wake_idle_s = max(15, min(300, int(float(os.environ['YAVER_STT_IDLE_UNLOAD_S']))))
        except (TypeError, ValueError):
            wake_idle_s = 60
        self._wake_stt = JsonWorker('yaver_linux.audio.worker', self, idle_ms=wake_idle_s * 1000)
        wake_env = self._wake_stt.process.processEnvironment()
        wake_env.insert('YAVER_STT_IDLE_UNLOAD_S', str(wake_idle_s))
        self._wake_stt.process.setProcessEnvironment(wake_env)
        self._wake_stt.result.connect(self._wake_transcribed)
        self._wake_stt.failed.connect(self._wake_verification_failed)
        self._wake_installing = False
        self._wake_status_note = ''
        self._wake_last_trigger_mono = 0.0
        self._wake_last_verification_mono = 0.0
        self._wake_retries = 0
        self._wake_detected_count = 0
        self._wake_resume_timer = QTimer(self)
        self._wake_resume_timer.setSingleShot(True)
        self._wake_resume_timer.setInterval(1500)
        self._wake_resume_timer.timeout.connect(self._sync_wake_word_standby)
        self._wake_capture_timer = QTimer(self)
        self._wake_capture_timer.setSingleShot(True)
        self._wake_capture_timer.timeout.connect(self._begin_capture)
        self._wake_session = False
        # Read-only KDE/WirePlumber per-app output mute/volume state (NEVER modifies audio settings)
        self._mixer_state = OutputMixerState()
        self._mixer_watcher = QFileSystemWatcher(self)
        self._mixer_watcher.fileChanged.connect(self._on_mixer_state_file_changed)
        self._mixer_watcher.directoryChanged.connect(self._on_mixer_state_file_changed)
        self._attach_mixer_watcher()
        # Google Chirp 3 HD optional cloud TTS state (voice catalog, usage & discovery)
        from .chirp3 import CURATED_TR_MALE_VOICES
        self._chirp3_voices: list[dict] = [dict(v) for v in CURATED_TR_MALE_VOICES]
        self._chirp3_discovery_status = 'Türkçe erkek Chirp 3 HD ses kataloğu hazır.'
        self._chirp3_usage_cache: dict = {}
        self._chirp3_meta_worker = JsonWorker('yaver_linux.audio.chirp3_worker', self, idle_ms=30_000)
        self._chirp3_meta_worker.result.connect(self._on_chirp3_meta_result)
        self._chirp3_meta_worker.failed.connect(self._on_chirp3_meta_failed)
        self._refresh_chirp3_usage_sync()
        if audio:
            self._wire_audio()
        QTimer.singleShot(0, self.checkModels)
        QTimer.singleShot(50, self.refreshOutputStreamState)

    @Property(str, notify=changed)
    def state(self): return self._state
    @Property(str, notify=changed)
    def displayState(self):
        return {
            'idle': 'Dinlemiyor',
            'listening': 'Dinliyor',
            'relistening': 'Dinliyor',
            'transcribing': 'Yanıt hazırlanıyor',
            'thinking': 'Yanıt hazırlanıyor',
            'synthesizing': 'Yanıt hazırlanıyor',
            'stt_permission': 'Yanıt hazırlanıyor',
            'speaking': 'Konuşuyor',
            'error': 'Hata oluştu',
        }.get(self._state, 'Dinlemiyor')
    @Property(str, notify=changed)
    def status(self): return self._status
    @Property(bool, notify=changed)
    def active(self): return self._active
    @Property(bool, notify=changed)
    def continuous(self): return self._active and self._continuous
    @Property(bool, notify=changed)
    def canRetry(self): return self._state == 'error' and not self._closed
    @Property(bool, notify=changed)
    def canStop(self): return self._active or self._state in ('synthesizing', 'speaking')
    @Property(bool, notify=changed)
    def microphoneActive(self): return self._mic
    def _full_duplex_active(self) -> bool:
        return bool(self._active and self._continuous and getattr(self.audio, 'supports_full_duplex', False))

    @Property(str, notify=changed)
    def microphoneStatus(self):
        if self._mic and self._state == 'speaking':
            return 'Konuşuyor · Sözünü kesmek için konuşabilirsin'
        if self._mic and self._state in ('thinking', 'synthesizing', 'transcribing'):
            return 'Çalışıyor · Durdurmak veya yeni komut vermek için konuşabilirsin'
        if self._mic: return 'Yaver dinliyor · Mikrofon açık'
        if self._wake_listening and self.wakeWordEnabled and self.enabled:
            return "Uyandırma kelimesi dinleniyor ('Yaver uyan') · Mikrofon beklemede"
        if self._availability=='missing':return 'Mikrofon bulunamadı'
        if self._availability=='denied':return 'Mikrofon izni reddedildi'
        if self._availability=='error':return 'Mikrofon veya ses servisi hatası · '+self._status
        if self._state=='error':return 'Mikrofon kapalı · '+self._status
        if self._state in ('transcribing','thinking','synthesizing','speaking','relistening','stt_permission'):
            return 'Mikrofon kapalı · '+self._status
        if self._active and self._state=='listening':return self._status
        return {'unchecked':'Mikrofon durumu denetlenmedi · Yaver dinlemiyor',
                'available':'Mikrofon bağlı · Yaver dinlemiyor', 'missing':'Mikrofon bulunamadı',
                'denied':'Mikrofon izni reddedildi', 'error':'Mikrofon veya ses servisi hatası'}.get(self._availability, 'Yaver dinlemiyor')

    @Property(float, notify=levelsChanged)
    def inputLevel(self): return self._input_level
    @Property(float, notify=levelsChanged)
    def outputLevel(self): return self._output_level
    @Property(bool, notify=changed)
    def outputMuted(self): return bool(self.preferences.values.get('voiceOutputMuted', False))
    @Property(bool, notify=changed)
    def outputStreamMuted(self): return bool(self._mixer_state.muted or self._mixer_state.system_muted)
    @Property(int, notify=changed)
    def outputStreamVolumePct(self): return int(self._mixer_state.volume_pct)
    @Property(str, notify=changed)
    def outputStreamWarning(self): return str(self._mixer_state.warning_tr or '')
    def _schedule_default_sink_refresh(self):
        """Refresh default sink display name asynchronously (never blocks Qt GUI thread)."""
        now = time.monotonic()
        if self._closed or not self._outputs or (now - self._default_sink_refresh_mono) < 10.0:
            return
        self._default_sink_refresh_mono = now
        outputs_snapshot = list(self._outputs)

        import threading
        def _probe():
            default_name = ''
            try:
                import shutil, subprocess
                if shutil.which('pactl'):
                    sink_id = subprocess.run(
                        ['pactl', 'get-default-sink'],
                        capture_output=True, text=True, timeout=0.25, check=False,
                    ).stdout.strip()
                    if sink_id:
                        sink_hex = sink_id.encode('utf-8').hex()
                        match = next(
                            (
                                d.get('name') for d in outputs_snapshot
                                if d.get('id') == sink_hex
                                or sink_id in bytes.fromhex(str(d.get('id') or '')).decode('utf-8', errors='ignore')
                            ),
                            None,
                        )
                        if match:
                            default_name = str(match)
            except Exception:
                default_name = ''
            if default_name and default_name != self._cached_default_sink_name and not self._closed:
                def _apply():
                    if not self._closed and default_name != self._cached_default_sink_name:
                        self._cached_default_sink_name = default_name
                        self.changed.emit()
                QTimer.singleShot(0, self, _apply)

        threading.Thread(target=_probe, daemon=True, name='yaver-default-sink-probe').start()

    @Property(str, notify=changed)
    def outputConnectionStatus(self):
        dev_name = 'Sistem varsayılanı'
        if self.output_id:
            match = next((d.get('name') for d in self._outputs if d.get('id') == self.output_id), None)
            dev_name = str(match) if match else 'Seçili çıkış cihazı'
        elif self._outputs:
            default_name = self._cached_default_sink_name
            dev_name = f"Sistem varsayılanı ({default_name or self._outputs[0].get('name', 'Hoparlör')})"
        vol_pct = int(round(max(0.0, min(1.0, float(self.volume))) * 100))
        if self.outputMuted:
            return f"Sessizde · {dev_name} · Ses %{vol_pct} (uygulamada kapatıldı)"
        if self._mixer_state.muted:
            return f"KDE Karıştırıcıda sessizde · {dev_name} · Düzey %{self._mixer_state.volume_pct}"
        if self._mixer_state.system_muted:
            return f"Sistem çıkışı sessizde · {dev_name}"
        if self._state == 'speaking':
            return f"Konuşuyor · {dev_name} · Ses %{vol_pct} · PipeWire akışı etkin"
        if not self._outputs and self.audio is None:
            return f"Hazır · {dev_name} · Ses %{vol_pct} · Açık"
        return f"Bağlı · {dev_name} · Ses %{vol_pct} · Açık"

    def _attach_mixer_watcher(self):
        try:
            wp_path = wireplumber_stream_properties_path()
            if wp_path.parent.is_dir():
                self._mixer_watcher.addPath(str(wp_path.parent))
            if wp_path.is_file():
                self._mixer_watcher.addPath(str(wp_path))
        except Exception:
            pass

    def _on_mixer_state_file_changed(self, _path=''):
        if self._closed:
            return
        self._attach_mixer_watcher()
        self.refreshOutputStreamState()

    @Slot()
    def refreshOutputStreamState(self):
        """Read-only check of KDE/WirePlumber mute & low-volume state for Yaver's audio output."""
        if self._closed:
            return
        playing = bool(self._state in ('speaking', 'synthesizing') or getattr(self.audio, '_playing', False))
        worker_pid = getattr(self.audio, 'worker_pid', None)
        try:
            state = inspect_yaver_output_mixer_state(
                check_live=playing,
                check_system_sink=False,
                worker_pid=worker_pid,
            )
        except Exception:
            return
        if state != self._mixer_state:
            self._mixer_state = state
            self.changed.emit()
    @Property(str, notify=changed)
    def transcript(self): return self._transcript

    @Slot()
    def clearTranscript(self):
        if self._transcript:
            self._transcript = ''
            self.changed.emit()

    @Slot(str, result=str)
    def cleanSubtitle(self, text):
        from .providers import clean_subtitle_text
        return clean_subtitle_text(str(text or ''), max_chars=220)
    @Property('QVariantList', notify=changed)
    def inputs(self): return [{'id': '', 'name': 'Sistem varsayılanı'}] + self._inputs
    @Property('QVariantList', notify=changed)
    def outputs(self): return [{'id': '', 'name': 'Sistem varsayılanı'}] + self._outputs
    @Property(str, notify=changed)
    def inputDevice(self): return self.input_id
    @Property(str, notify=changed)
    def outputDevice(self): return self.output_id
    @Property(str, notify=changed)
    def sttModel(self): return self.preferences.values['sttModel']
    @Property(str,notify=changed)
    def sttLanguage(self):return self.preferences.values.get('sttLanguage','tr')

    @Property('QVariantList',notify=changed)
    def sttModels(self):
        result=[]
        for identity,name,folder in (('turbo','Whisper Large V3 Turbo · CPU int8','faster-whisper-large-v3-turbo'),
                                     ('base','Whisper base · Önceki yerel model','faster-whisper-base')):
            path=str(self._project_models/folder)
            try:stt_files(path);ready=True
            except (ValueError,OSError):ready=False
            result.append({'id':identity,'name':name+(' · Kurulu' if ready else ' · Kurulu değil'),'path':path,'installed':ready})
        return result

    @Property(int,notify=changed)
    def sttModelIndex(self):return next((i for i,item in enumerate(self.sttModels) if item['path']==self.sttModel),-1)

    @Slot(str,str)
    def selectSttModel(self,identity,language):
        if language not in ('tr','en','auto'):return
        selected=next((item for item in self.sttModels if item['id']==identity),None)
        if not selected or not selected['installed']:
            self._error('Seçilen yerel STT modeli kurulu değil; mevcut model korundu.');return
        if self.active:self._error('STT modeli değişti; Yeniden dene ile görüşmeyi sürdür.')
        else:self.stop()
        values={'sttModel':selected['path'],'sttLanguage':language}
        if self.sttModel!=selected['path']:
            try:stt_files(self.sttModel);values['sttFallbackModel']=self.sttModel
            except (ValueError,OSError):pass
        try:self.preferences.set(**values)
        except OSError:self._error('STT modeli tercihi kaydedilemedi.');return
        self.checkModels()
    @Property(str,notify=changed)
    def sttEngine(self): return self.preferences.values.get('sttEngine','local')

    @Slot(str)
    def selectSttEngine(self,engine):
        if engine not in ('local','openai','auto'): return
        if self.active: self._error('Tanıma motoru değişti; Yeniden dene ile devam edebilirsin.')
        try: self.preferences.set(sttEngine=engine)
        except OSError: self._error('Tanıma tercihi kaydedilemedi.');return
        self.checkModels()
    @Property(str, notify=changed)
    def ttsModel(self): return self.preferences.values['ttsModel']
    @Property(str, notify=changed)
    def ttsEngine(self): return self.preferences.values.get('ttsEngine','pocket')
    @Property(str, notify=changed)
    def pocketVoice(self): return self.preferences.values.get('pocketVoice','male_1')
    @Property(str, notify=changed)
    def chirp3Voice(self):
        from .chirp3 import CHIRP3_DEFAULT_VOICE, sanitize_chirp3_voice_id
        return sanitize_chirp3_voice_id(self.preferences.values.get('chirp3Voice', CHIRP3_DEFAULT_VOICE))
    @Property('QVariantList', notify=changed)
    def chirp3Voices(self): return list(self._chirp3_voices)
    @Property(int, notify=changed)
    def chirp3MonthlyLimit(self): return int(self.preferences.values.get('chirp3MonthlyLimit', 950000))
    @Property(bool, notify=changed)
    def chirp3AllowPaidOverage(self): return bool(self.preferences.values.get('chirp3AllowPaidOverage', False))
    @Property(str, notify=changed)
    def chirp3BillingNotice(self):
        from .chirp3 import CHIRP3_BILLING_NOTICE_TR
        return CHIRP3_BILLING_NOTICE_TR
    @Property(str, notify=changed)
    def chirp3DiscoveryStatus(self): return self._chirp3_discovery_status
    @Property(float, notify=changed)
    def chirp3UsageRatio(self):
        pct = float(self._chirp3_usage_cache.get('percent_used') or 0.0)
        return max(0.0, min(1.0, pct / 100.0))
    @Property(bool, notify=changed)
    def chirp3QuotaReached(self): return bool(self._chirp3_usage_cache.get('limit_reached', False))
    @Property(str, notify=changed)
    def chirp3UsageSummary(self):
        u = self._chirp3_usage_cache or {}
        used = int(u.get('chars_used') or 0)
        limit = int(u.get('limit_chars') or self.chirp3MonthlyLimit)
        month = str(u.get('month') or '')
        rem = max(0, limit - used)
        overage = ' · Ücretli aşım AÇIK' if self.chirp3AllowPaidOverage else ' · Sınırda yerel sese geçer'
        return f"Bu ay ({month}): {used:,} / {limit:,} karakter (kalan: {rem:,} · resmî ücretsiz kota 1.000.000){overage}".replace(',', '.')

    def _chirp3_quota_db_path(self) -> Path:
        pref_path = getattr(self.preferences, 'path', None)
        if pref_path is not None:
            return Path(pref_path).parent / 'chirp3-usage.sqlite3'
        return _yaver_root() / '.runtime' / 'chirp3-usage.sqlite3'

    def _refresh_chirp3_usage_sync(self):
        try:
            from .chirp3 import Chirp3QuotaStore
            store = Chirp3QuotaStore(self._chirp3_quota_db_path())
            self._chirp3_usage_cache = store.get_usage(monthly_limit=self.chirp3MonthlyLimit)
        except Exception:
            self._chirp3_usage_cache = {
                'month': '',
                'chars_used': 0,
                'limit_chars': self.chirp3MonthlyLimit,
                'remaining_chars': self.chirp3MonthlyLimit,
                'percent_used': 0.0,
                'limit_reached': False,
            }

    def _on_chirp3_meta_result(self, data):
        if isinstance(data.get('usage'), dict):
            self._chirp3_usage_cache = dict(data['usage'])
        voices = data.get('voices')
        if isinstance(voices, list) and voices:
            self._chirp3_voices = voices
            api_cnt = sum(1 for v in voices if v.get('source') == 'api')
            if api_cnt > 0:
                self._chirp3_discovery_status = f"Google Cloud API üzerinden {api_cnt} Türkçe erkek Chirp 3 HD sesi doğrulandı."
            else:
                self._chirp3_discovery_status = "API erişimi yok veya kimlik doğrulanmadı; yerleşik Türkçe erkek Chirp 3 HD ses listesi gösteriliyor."
        elif data.get('error'):
            self._chirp3_discovery_status = str(data['error'])
        self.changed.emit()

    def _on_chirp3_meta_failed(self, msg):
        self._chirp3_discovery_status = f"Ses keşfi tamamlanamadı ({msg}); yerel liste korunuyor."
        self.changed.emit()

    @Slot()
    def refreshChirp3Voices(self):
        self._chirp3_discovery_status = 'Google Cloud API üzerinden Türkçe erkek Chirp 3 HD sesleri keşfediliyor…'
        self.changed.emit()
        self._chirp3_meta_worker.submit({
            'op': 'voices',
            'id': int(time.monotonic() * 1000) & 0x7FFFFFFF,
            'quotaDb': str(self._chirp3_quota_db_path()),
            'monthlyLimit': self.chirp3MonthlyLimit,
            'allowPaidOverage': self.chirp3AllowPaidOverage,
        }, timeout=12000)

    @Slot(str)
    def selectChirp3Voice(self, voice_id):
        from .chirp3 import sanitize_chirp3_voice_id
        vid = sanitize_chirp3_voice_id(voice_id)
        try:
            self.preferences.set(chirp3Voice=vid)
        except OSError:
            self._error('Chirp 3 HD ses seçimi kaydedilemedi.')
            return
        self.changed.emit()

    @Slot(int, bool)
    def setChirp3QuotaPolicy(self, monthly_limit, allow_paid_overage):
        try:
            self.preferences.set(
                chirp3MonthlyLimit=max(1000, min(10_000_000, int(monthly_limit))),
                chirp3AllowPaidOverage=bool(allow_paid_overage),
            )
        except OSError:
            self._error('Chirp 3 HD kota tercihi kaydedilemedi.')
            return
        self._refresh_chirp3_usage_sync()
        self.changed.emit()

    @Slot(str)
    def previewChirp3Voice(self, voice_id):
        from .chirp3 import sanitize_chirp3_voice_id
        vid = sanitize_chirp3_voice_id(voice_id)
        self.selectChirp3Voice(vid)
        if self.ttsEngine != 'chirp3':
            self.selectEngine('chirp3', self.pocketVoice)
        self.preview()

    @Property(str, notify=changed)
    def engineStatus(self):
        if self.ttsEngine=='chirp3':
            if getattr(self.tts,'_chirp3_unavailable',False):
                return f"Google Chirp 3 HD geçici kullanılamadı ({getattr(self.tts,'_chirp3_last_error','')}) · Otomatik yerel yedek etkin"
            short = self.chirp3Voice.rsplit('-', 1)[-1]
            return f"Google Chirp 3 HD · {short} · Akışlı doğal Türkçe ses · Çevrimdışı/kota yedeği açık"
        if self.ttsEngine=='piper': return 'Piper seçili · Yerel CPU üretimi'
        if getattr(self.tts,'_pocket_unavailable',False): return 'Bu oturumda Pocket TTS kullanılamadı · Piper yedeği etkin'
        from .pocket import assets
        try: assets(self.preferences.values)
        except (ValueError,OSError): return 'Pocket TTS hazır değil · Piper yedeği kullanılacak; indirme yapılmaz.'
        return 'Pocket TTS Turkish · CPU · '+self.pocketVoice+' · Nötr (duygu etiketi yok) · Piper yedeği açık'

    def _synthesis_diagnostic(self,message,data):
        self.diagnostic.emit(message,data)
        if self._state=='synthesizing': self._status=message+' · Mikrofon kapalı'
        self._refresh_chirp3_usage_sync()
        self.changed.emit()

    @Slot(str,str)
    def selectEngine(self,engine,voice):
        from .pocket import VOICES
        if engine not in ('pocket','piper','chirp3'): return
        if engine == 'pocket' and voice not in VOICES: return
        if self.active: self._error('Ses motoru değişti; Yeniden dene ile devam edebilirsin.')
        else: self.stop()
        try:
            if engine == 'chirp3':
                self.preferences.set(ttsEngine='chirp3')
            else:
                self.preferences.set(ttsEngine=engine,pocketVoice=voice if voice in VOICES else self.pocketVoice)
        except OSError: self._error('Ses motoru tercihi kaydedilemedi.');return
        if hasattr(self.tts,'reset'): self.tts.reset()
        self._refresh_chirp3_usage_sync()
        self.checkModels()
    @Property(float, notify=changed)
    def speechRate(self): return self.preferences.values['speechRate']
    @Property(float, notify=changed)
    def volume(self): return self.preferences.values['volume']
    @Property(bool, notify=changed)
    def spokenReplies(self): return self.enabled and self.preferences.values['spokenReplies']

    @Property(str,notify=changed)
    def voiceResponseLength(self):return self.preferences.values.get('voiceResponseLength','short')
    @Property(str,notify=changed)
    def textResponseLength(self):return self.preferences.values.get('textResponseLength','balanced')
    @Slot(str,str)
    def configureAnswers(self,voice,text):
        if voice not in ('short','detailed') or text not in ('short','balanced','detailed'):return
        try:self.preferences.set(voiceResponseLength=voice,textResponseLength=text)
        except OSError:
            self._status='Yanıt uzunluğu kaydedilemedi; önceki tercih korundu.'
        self.changed.emit()

    @Property(int, notify=changed)
    def silenceMs(self): return max(600, min(3000, self.preferences.values.get('vadSilenceMs', 1200)))

    @Property(float, notify=changed)
    def vadThreshold(self):
        value=self.preferences.values.get('vadThreshold', 0.018)
        return max(0.005, min(0.08, value)) if math.isfinite(value) else 0.018

    @Slot(int, float)
    def configureDetection(self, silence_ms, threshold):
        if not math.isfinite(threshold):
            self._error('Mikrofon eşiği geçersiz.'); return
        try:
            self.preferences.set(vadSilenceMs=max(600,min(3000,int(silence_ms))),
                                 vadThreshold=max(0.005,min(0.08,float(threshold))))
        except OSError:
            self._error('Konuşma algılama ayarları kaydedilemedi. Dosya erişimini kontrol et.'); return
        if self._active:
            self._error('Konuşma algılama ayarları değişti. Görüşmeyi sürdürmek için Yeniden dene.')
        self.changed.emit()

    def _wire_audio(self):
        self.startInput.connect(self.audio.start_input)
        self.stopInput.connect(self.audio.stop_input)
        self.releaseInput.connect(self.audio.finish_input)
        self.playOutput.connect(self.audio.play)
        self.stopOutput.connect(self.audio.stop_output)
        self.enumerateDevices.connect(self.audio.refresh)
        self.audio.utterance.connect(self._recognize)
        if hasattr(self.audio, 'earlyUtterance'):
            self.audio.earlyUtterance.connect(self._recognize_early)
        if hasattr(self.audio, 'bargeIn'):
            self.audio.bargeIn.connect(self._on_barge_in)
        if hasattr(self.audio, 'wakeWordDetected'):
            self.audio.wakeWordDetected.connect(self._on_wake_word_detected)
        if hasattr(self.audio, 'wakeWordBurst'):
            self.audio.wakeWordBurst.connect(self._on_wake_word_burst)
        self.audio.level.connect(self._input_meter)
        self.audio.outputLevel.connect(self._output_meter)
        self.audio.inputActive.connect(self._mic_changed)
        self.audio.playbackDone.connect(self._playback_done)
        self.audio.devices.connect(self._devices)
        self.audio.failed.connect(self._error)
        if hasattr(self.audio, 'diagnostic'):
            self.audio.diagnostic.connect(self._audio_diagnostic)

    def snapshot(self):
        """Only lifecycle flags: never transcripts, device IDs, PCM or model paths."""
        return {'state':self._state, 'active':self._active, 'continuous':self.continuous,
                'canRecord':self.canRecord, 'listening':self._mic, 'speaking':self._state=='speaking',
                'awaiting_reply':self.awaiting_reply, 'stt_busy':bool(getattr(self.stt,'busy',False)),
                'tts_busy':bool(getattr(self.tts,'busy',False)), 'resume_pending':self.resume_timer.isActive()}

    def _audio_diagnostic(self, message, data):
        self.diagnostic.emit(message, dict(self.snapshot(), aygıt=data))

    def _phase_timeout(self):
        self._error('Mikrofon açılma bildirimi gelmedi.' if self._state=='listening'
                    else 'Seslendirme bitiş bildirimi gelmedi. Ses bağlantısını Yeniden dene ile kurtar.')

    def _ensure_audio(self):
        if self.audio:
            return
        from .process import AudioProcess
        self.audio = AudioProcess(self)
        self._owns_audio = True
        self._wire_audio()

    def _discover_models(self):
        models = self._project_models
        values = self.preferences.values
        defaults = {}
        # Repair only the known old project path, never replace an arbitrary
        # saved custom model or a valid existing installation.
        legacy = models.parent / 'faster-whisper-base'
        try:
            saved = local_model_path(values['sttModel'])
            if saved == str(legacy) and not legacy.exists():
                defaults['sttModel'] = str(stt_files(str(models / 'faster-whisper-base')))
        except (ValueError, OSError):
            pass
        if not values['sttModel'] or not values['ttsModel']:
            defaults.update({key:value for key,value in discover_models(models).items() if not values[key]})
        if defaults: self.preferences.set(**defaults)

    @Property(str, notify=changed)
    def setupStatus(self): return self._setup_status

    @Property(bool, notify=changed)
    def canRecord(self): return self.enabled and not self._stt_issue and (not self.spokenReplies or not self._tts_issue)

    @Property(bool,notify=changed)
    def enabled(self):return self.preferences.values.get('voiceEnabled',True)

    @Property(bool, notify=changed)
    def wakeWordEnabled(self):
        return bool(self.preferences.values.get('wakeWordEnabled', False))

    @Property(float, notify=changed)
    def wakeWordSensitivity(self):
        return float(self.preferences.values.get('wakeWordSensitivity', 0.50))

    @Property(bool, notify=changed)
    def wakeWordChime(self):
        return bool(self.preferences.values.get('wakeWordChime', True))

    @Property(bool, notify=changed)
    def wakeWordShowWindow(self):
        return bool(self.preferences.values.get('wakeWordShowWindow', True))

    @Slot(bool)
    def setWakeWordShowWindow(self, show_window):
        try:
            self.preferences.set(wakeWordShowWindow=bool(show_window))
        except OSError:
            self._wake_status_note = 'Uyandırma pencere tercihi kaydedilemedi.'
        self.changed.emit()

    @Property(bool, notify=changed)
    def wakeWordListening(self):
        return bool(self._wake_listening)

    @Property(bool, notify=changed)
    def wakeWordModelsInstalled(self):
        from .wake_word import wakeword_model_status
        return bool(wakeword_model_status(self._project_models).get('installed', False))

    @Property(bool, notify=changed)
    def wakeWordInstalling(self):
        return bool(self._wake_installing)

    @Property(str, notify=changed)
    def wakeWordSetupInfo(self):
        from .wake_word_info import WAKEWORD_SETUP_INFO_TR
        return WAKEWORD_SETUP_INFO_TR

    @Property(str, notify=changed)
    def wakeWordStatus(self):
        if self._wake_status_note:
            return self._wake_status_note
        if not self.enabled:
            return 'Sesli asistan kapalı; uyandırma kelimesi dinlemiyor.'
        if not self.wakeWordEnabled:
            return "Kapalı (varsayılan) · Yalnızca açık kullanıcı tercihiyle açılır."
        if self._availability == 'denied':
            return 'Mikrofon izni reddedildi; uyandırma kelimesi durduruldu.'
        if self._active:
            return 'Aktif sesli görüşme sürüyor (uyandırma beklemede).'
        from .wake_word import wakeword_model_status
        st = wakeword_model_status(self._project_models)
        engine = (
            'openWakeWord ONNX'
            if (st.get('engine') == 'openwakeword_onnx' and bool(st.get('present')))
            else 'Silero VAD + yerel kısa doğrulama'
        )
        if self._wake_listening:
            return f"Etkin · 'Yaver uyan' bekleniyor ({engine})."
        return f"Etkin · Hazırlanıyor ({engine})."

    @Slot(bool)
    def setWakeWordEnabled(self, enabled):
        flag = bool(enabled)
        self._wake_status_note = ''
        self._wake_retries = 0
        try:
            self.preferences.set(wakeWordEnabled=flag)
        except OSError:
            self._wake_status_note = 'Uyandırma kelimesi tercihi kaydedilemedi.'
            self.changed.emit()
            return
        if not flag:
            self._stop_wake_standby()
        else:
            self._sync_wake_word_standby()
        self.changed.emit()

    @Slot(float, bool)
    def configureWakeWord(self, sensitivity, chime):
        sens = round(max(0.25, min(0.85, float(sensitivity))), 2)
        try:
            self.preferences.set(wakeWordSensitivity=sens, wakeWordChime=bool(chime))
        except OSError:
            self._wake_status_note = 'Uyandırma kelimesi ayarları kaydedilemedi.'
            self.changed.emit()
            return
        if self._wake_listening and self.audio is not None and hasattr(self.audio, 'configure_wake_word'):
            from .wake_word import wakeword_model_dir
            self.audio.configure_wake_word(True, sens, str(wakeword_model_dir(self._project_models)))
        self.changed.emit()

    @Slot()
    def installWakeWordModels(self):
        """Explicit user-consented installation of the 3 openWakeWord ONNX files (~2.6 MB)."""
        if self._wake_installing or self._closed:
            return
        import threading
        self._wake_installing = True
        self._wake_status_note = 'openWakeWord ONNX modelleri (~2,6 MB) indiriliyor…'
        self.changed.emit()

        def _worker():
            from .wake_word import install_openwakeword_models
            res = install_openwakeword_models(self._project_models)
            def _finish():
                self._wake_installing = False
                if res.get('ok'):
                    self._wake_status_note = 'openWakeWord ONNX modelleri kuruldu (~2,6 MB, CC BY-NC-SA 4.0).'
                    if self.wakeWordEnabled and not self._active:
                        self._sync_wake_word_standby()
                else:
                    self._wake_status_note = str(res.get('error') or 'Uyandırma modelleri indirilemedi.')
                self.changed.emit()
            QTimer.singleShot(0, self, _finish)

        threading.Thread(target=_worker, daemon=True, name='jarvis-wakeword-install').start()

    def _stop_wake_standby(self, *, keep_input_for_handoff: bool = False):
        self._wake_resume_timer.stop()
        if self._wake_verify_pending:
            self._wake_stt.cancel()
        self._wake_verify_pending = False
        self._wake_queued_burst = None
        was = self._wake_listening
        self._wake_listening = False
        if self.audio is not None:
            if keep_input_for_handoff:
                if hasattr(self.audio, 'configure_wake_word'):
                    try:
                        self.audio.configure_wake_word(False, self.wakeWordSensitivity, '', keep_input=True)
                    except TypeError:
                        # AudioProcess / legacy double lacks keep_input kwarg; leave live standby
                        # stream intact so start_input() drains PostWakeCarry with zero blind gap.
                        pass
            else:
                if hasattr(self.audio, 'configure_wake_word'):
                    self.audio.configure_wake_word(False, self.wakeWordSensitivity, '')
                if hasattr(self.audio, 'stop_wake_standby'):
                    self.audio.stop_wake_standby()
        if was:
            self.diagnostic.emit('Uyandırma kelimesi dinleme durduruldu', self.snapshot())
            self.changed.emit()

    def _sync_wake_word_standby(self):
        if self._closed or not self.enabled or not self.wakeWordEnabled:
            self._stop_wake_standby()
            return
        if self._active or self._state != 'idle':
            return
        app = QCoreApplication.instance()
        if app is not None:
            state = app.checkPermission(QMicrophonePermission())
            if state == Qt.PermissionStatus.Denied:
                self._availability = 'denied'
                self._stop_wake_standby()
                self._wake_status_note = 'Mikrofon izni reddedildi; uyandırma kelimesi durduruldu.'
                self.changed.emit()
                return
            if state == Qt.PermissionStatus.Undetermined:
                app.requestPermission(QMicrophonePermission(), self, self._wake_permission_ready)
                return
        self._start_wake_standby_now()

    def _wake_permission_ready(self, permission):
        if self._closed or not self.wakeWordEnabled or not self.enabled or self._active:
            return
        if permission.status() == Qt.PermissionStatus.Granted:
            self._start_wake_standby_now()
        else:
            self._availability = 'denied'
            self._stop_wake_standby()
            self._wake_status_note = 'Mikrofon izni verilmedi; uyandırma kelimesi kapatıldı.'
            self.changed.emit()

    def _start_wake_standby_now(self):
        if self._closed or not self.enabled or not self.wakeWordEnabled or self._active or self._state != 'idle' or self._wake_listening:
            return
        self._ensure_audio()
        if not hasattr(self.audio, 'start_wake_standby'):
            return
        from .wake_word import wakeword_model_dir, wakeword_model_status
        mdir = str(wakeword_model_dir(self._project_models))
        ww_st = wakeword_model_status(self._project_models)
        if hasattr(self.audio, 'configure_wake_word'):
            self.audio.configure_wake_word(True, self.wakeWordSensitivity, mdir)
        self._wake_listening = True
        self.audio.start_wake_standby(self.input_id)
        self.diagnostic.emit('Uyandırma kelimesi dinleme başlatıldı', {
            'onnx_installed': bool(ww_st.get('onnx_installed', False)),
            'sensitivity': self.wakeWordSensitivity,
        })
        self.changed.emit()

    def _local_wake_stt_model(self) -> str:
        """Prefer fast local `faster-whisper-base` for short wake-burst confirmation (NEVER cloud)."""
        base_cand = str(self._project_models / 'faster-whisper-base')
        try:
            stt_files(base_cand)
            return base_cand
        except (ValueError, OSError):
            pass
        try:
            stt_files(self.sttModel)
            return self.sttModel
        except (ValueError, OSError):
            return ''

    def _on_wake_word_burst(self, pcm: bytes, score: float, engine: str, latency_ms: float, heard: float | None = None):
        """Locally verify a short Silero-VAD-gated burst (0.3-3.2 s) without cloud calls."""
        if (self._closed or not self.enabled or not self.wakeWordEnabled
                or self._active or self._state != 'idle' or not self._wake_listening):
            return
        try:
            from ..workload_state import is_gaming_active
            if is_gaming_active():
                self.diagnostic.emit('Oyun etkinken pasif uyandırma doğrulaması ertelendi', {'audio_ms': len(pcm) // 32})
                return
        except Exception:
            pass
        now = time.monotonic()
        if now - self._wake_last_trigger_mono < 2.0:
            return
        if self._wake_verify_pending or self._wake_stt.busy:
            # Keep the freshest single follow-up burst so a repeated "Yaver uyan" is never silently dropped.
            self._wake_queued_burst = (pcm, score, engine, latency_ms, now)
            return
        if now - self._wake_last_verification_mono < 0.35:
            self._wake_queued_burst = (pcm, score, engine, latency_ms, now)
            return
        model_path = self._local_wake_stt_model()
        if not model_path:
            return
        self._wake_verify_pending = True
        self._wake_last_verification_mono = now
        self._wake_pending_meta = (score, engine, latency_ms, time.monotonic())
        self._note_utterance(pcm, now if heard is None else heard, 0.0)
        self.diagnostic.emit('Yerel uyandırma adayı', {'audio_ms': len(pcm) // 32, 'score': score, 'engine': engine})
        if self._wake_stt.submit({'op': 'stt', 'model': model_path, 'language': 'tr', 'wake': True, 'pcm': base64.b64encode(pcm).decode()}, timeout=10_000) is False:
            self._wake_verify_pending = False

    def _drain_queued_wake_burst(self):
        queued = self._wake_queued_burst
        self._wake_queued_burst = None
        if queued is None:
            return
        pcm, score, engine, latency_ms, queued_at = queued
        if time.monotonic() - queued_at <= 2.5:
            self._on_wake_word_burst(pcm, score, engine, latency_ms, queued_at)

    def _wake_verification_failed(self, _):
        self._wake_verify_pending = False
        self.diagnostic.emit('Yerel uyandırma doğrulaması tamamlanamadı', {})
        if self._wake_queued_burst is None:
            clear_pw = getattr(self.audio, 'clear_post_wake', None)
            if callable(clear_pw):
                clear_pw()
        self._drain_queued_wake_burst()

    def _wake_transcribed(self, result):
        if not self._wake_verify_pending:
            return
        self._wake_verify_pending = False
        if self._closed or not self.wakeWordEnabled or self._active or self._state != 'idle':
            self._wake_queued_burst = None
            return
        from .wake_word import match_wake_phrase
        raw_text = str(result.get('text', '')).strip()
        matched, remainder = match_wake_phrase(raw_text)
        rejected = bool(result.get('wakeRejected'))
        matched = matched and not rejected
        conf = result.get('confidence') if isinstance(result.get('confidence'), dict) else {}
        self.diagnostic.emit(
            'Yerel uyandırma doğrulandı' if matched else
            ('Yerel uyandırma ikinci çözümlemede reddedildi' if rejected else 'Yerel uyandırma eşleşmedi'),
            {
                'seconds': result.get('seconds', 0),
                'empty': not bool(raw_text),
                'avgLogprob': float(conf.get('avgLogprob', 0.0) or 0.0),
                'noSpeechProb': float(conf.get('noSpeechProb', 0.0) or 0.0),
                'rejected': rejected,
            },
        )
        if matched:
            self._wake_queued_burst = None
            score, engine, lat, start = self._wake_pending_meta
            lat += (time.monotonic() - start) * 1000
            self._on_wake_word_detected(max(score, 0.75), f'{engine}+local_phrase', lat, inline_command=remainder)
        else:
            if self._wake_queued_burst is None:
                clear_pw = getattr(self.audio, 'clear_post_wake', None)
                if callable(clear_pw):
                    clear_pw()
            self._drain_queued_wake_burst()

    def _on_wake_word_detected(self, score: float, engine: str, latency_ms: float, *, inline_command: str = ''):
        """Activate voice conversation cleanly when 'Yaver uyan' is confirmed."""
        if self._closed or not self.enabled or not self.wakeWordEnabled or self._active:
            return
        if self._state in ('speaking', 'synthesizing', 'thinking', 'transcribing'):
            return
        now = time.monotonic()
        if (now - self._wake_last_trigger_mono) < 2.0:
            return
        self._wake_last_trigger_mono = now
        self._wake_detected_count += 1
        # Keep the live PipeWire standby stream alive for seamless PostWakeCarry handoff when capturing a command.
        self._stop_wake_standby(keep_input_for_handoff=not bool(inline_command))
        self._wake_session = True
        self.diagnostic.emit('Yaver uyan uyandırma kelimesi etkinleştirildi', {
            'engine': engine,
            'score': round(float(score), 4),
            'latency_ms': round(float(latency_ms), 1),
            'has_inline_command': bool(inline_command),
        })
        self.start(True)
        has_chime = self._wake_activation_feedback(engine, score, keep_input=not bool(inline_command))
        if inline_command:
            self._transcript = inline_command
            self.awaiting_reply = True
            self._set('thinking', 'Yanıt hazırlanıyor')
            self.message.emit(inline_command)
        elif has_chime:
            self._wake_capture_timer.start(200)
        else:
            self._begin_capture()

    def _wake_activation_feedback(self, engine, score, *, keep_input: bool | None = None):
        self.wakeWordActivated.emit(str(engine), float(score))
        if self.wakeWordChime and self.audio is not None and hasattr(self.audio, 'play'):
            try:
                from .wake_word import synthesize_activation_chime
                chime_pcm, chime_rate = synthesize_activation_chime()
                keep = self._full_duplex_active() if keep_input is None else bool(keep_input)
                try:
                    self.audio.play(chime_pcm, chime_rate, self.output_id, min(0.5, self.volume), keep_input=keep)
                except TypeError:
                    self.audio.play(chime_pcm, chime_rate, self.output_id, min(0.5, self.volume))
                return True
            except Exception:
                pass
        return False

    @Slot(bool)
    def setEnabled(self,enabled):
        was_enabled = self.enabled
        if not enabled:
            self._stop_wake_standby()
            self.stopAllSpeech()
            self.stop(reason='voice_disabled_setting', initiator='voice_settings')
            if self._owns_audio and self.audio is not None:
                self.audio.close(permanent=False)
        self.preferences.set(voiceEnabled=bool(enabled))
        if enabled and not was_enabled:
            self.refreshDevices()
            if self.wakeWordEnabled:
                self._sync_wake_word_standby()
        self.changed.emit()

    @Slot(float,float)
    def setPlayback(self,rate,volume):
        clamped_rate = max(.7, min(1.4, float(rate)))
        clamped_vol = max(0., min(1., float(volume)))
        self.preferences.set(speechRate=clamped_rate, volume=clamped_vol)
        if self.audio is not None and hasattr(self.audio, 'set_output_volume'):
            try:
                self.audio.set_output_volume(0.0 if self.outputMuted else clamped_vol)
            except Exception:
                pass
        self.changed.emit()

    @Slot(bool)
    def setOutputMuted(self, muted):
        want_muted = bool(muted)
        self.preferences.set(voiceOutputMuted=want_muted)
        if want_muted:
            self.stopAllSpeech()
            if self.audio is not None and hasattr(self.audio, 'set_output_volume'):
                try:
                    self.audio.set_output_volume(0.0)
                except Exception:
                    pass
        else:
            worker_pid = getattr(self.audio, 'worker_pid', None) if self.audio is not None else None
            unmute_yaver_output_stream(worker_pid=worker_pid)
            if self.audio is not None and hasattr(self.audio, 'set_output_volume'):
                try:
                    self.audio.set_output_volume(self.volume)
                except Exception:
                    pass
            self.refreshOutputStreamState()
        self.changed.emit()

    @Slot()
    def unmuteSystemOutputStream(self):
        worker_pid = getattr(self.audio, 'worker_pid', None) if self.audio is not None else None
        unmute_yaver_output_stream(worker_pid=worker_pid)
        if self.outputMuted:
            self.preferences.set(voiceOutputMuted=False)
        self.refreshOutputStreamState()
        self.changed.emit()

    @Property(bool, notify=changed)
    def canPreview(self): return not self._tts_issue

    @Slot(str, result=str)
    def localModelPath(self, url):
        value=QUrl(url)
        return value.toLocalFile() if value.isLocalFile() else ''

    @Property(str, constant=True)
    def setupInstructions(self):
        from .setup import SETUP_INSTRUCTIONS
        return SETUP_INSTRUCTIONS

    @Slot()
    def checkModels(self):
        if self._closed: return
        self._discover_models()
        issues=[]
        for label,check,attribute in (('STT',self._stt_preflight,'_stt_issue'),('TTS',self._tts_preflight,'_tts_issue')):
            try: check(); issue=''
            except (ValueError,OSError) as exc: issue=str(exc) if isinstance(exc,ValueError) else 'Model dosyası okunamadı.'
            setattr(self,attribute,issue)
            issues.append(label+': '+(issue or 'Dosya ve bağımlılıklar bulundu; yükleme/kalite testi bekliyor.'))
        self._setup_status='\n'.join(issues)
        if self.wakeWordEnabled and self.enabled and not self._active and self._state == 'idle':
            QTimer.singleShot(250, self._sync_wake_word_standby)
        self.changed.emit()

    @Slot()
    def refreshDevices(self):
        self._ensure_audio()
        self.enumerateDevices.emit()

    @Slot(str, str)
    def selectDevices(self, input_id, output_id):
        if self.continuous:
            self._error('Ses cihazı değişti. Görüşmeyi sürdürmek için Yeniden dene.')
        else:
            self.stop()
        self.input_id, self.output_id = input_id, output_id
        self.preferences.set(inputDevice=input_id, outputDevice=output_id)
        self.changed.emit()

    @Slot(str)
    def selectInputDevice(self, input_id):
        self.selectDevices(input_id, self.output_id)

    @Slot(str)
    def selectOutputDevice(self, output_id):
        self.selectDevices(self.input_id, output_id)

    @Slot(str, str, float, float, bool)
    def configure(self, stt_model, tts_model, rate, volume, spoken):
        if self.continuous:
            self._error('Ses ayarları değişti. Görüşmeyi sürdürmek için Yeniden dene.')
        else:
            self.stop()
        try:
            self.preferences.set(sttModel=local_model_path(stt_model), ttsModel=tts_model.strip(),
                                 speechRate=max(0.7, min(1.4, rate)), volume=max(0, min(1, volume)), spokenReplies=spoken)
        except (OSError, ValueError) as exc:
            self._setup_status=str(exc) if isinstance(exc,ValueError) else 'Ses ayarları kaydedilemedi; dosya erişimini kontrol et.'
            self.changed.emit()
            return
        self.checkModels()

    def _preflight(self, recording=True):
        if recording: self._stt_preflight()
        if self.spokenReplies or not recording: self._tts_preflight()

    def _stt_preflight(self):
        if self.sttEngine=='openai':
            if not self.preferences.values.get('sttApiConfigured',False):
                raise ValueError('OpenAI ses tanıma anahtarı eklenmedi. Yerel motoru seçebilir veya güvenli depoya anahtar ekleyebilirsin.')
            return
        try: stt_files(self.sttModel)
        except ValueError:
            if self.sttEngine=='auto' and self.preferences.values.get('sttApiConfigured',False): return
            raise
        if not importlib.util.find_spec('faster_whisper'):
            raise ValueError('Yerel STT için faster-whisper bağımlılığı eksik.')

    def _tts_preflight(self):
        if self.ttsEngine=='pocket':
            from .pocket import assets
            try: assets(self.preferences.values);return
            except (ValueError,OSError): pass
        tts_files(self.ttsModel)
        if not importlib.util.find_spec('piper'):
            raise ValueError('Yerel TTS için piper-tts bağımlılığı eksik.')

    def _set_workers_keep_warm(self, warm: bool) -> None:
        """Keep STT & TTS workers warm during active continuous voice sessions; shed RAM immediately under gaming or memory pressure."""
        effective_warm = bool(warm)
        if effective_warm:
            try:
                from ..workload_state import is_gaming_active, read_memory_pressure
                if is_gaming_active():
                    effective_warm = False
                else:
                    mp = read_memory_pressure()
                    if str(mp.get('level') or mp.get('pressure') or '') in ('high', 'critical'):
                        effective_warm = False
            except Exception:
                pass
        # Measured warm PSS is ~1.83 GiB combined (Pocket TTS 931 MiB + Whisper Turbo 942 MiB);
        # 60 s active-session warm hold preserves low multi-turn latency without pinning ~1.8 GiB
        # for 3 minutes, and immediately drops to 25 s (or stops idle workers) under gaming/RAM pressure.
        # With little memory they stay 8 s: enough for a quick exchange, and a long task then runs without some 270 MB of
        # small models that load again in 0.35 s (measured on two cores, 2026-12-22).
        from ..workload_state import light_profile
        light = light_profile()
        target_ms = 8_000 if light else 60_000 if effective_warm else 25_000
        if isinstance(self.stt, JsonWorker) and not self.stt._closed:
            self.stt.idle_timer.setInterval(target_ms)
            try:
                env = self.stt.process.processEnvironment()
                env.insert('YAVER_STT_IDLE_UNLOAD_S', str(target_ms // 1000))
                self.stt.process.setProcessEnvironment(env)
            except Exception:
                pass
            if effective_warm and self.stt.idle_timer.isActive():
                self.stt.idle_timer.start(target_ms)
        set_warm = getattr(self.tts, 'set_keep_warm', None)
        if callable(set_warm):
            set_warm(effective_warm or light, warm_idle_ms=8_000 if light else 60_000, default_idle_ms=25_000)

    def release_warm_workers_for_resource_pressure(self) -> None:
        """Called when gaming starts or real memory pressure rises: stop idle voice worker processes so ~1.8 GiB PSS returns to the OS."""
        self._set_workers_keep_warm(False)
        if self.state in ('idle', 'listening') and not self.microphoneActive:
            if isinstance(self.stt, JsonWorker) and not self.stt._closed:
                try:
                    if not getattr(self.stt, 'busy', False):
                        self.stt.stop()
                except Exception:
                    pass
            pocket = getattr(self.tts, 'pocket', None)
            if pocket is not None and not getattr(pocket, '_closed', False):
                try:
                    if not getattr(pocket, 'busy', False) and hasattr(pocket, 'stop'):
                        pocket.stop()
                except Exception:
                    pass

    @staticmethod
    def _norm_echo_text(text: str) -> str:
        import re as _re
        s = str(text or '').strip()
        if not s:
            return ''
        s = s.replace('İ', 'i').replace('I', 'ı').casefold().replace('i\u0307', 'i')
        s = _re.sub(r"[^\wçğıöşü ]+", ' ', s)
        return _re.sub(r'\s+', ' ', s).strip()

    _utterance_span: tuple[float, float] | None = None  # son sözün kaydedildiği aralık

    def _echo_log(self, name: str) -> deque:
        """`_spoken_log`: (an, okunan metin). `_playback_spans`: [başlangıç, bitiş]; süren okumada bitiş sonsuz."""
        return self.__dict__.setdefault(name, deque(maxlen=60))

    def _note_utterance(self, pcm: bytes, arrived: float, waited_s: float) -> None:
        """Sözün kaydedildiği aralık. Kayıt, `waited_s` sessizlikten sonra ve sessizliğin sonu kırpılarak gelir."""
        end = arrived - max(0.0, waited_s - KEPT_QUIET_S)
        seconds = len(pcm) / 32000.0  # 16 kHz, 16 bit, tek kanal
        self._utterance_span = (end - max(seconds - PRE_ROLL_S, 0.1), end)

    def _record_spoken_text(self, text: str) -> None:
        norm = self._norm_echo_text(text)
        if not norm:
            return
        self._echo_log('_spoken_log').append((time.monotonic(), norm))
        prev = str(getattr(self, '_last_spoken_text_norm', '') or '')
        if getattr(self, '_stream_speech_active', False) and prev:
            combined = f'{prev} {norm}'.strip()
            self._last_spoken_text_norm = combined[-600:]
        else:
            self._last_spoken_text_norm = norm[-600:]

    def _mark_tts_playback_started(self) -> None:
        if not self._tts_playing:
            self._echo_log('_playback_spans').append([time.monotonic(), float('inf')])
        self._tts_playing = True

    def _mark_tts_playback_ended(self) -> None:
        if getattr(self, '_tts_playing', False):
            self._tts_playing = False
            self._last_tts_end_mono = time.monotonic()
            if spans := self._echo_log('_playback_spans'):
                spans[-1][1] = self._last_tts_end_mono

    def heard_while_speaking(self, tail_s: float = SPEAKER_TAIL_S) -> bool:
        """Son söz Yaver okurken ya da sesi sönerken mi kaydedildi? Çözümleme süresi sonucu değiştirmez."""
        if self._utterance_span is None:
            return bool(self._tts_playing)
        start, end = self._utterance_span
        return any(begin <= end and start <= stop + tail_s for begin, stop in self._echo_log('_playback_spans'))

    def repeats_spoken_text(self, text: str) -> bool:
        """Yaver okurken kaydedilen söz, okuduğu metnin parçası mı? Araya giren başka komutlar elenmez."""
        if not self.heard_while_speaking(ECHO_TAIL_S):
            return False
        start, end = self._utterance_span or (time.monotonic(),) * 2
        # Yalnız o sıradaki okumanın metni: parça parça okunan yanıt tek okumadır, daha önceki yanıtlar sayılmaz.
        reading = None
        for begin, stop in reversed(self._echo_log('_playback_spans')):
            if begin <= end and (stop + ECHO_TAIL_S >= start if reading is None else reading - stop <= READING_GAP_S):
                reading = begin
            elif reading is not None:
                break
        if reading is None:
            return False
        spoken = ' '.join(norm for at, norm in self._echo_log('_spoken_log') if at >= reading - SYNTHESIS_LEAD_S)
        return is_part_of_speech(self._norm_echo_text(text), spoken)

    def is_likely_tts_echo(self, text: str, *, window_sec: float = 1.1) -> bool:
        """Return True if `text` is likely Yaver's own TTS audio bleeding back into STT."""
        cand = self._norm_echo_text(text)
        if not cand:
            return False
        if bool(getattr(self, '_tts_playing', False)):
            return True
        if self.repeats_spoken_text(text):
            return True
        last_end = float(getattr(self, '_last_tts_end_mono', 0.0) or 0.0)
        if last_end <= 0.0 or (time.monotonic() - last_end) > float(window_sec):
            return False
        spoken = str(getattr(self, '_last_spoken_text_norm', '') or '')
        if not spoken:
            return False
        if cand in spoken:
            return True
        cand_words = [w for w in cand.split() if len(w) >= 2] or cand.split()
        spoken_words = set(spoken.split())
        if not cand_words or not spoken_words:
            return False
        overlap = sum(1 for w in cand_words if w in spoken_words) / len(cand_words)
        return overlap >= 0.65

    def _reset_pocket_chunk_stream(self) -> None:
        self._pocket_stream_open = False
        self._pocket_chunk_playing = False
        self._pocket_chunk_played_any = False
        queue_ref = getattr(self, '_pocket_chunk_queue', None)
        if isinstance(queue_ref, list):
            queue_ref.clear()

    @Slot(bool)
    def start(self, continuous=True):
        if self._closed or self._active or not self.enabled:
            return
        self._wake_resume_timer.stop()
        if not self._wake_session:
            if self._wake_listening:
                self._stop_wake_standby()
            else:
                clear_pw = getattr(self.audio, 'clear_post_wake', None)
                if callable(clear_pw):
                    clear_pw()
        self._wake_listening = False
        self._wake_verify_pending = False
        self._active = True
        self._recoveries = 0
        self._mute_reply = False
        self._transcript = ''
        self._continuous = continuous
        self._ptt_held = not continuous
        if continuous:
            self._set_workers_keep_warm(True)
        if not self._wake_session:
            self._begin_capture()

    def _begin_capture(self):
        if not self._active or self._closed:
            return
        try:
            self._preflight()
        except ValueError as exc:
            self._error(str(exc))
            return
        self.awaiting_reply = False
        app = QCoreApplication.instance()
        permission = QMicrophonePermission()
        state = app.checkPermission(permission)
        if state == Qt.PermissionStatus.Denied:
            self._error('Mikrofon izni reddedildi. KDE uygulama izinlerini kontrol et.')
            return
        if state == Qt.PermissionStatus.Undetermined:
            self._set('idle', 'Mikrofon izni bekleniyor…')
            app.requestPermission(permission, self, self._permission_ready)
            return
        self._listen()

    @Slot()
    def retry(self):
        if self.canRetry:
            self._recoveries = 0
            continuous=self.continuous
            self._halt_io()
            if self._availability == 'error':
                self._availability = 'available' if self._inputs else 'unchecked'
            # Restart only the device sidecar; account, models and settings stay.
            if self.audio and hasattr(self.audio,'close'):
                try:
                    self.audio.close(permanent=False)
                except TypeError:
                    self.audio.close()
            self.diagnostic.emit('Ses bağlantısı kullanıcı isteğiyle yeniden başlatılıyor', self.snapshot())
            if continuous: self._begin_capture()
            else: self.stop()  # PTT needs a new deliberate press, never auto-listen.

    def pressToTalk(self):
        if not self._active:
            self.start(False)

    def cancelPushToTalk(self):
        if self._active and not self._continuous and self._ptt_held:
            self.stop()

    def _permission_ready(self, permission):
        if not self._active:
            return
        if permission.status() == Qt.PermissionStatus.Granted:
            self._listen()
        else:
            self._error('Mikrofon izni verilmedi.')

    def _listen(self):
        if not self._active or self._closed:
            return
        self._ensure_audio()
        if hasattr(self.audio, 'configure_capture'):
            try:
                self.audio.configure_capture(self._continuous, self.silenceMs, self.vadThreshold, output_device=self.output_id)
            except TypeError:
                self.audio.configure_capture(self._continuous, self.silenceMs, self.vadThreshold)
        self._forget_early()
        self._set('listening', 'Dinliyor · Mikrofon açılıyor…')
        self.startInput.emit(self.input_id)

    @Slot()
    def release(self):
        self._ptt_held = False
        if self._active and self._state == 'listening' and not self._continuous:
            self.releaseInput.emit()
        elif self._active and self._state == 'idle' and not self._continuous:
            self.stop()

    def _forget_early(self):
        timer = getattr(self, '_early_commit_timer', None)
        if timer is not None:
            timer.stop()
        self._early_pcm = self._early_next = b''
        self._early_result = None
        self._early_started_mono = 0.0

    def _cancel_stt(self):
        self._forget_early()
        self._early_running = False
        self.stt.cancel()

    @staticmethod
    def _is_closed_early_utterance(result: dict) -> bool:
        """True when an early STT decode is confident and looks syntactically complete."""
        if not isinstance(result, dict):
            return False
        text = str(result.get('text', '') or '').strip()
        if len(text) < 2:
            return False
        conf = result.get('confidence') if isinstance(result.get('confidence'), dict) else {}
        if conf.get('veryLowConfidence') or conf.get('uncertain'):
            return False
        ns = float(conf.get('noSpeechProb', 0.0) or 0.0)
        lp = float(conf.get('avgLogprob', 0.0) or 0.0)
        if ns >= 0.35 or (lp != 0.0 and lp < -0.60):
            return False
        # Require explicit terminal punctuation so mid-sentence pauses ("Dosyayı sil... me") are never cut off.
        if not text.endswith(('.', '?', '!', '…')) or text.endswith('...'):
            return False
        last_word = text.rstrip('.?!… ').split()[-1].casefold() if text.rstrip('.?!… ').split() else ''
        if last_word in ('ve', 'veya', 'ama', 'fakat', 'çünkü', 'ile', 'için', 'ki', 'da', 'de', 'yani', 'şey'):
            return False
        return True

    def _schedule_early_commit(self, result: dict) -> None:
        timer = getattr(self, '_early_commit_timer', None)
        if timer is None or self._closed or not self._active or self._state != 'listening':
            return
        if not self._continuous or self.silenceMs <= 750:
            return
        if not self._is_closed_early_utterance(result):
            return
        started = float(getattr(self, '_early_started_mono', 0.0) or 0.0)
        elapsed_ms = (time.monotonic() - started) * 1000.0 if started > 0.0 else 0.0
        # Early snapshot fires at 400 ms of silence; wait until at least 750 ms total silence.
        remaining_ms = max(40, int(round(350.0 - elapsed_ms)))
        timer.start(remaining_ms)

    def _commit_early_utterance(self) -> None:
        if self._closed or not self._active or self._state != 'listening':
            return
        if self._early_running or not self._early_pcm or self._early_result is None:
            return
        # If live mic input just rose above speech floor, do NOT cut the user off.
        speech_floor = max(0.012, self.vadThreshold * 0.85)
        if self._input_level >= speech_floor:
            return
        pcm = self._early_pcm
        result = self._early_result
        if self._full_duplex_active():
            if hasattr(self.audio, 'set_barge_in'):
                self.audio.set_barge_in(True)
        else:
            self.stopInput.emit()
        self._transcript = ''
        self._note_utterance(pcm, self._early_heard_mono, EARLY_WAIT_S)
        self._pending_pcm = pcm
        self._api_requested = False
        self._local_fallback = False
        status_txt = (
            'Anlıyor · Türkçe konuşma çözümleniyor · Kesinti dinleme açık'
            if self._full_duplex_active()
            else 'Anlıyor · Türkçe konuşma çözümleniyor · Mikrofon kapalı'
        )
        self._set('transcribing', status_txt)
        self._maybe_emit_speech_prewarm()
        self._use_early(result)

    def _recognize_early(self, pcm, heard: float | None = None):
        """`pcm` is the recording so far, sent at the first pause; empty means the speaker went on."""
        if not pcm:
            self._forget_early()
            return
        if not self._active or self._state != 'listening' or self.sttEngine == 'openai':
            return
        if self._early_running:
            self._early_next, self._early_next_mono = pcm, time.monotonic()
            return
        heard = time.monotonic() if heard is None else heard
        if getattr(self.stt, 'busy', False):
            return
        self._forget_early()
        if self.stt.submit(self._stt_request(pcm)) is not False:
            self._early_pcm, self._early_running = pcm, True
            self._early_started_mono = time.monotonic()
            self._early_heard_mono = heard

    def _stt_result(self, result):
        if not self._early_running:
            self._transcribed(result)
            return
        self._early_running = False
        if self._state == 'transcribing':
            if self._early_pcm == self._pending_pcm:
                self._use_early(result)
            else:
                self._submit_final()
            return
        if self._early_next:
            self._recognize_early(self._early_next, self._early_next_mono)
        elif self._early_pcm:
            self._early_result = result
            self._schedule_early_commit(result)

    def _stt_failed(self, message):
        if not self._early_running:
            self._stt_error(message)
            return
        self._early_running = False
        self._forget_early()
        if self._state == 'transcribing':
            self._submit_final()

    def _use_early(self, result):
        self._forget_early()
        self.diagnostic.emit('Konuşma sessizlik beklenirken çözümlendi', {'seconds': result.get('seconds', 0)})
        self._transcribed(result)

    def _submit_final(self):
        self._forget_early()
        if self.stt.submit(self._stt_request(self._pending_pcm)) is False:
            self._stt_error('Yerel tanıma motoru meşgul; kayıt gönderilmedi.')

    def _recognize(self, pcm):
        if not self._active or self._state != 'listening':
            return
        if self._full_duplex_active():
            if hasattr(self.audio, 'set_barge_in'):
                self.audio.set_barge_in(True)
        else:
            self.stopInput.emit()
        self._transcript = ''
        self._note_utterance(pcm, time.monotonic(), self.silenceMs / 1000.0 if self._continuous else 0.0)
        self._pending_pcm=pcm
        self._api_requested=False
        self._local_fallback=False
        if self.sttEngine=='openai': self._ask_api_consent();return
        status_txt = (
            'Anlıyor · Türkçe konuşma çözümleniyor · Kesinti dinleme açık'
            if self._full_duplex_active()
            else 'Anlıyor · Türkçe konuşma çözümleniyor · Mikrofon kapalı'
        )
        self._set('transcribing', status_txt)
        self._maybe_emit_speech_prewarm()
        if self._early_running:
            return  # _stt_result uses this decode or, if it is of an unfinished sentence, sends the final one.
        if self._early_result is not None and self._early_pcm == pcm:
            self._use_early(self._early_result)
        else:
            self._submit_final()

    def _fitting_stt_model(self) -> str:
        """The chosen model; with little memory the small one, if it is installed beside it (1604 against 157 MB, 2026-12-22)."""
        from ..workload_state import light_profile
        if self.sttModel and light_profile():
            try:
                return str(stt_files(str(Path(self.sttModel).with_name('faster-whisper-base'))))
            except (ValueError, OSError):
                pass
        return self.sttModel

    def _stt_request(self, pcm):
        extra_hints = ''
        if self.preferences is not None:
            wp = self.preferences.values.get('weatherPlace') or {}
            loc_hint = str((wp.get('name') if isinstance(wp, dict) else '') or self.preferences.values.get('savedLocation') or '').strip()
            if loc_hint:
                extra_hints = ', '.join(p.strip() for p in loc_hint.split(',')[:2] if p.strip())[:64]
        req = {'op': 'stt', 'model': self._fitting_stt_model(), 'language':self.sttLanguage,'pcm': base64.b64encode(pcm).decode()}
        if extra_hints:
            req['extraHints'] = extra_hints
        return req

    def _stt_error(self,message):
        if self._wake_verify_pending:
            self._wake_verify_pending = False
            return
        fallback=self.preferences.values.get('sttFallbackModel','')
        if self._state=='transcribing' and self._pending_pcm and fallback and fallback!=self.sttModel and not getattr(self,'_local_fallback',False):
            try:stt_files(fallback)
            except (ValueError,OSError):pass
            else:
                self._local_fallback=True
                self._set('transcribing','Yerel tanıma başarısız · Önceki yerel model deneniyor · Mikrofon kapalı')
                self.stt.submit({'op':'stt','model':fallback,'language':self.sttLanguage,'pcm':base64.b64encode(self._pending_pcm).decode()})
                return
        if self.sttEngine=='auto' and self._pending_pcm and self._state=='transcribing' and not self._api_requested:
            self._ask_api_consent()
        else: self._error(message)

    def _ask_api_consent(self):
        self._api_requested=True
        self._set('stt_permission','Bu ses kaydı için ücretli OpenAI transkripsiyon izni bekleniyor · Mikrofon kapalı')
        self.apiConsentRequested.emit()

    @Slot(bool)
    def confirmApiTranscription(self,allowed):
        if self._state!='stt_permission' or not self._pending_pcm or not self._active: return
        if not allowed:
            self._error('Bulut ses tanıma izni verilmedi; kayıt OpenAI API’ye gönderilmedi.');return
        if not self.preferences.values.get('sttApiConfigured',False):
            self._error('OpenAI ses tanıma anahtarı eklenmedi; kayıt gönderilmedi.');return
        pcm,self._pending_pcm=self._pending_pcm,b''
        self._set('transcribing','Anlıyor · İzin verilen kayıt OpenAI API’ye gönderiliyor · Mikrofon kapalı')
        self.api_stt.submit({'op':'openai_stt','pcm':base64.b64encode(pcm).decode(),'confirmed':True},timeout=30000)

    def _transcribed(self, result):
        if not self._active or self._state != 'transcribing':
            return
        self._transcript = str(result.get('text', '')).strip()
        if self.wakeWordEnabled and self._transcript:
            from .wake_word import match_wake_phrase
            matched, remainder = match_wake_phrase(self._transcript)
            if matched:
                self._transcript = remainder
                if not remainder:
                    self._wake_session = not self._continuous or self._wake_session
                    self._continuous = True
                    self._pending_pcm = b''
                    rang = self._wake_activation_feedback('local_transcript', 1.0)
                    self._resume_after_turn()
                    if rang and not self._mic:
                        self._wake_capture_timer.start(220)
                    return
        if not self._transcript:
            self._pending_pcm = b''
            if self.continuous:
                # In continuous conversation, empty/filtered noise must NOT pause or break the session!
                self.diagnostic.emit('Boş veya gürültü transkripti; sürekli dinleme devam ediyor', self.snapshot())
                if self._reply_during_recognition:
                    (args, kwargs), self._reply_during_recognition = self._reply_during_recognition, None
                    self._resume_after_turn()
                    self.reply(*args, **kwargs)
                else:
                    self._resume_after_turn()
                return
            self._stt_error('Anlaşılır konuşma algılanamadı. Daha yakın veya daha sessiz bir ortamda tekrar dene.')
            return
        self._pending_pcm=b''
        self._recoveries = 0
        self._reply_during_recognition = None
        conf = result.get('confidence') if isinstance(result, dict) and isinstance(result.get('confidence'), dict) else {}
        self._last_stt_confidence = dict(conf)
        if conf.get('veryLowConfidence'):
            # Handle very uncertain/garbled Turkish transcripts gracefully instead of mis-triggering actions
            self.diagnostic.emit(
                'Düşük güvenilirlikli ses transkripti; netleştirme istendi',
                {**self.snapshot(), 'confidence': conf},
            )
            self._transcript = ''
            if self.continuous and self.spokenReplies:
                self._speak('Tam anlayamadım, lütfen kısaca tekrar eder misin?')
            elif self.continuous:
                self._resume_after_turn()
            else:
                self._stt_error('Konuşma güvenilir biçimde çözümlenemedi. Lütfen tekrar dene.')
            return
        norm_tx = self._transcript.replace('İ', 'i').casefold().replace('i\u0307', 'i').strip(' .!?,;:')
        now_tx = time.monotonic()
        if (
            self.continuous
            and self._full_duplex_active()
            and norm_tx
            and len(norm_tx) <= 80
            and norm_tx == self._last_sent_transcript_norm
            and (now_tx - self._last_sent_transcript_mono) < 2.2
            and not any(k in norm_tx for k in ('devam', 'tekrar', 'aşağı', 'asagi', 'yukarı', 'yukari', 'daha'))
        ):
            self.diagnostic.emit('Tekrarlayan ses transkripti elendi', self.snapshot())
            self._transcript = ''
            self._resume_after_turn()
            return
        self._last_sent_transcript_norm = norm_tx
        self._last_sent_transcript_mono = now_tx
        self._mute_reply = False
        self.await_command_reply()
        self.message.emit(self._transcript)

    def await_command_reply(self):
        self.awaiting_reply = True
        self._set(
            'thinking',
            'Yanıt hazırlanıyor · Durdurmak için konuşabilirsin' if self._full_duplex_active() else 'Yanıt hazırlanıyor · Mikrofon kapalı',
        )

    def holdVisualReply(self):
        """Keep a continuous call open through capture and model completion."""
        if not self.continuous:return
        if self._full_duplex_active():
            self.tts.cancel()
            self.stopOutput.emit()
            if hasattr(self.audio, 'set_barge_in'):
                self.audio.set_barge_in(True)
        else:
            self._halt_io()
        self._mute_reply=False
        self.awaiting_reply=True
        self._set('thinking','Ekran inceleniyor · Yanıt bekleniyor' + (' · Kesinti dinleme açık' if self._full_duplex_active() else ' · Mikrofon kapalı'))

    def reply(self, text, successful=True, voice_turn=False,detailed=False, speak_failure=False, force_speak=False):
        if self._closed: return
        if voice_turn and self.continuous and self._state in ('listening', 'transcribing', 'stt_permission'):
            self._reply_during_recognition = (
                (text, successful), {'voice_turn': voice_turn, 'detailed': detailed, 'speak_failure': speak_failure, 'force_speak': force_speak},
            )
            return
        if self._mute_reply:
            self._mute_reply=False
            if self.awaiting_reply:
                self.awaiting_reply=False
                self._resume_after_turn()
            return
        allow_speak = bool(self.spokenReplies or force_speak)
        if not self.awaiting_reply:
            if voice_turn:
                if self._state == 'thinking':
                    if self._active and allow_speak and (successful or speak_failure):
                        spoken_msg = text.strip() if text.strip() else ('İşlem tamamlanamadı. Ayrıntıları ekranda paylaştım.' if speak_failure else '')
                        if spoken_msg:
                            self._speak(spoken_msg, detailed)
                            return
                    self._resume_after_turn()
                return  # A cancelled voice turn must not become typed-answer TTS.
            if (successful or (speak_failure and self._active)) and text.strip() and allow_speak and (not self._active or self.continuous):
                try: self._preflight(recording=False)
                except ValueError:
                    if self._state == 'thinking':
                        self._resume_after_turn()
                    return
                self._speak(text,detailed)
            elif self._state == 'thinking':
                self._resume_after_turn()
            return
        self.awaiting_reply = False
        self._pending_pcm=b''
        self.api_stt.cancel()
        if not successful:
            # An accepted action may already have run. Never replay the command,
            # but during an active voice conversation announce meaningful failure outcomes clearly.
            self.diagnostic.emit('İstek tamamlanamadı; otomatik tekrar gönderilmedi',self.snapshot())
            if speak_failure and allow_speak and (self._active or voice_turn):
                failure_spoken = text.strip() or 'İşlem tamamlanamadı. Ayrıntıları ekranda paylaştım.'
                self._speak(failure_spoken, detailed=False)
            else:
                self._resume_after_turn()
        elif allow_speak and text.strip():
            self._transcript = ''
            self._speak(text,detailed)
        else:
            self._transcript = ''
            self._resume_after_turn()

    def _speak(self, text,detailed=False):
        if self.outputMuted:
            self._finish_greeting(False, 'output_muted')
            self._resume_after_turn()
            return
        from .providers import speech_summary
        text=speech_summary(text,detailed or self.voiceResponseLength=='detailed')
        self._ensure_audio()
        if self._full_duplex_active():
            if hasattr(self.audio, 'set_barge_in'):
                self.audio.set_barge_in(True)
            self._set('synthesizing', 'Konuşmaya hazırlanıyor · Sözünü kesmek için konuşabilirsin')
        else:
            self.stopInput.emit()
            self._set('synthesizing', 'Konuşmaya hazırlanıyor · Mikrofon kapalı')
        self.phase_timer.start(45_000 if self._speaking_greeting else 25_000)
        if not text.strip():
            self._finish_greeting(False, 'empty_text')
            self._resume_after_turn();return
        self._reset_pocket_chunk_stream()
        self._pocket_stream_open = True
        self._record_spoken_text(text)
        payload = {'op': 'tts', 'model': self.ttsModel, 'text': text, 'speed': self.speechRate}
        if self.tts.submit(payload) is False:
            if self._speaking_approval_notice:
                self._pocket_stream_open = False
                self._handle_approval_speech_failure('tts_busy')
                return
            if not getattr(self.tts, 'busy', False):
                self._pocket_stream_open = False
                self._finish_greeting(False, 'tts_submit_failed')
                self._error('Sesli cevap hazırlanamadı; tekrar deneyebilirsin.')
                return
            # Recover cleanly from tts.busy contention: cancel stale synthesis and re-submit instead of erroring.
            self.diagnostic.emit('Ses üretim motoru meşgul; önceki sentez iptal edilip yeniden gönderiliyor', self.snapshot())
            try:
                self.tts.cancel()
            except Exception:
                pass
            if self.tts.submit(payload) is False:
                self._pocket_stream_open = False
                prev = getattr(self, '_deferred_speak', None)
                attempts = (prev[2] + 1) if (prev and prev[0] == text) else 1
                timer = getattr(self, '_deferred_speak_timer', None)
                if attempts <= 3 and timer is not None and not self._closed:
                    self._deferred_speak = (text, bool(detailed), attempts)
                    timer.start(180)
                    return
                self._deferred_speak = None
                self._finish_greeting(False, 'tts_busy')
                self._resume_after_turn()

    def _retry_deferred_speak(self) -> None:
        item = getattr(self, '_deferred_speak', None)
        self._deferred_speak = None
        if not item or self._closed:
            return
        text, detailed, attempts = item
        if self._state not in ('synthesizing', 'idle', 'listening', 'thinking'):
            return
        self._speak(text, detailed=detailed)

    @Slot()
    def preview(self):
        if self._active:
            return
        if self.outputMuted or self.outputStreamMuted:
            self.setOutputMuted(False)
        self.stop()
        try:
            self._preflight(recording=False)
        except ValueError as exc:
            self._error(str(exc))
            return
        self._speak('Merhaba ' + self.preferences.values.get('addressName', '') + '. Ben Yaver. Sesimi böyle duyacaksın. Bugün nasıl yardımcı olabilirim?')

    def _clear_stream_speech(self) -> None:
        """Immediately discard pending streaming speech segments and invalidate stale TTS work."""
        self._stream_speech_epoch += 1
        self._stream_speech_active = False
        self._stream_speech_ended = False
        self._stream_text_queue.clear()
        self._stream_pcm_queue.clear()
        self._stream_tts_in_flight = False
        self._stream_playing = False
        self._stream_spoke_any = False
        if self._stream_segmenter is not None:
            self._stream_segmenter.reset()

    @property
    def last_speech_metrics(self) -> dict:
        return {
            'first_segment_ms': self._stream_first_seg_ms,
            'first_tts_ready_ms': self._stream_first_tts_ms,
            'first_audible_ms': self._stream_first_audible_ms,
            'streamed_segments': self._stream_segmenter.emitted_count if self._stream_segmenter is not None else 0,
        }

    def start_stream_speech(self, *, voice_turn: bool = False, detailed: bool = False) -> bool:
        """Arm incremental streaming speech playback for the active response turn."""
        if self._closed or self._mute_reply or self.outputMuted:
            return False
        if not self.spokenReplies:
            return False
        # Require full-duplex-capable production audio backend (or lazy production AudioProcess)
        # so legacy half-duplex test doubles keep single-shot turn synthesis behavior.
        if self.audio is not None and not getattr(self.audio, 'supports_full_duplex', False):
            return False
        if voice_turn and not self.awaiting_reply:
            return False
        if not voice_turn and self._active:
            return False
        try:
            self._preflight(recording=False)
        except ValueError:
            return False
        from ..rich_content import StreamingSpeechSegmenter
        replaces_speech = self._stream_speech_active
        self._clear_stream_speech()
        if replaces_speech:  # the previous answer is still being read: its sound must not mix with this one
            self.tts.cancel()
            self.stopOutput.emit()
        # Same contract as speech_summary(): "Kısa · 1–3 cümle" or "Ayrıntılı".
        detailed = detailed or self.voiceResponseLength == 'detailed'
        self._stream_budget = (8, 1400) if detailed else (3, 320)
        self._stream_segmenter = StreamingSpeechSegmenter()
        self._stream_speech_active = True
        self._stream_speech_ended = False
        self._stream_started_mono = time.monotonic()
        self._stream_first_seg_ms = None
        self._stream_first_tts_ms = None
        self._stream_first_audible_ms = None
        return True

    def _enqueue_stream_segment(self, seg: str) -> bool:
        """Queue one sentence within the spoken-length preference; the rest stays on screen only."""
        from .speech_policy import whole_sentences
        count, chars = self._stream_budget
        if count <= 0:
            return False
        if len(seg) > chars:
            self._stream_budget = (0, 0)
            if self._stream_first_seg_ms is not None:
                return False
            seg = whole_sentences(seg, chars)
        else:
            self._stream_budget = (count - 1, chars - len(seg))
        self._stream_text_queue.append(seg)
        if self._stream_first_seg_ms is None and self._stream_started_mono > 0:
            self._stream_first_seg_ms = round((time.monotonic() - self._stream_started_mono) * 1000.0, 1)
        return True

    def feed_stream_text(self, chunk: str) -> int:
        """Feed incremental provider text deltas; synthesizes & plays sentences as they arrive."""
        if not self._stream_speech_active or self._closed or self._mute_reply or not chunk:
            return 0
        if self._stream_segmenter is None:
            return 0
        enqueued = sum(self._enqueue_stream_segment(seg) for seg in self._stream_segmenter.feed(chunk))
        if enqueued:
            self._pump_stream_tts()
        return enqueued

    def reset_turn_mute(self) -> None:
        """Clear per-turn speech suppression and live guidance dedup keys when a new user turn begins."""
        self._mute_reply = False
        self._speaking_live_guidance = False
        self._live_guidance_keys.clear()

    def speak_live_guidance(self, text: str, *, dedup_key: str = '', voice_turn: bool = False) -> bool:
        """Speak a brief, non-interrupting collaboration notice (e.g. Polkit/approval) mid-turn in voice mode.

        Never interrupts active streaming reply speech, user speech, STT, or ongoing TTS playback.
        When playback ends while `awaiting_reply` is still True, returns cleanly to `thinking`.
        """
        clean = " ".join(str(text or '').split()).strip()
        if self._closed or self._mute_reply or not self.spokenReplies or not clean:
            return False
        if not (self._active or voice_turn):
            return False
        if self._stream_speech_active or getattr(self.tts, 'busy', False) or getattr(self.stt, 'busy', False):
            return False
        key = str(dedup_key or clean[:64]).strip()
        if key in self._live_guidance_keys:
            return False
        speech_floor = max(0.012, self.vadThreshold * 0.85)
        if self._active and self._input_level >= speech_floor:
            return False
        try:
            self._preflight(recording=False)
        except ValueError:
            return False
        self._live_guidance_keys.add(key)
        self._live_guidance_history.append((key, clean))
        if len(self._live_guidance_history) > 12:
            self._live_guidance_history = self._live_guidance_history[-12:]
        self._speaking_live_guidance = True
        self.diagnostic.emit('Anlık sesli yönlendirme konuşuluyor', {'key': key[:48], **self.snapshot()})
        self._speak(clean, detailed=False)
        return True

    def notify_approval_speech(self, approval_id: str, text: str) -> bool:
        """Speak a real approval alert ONCE per approval_id in BOTH text-chat and voice modes.

        Queues safely when TTS/STT/streaming playback is busy, retries cleanly on transient
        TTS failure, and never crashes or hijacks the active voice conversation.
        """
        aid = str(approval_id or '').strip()
        clean = " ".join(str(text or '').split()).strip()
        if self._closed or not aid or not clean:
            return False
        if self.outputMuted or self.outputStreamMuted:
            return False
        pref_enabled = bool(
            self.spokenReplies
            or self.preferences.values.get('spokenSecurityAlerts', True)
        )
        if not pref_enabled:
            return False
        if aid in self._spoken_approval_ids:
            return False
        if any(item.get('id') == aid for item in self._approval_speech_queue):
            return False
        if self._active_approval_speech and self._active_approval_speech.get('id') == aid:
            return False
        if len(self._approval_speech_queue) >= 8:
            self._approval_speech_queue.pop(0)
        self._approval_speech_queue.append({'id': aid, 'text': clean, 'attempts': 0})
        self.diagnostic.emit('Onay sesli bildirimi kuyruğa alındı', {'approval_id': aid[:48], 'queue_len': len(self._approval_speech_queue)})
        if self._can_speak_approval_now():
            self._try_drain_approval_speech()
        else:
            self._schedule_approval_speech_drain(delay_ms=250)
        return True

    def cancel_approval_speech(self, approval_id: str) -> None:
        """Remove a queued approval alert if the approval was already resolved/cancelled."""
        aid = str(approval_id or '').strip()
        if not aid:
            return
        self._approval_speech_queue = [item for item in self._approval_speech_queue if item.get('id') != aid]

    def _can_speak_approval_now(self) -> bool:
        if self._closed or self.outputMuted or self.outputStreamMuted:
            return False
        if self._speaking_approval_notice or self._stream_speech_active:
            return False
        if self._state in ('speaking', 'synthesizing'):
            return False
        if getattr(self.tts, 'busy', False) or getattr(self.stt, 'busy', False):
            return False
        return True

    def _schedule_approval_speech_drain(self, *, delay_ms: int = 300) -> None:
        if self._closed or not self._approval_speech_queue:
            return
        if not self._approval_speech_timer.isActive():
            self._approval_speech_timer.start(max(120, int(delay_ms)))

    def _try_drain_approval_speech(self) -> None:
        if self._closed or not self._approval_speech_queue:
            return
        if not self._can_speak_approval_now():
            self._schedule_approval_speech_drain(delay_ms=350)
            return
        try:
            self._preflight(recording=False)
        except ValueError as exc:
            self.diagnostic.emit('Onay sesli bildirimi ön-denetim engeli', {'reason': str(exc)[:160]})
            self._approval_speech_queue.clear()
            return
        item = self._approval_speech_queue.pop(0)
        aid = str(item.get('id') or '')
        text = str(item.get('text') or '')
        if not aid or not text or aid in self._spoken_approval_ids:
            if self._approval_speech_queue:
                self._schedule_approval_speech_drain(delay_ms=150)
            return
        self._active_approval_speech = item
        self._speaking_approval_notice = True
        self.diagnostic.emit(
            'Onay sesli bildirimi konuşuluyor',
            {'approval_id': aid[:48], 'attempt': int(item.get('attempts', 0)) + 1, **self.snapshot()},
        )
        self._speak(text, detailed=False)

    def _handle_approval_speech_failure(self, reason: str) -> None:
        item = self._active_approval_speech
        self._active_approval_speech = None
        self._speaking_approval_notice = False
        self.phase_timer.stop()
        if item is not None:
            attempts = int(item.get('attempts', 0)) + 1
            item['attempts'] = attempts
            if attempts < 3:
                self._approval_speech_queue.insert(0, item)
                self.diagnostic.emit(
                    'Onay sesli bildirimi yeniden denenecek',
                    {'approval_id': str(item.get('id', ''))[:48], 'attempt': attempts, 'reason': str(reason)[:120]},
                )
            else:
                self.diagnostic.emit(
                    'Onay sesli bildirimi verilemedi',
                    {'approval_id': str(item.get('id', ''))[:48], 'reason': str(reason)[:120]},
                )
        if self._active and self._continuous:
            if self._full_duplex_active() and self._mic:
                self._set('listening', 'Dinliyor · Konuşma bitince otomatik gönderilir')
            elif self.awaiting_reply:
                self._set('thinking', 'İşlem sürüyor · Onay veya yanıt bekleniyor…')
            else:
                self._set('listening', 'Dinliyor · Konuşma bitince otomatik gönderilir')
        else:
            self._set('idle', 'Yaver şu anda dinlemiyor')
        if self._approval_speech_queue:
            self._schedule_approval_speech_drain(delay_ms=450)

    def finish_stream_speech(self, successful: bool, *, fallback_text: str = '', voice_turn: bool = False, detailed: bool = False, speak_failure: bool = False) -> bool:
        """Flush any trailing streamed sentence; returns True if streaming speech handled this turn."""
        if self._mute_reply:
            self._clear_stream_speech()
            self._mute_reply = False
            if self.awaiting_reply:
                self.awaiting_reply = False
                self._resume_after_turn()
            return True
        if not self._stream_speech_active:
            return False
        if not successful:
            # Cancelled/failed mid-stream: cancel pending synthesis & playback cleanly.
            self._clear_stream_speech()
            self.tts.cancel()
            self.stopOutput.emit()
            if self.awaiting_reply:
                self.awaiting_reply = False
            if speak_failure and self.spokenReplies and (self._active or voice_turn):
                failure_spoken = (fallback_text or '').strip() or 'İşlem tamamlanamadı. Ayrıntıları ekranda paylaştım.'
                self._speak(failure_spoken, detailed=False)
                return True
            self._resume_after_turn()
            return True
        if self._stream_segmenter is not None:
            for seg in self._stream_segmenter.finish():
                self._enqueue_stream_segment(seg)
        self._stream_speech_ended = True
        self.awaiting_reply = False
        self._transcript = ''
        if self._stream_text_queue or self._stream_pcm_queue or self._stream_tts_in_flight or self._stream_playing:
            self._pump_stream_tts()
            return True
        if self._stream_spoke_any:
            # All streamed segments already played cleanly before provider closed the turn -> resume listening!
            self._stream_speech_active = False
            self._stream_speech_ended = False
            self._resume_after_turn()
            return True
        # Nothing was emitted during streaming (e.g., short tool-only answer) -> fall back to normal reply()
        self._clear_stream_speech()
        return False

    def _pump_stream_tts(self) -> None:
        if not self._stream_speech_active or self._closed:
            return
        if self._stream_tts_in_flight:
            return
        if len(self._stream_pcm_queue) >= self._MAX_STREAM_PCM_BUFFERS:
            return
        if not self._stream_text_queue:
            if self._stream_speech_ended and not self._stream_playing and not self._stream_pcm_queue:
                self._stream_speech_active = False
                self._stream_speech_ended = False
                self._resume_after_turn()
            return
        next_text = self._stream_text_queue.pop(0)
        self._ensure_audio()
        if not self._stream_playing:
            if self._full_duplex_active():
                if hasattr(self.audio, 'set_barge_in'):
                    self.audio.set_barge_in(True)
                self._set('synthesizing', 'Konuşmaya hazırlanıyor · Sözünü kesmek için konuşabilirsin')
            else:
                self.stopInput.emit()
                self._set('synthesizing', 'Konuşmaya hazırlanıyor · Mikrofon kapalı')
            self.phase_timer.start(25_000)
        epoch = self._stream_speech_epoch
        self._stream_tts_in_flight = True
        self._stream_spoke_any = True
        self._record_spoken_text(next_text)
        if self.tts.submit({'op': 'tts', 'model': self.ttsModel, 'text': next_text, 'speed': self.speechRate, '_stream_epoch': epoch}) is False:
            self._stream_tts_in_flight = False
            self._stream_text_queue.insert(0, next_text)

    def _play_next_stream_pcm(self) -> None:
        if not self._stream_speech_active or self._closed or self._stream_playing:
            return
        if not self._stream_pcm_queue:
            if self._stream_speech_ended and not self._stream_tts_in_flight and not self._stream_text_queue:
                self._stream_speech_active = False
                self._stream_speech_ended = False
                self._resume_after_turn()
            else:
                self._pump_stream_tts()
            return
        pcm, rate = self._stream_pcm_queue.pop(0)
        self._stream_playing = True
        self._mark_tts_playback_started()
        fd_active = self._full_duplex_active()
        self._set('speaking', 'Konuşuyor · Sözünü kesmek için konuşabilirsin' if fd_active else 'Konuşuyor · Mikrofon kapalı')
        self.phase_timer.start(round(len(pcm) / (2 * rate) * 1000) + 10_000)
        if self._stream_first_audible_ms is None and self._stream_started_mono > 0:
            self._stream_first_audible_ms = round((time.monotonic() - self._stream_started_mono) * 1000.0, 1)
        if fd_active and hasattr(self.audio, 'play'):
            try:
                self.audio.play(pcm, rate, self.output_id, self.volume, keep_input=True, epoch=self._stream_speech_epoch)
            except TypeError:
                self.audio.play(pcm, rate, self.output_id, self.volume, keep_input=True)
        else:
            self.playOutput.emit(pcm, rate, self.output_id, self.volume)
        # Pre-synthesize next queued sentence while current segment plays!
        self._pump_stream_tts()

    def _play_next_pocket_chunk(self) -> None:
        if self._closed or getattr(self, '_pocket_chunk_playing', False):
            return
        queue_ref = getattr(self, '_pocket_chunk_queue', None)
        if not queue_ref:
            return
        pcm, rate = queue_ref.pop(0)
        self._pocket_chunk_playing = True
        self._pocket_chunk_played_any = True
        self._mark_tts_playback_started()
        fd_active = self._full_duplex_active()
        self._set('speaking', 'Konuşuyor · Sözünü kesmek için konuşabilirsin' if fd_active else 'Konuşuyor · Mikrofon kapalı')
        self.phase_timer.start(round(len(pcm) / (2 * rate) * 1000) + 10_000)
        self._stream_speech_epoch += 1
        if fd_active and hasattr(self.audio, 'play'):
            try:
                self.audio.play(pcm, rate, self.output_id, self.volume, keep_input=True, epoch=self._stream_speech_epoch)
            except TypeError:
                self.audio.play(pcm, rate, self.output_id, self.volume, keep_input=True)
        else:
            self.playOutput.emit(pcm, rate, self.output_id, self.volume)

    def _synthesized_chunk(self, result):
        """Play streaming Pocket TTS audio chunks immediately as they arrive (~350 ms first-audio)."""
        if self._closed or not isinstance(result, dict):
            return
        try:
            raw_b64 = result.get('pcm_b64') or result.get('pcm')
            pcm = base64.b64decode(raw_b64, validate=True)
            rate = int(result.get('rate') or result.get('sampleRate') or 24000)
            if not pcm or not 8000 <= rate <= 48000 or len(pcm) > rate * 180:
                return
        except (ValueError, KeyError, TypeError):
            return
        if self._stream_speech_active and self._stream_tts_in_flight:
            if self._stream_first_tts_ms is None and self._stream_started_mono > 0:
                self._stream_first_tts_ms = round((time.monotonic() - self._stream_started_mono) * 1000.0, 1)
            self._stream_pcm_queue.append((pcm, rate))
            if not self._stream_playing:
                self._play_next_stream_pcm()
            return
        if self._state not in ('synthesizing', 'speaking'):
            return
        if self._speaking_greeting:
            self._greeting_engine = str(result.get('engine') or getattr(self.tts, 'engine', '') or self.ttsEngine)
        if not hasattr(self, '_pocket_chunk_queue'):
            self._pocket_chunk_queue = []
        self._pocket_chunk_queue.append((pcm, rate))
        if not getattr(self, '_pocket_chunk_playing', False):
            self._play_next_pocket_chunk()

    def _synthesized(self, result):
        if self._closed:
            return
        if isinstance(result, dict) and isinstance(result.get('usage'), dict):
            self._chirp3_usage_cache = dict(result['usage'])
            self.changed.emit()
        if self._stream_speech_active and self._stream_tts_in_flight:
            self._stream_tts_in_flight = False
            if isinstance(result, dict) and result.get('done') is True and 'pcm' not in result:
                if not self._stream_playing:
                    self._play_next_stream_pcm()
                else:
                    self._pump_stream_tts()
                return
            try:
                pcm = base64.b64decode(result['pcm'], validate=True)
                rate = int(result['sampleRate'])
                if not pcm or not 8000 <= rate <= 48000 or len(pcm) > rate * 180:
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                self._clear_stream_speech()
                self._error('Ses motorunun yanıtı geçersiz.')
                return
            if self._stream_first_tts_ms is None and self._stream_started_mono > 0:
                self._stream_first_tts_ms = round((time.monotonic() - self._stream_started_mono) * 1000.0, 1)
            self._stream_pcm_queue.append((pcm, rate))
            if not self._stream_playing:
                self._play_next_stream_pcm()
            else:
                self._pump_stream_tts()
            return
        if isinstance(result, dict) and result.get('done') is True and 'pcm' not in result:
            self._pocket_stream_open = False
            if self._state not in ('synthesizing', 'speaking'):
                return
            if getattr(self, '_pocket_chunk_playing', False):
                return
            if getattr(self, '_pocket_chunk_queue', None):
                self._play_next_pocket_chunk()
                return
            if getattr(self, '_pocket_chunk_played_any', False):
                self._pocket_chunk_played_any = False
                self._set('speaking', 'Konuşuyor')
                self._playback_done()
                return
            self._error('Ses motorunun yanıtı geçersiz.')
            return
        if self._state != 'synthesizing':
            return
        self._pocket_stream_open = False
        try:
            pcm = base64.b64decode(result['pcm'], validate=True)
            rate = int(result['sampleRate'])
            if not pcm or not 8000 <= rate <= 48000 or len(pcm) > rate * 180:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            self._error('Ses motorunun yanıtı geçersiz.')
            return
        if self._speaking_greeting:
            self._greeting_engine = str(result.get('engine') or getattr(self.tts, 'engine', '') or self.ttsEngine)
        self._mark_tts_playback_started()
        fd_active = self._full_duplex_active()
        self._set('speaking', 'Konuşuyor · Sözünü kesmek için konuşabilirsin' if fd_active else 'Konuşuyor · Mikrofon kapalı')
        self.phase_timer.start(round(len(pcm)/(2*rate)*1000)+10_000)
        self._stream_speech_epoch += 1
        if fd_active and hasattr(self.audio, 'play'):
            try:
                self.audio.play(pcm, rate, self.output_id, self.volume, keep_input=True, epoch=self._stream_speech_epoch)
            except TypeError:
                self.audio.play(pcm, rate, self.output_id, self.volume, keep_input=True)
        else:
            self.playOutput.emit(pcm, rate, self.output_id, self.volume)

    def _finish_greeting(self, succeeded: bool, detail: str = '') -> None:
        if not self._speaking_greeting:
            return
        eng = detail or self._greeting_engine or self.ttsEngine
        self._speaking_greeting = False
        self._greeting_engine = ''
        self._greeting_last_ok = bool(succeeded)
        self.greetingFinished.emit(bool(succeeded), str(eng if succeeded else (detail or 'cancelled')))

    def speak_greeting(self, text: str) -> bool:
        """Speak the short daily startup greeting using the configured local TTS engine.

        Emits `greetingFinished(True, engine)` ONLY after synthesis AND playback finish cleanly.
        Any preflight error, synthesis failure, timeout, or interruption emits `greetingFinished(False, reason)`.
        """
        clean = ' '.join(str(text or '').split()).strip()[:320]
        if self._closed or not clean or not self.enabled:
            self._greeting_last_ok = False
            self.greetingFinished.emit(False, 'disabled')
            return False
        if self._active or self._state in ('synthesizing', 'speaking') or getattr(self.tts, 'busy', False):
            self._greeting_last_ok = False
            self.greetingFinished.emit(False, 'busy')
            return False
        try:
            self._preflight(recording=False)
        except ValueError as exc:
            self._greeting_last_ok = False
            self.greetingFinished.emit(False, str(exc))
            return False
        self._speaking_greeting = True
        self._greeting_engine = ''
        self._greeting_last_ok = None
        self.diagnostic.emit('Günlük sesli karşılama oynatılıyor', self.snapshot())
        self._speak(clean, detailed=False)
        return self._speaking_greeting or self._greeting_last_ok is True

    def speak_notification(self, text: str, *, dedup_key: str = '', critical: bool = False) -> bool:
        """Speak an automation/Guardian notification using the exact configured Yaver voice.

        Works both during an active voice conversation (via non-intrusive announcement queue)
        and when Yaver is idle on the desktop (via configured Pocket/Piper SpeechSynthesis).
        Critical security notifications are queued instead of dropped if a greeting is playing.
        """
        from .speech_policy import whole_sentences
        clean = whole_sentences(text, 320)
        if self._closed or not clean or not self.enabled:
            return False
        import time as _t
        key = str(dedup_key or '').strip() or clean.casefold()
        now = _t.monotonic()
        recent = getattr(self, '_recent_notification_keys', {})
        if now - recent.get(key, -1e9) < 60.0:
            return False  # the same notice is never spoken twice in a row
        recent = {k: v for k, v in recent.items() if now - v < 600.0}
        recent[key] = now
        self._recent_notification_keys = recent
        if self._active:
            return self.queue_announcement(clean, dedup_key=dedup_key, force=True)
        if self._state in ('synthesizing', 'speaking') or getattr(self.tts, 'busy', False):
            if critical:
                if not any(existing_key == key for existing_key, _ in self._pending_critical_notices):
                    if len(self._pending_critical_notices) >= 4:
                        self._pending_critical_notices.pop(0)
                    self._pending_critical_notices.append((key, clean))
                return True
            return False
        try:
            self._preflight(recording=False)
        except ValueError:
            return False
        self._speaking_announcement = True
        self.diagnostic.emit('Otomasyon sesli bildirimi oynatılıyor', self.snapshot())
        self._speak(clean, detailed=False)
        return True

    def _drain_pending_critical_notices(self) -> None:
        if self._closed or not self.enabled or not self._pending_critical_notices:
            return
        if self._active:
            while self._pending_critical_notices:
                key, text = self._pending_critical_notices.pop(0)
                self.queue_announcement(text, dedup_key=key, force=True)
            return
        if self._state in ('synthesizing', 'speaking') or getattr(self.tts, 'busy', False):
            QTimer.singleShot(350, self._drain_pending_critical_notices)
            return
        try:
            self._preflight(recording=False)
        except ValueError:
            self._pending_critical_notices.clear()
            return
        _key, text = self._pending_critical_notices.pop(0)
        self._speaking_announcement = True
        self.diagnostic.emit('Kritik güvenlik sesli bildirimi oynatılıyor', self.snapshot())
        self._speak(text, detailed=False)

    def queue_announcement(self, text: str, *, dedup_key: str = '', force: bool = False) -> bool:
        """Queue a non-intrusive Turkish spoken notification while voice conversation is active.

        Never interrupts active user speech, TTS playback, STT transcription, or in-flight turns.
        Delivers automatically once the conversation returns to quiet `listening`.
        """
        clean = str(text or '').strip()
        # force: the caller already applied its own (independent) speech preference.
        if self._closed or not self._active or not (force or self.spokenReplies) or not clean:
            return False
        key = str(dedup_key or '').strip()
        if key and any(existing_key == key for existing_key, _ in self._announcement_queue):
            return False
        if len(self._announcement_queue) >= 6:
            self._announcement_queue.pop(0)
        self._announcement_queue.append((key, clean))
        self._schedule_announcement_drain(delay_ms=250)
        return True

    @property
    def pendingAnnouncementCount(self) -> int:
        return len(self._announcement_queue)

    def _can_speak_announcement_now(self) -> bool:
        if self._closed or not self._active or not self.enabled:
            return False
        if self._state != 'listening' or self.awaiting_reply or self._stream_speech_active:
            return False
        if getattr(self.tts, 'busy', False) or getattr(self.stt, 'busy', False):
            return False
        if callable(self._external_busy_check):
            try:
                if self._external_busy_check():
                    return False
            except Exception:
                pass
        speech_floor = max(0.012, self.vadThreshold * 0.85)
        if self._input_level >= speech_floor:
            return False
        if self._last_user_voice_mono > 0 and (time.monotonic() - self._last_user_voice_mono) < 0.85:
            return False
        return True

    def _schedule_announcement_drain(self, *, delay_ms: int = 350) -> None:
        if self._closed or not self._active or not self._announcement_queue:
            return
        if not self._announcement_timer.isActive():
            self._announcement_timer.start(max(100, int(delay_ms)))

    def _try_drain_announcements(self) -> None:
        if self._closed or not self._active or not self._announcement_queue:
            return
        if not self._can_speak_announcement_now():
            self._announcement_timer.start(550)
            return
        try:
            self._preflight(recording=False)
        except ValueError:
            self._announcement_queue.clear()
            return
        _key, text = self._announcement_queue.pop(0)
        self._speaking_announcement = True
        self.diagnostic.emit('Arka plan işlem bildirimi seslendiriliyor', self.snapshot())
        self._speak(text, detailed=False)

    def _on_barge_in(self, cut_ms: float = 0.0):
        """User began speaking while Yaver was talking or running a task: cut TTS & listen immediately."""
        if self._closed or not self._full_duplex_active():
            return
        if self._state not in ('thinking', 'synthesizing', 'speaking'):
            return
        was_speaking_or_streaming = bool(self._stream_speech_active or self._state in ('speaking', 'synthesizing'))
        self._speaking_announcement = False
        if self._speaking_approval_notice:
            if self._active_approval_speech and self._active_approval_speech.get('id'):
                self._spoken_approval_ids.add(str(self._active_approval_speech['id']))
            self._active_approval_speech = None
            self._speaking_approval_notice = False
        self._finish_greeting(False, 'barge_in')
        self._clear_stream_speech()
        self._reset_pocket_chunk_stream()
        self._mark_tts_playback_ended()
        if was_speaking_or_streaming and self.awaiting_reply:
            self._mute_reply = True
        self.recovery_timer.stop()
        self.phase_timer.stop()
        self.resume_timer.stop()
        self._pending_pcm = b''
        self.api_stt.cancel()
        if getattr(self.stt, 'busy', False):
            self._cancel_stt()
        self.tts.cancel()
        self.stopOutput.emit()
        self._output_level = 0.0
        self.levelsChanged.emit()
        self._transcript = ''
        self._set('listening', 'Sözün algılandı · Seni dinliyorum…')
        if self._mic:
            # Mic is already open in full-duplex mode; do not arm the 8s mic-open watchdog!
            self.phase_timer.stop()
        self.diagnostic.emit('Tam çift yönlü kesinti (barge-in) işlendi', {'cut_ms': round(float(cut_ms), 2), **self.snapshot()})
        self.bargeInDetected.emit(float(cut_ms))

    def _playback_done(self):
        # Ignore late completion notifications from cancelled/old playback.
        if self._closed or self._state != 'speaking':
            return
        if getattr(self, '_pocket_chunk_playing', False):
            self._pocket_chunk_playing = False
            if getattr(self, '_pocket_chunk_queue', None):
                self._play_next_pocket_chunk()
                return
            if getattr(self, '_pocket_stream_open', False):
                self._set('synthesizing', 'Konuşmanın devamı hazırlanıyor…')
                return
            self._pocket_chunk_played_any = False
        self._mark_tts_playback_ended()
        self._speaking_announcement = False
        if self._speaking_greeting:
            self._finish_greeting(True, self._greeting_engine or self.ttsEngine)
        if self._speaking_approval_notice:
            done_item = self._active_approval_speech
            self._active_approval_speech = None
            self._speaking_approval_notice = False
            if done_item and done_item.get('id'):
                self._spoken_approval_ids.add(str(done_item['id']))
                if len(self._spoken_approval_ids) > 300:
                    self._spoken_approval_ids.clear()
            if self._approval_speech_queue:
                if self._active and self._continuous and self._full_duplex_active() and self._mic:
                    self._set('listening', 'Dinliyor · Onay veya yanıt bekleniyor…')
                elif self._active and self.awaiting_reply:
                    self._set('thinking', 'İşlem sürüyor · Onay veya yanıt bekleniyor…')
                else:
                    self._set('idle', 'Yaver şu anda dinlemiyor')
                self.phase_timer.stop()
                self._schedule_approval_speech_drain(delay_ms=200)
                return
            if self._active and self._continuous:
                if self._full_duplex_active() and self._mic:
                    if hasattr(self.audio, 'set_barge_in'):
                        self.audio.set_barge_in(False)
                    self._set('listening', 'Dinliyor · Onay veya yanıt bekleniyor…')
                    self.phase_timer.stop()
                    return
                if self.awaiting_reply:
                    self._set('thinking', 'İşlem sürüyor · Onay veya yanıt bekleniyor…')
                    self.phase_timer.stop()
                    return
            elif not self._active:
                self._set('idle', 'Yaver şu anda dinlemiyor')
                self.phase_timer.stop()
                return
        if self._speaking_live_guidance:
            self._speaking_live_guidance = False
            if self.awaiting_reply:
                self._set('thinking', 'İşlem sürüyor · Onay veya yanıt bekleniyor…')
                self.phase_timer.stop()
                return
        if self._stream_speech_active:
            self._stream_playing = False
            if self._stream_pcm_queue:
                self._play_next_stream_pcm()
                return
            if not (self._stream_text_queue or self._stream_tts_in_flight or self._stream_speech_ended):
                # The model is still working (maybe a long tool call); no playback is due, so no deadline.
                self.phase_timer.stop()
                if self.awaiting_reply:
                    self._set('thinking', 'Yanıtın devamı hazırlanıyor…')
                else:
                    self._set('synthesizing', 'Yanıtın devamı hazırlanıyor…')
                return
            if self._stream_text_queue or self._stream_tts_in_flight:
                # Waiting briefly for next sentence synthesis
                self._set('synthesizing', 'Sonraki cümle hazırlanıyor…')
                self._pump_stream_tts()
                return
            self._stream_speech_active = False
            self._stream_speech_ended = False
        self.diagnostic.emit('Seslendirme tamamlandı; sonraki duruma geçiliyor', self.snapshot())
        self._resume_after_turn()
        if self._approval_speech_queue:
            self._schedule_approval_speech_drain(delay_ms=200)

    def _resume_after_turn(self):
        if self._active and self._continuous:
            if self._full_duplex_active() and self._mic:
                # Microphone is already open in full-duplex mode: switch back to normal listening immediately!
                if hasattr(self.audio, 'set_barge_in'):
                    self.audio.set_barge_in(False)
                self._set('listening', 'Dinliyor · Konuşma bitince otomatik gönderilir')
                self.phase_timer.stop()
                if self._announcement_queue:
                    self._schedule_announcement_drain(delay_ms=650)
                return
            self._set('relistening', 'Tekrar dinliyor · Sesin sönmesi bekleniyor')
            self.resume_timer.start()
        else:
            self.stop(reason='turn_finished_non_continuous', initiator='voice_lifecycle')

    @Property('QVariantMap', notify=changed)
    def speechPreferences(self):
        from .speech_policy import SPEECH_PREFERENCES
        return {k: bool(self.preferences.values.get(k, True)) for k in SPEECH_PREFERENCES}

    @Slot(str, bool)
    def setSpeechPreference(self, key: str, on: bool):
        """Owner toggles one of the four independent speech preferences; turning one off is immediate."""
        from .speech_policy import SPEECH_PREFERENCES
        if key not in SPEECH_PREFERENCES:
            return
        try:
            self.preferences.set(**{key: bool(on)})
        except (OSError, ValueError):
            return
        if not on:
            self.stopAllSpeech()
        self.changed.emit()

    @Slot()
    def stopAllSpeech(self):
        """Stop playback now and drop every queued announcement (window close, preference off)."""
        if self._closed: return
        self._announcement_queue.clear()
        self._approval_speech_queue.clear()
        self._active_approval_speech = None
        self._speaking_approval_notice = False
        self._approval_speech_timer.stop()
        self._pending_critical_notices.clear()
        self._speaking_announcement = False
        self._finish_greeting(False, 'stopped')
        if self._state in ('speaking', 'synthesizing') or self._stream_speech_active or getattr(self.tts, 'busy', False):
            self.interruptSpeech()
        else:
            self._clear_stream_speech()
            self.tts.cancel(); self.stopOutput.emit()

    def stop_current_answer(self) -> bool:
        """A newer typed message replaces the answer being read; notices and approvals are not cut.

        A voice turn still waiting for its reply is left to its own completion path.
        """
        if (self._closed or self.awaiting_reply or self._speaking_announcement or self._speaking_approval_notice
                or self._speaking_live_guidance or self._speaking_greeting):
            return False
        if not (self._stream_speech_active or self._state in ('speaking', 'synthesizing')):
            return False
        self.interruptSpeech()
        self._mute_reply = False  # a steered turn goes on and may still speak its result
        return True

    @Slot()
    def interruptSpeech(self):
        """Stop speech playback and suppress further speech for the current response ONLY.

        NEVER cancels active text generation, research, tool execution, or pending results.
        """
        if self._closed: return
        self._finish_greeting(False, 'interrupted')
        was_streaming = bool(self._stream_speech_active)
        turn_in_progress = bool(was_streaming or self._state == 'thinking' or self.awaiting_reply)
        if turn_in_progress:
            self._mute_reply = True
        self._clear_stream_speech()
        self._reset_pocket_chunk_stream()
        self._mark_tts_playback_ended()
        self.diagnostic.emit('Ses kullanıcı tarafından kesildi (yanıt/görev iptal edilmedi)', self.snapshot())
        if self._state=='thinking' and self.awaiting_reply:
            self.tts.cancel();self.stopOutput.emit()
            self._output_level = 0.0
            self.levelsChanged.emit()
            self._status='Ses susturuldu · Metin yanıtı bekleniyor, ardından tekrar dinlenecek'
            self.changed.emit();return
        if self._state in ('speaking','synthesizing','relistening','transcribing','stt_permission'):
            continuous=self.continuous
            self._transcript = ''
            self.recovery_timer.stop()
            self.phase_timer.stop()
            self.resume_timer.stop()
            self.tts.cancel()
            self.stopOutput.emit()
            self._output_level = 0.0
            self.levelsChanged.emit()
            if continuous and self._full_duplex_active() and self._mic:
                self.awaiting_reply = False
                self._pending_pcm = b''
                self.api_stt.cancel()
                if getattr(self.stt, 'busy', False):
                    self._cancel_stt()
                self._resume_after_turn()
                return
            if continuous:
                self._halt_io()
                self._resume_after_turn()
            else:
                # Non-continuous (typed chat / PTT) speech stop: release active/mic state cleanly
                # while keeping `_mute_reply = True` if streaming text is still completing.
                self._halt_io()
                self._active = False
                self._mic = False
                self._ptt_held = False
                self.awaiting_reply = False
                self._set('idle', 'Ses susturuldu · Metin yanıtı devam ediyor' if turn_in_progress else 'Hazır')
        else:
            self.tts.cancel();self.stopOutput.emit()
            self._output_level = 0.0
            self.levelsChanged.emit()
            self.changed.emit()

    def _devices(self, inputs, outputs):
        was_missing = self._availability == 'missing'
        self._inputs, self._outputs = inputs, outputs
        if outputs:
            self._schedule_default_sink_refresh()
        available=any(not self.input_id or d['id']==self.input_id for d in inputs)
        if not available: self._availability='missing'
        elif self._availability != 'denied': self._availability='available'
        if was_missing and available and self.continuous and self._state == 'error':
            self._recoveries = 0
            self.recovery_timer.start(250)
        if was_missing and available and self.wakeWordEnabled and not self._active:
            self._wake_retries = 0
            self._wake_status_note = ''
            QTimer.singleShot(0, self._sync_wake_word_standby)
        self.changed.emit()

    def _mic_changed(self, active):
        was_active=self._mic
        if self._wake_listening and not self._active and self._state == 'idle':
            if active:
                if self._wake_retries:
                    self._wake_status_note = ''
                self._wake_retries = 0
                self._availability = 'available'
            self.changed.emit()
            return
        fd_states = ('listening', 'transcribing', 'thinking', 'synthesizing', 'speaking', 'relistening')
        allowed = self._active and (self._state in fd_states if self._full_duplex_active() else self._state == 'listening')
        if not active and not was_active and not allowed:
            return
        self._mic = active and allowed
        if self._mic and self._state == 'listening': self.phase_timer.stop()
        if active: self._availability = 'available'
        if active and not allowed:
            self.stopInput.emit()
        elif active and self._state == 'listening':
            self._status = 'Dinliyor · Konuşma bitince otomatik gönderilir' if self._continuous else 'Dinliyor · Göndermek için düğmeyi bırak'
        elif was_active and allowed and self._state == 'listening':
            self._status='Mikrofon kaydı kesildi · Ses bağlantısı denetleniyor'
            self.phase_timer.start(8000)
        self.diagnostic.emit('Mikrofon etkinliği değişti', self.snapshot())
        self.changed.emit()

    def _maybe_emit_speech_prewarm(self) -> None:
        now = time.monotonic()
        if (now - self._last_prewarm_mono) >= 3.0 and not self._closed:
            self._last_prewarm_mono = now
            self.speechPreWarmRequested.emit()

    def _input_meter(self, value):
        new_val = value if (self._mic and (self._state == 'listening' or self._full_duplex_active())) else 0.0
        if self._mic and self._state == 'listening' and value >= max(0.012, self.vadThreshold * 0.85):
            self._last_user_voice_mono = time.monotonic()
            self._maybe_emit_speech_prewarm()
        if new_val != self._input_level:
            self._input_level = new_val
            self.levelsChanged.emit()

    def _output_meter(self, value):
        new_val = value if self._state == 'speaking' else 0.0
        if new_val != self._output_level:
            self._output_level = new_val
            self.levelsChanged.emit()

    def _set(self, state, status):
        previous=self._state
        if previous == state and self._status == status:
            return
        self.phase_timer.stop()
        if state!='relistening':self.resume_timer.stop()
        self._state, self._status = state, status
        if state=='listening' and not self._mic: self.phase_timer.start(8000)
        self.diagnostic.emit('Ses durumu değişti: '+previous+' → '+state, self.snapshot())
        self.changed.emit()

    def _error(self, message):
        if self._closed:
            return
        if self._speaking_approval_notice:
            self._handle_approval_speech_failure(message)
            return
        if self._wake_listening and not self._active:
            self._stop_wake_standby()
            self._wake_status_note = message
            self._wake_retries += 1
            if self._wake_retries <= 4:
                self._wake_resume_timer.start(min(15_000, 1500 * 2 ** (self._wake_retries - 1)))
            self.changed.emit()
            return
        self.diagnostic.emit('Ses işlemi duraklatıldı: '+message, self.snapshot())
        self._finish_greeting(False, message)
        keep_session = self.continuous
        self._halt_io()
        self._active = keep_session
        if 'Mikrofon izni' in message: self._availability = 'denied'
        elif 'Mikrofon bulunamadı' in message: self._availability = 'missing'
        elif any(x in message.casefold() for x in ('mikrofon','ses servisi','ses aygıtı')): self._availability = 'error'
        self._set('error', message + (' Görüşme açık ve duraklatıldı; Yeniden dene ile devam edebilirsin.' if keep_session else ''))
        device_issue=any(word in message.casefold() for word in ('mikrofon','ses servisi','ses aygıtı','ses bağlantısı'))
        denied=any(word in message.casefold() for word in ('izin','redded','bulunamadı'))
        if keep_session and device_issue and not denied and self._recoveries<4:
            self._recoveries+=1
            self.recovery_timer.start(500*self._recoveries)

    def _recover_audio(self):
        if self._closed or not self.continuous or self._state!='error':return
        if self.audio and hasattr(self.audio,'close'):
            try:
                self.audio.close(permanent=False)
            except TypeError:
                self.audio.close()
        self._begin_capture()

    def _halt_io(self):
        self._wake_capture_timer.stop()
        self.recovery_timer.stop()
        self.phase_timer.stop()
        self.resume_timer.stop()
        deferred_timer = getattr(self, '_deferred_speak_timer', None)
        if deferred_timer is not None:
            deferred_timer.stop()
        self._deferred_speak = None
        self._reset_pocket_chunk_stream()
        self._mark_tts_playback_ended()
        self._reply_during_recognition = None
        self.awaiting_reply = False
        self._pending_pcm=b''
        self.api_stt.cancel()
        self._ptt_held = False
        if getattr(self.stt,'busy',True): self._cancel_stt()
        self._forget_early()
        self.tts.cancel()
        self.stopInput.emit()
        self.stopOutput.emit()
        self._mic = False
        self._input_level = self._output_level = 0.0
        self.levelsChanged.emit()

    @Slot()
    @Slot(str, str)
    def stop(self, reason: str = 'explicit_stop', initiator: str = 'voice'):
        was_active = self._active
        was_continuous = self.continuous
        prev_state, prev_status = self._state, self._status
        if was_active or was_continuous:
            self.last_stop_reason = str(reason or 'explicit_stop')
            self.last_stop_initiator = str(initiator or 'voice')
            self.diagnostic.emit('Sesli görüşme sonlandırıldı', {
                'reason': self.last_stop_reason,
                'initiator': self.last_stop_initiator,
                'was_continuous': was_continuous,
                'prev_state': prev_state,
                **self.snapshot(),
            })
        changed_extra = bool(self._transcript) or self._availability == 'error'
        self._announcement_timer.stop()
        self._announcement_queue.clear()
        if reason != 'turn_finished_non_continuous':
            self._pending_critical_notices.clear()
        self._speaking_announcement = False
        self._finish_greeting(False, reason)
        self._clear_stream_speech()
        self._active = False
        self._continuous = False
        self._wake_session = False
        self._mute_reply = False
        self._transcript = ''
        if self._availability == 'error':
            self._availability = 'available' if self._inputs else 'unchecked'
        self._halt_io()
        self._set_workers_keep_warm(False)
        if was_continuous:
            if isinstance(self.stt, JsonWorker):
                self.stt.release_idle()
            release_tts = getattr(self.tts, 'release_idle', None)
            if callable(release_tts):
                release_tts()
        else:
            # Non-continuous spoken reply / PTT / notification: keep hot for 20s for quick follow-ups,
            # then safely retire idle Pocket (~836 MiB) and Whisper (~1.1 GiB) workers.
            if (
                isinstance(self.stt, JsonWorker)
                and not self.stt._closed
                and not self.stt.busy
                and self.stt.process.state() != self.stt.process.ProcessState.NotRunning
            ):
                self.stt.idle_timer.start(20_000)
            sched_unload = getattr(self.tts, 'schedule_idle_unload', None)
            if callable(sched_unload):
                sched_unload(20_000)
        self._set('idle', 'Yaver şu anda dinlemiyor')
        if (not self._closed and self.enabled and self._pending_critical_notices
                and reason == 'turn_finished_non_continuous'):
            QTimer.singleShot(150, self._drain_pending_critical_notices)
        if (not self._closed and self.enabled and self.wakeWordEnabled
                and reason not in ('app_shutdown', 'voice_disabled_setting')
                and self._availability != 'denied'):
            self._wake_resume_timer.start()
        if changed_extra and prev_state == 'idle' and prev_status == 'Yaver şu anda dinlemiyor':
            self.changed.emit()

    def close(self):
        self._stop_wake_standby()
        self.stop(reason='app_shutdown', initiator='voice_close')
        self._closed = True
        self._wake_stt.close()
        if hasattr(self._chirp3_meta_worker, 'close'): self._chirp3_meta_worker.close()
        if hasattr(self.stt,'close'): self.stt.close()
        else: self.stt.cancel()
        if hasattr(self.api_stt,'close'): self.api_stt.close()
        else: self.api_stt.cancel()
        if hasattr(self.tts,'close'): self.tts.close()
        if self._owns_audio: self.audio.close()

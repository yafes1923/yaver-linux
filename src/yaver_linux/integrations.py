"""Async credential UI. Only configured flags are saved as preferences."""
from PySide6.QtCore import QObject,QTimer,Signal,Property,Slot
from .jobs import JsonWorker

_MANAGED_SERVICES = {
    'brave-search': 'braveConfigured',
    'serper-search': 'serperConfigured',
    'exa-search': 'exaConfigured',
    'tavily-search': 'tavilyConfigured',
    'openai-stt': 'sttApiConfigured',
    'openai-api': 'openaiApiConfigured',
    'openrouter-free': 'openrouterFreeConfigured',
    'google-cloud-tts': 'chirp3ApiConfigured',
}


class IntegrationSettings(QObject):
    changed=Signal()
    def __init__(self,preferences,parent=None,worker=None):
        super().__init__(parent);self.preferences=preferences
        self.worker=worker or JsonWorker('yaver_linux.credentials_worker',self,idle_ms=60_000)
        self.worker.result.connect(self._result);self.worker.failed.connect(self._error)
        self._busy=False;self._status='Anahtarlar işletim sisteminin güvenli kimlik deposunda saklanır.'
        # Saved "configured" flags can outlive the secret itself (keyring reset, another profile, manual
        # removal); research then reports every paid provider as missing. Reconcile once at start-up:
        # presence only, no network, values never leave the worker.
        try:
            from .desktop_notifications import desktop_side_effects_allowed
            reconcile = desktop_side_effects_allowed()
        except Exception:
            reconcile = False
        if reconcile and any(self.preferences.values.get(f) for f in
                             ('braveConfigured','serperConfigured','exaConfigured','tavilyConfigured')):
            QTimer.singleShot(6000, self._startup_reconcile)
        # The reverse case: an OpenAI API key already in the Secret Service (stored by another tool or an earlier
        # install) showed "Anahtar yok" and kept Connect disabled because only the saved flag was consulted
        # (2026-12-12). One presence-only check at start-up; the value never leaves the worker.
        if reconcile and not self.preferences.values.get('openaiApiConfigured', False):
            QTimer.singleShot(7000, lambda: self.checkKey('openai-api'))
    def _startup_reconcile(self):
        if not self._busy:
            self.checkAllSearchKeys()
    @Property(bool,notify=changed)
    def busy(self): return self._busy
    @Property(str,notify=changed)
    def status(self): return self._status
    @Property(bool,notify=changed)
    def braveConfigured(self): return self.preferences.values.get('braveConfigured',False)
    @Property(bool,notify=changed)
    def serperConfigured(self): return self.preferences.values.get('serperConfigured',False)
    @Property(bool,notify=changed)
    def exaConfigured(self): return self.preferences.values.get('exaConfigured',False)
    @Property(bool,notify=changed)
    def tavilyConfigured(self): return self.preferences.values.get('tavilyConfigured',False)
    @Property(bool,notify=changed)
    def sttConfigured(self): return self.preferences.values.get('sttApiConfigured',False)
    @Property(bool,notify=changed)
    def openaiApiConfigured(self): return self.preferences.values.get('openaiApiConfigured',False)
    @Property(bool,notify=changed)
    def openrouterFreeConfigured(self): return self.preferences.values.get('openrouterFreeConfigured',False)
    @Property(bool,notify=changed)
    def chirp3ApiConfigured(self): return self.preferences.values.get('chirp3ApiConfigured',False)
    @Slot(str,str)
    def saveKey(self,service,key):
        if self._busy or service not in _MANAGED_SERVICES: return
        if not 8<=len(key)<=512 or any(c.isspace() for c in key): self._error('Anahtar biçimi geçersiz.');return
        self._busy=True;self._status='Güvenli kimlik deposuna kaydediliyor…';self.changed.emit()
        self.worker.submit({'op':'store','service':service,'key':key},timeout=12000)
    @Slot(str)
    def clearKey(self,service):
        if self._busy or service not in _MANAGED_SERVICES: return
        self._busy=True;self.changed.emit();self.worker.submit({'op':'clear','service':service},timeout=12000)
    @Slot(str)
    def checkKey(self,service):
        if self._busy or service not in _MANAGED_SERVICES:return
        self._busy=True;self._status='Güvenli depodan okuma denetleniyor; internet isteği yapılmaz.';self.changed.emit()
        if self.worker.submit({'op':'check','service':service},timeout=12000) is False:self._error('Güvenli depo işçisi meşgul; yeniden deneyebilirsin.')
    @Slot()
    def checkAllSearchKeys(self):
        if self._busy:return
        self._busy=True;self._status='Tüm arama anahtarları güvenli depoda doğrulanıyor (ağ kullanılmaz)…';self.changed.emit()
        if self.worker.submit({'op':'check_all_search'},timeout=15000) is False:self._error('Güvenli depo işçisi meşgul; yeniden deneyebilirsin.')
    def _result(self,result):
        if result.get('op') == 'check_all_search' and isinstance(result.get('states'), dict):
            labels = {'serper-search': 'Google (Serper)', 'exa-search': 'Exa', 'tavily-search': 'Tavily', 'brave-search': 'Brave'}
            present, missing = [], []
            updates = {}
            for svc, configured in result['states'].items():
                if svc in _MANAGED_SERVICES and isinstance(configured, bool):
                    updates[_MANAGED_SERVICES[svc]] = configured
                    (present if configured else missing).append(labels.get(svc, svc))
            if updates:
                try: self.preferences.set(**updates)
                except OSError: self._error('Anahtar durumu kaydedilemedi; güvenli depodaki kayıtlar korunuyor.');return
            self._busy = False
            if present and not missing:
                self._status = f"Güvenli depo doğrulandı: {', '.join(present)} anahtarları mevcut."
            elif present and missing:
                self._status = (
                    f"Güvenli depoda bulunanlar: {', '.join(present)}. "
                    f"Depoda bulunmayanlar: {', '.join(missing)} (ücretsiz arama yedeği kullanılır)."
                )
            else:
                self._status = "Güvenli depoda kayıtlı ücretli arama anahtarı bulunamadı; ücretsiz kamusal arama yedeği kullanılır."
            self.changed.emit()
            return
        service = result.get('service')
        if service not in _MANAGED_SERVICES or not isinstance(result.get('configured'),bool):
            self._error('Güvenli depo yanıtı geçersiz; ayarlar değiştirilmedi.');return
        flag = _MANAGED_SERVICES[service]
        try: self.preferences.set(**{flag:bool(result['configured'])})
        except OSError: self._error('Anahtar durumu kaydedilemedi; güvenli depodaki kayıt korunuyor.');return
        self._busy=False
        self._status=(
            'Güvenli kimlik deposu doğrulandı; anahtar mevcut (ekranda veya raporda gösterilmez).'
            if result['configured'] else
            'Güvenli kimlik deposunda bu sağlayıcı için anahtar bulunamadı; kayıt durumu güncellendi.'
        )
        self.changed.emit()
    def _error(self,message): self._busy=False;self._status=message;self.changed.emit()
    def close(self):
        if hasattr(self.worker, 'close'): self.worker.close()
        else: self.worker.cancel()

"""Only non-secret preferences; explicit per-project paths, no account access."""
import json
import math
import os
from pathlib import Path
from .network.providers import DEFAULT_SEARCH_ENDPOINT
from .network.research_cache import CATEGORIES, INTERVALS
from .network.search_order import PROVIDER_LABELS, valid_order
from .providers.free_api import normalize_service
from .providers.fallback import DEFAULT_FALLBACK_ORDER, normalize_fallback_order
from .workload_state import PROFILES, suggested_profile

DEFAULTS = {'selectedMode':'Sadece Öneri','selectedModel':'','chatProvider':'codex','acpModel':'','acpAutoConnect':True,'codexEffort':'','acpEffort':'','openaiApiEffort':'','manualDisconnect':{},'accountLabels':{},'accountProfiles':{},'autoFallbackEnabled':False,'autoFallbackOrder':list(DEFAULT_FALLBACK_ORDER),'autoFallbackAllowPaidApi':False,'controlEngine':'v1','freeQuotaSaverEnabled':False,'openaiApiConfigured':False,'openaiApiService':'openai','openrouterFreeConfigured':False,'openrouterFreeModel':'','openaiApiAutoConnect':True,'openaiApiModel':'','openaiApiBudgetUsd':4.84,'theme':'obsidian','rememberSession': False, 'autoConnect': False, 'sttModel': '', 'ttsModel': '',
            'ttsEngine': 'pocket', 'pocketPython': '', 'setupCompleted': False,
            'pocketModel': '', 'pocketVoice': 'male_1',
            'chirp3Voice': 'tr-TR-Chirp3-HD-Charon', 'chirp3ApiConfigured': False,
            'chirp3MonthlyLimit': 950000, 'chirp3AllowPaidOverage': False,
            'mediaAllowPaidApi': False, 'mediaMonthlyBudgetUsd': 2.0,
            'sttEngine':'local','sttApiConfigured':False,'braveConfigured':False,'serperConfigured':False,'exaConfigured':False,'exaSearchMode':'lite',
            'sttLanguage':'tr','sttFallbackModel':'',
            'voiceResponseLength':'short','textResponseLength':'balanced',
            'searchProvider':'auto','searchRoutingMode':'','searchProviderOrder':[],'searchDisabledProviders':[],
            'tavilyConfigured':False,'tavilySearchMode':'basic',
            'speechRate': 0.95, 'volume': 0.8, 'voiceOutputMuted': False, 'spokenReplies': True, 'spokenTaskCompletions': True, 'spokenAutomationNotifications': True, 'spokenSecurityAlerts': True,
            'vadSilenceMs': 1200, 'vadThreshold': 0.018,
            'wakeWordEnabled': False, 'wakeWordSensitivity': 0.50, 'wakeWordChime': True, 'wakeWordShowWindow': True,
            'startAtLogin': False, 'startInBackground': False, 'closeToTray': False,
            'startupVoiceGreeting': False,
            'animationQuality': 1, 'performanceProfile': 'auto', 'addressName': '', 'weatherPlace': {}, 'savedLocation':'', 'locationUseAllowed':True,
            'navigationOpen':True,'backgroundResearchEnabled':True,'backgroundResearchInterval':60,
            'backgroundResearchDisabledCategories':[],
            'reducedMotion':False,'orbPaused':False,'orbPanelOpen':False,'yaverViewMode':'orb','shareMetrics':False,'screenSharingAllowed':True,'desktopNotifications':True,'voiceEnabled':True,'defaultLanguage':'tr',
            'startupBriefingEnabled':False,'startupBriefingFrequency':'once_daily',
            'startupBriefingScheduledTime':'08:30','startupBriefingNotifyDesktop':True,
            'startupBriefingReminders':True,'startupBriefingInterruptedTasks':True,
            'startupBriefingWeather':True,'startupBriefingNews':True,'startupBriefingSecurity':True,
            'startupBriefingSystemHealth':True,'startupBriefingUpdates':True,'startupBriefingTasks':True,
            'startupBriefingSpoken':False,
            'proactiveEnabled':False,'proactiveQuietHoursEnabled':True,
            'proactiveQuietHoursStart':'23:00','proactiveQuietHoursEnd':'08:00',
            'proactiveRespectGameMode':True,'proactiveMinSeverity':'attention',
            'proactiveCooldownMinutes':90,
            'proactiveDailyNonCriticalLimit':4,'proactiveAllowCriticalSecurityInGameMode':True,
            'proactiveCategories':{
                'hardware_thermal':True,'security_updates':True,'storage_health':True,
                'interrupted_tasks':True,'failed_automations':True,'useful_lessons':True,
                'upcoming_reminders':True,'game_deferred_jobs':True,
            },
            'inputDevice': '', 'outputDevice': '', 'outputRouting': 'system', 'autoLocation': False, 'autoOpenApps': False, 'searchEndpoint': DEFAULT_SEARCH_ENDPOINT,
            'statusOrbEnabled': True, 'statusOrbSize': 'normal', 'statusOrbHideInGames': True, 'statusOrbPosition': {},
            'learningAutoEnabled': True, 'learningManualPaused': False, 'learningManualPauseReason': '',
            'learningPauseInGames': True, 'learningPauseOnHighRam': True, 'learningPauseOnHighCpu': True,
            'learningAutoMergeDuplicates': True, 'learningAutoEvaluateLowSuccess': True,
            'learningAutoCleanUnused': True, 'learningAutoPermanentDelete': False,
            'learningArchiveRetentionDays': 30, 'learningUnusedEvalDays': 90}


class Preferences:
    def __init__(self, directory):
        self.path = Path(directory) / 'preferences.json'
        self.values = dict(DEFAULTS)
        self._disk_needs_sync = False
        if self.path.is_symlink():
            raise ValueError('Ayar dosyası sembolik bağlantı olamaz.')
        loaded_data = None
        try:
            data = json.loads(self.path.read_text())
            if isinstance(data, dict):
                loaded_data = data
            for key, default in DEFAULTS.items():
                if key in data and (type(data[key]) is type(default) or (isinstance(default, float) and type(data[key]) is int)):
                    self.values[key] = float(data[key]) if isinstance(default, float) else data[key]
        except (OSError, ValueError, TypeError):
            pass
        if not isinstance(loaded_data, dict) or 'animationQuality' not in loaded_data:
            self.values['animationQuality'] = 0 if suggested_profile()[0] == 'low' else 1  # a new installation starts with what suits it
        if not self.values['searchEndpoint']:
            self.values['searchEndpoint']=DEFAULT_SEARCH_ENDPOINT
        # Retired Basic mode must never inherit Root or launch permissions.
        if self.values['selectedMode'] not in ('Sadece Öneri','Root'):
            self.values['selectedMode']='Sadece Öneri'
            self.values['autoOpenApps']=False
        if self.values['searchProvider'] not in ('auto','serper','brave','searxng','exa','tavily'):
            self.values['searchProvider']='auto'
        if self.values['exaSearchMode'] not in ('lite', 'auto'):
            self.values['exaSearchMode']='lite'
        self.values['openaiApiService'] = normalize_service(self.values.get('openaiApiService'))
        if self.values['chatProvider'] not in ('codex', 'openai_api', 'antigravity_acp'):
            self.values['chatProvider']='codex'
        if self.values['theme'] not in ('obsidian', 'classic_blue', 'sandstone'):
            self.values['theme']='obsidian'
        if self.values.get('performanceProfile') not in PROFILES:
            self.values['performanceProfile'] = 'auto'
        if self.values.get('yaverViewMode') not in ('orb', 'face'):
            self.values['yaverViewMode'] = 'orb'
        for ek in ('codexEffort', 'acpEffort', 'openaiApiEffort'):
            if self.values.get(ek) not in ('', 'low', 'medium', 'high'):
                self.values[ek] = ''
        if not isinstance(self.values.get('manualDisconnect'), dict):
            self.values['manualDisconnect'] = {}
        self.values['manualDisconnect'] = {
            k: bool(v) for k, v in self.values['manualDisconnect'].items()
            if k in ('codex', 'antigravity_acp', 'openai_api')
        }
        self._validate_account_labels(self.values)
        self._validate_account_profiles(self.values)
        self.values['autoFallbackEnabled'] = bool(self.values.get('autoFallbackEnabled', False))
        self.values['autoFallbackAllowPaidApi'] = bool(self.values.get('autoFallbackAllowPaidApi', False))
        self.values['controlEngine'] = 'v2' if self.values.get('controlEngine') == 'v2' else 'v1'
        self.values['freeQuotaSaverEnabled'] = bool(self.values.get('freeQuotaSaverEnabled', False))
        self.values['autoFallbackOrder'] = normalize_fallback_order(self.values.get('autoFallbackOrder'))
        # Migrate legacy profiles where acpAutoConnect defaulted to False before Dec 1
        # without any intentional user disconnect of Antigravity ACP.
        if (
            not self.values.get('acpAutoConnect', True)
            and not self.values['manualDisconnect'].get('antigravity_acp', False)
        ):
            self.values['acpAutoConnect'] = True
        self.values['openaiApiBudgetUsd'] = self._clean_budget_usd(self.values.get('openaiApiBudgetUsd', 4.84))
        if self.values['openaiApiBudgetUsd'] <= 0.0:
            self.values['autoFallbackAllowPaidApi'] = False
        if self.values.get('startupBriefingFrequency') not in ('once_daily', 'morning_and_evening', 'every_start'):
            self.values['startupBriefingFrequency'] = 'once_daily'
        self.values['wakeWordSensitivity'] = round(max(0.25, min(0.85, float(self.values.get('wakeWordSensitivity', 0.50)))), 2)
        if self.values.get('ttsEngine') not in ('pocket', 'piper', 'chirp3'):
            self.values['ttsEngine'] = 'pocket'
        self.values['chirp3MonthlyLimit'] = max(1000, min(10_000_000, int(self.values.get('chirp3MonthlyLimit', 950000))))
        self.values['chirp3AllowPaidOverage'] = bool(self.values.get('chirp3AllowPaidOverage', False))
        self.values['mediaAllowPaidApi'] = bool(self.values.get('mediaAllowPaidApi', False))
        self.values['mediaMonthlyBudgetUsd'] = self._clean_budget_usd(self.values.get('mediaMonthlyBudgetUsd', 2.0))
        self._validate_search_order(self.values)
        self._validate_background(self.values)
        self._validate_status_orb(self.values)
        self._validate_learning_prefs(self.values)
        if isinstance(loaded_data, dict):
            self._disk_needs_sync = any(
                loaded_data.get(k) != self.values[k] for k in loaded_data if k in self.values
            )

    @staticmethod
    def _clean_budget_usd(raw) -> float:
        try:
            val = float(raw)
        except (TypeError, ValueError):
            return 0.0
        if not math.isfinite(val) or val <= 0.0:
            return 0.0
        return round(max(0.05, min(50.0, val)), 2)

    @staticmethod
    def _validate_account_labels(values):
        raw = values.get('accountLabels')
        if not isinstance(raw, dict):
            values['accountLabels'] = {}
            return
        cleaned = {}
        for k, v in raw.items():
            if k in ('codex', 'antigravity_acp') and isinstance(v, str):
                txt = ' '.join(ch for ch in v.strip().splitlines() if ch.strip())
                txt = ''.join(c for c in txt if ord(c) >= 32).strip()[:64]
                if txt:
                    cleaned[k] = txt
        values['accountLabels'] = cleaned

    @staticmethod
    def _validate_account_profiles(values):
        """Validate strictly non-secret cached verified identity metadata (never stores tokens or secrets)."""
        raw = values.get('accountProfiles')
        if not isinstance(raw, dict):
            values['accountProfiles'] = {}
            return
        cleaned = {}
        for k, entry in raw.items():
            if k not in ('codex', 'antigravity_acp') or not isinstance(entry, dict):
                continue
            def _clean(field, max_len):
                val = entry.get(field)
                if not isinstance(val, str):
                    return ''
                txt = ' '.join(line.strip() for line in val.splitlines() if line.strip())
                return ''.join(c for c in txt if ord(c) >= 32).strip()[:max_len]
            email = _clean('email', 160)
            if email and ('@' not in email or ' ' in email):
                email = ''
            name = _clean('name', 96)
            plan = _clean('plan', 64)
            workspace = _clean('workspace', 96)
            tier_id = _clean('tier_id', 64)
            if email or name:
                cleaned[k] = {
                    'email': email,
                    'name': name,
                    'plan': plan,
                    'workspace': workspace,
                    'tier_id': tier_id,
                }
        values['accountProfiles'] = cleaned

    @staticmethod
    def _validate_search_order(values):
        order = values['searchProviderOrder']
        if not valid_order(order):
            values['searchProviderOrder'] = []
        else:
            values['searchProvider'] = order[0]
        disabled = values['searchDisabledProviders']
        values['searchDisabledProviders'] = [p for p in PROVIDER_LABELS if isinstance(disabled, list) and p in disabled]
        if values['searchRoutingMode'] not in ('','auto','manual'):
            values['searchRoutingMode']=''
        if values['tavilySearchMode'] not in ('basic','advanced'):
            values['tavilySearchMode'] = 'basic'

    @staticmethod
    def _validate_background(values):
        if values['backgroundResearchInterval'] not in INTERVALS:
            values['backgroundResearchInterval'] = 60
        disabled = values['backgroundResearchDisabledCategories']
        values['backgroundResearchDisabledCategories'] = [c for c in CATEGORIES if c in disabled]

    @staticmethod
    def _validate_status_orb(values):
        values['statusOrbEnabled'] = bool(values.get('statusOrbEnabled', True))
        values['statusOrbHideInGames'] = bool(values.get('statusOrbHideInGames', True))
        if values.get('statusOrbSize') not in ('small', 'normal', 'large'):
            values['statusOrbSize'] = 'normal'
        pos = values.get('statusOrbPosition')
        if not isinstance(pos, dict) or not pos:
            values['statusOrbPosition'] = {}
            return
        try:
            fx = float(pos.get('fx'))
            fy = float(pos.get('fy'))
            if not (math.isfinite(fx) and math.isfinite(fy)):
                raise ValueError('non-finite')
            fx = round(min(1.0, max(0.0, fx)), 4)
            fy = round(min(1.0, max(0.0, fy)), 4)
            out = ''.join(ch for ch in str(pos.get('output') or '') if ch.isalnum() or ch in '._:-')[:64]
            values['statusOrbPosition'] = {'fx': fx, 'fy': fy, 'output': out}
        except (TypeError, ValueError):
            values['statusOrbPosition'] = {}

    @staticmethod
    def _validate_learning_prefs(values):
        for bk, default in (
            ('learningAutoEnabled', True),
            ('learningManualPaused', False),
            ('learningPauseInGames', True),
            ('learningPauseOnHighRam', True),
            ('learningPauseOnHighCpu', True),
            ('learningAutoMergeDuplicates', True),
            ('learningAutoEvaluateLowSuccess', True),
            ('learningAutoCleanUnused', True),
            ('learningAutoPermanentDelete', False),
        ):
            values[bk] = bool(values.get(bk, default))
        reason = values.get('learningManualPauseReason', '')
        if not isinstance(reason, str):
            reason = ''
        values['learningManualPauseReason'] = ''.join(c for c in reason.strip() if ord(c) >= 32)[:160]
        try:
            ret_days = int(values.get('learningArchiveRetentionDays', 30))
        except (TypeError, ValueError):
            ret_days = 30
        values['learningArchiveRetentionDays'] = max(7, min(365, ret_days))
        try:
            eval_days = int(values.get('learningUnusedEvalDays', 90))
        except (TypeError, ValueError):
            eval_days = 90
        values['learningUnusedEvalDays'] = max(30, min(730, eval_days))

    def set(self, **values):
        updated=dict(self.values)
        updated.update({k: v for k, v in values.items() if k in DEFAULTS})
        if 'outputDevice' in values:
            updated['outputRouting'] = 'manual' if values['outputDevice'] else 'system'
        if updated['selectedMode'] not in ('Sadece Öneri','Root'):
            updated['selectedMode']='Sadece Öneri'
            updated['autoOpenApps']=False
        if updated['searchProvider'] not in ('auto','serper','brave','searxng','exa','tavily'):
            updated['searchProvider']='auto'
        if updated['exaSearchMode'] not in ('lite', 'auto'):
            updated['exaSearchMode']='lite'
        updated['openaiApiService'] = normalize_service(updated.get('openaiApiService'))
        if updated['chatProvider'] not in ('codex', 'openai_api', 'antigravity_acp'):
            updated['chatProvider']='codex'
        if updated['theme'] not in ('obsidian', 'classic_blue', 'sandstone'):
            updated['theme']='obsidian'
        for ek in ('codexEffort', 'acpEffort', 'openaiApiEffort'):
            if updated.get(ek) not in ('', 'low', 'medium', 'high'):
                updated[ek] = ''
        if not isinstance(updated.get('manualDisconnect'), dict):
            updated['manualDisconnect'] = {}
        updated['manualDisconnect'] = {
            k: bool(v) for k, v in updated['manualDisconnect'].items()
            if k in ('codex', 'antigravity_acp', 'openai_api')
        }
        self._validate_account_labels(updated)
        self._validate_account_profiles(updated)
        updated['autoFallbackEnabled'] = bool(updated.get('autoFallbackEnabled', False))
        updated['autoFallbackAllowPaidApi'] = bool(updated.get('autoFallbackAllowPaidApi', False))
        updated['controlEngine'] = 'v2' if updated.get('controlEngine') == 'v2' else 'v1'
        updated['freeQuotaSaverEnabled'] = bool(updated.get('freeQuotaSaverEnabled', False))
        updated['autoFallbackOrder'] = normalize_fallback_order(updated.get('autoFallbackOrder'))
        updated['openaiApiBudgetUsd'] = self._clean_budget_usd(updated.get('openaiApiBudgetUsd', 4.84))
        if updated['openaiApiBudgetUsd'] <= 0.0:
            updated['autoFallbackAllowPaidApi'] = False
        updated['wakeWordSensitivity'] = round(max(0.25, min(0.85, float(updated.get('wakeWordSensitivity', 0.50)))), 2)
        if updated.get('ttsEngine') not in ('pocket', 'piper', 'chirp3'):
            updated['ttsEngine'] = 'pocket'
        updated['chirp3MonthlyLimit'] = max(1000, min(10_000_000, int(updated.get('chirp3MonthlyLimit', 950000))))
        updated['chirp3AllowPaidOverage'] = bool(updated.get('chirp3AllowPaidOverage', False))
        updated['mediaAllowPaidApi'] = bool(updated.get('mediaAllowPaidApi', False))
        updated['mediaMonthlyBudgetUsd'] = self._clean_budget_usd(updated.get('mediaMonthlyBudgetUsd', 2.0))
        self._validate_search_order(updated)
        self._validate_background(updated)
        self._validate_status_orb(updated)
        self._validate_learning_prefs(updated)
        if updated == self.values and self.path.is_file() and not self._disk_needs_sync:
            return
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.tmp')
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w') as stream:
            json.dump(updated, stream, ensure_ascii=False)
        temporary.replace(self.path)
        self.values=updated
        self._disk_needs_sync = False

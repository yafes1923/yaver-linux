"""Official app-server JSONL client. Authentication stays inside Codex RAM."""

from datetime import datetime, timezone
import hashlib
import json
import time
import re
from ..answer_policy import VOICE_INSTRUCTIONS
from ..safety_constitution import build_provider_system_prompt

from PySide6.QtCore import QProcess, QProcessEnvironment, QThread, QTimer, Qt, Signal

from .base import ChatProvider
from .sandbox import codex_state_home, find_binary, sandbox_command, config_overrides
from ..security import safe_auth_url
from ..time_format import TURKEY_TZ


SILENT_TURN_S = 25.0  # the first sign of thinking normally comes within 1-6 s

class CodexProvider(ChatProvider):
    transportLost = Signal()
    _writeOnOwnerThread = Signal(object)
    modelInfoChanged = Signal()
    accountInfoChanged = Signal()
    identityReplaced = Signal(str)
    connectionTestFinished = Signal(str, str)
    inputSubmitted = Signal(dict)
    toolCallRequested = Signal(object, dict)
    toolActivity = Signal(dict)
    supports_scoped_threads = True
    supports_reasoning_effort = True
    supports_output_schema = True
    supports_dynamic_tools = True

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        environment = QProcessEnvironment()
        environment.insert("PATH", "/usr/bin:/bin")
        self.process.setProcessEnvironment(environment)
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.readyReadStandardError.connect(self._stderr)
        # QProcess is not thread-safe: writes from tool workers or approval-expiry timers are
        # handed to the provider's own thread instead of sitting unflushed in a foreign one.
        self._writeOnOwnerThread.connect(self._write, Qt.ConnectionType.QueuedConnection)
        self.process.errorOccurred.connect(self._process_error)
        self.process.finished.connect(self._finished)
        self.process.started.connect(self._started)
        self.buffer = b""
        self.pending = {}
        self.sequence = 0
        self.stage = "closed"
        self.ready = False
        self.authenticated = False
        self.side = None
        self.busy = False
        self._threads = {}
        self._thread_models = {}
        self._thread_tool_fingerprints = {}
        self._thread_ws_modes = {}
        self._thread_completed_turns = {}
        self._compacting_scopes: dict[str, float] = {}
        self._last_send_payload: dict | None = None
        self._reused_existing_thread = False
        self._fresh_thread_retry_done = False
        self._dynamic_tool_handler = None
        self._active_turn_has_dynamic_tools = False
        self._in_flight_tool_req_ids = set()
        self._active_scope = "chat"
        self._active_thread_id = ""
        self._pending_turn_options = {}
        self._thread_start_mono = 0.0
        self._turn_started_mono = 0.0
        self._got_first_delta = False
        self._got_turn_activity = False
        self._turn_alive = False
        self.last_thread_start_ms = 0
        self.last_first_delta_ms = 0
        self.turn_id = ""
        self.login_id = ""
        self.last_model = ""
        self.requested_model=self.configured_model=self.model_provider=self.routed_model=''
        self.account_email = ""
        self.account_name = ""
        self.account_avatar = ""
        self.account_plan = ""
        self.account_workspace = ""
        self.account_user_id = ""
        self._persisted_identity: dict[str, str] = {}
        self._auth_switching = False
        self._refresh_attempted = False
        self._quota_remaining_summary = ""
        self._quota_exhausted = False
        self._quota_reset_at = 0.0
        self._connection_test_active = False
        self._last_models_count = 0

        self._text = ""
        self._active_agent_item_id = ""
        self._needs_paragraph_sep = False
        self.last_failure=''
        self.failure_category=''
        self.last_token_usage: dict[str, int] = {}
        self._quota_reset_hint=''
        self._quota_exhausted_window=''
        self._closing = False
        self._cancel_requested = False
        self._connection_error = ""
        self._startup_hint = ""
        self.secret_socket = None
        self.startup_timer = QTimer(self)
        self.startup_timer.setSingleShot(True)
        self.startup_timer.setInterval(20_000)
        self.startup_timer.timeout.connect(self._startup_timeout)
        self.server_start_timer = QTimer(self)
        self.server_start_timer.setSingleShot(True)
        self.server_start_timer.timeout.connect(self._start_server)
        self.watchdog = QTimer(self)
        self.watchdog.setInterval(1000)
        self.watchdog.timeout.connect(self._timeouts)

    @property
    def thread_id(self):
        return self._threads.get("chat", "")

    @thread_id.setter
    def thread_id(self, value):
        val = str(value or "")
        if val:
            self._threads["chat"] = val
        else:
            self._threads.pop("chat", None)
        if not self.busy or self._active_scope == "chat":
            self._active_thread_id = val

    def connect_service(self):
        if self.stage != "closed" or self.process.state() != QProcess.ProcessState.NotRunning:
            return
        self._closing = False
        self._refresh_attempted = False
        self._connection_error = ""
        self._startup_hint = ""
        try:
            self.binary = find_binary()
            command = sandbox_command(self.binary, ["--version"])
        except (OSError, RuntimeError) as exc:
            self._abort(str(exc)); return
        self.stage = "identity"
        self.buffer = b""
        self.statusChanged.emit("Codex güvenlik profili doğrulanıyor…")
        self.startup_timer.start()
        self.process.start(command[0], command[1:])

    def _start_server(self):
        if self._closing or self.stage != "server":
            return
        try:
            arguments = ["app-server", "--listen", "stdio://"] + config_overrides("keyring" if self.secret_socket else "ephemeral")
            command = (sandbox_command(self.binary, arguments, self.secret_socket) if self.secret_socket
                       else sandbox_command(self.binary, arguments))
        except (OSError, RuntimeError) as exc:
            self._abort(str(exc))
            return
        self.startup_timer.start()
        self.process.start(command[0], command[1:])

    def _started(self):
        if self.stage == "server" and not self._closing:
            self.startup_timer.stop()
            self.watchdog.start()
            self._refresh_attempted = False
            self._request("initialize", {"clientInfo": {"name": "yaver_linux", "title": "Yaver Linux", "version": "0.1.0"},
                                         "capabilities": {"experimentalApi": True}}, self._initialized)

    def _initialized(self, result):
        if not isinstance(result, dict):
            self._abort("Codex uyumluluk denetimi başarısız: initialize yanıtının biçimi geçersiz."); return
        if result.get("codexHome") != codex_state_home():
            self._abort("Codex uyumluluk denetimi başarısız: geçici CODEx_HOME izolasyonu doğrulanamadı."); return
        # These are the security-sensitive app-server contracts Yaver relies
        # on. Unknown protocol changes fail closed and name the failed check.
        # userAgent is diagnostic metadata and is absent on earlier supported
        # app-server builds. Validate it only when supplied; codexHome and the
        # live JSONL handshake remain the required isolation/protocol checks.
        if "userAgent" in result and (not isinstance(result["userAgent"], str) or not result["userAgent"].strip()):
            self._abort("Codex uyumluluk denetimi başarısız: initialize userAgent alanı geçersiz."); return
        self._write({"method": "initialized"})
        self.ready = True
        # The account is not known yet: "girişi gerekli" is announced only after account/read says signed out.
        # Announcing it here made a waking keyring session look signed out (2026-12-13 live).
        self.statusChanged.emit("Codex hazır · ChatGPT hesabı doğrulanıyor…")
        self._request("account/read", {"refreshToken": False}, self._account)

    @staticmethod
    def _format_plan_type(plan_type: str) -> str:
        raw = str(plan_type or "").strip().lower()
        mapping = {
            "free": "ChatGPT Free",
            "go": "ChatGPT Go",
            "plus": "ChatGPT Plus",
            "pro": "ChatGPT Pro",
            "prolite": "ChatGPT Pro Lite",
            "promax": "ChatGPT Pro Max",
            "team": "ChatGPT Team",
            "business": "ChatGPT Business",
            "self_serve_business_prolite": "ChatGPT Business",
            "self_serve_business_usage_based": "ChatGPT Business",
            "enterprise": "ChatGPT Enterprise",
            "ent26": "ChatGPT Enterprise",
            "enterprise_cbp_automation": "ChatGPT Enterprise",
            "enterprise_cbp_usage_based": "ChatGPT Enterprise",
            "edu": "ChatGPT Edu",
            "edu_plus": "ChatGPT Edu Plus",
            "edu_pro": "ChatGPT Edu Pro",
            "sci": "ChatGPT Science",
            "sci_plus": "ChatGPT Science Plus",
            "unknown": "",
        }
        if raw in mapping:
            return mapping[raw]
        return f"ChatGPT ({plan_type})" if plan_type else ""

    @staticmethod
    def _safe_local_avatar(raw: object) -> str:
        val = str(raw or "").strip()
        if val.startswith("data:image/") and ";base64," in val and len(val) <= 200_000:
            return val
        return ""

    @property
    def login_pending(self) -> bool:
        return bool(self._auth_switching or self.login_id)

    @property
    def auth_flow_state(self) -> str:
        if self._auth_switching and not self.login_id:
            return "switching"
        if self.login_id:
            return "awaiting_browser"
        return "idle"

    def account_info(self) -> dict:
        is_auth = bool(self.authenticated and not self.login_pending)
        email = self.account_email if is_auth else ""
        name = self.account_name if is_auth else ""
        avatar = self.account_avatar if is_auth else ""
        verified = bool(is_auth and (email or name))
        return {
            "provider": "codex",
            "identity": email or name,
            "email": email,
            "name": name,
            "avatar": avatar,
            "verified": verified,
            "plan": self.account_plan if is_auth else "",
            "workspace": self.account_workspace if is_auth else "",
            "quota_summary": self._quota_remaining_summary if is_auth else "",
            "authenticated": is_auth,
            "ready": bool(self.ready),
            "supports_logout": True,
            "auth_state": self.auth_flow_state,
            "limitation": (
                "Resmî Codex protokolü profil fotoğrafı veya görünen ad paylaşmaz; doğrulanmış e-posta, abonelik ve kota bilgisi gösterilir."
                if (is_auth and verified and not name and not avatar)
                else ""
            ),
        }

    def invalidate_account_caches(self) -> None:
        """Clear stale threads, quota errors, and cached model metadata without touching Yaver history/memory."""
        self._threads.clear()
        self._thread_models.clear()
        self._thread_tool_fingerprints.clear()
        self._thread_ws_modes.clear()
        self._thread_completed_turns.clear()
        self._active_thread_id = ""
        self._quota_reset_hint = ""
        self._quota_exhausted_window = ""
        self._quota_remaining_summary = ""
        self._quota_exhausted = False
        self._quota_reset_at = 0.0
        self.last_failure = ""
        self.failure_category = ""
        self.last_model = ""
        self.configured_model = ""
        self.routed_model = ""
        self.modelInfoChanged.emit()

    def login(self):
        if not self.ready:
            self._fail("Önce Codex bağlantısını başlat."); return
        if self.login_id:
            self._fail("Giriş zaten bekleniyor. Tarayıcıdaki işlemi tamamla veya iptal et."); return
        self._auth_switching = True
        self.accountInfoChanged.emit()
        self.statusChanged.emit("ChatGPT girişi hazırlanıyor…")
        self._request("account/login/start", {"type": "chatgpt"}, self._login_started, timeout=40)

    def logout(self, callback):
        if self.ready:
            def _after_logout(_):
                self.account_email = ""
                self.account_name = ""
                self.account_avatar = ""
                self.account_plan = ""
                self.account_workspace = ""
                self.account_user_id = ""
                self._persisted_identity = {}
                self.authenticated = False
                self.invalidate_account_caches()
                self.authenticatedChanged.emit(False)
                self.modelsChanged.emit([])
                self.quotaChanged.emit("Kota bilgisi bağlantıdan sonra gösterilir")
                self.accountInfoChanged.emit()
                if callable(callback):
                    callback()
            self._request("account/logout", {}, _after_logout)

    def switch_account(self):
        """Explicitly user-initiated ChatGPT account switch: clear old identity -> logout -> start fresh OAuth login."""
        if not self.ready:
            self._fail("Hesap değiştirmek için önce Codex bağlantısını başlat."); return
        if self.busy:
            self._fail("Aktif yanıt tamamlanmadan hesap değiştirilemez."); return
        if self.login_id:
            self.cancel_login()
        self._auth_switching = True
        self.account_email = ""
        self.account_name = ""
        self.account_avatar = ""
        self.account_plan = ""
        self.account_workspace = ""
        self.account_user_id = ""
        self._persisted_identity = {}
        was_auth = self.authenticated
        self.authenticated = False
        self.invalidate_account_caches()
        if was_auth:
            self.authenticatedChanged.emit(False)
            self.modelsChanged.emit([])
        self.quotaChanged.emit("ChatGPT · Hesap değiştirme bekleniyor")
        self.accountInfoChanged.emit()
        self.statusChanged.emit("Mevcut ChatGPT oturumundan çıkılıyor…")
        self.logout(self.login)

    def _login_started(self, result):
        url = result.get("authUrl", "")
        if result.get("type") != "chatgpt" or not safe_auth_url(url):
            self._auth_switching = False
            self.accountInfoChanged.emit()
            self._fail("Codex geçerli bir resmî giriş adresi döndürmedi."); return
        self.login_id = result["loginId"]
        self._auth_switching = False
        self.loginReady.emit(url)
        self.accountInfoChanged.emit()
        self.statusChanged.emit("Tarayıcıda ChatGPT girişini tamamla")

    def cancel_login(self):
        if self.login_id and self.ready:
            self._request("account/login/cancel", {"loginId": self.login_id}, lambda _: None)
        self.login_id = ""
        self._auth_switching = False
        self.loginReady.emit("")
        self.accountInfoChanged.emit()
        self.statusChanged.emit("Giriş iptal edildi")

    def _finish_connection_test(self, state: str, message: str) -> None:
        if not self._connection_test_active:
            return
        self._connection_test_active = False
        self.connectionTestFinished.emit(state, message)

    def test_connection(self) -> None:
        """Verify live ChatGPT/Codex usability (auth, connectivity, models, quota) using 0 LLM tokens."""
        if self.busy:
            self.connectionTestFinished.emit("connection_error", "Aktif yanıt tamamlanmadan bağlantı testi çalıştırılamaz.")
            return
        if self.login_pending:
            self.connectionTestFinished.emit("auth_error", "Hesap doğrulaması sürüyor; önce işlemi tamamla veya iptal et.")
            return
        if not self.ready or self.process.state() != QProcess.ProcessState.Running:
            self._connection_test_active = True
            self.connect_service()
            return
        self._connection_test_active = True
        self._request("account/read", {"refreshToken": False}, self._account)

    def seed_verified_identity(self, profile: dict | None) -> None:
        if not isinstance(profile, dict):
            self._persisted_identity = {}
            return
        email = str(profile.get("email") or "").strip()
        name = str(profile.get("name") or "").strip()
        plan = str(profile.get("plan") or "").strip()
        workspace = str(profile.get("workspace") or "").strip()
        if email or name:
            self._persisted_identity = {
                "email": email,
                "name": name,
                "plan": plan,
                "workspace": workspace,
            }
        else:
            self._persisted_identity = {}

    def clear_persisted_identity(self) -> None:
        self._persisted_identity = {}

    def _account(self, result):
        account = result.get("account") if isinstance(result, dict) else None
        prev_identity = (self.account_email, self.account_name, self.account_plan, self.account_workspace)
        prev_email = self.account_email or str(self._persisted_identity.get("email") or "")
        self.authenticated = bool(account and account.get("type") == "chatgpt")
        if not self.authenticated and self.secret_socket is not None and not self._refresh_attempted and not self._auth_switching:
            # Saved keyring session exists: try silent refreshToken renewal once before declaring logged out!
            self._refresh_attempted = True
            self.statusChanged.emit("Kayıtlı ChatGPT oturumu yenileniyor…")
            self._request("account/read", {"refreshToken": True}, self._account)
            return
        if self.authenticated:
            self._refresh_attempted = False
            live_email = str(account.get("email") or "").strip()
            live_name = str(account.get("name") or account.get("displayName") or "").strip()
            live_avatar = self._safe_local_avatar(account.get("avatarUrl") or account.get("picture"))
            live_plan = self._format_plan_type(str(account.get("planType") or ""))
            live_workspace = str(account.get("workspaceName") or "").strip()
            live_uid = str(result.get("userId") or "").strip() if isinstance(result, dict) else ""

            replaced = bool(live_email and prev_email and live_email.lower() != prev_email.lower())
            if replaced:
                self.account_email = live_email
                self.account_name = live_name
                self.account_avatar = live_avatar
                self.account_plan = live_plan
                self.account_workspace = live_workspace
                self.account_user_id = live_uid
                self.invalidate_account_caches()
                self.identityReplaced.emit(live_email)
            else:
                # Never overwrite a valid non-empty verified identity with empty partial metadata
                if live_email:
                    self.account_email = live_email
                elif not self.account_email and self._persisted_identity.get("email"):
                    self.account_email = str(self._persisted_identity["email"])
                if live_name:
                    self.account_name = live_name
                elif not self.account_name and self._persisted_identity.get("name") and (
                    not live_email or live_email.lower() == str(self._persisted_identity.get("email") or "").lower()
                ):
                    self.account_name = str(self._persisted_identity["name"])
                if live_avatar:
                    self.account_avatar = live_avatar
                if live_plan:
                    self.account_plan = live_plan
                elif not self.account_plan and self._persisted_identity.get("plan"):
                    self.account_plan = str(self._persisted_identity["plan"])
                if live_workspace or "workspaceName" in account:
                    self.account_workspace = live_workspace
                if live_uid:
                    self.account_user_id = live_uid
                if prev_identity != (self.account_email, self.account_name, self.account_plan, self.account_workspace):
                    self.invalidate_account_caches()

            if self.account_email or self.account_name:
                self._persisted_identity = {
                    "email": self.account_email,
                    "name": self.account_name,
                    "plan": self.account_plan,
                    "workspace": self.account_workspace,
                }
            self.login_id = ""
            self._auth_switching = False
            self.loginReady.emit("")
        else:
            self.account_email = ""
            self.account_name = ""
            self.account_avatar = ""
            self.account_plan = ""
            self.account_workspace = ""
            self.account_user_id = ""
            self._persisted_identity = {}
            self.invalidate_account_caches()
        self.authenticatedChanged.emit(self.authenticated)
        self.accountInfoChanged.emit()
        if self.authenticated:
            label = f"ChatGPT bağlı ({self.account_plan})" if self.account_plan else "ChatGPT bağlı"
            self.statusChanged.emit(label)
            self._request("model/list", {"limit": 100}, self._models)
            self._request("account/rateLimits/read", {}, self._quota, optional=True)
        else:
            self.statusChanged.emit("Codex hazır · ChatGPT girişi gerekli")
            if self._connection_test_active:
                self._finish_connection_test(
                    "auth_error",
                    "Kimlik doğrulama hatası: ChatGPT oturumu kapalı veya süresi dolmuş. 'Giriş yap' ile oturum aç.",
                )

    def _models(self, result):
        models = result.get('data', []) if isinstance(result, dict) else []
        if not isinstance(models, list): models = []
        parsed = [{"id": x["id"], "name": x.get("displayName", x["id"]),
                   "default": bool(x.get("isDefault")),
                   "inputModalities": [m for m in x.get('inputModalities', []) if m in ('text','image')]
                       if isinstance(x.get('inputModalities'), list) else []}
                  for x in models if isinstance(x, dict) and isinstance(x.get("id"), str)]
        self._last_models_count = len(parsed)
        self.modelsChanged.emit(parsed)

    @staticmethod
    def _window_label(minutes):
        if not isinstance(minutes, (int, float)) or minutes <= 0:
            return ""
        mins = int(round(minutes))
        if mins == 10080:
            return "Haftalık"
        if mins < 60:
            return f"{mins} dk"
        if mins < 1440:
            return f"{mins // 60} saat"
        return f"{round(mins / 1440)} gün"

    @staticmethod
    def _format_reset_ts(ts):
        if not isinstance(ts, (int, float)) or isinstance(ts, bool):
            return ""
        if not 1_000_000_000 <= ts <= 4_102_444_800:
            return ""
        dt = datetime.fromtimestamp(ts, timezone.utc).astimezone(TURKEY_TZ)
        months = ('Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran',
                  'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık')
        return f"{dt.day} {months[dt.month - 1]} {dt:%H.%M}"

    @staticmethod
    def _any_limit_bucket_reached(result) -> bool:
        """True when any per-limit bucket (e.g. a model-specific limit) in the snapshot is used up."""
        by_id = result.get("rateLimitsByLimitId") if isinstance(result, dict) else None
        if not isinstance(by_id, dict):
            return False
        for entry in by_id.values():
            if not isinstance(entry, dict):
                continue
            if entry.get("rateLimitReachedType") == "rate_limit_reached" or entry.get("spendControlReached") is True:
                return True
            for key in ("primary", "secondary"):
                used = (entry.get(key) or {}).get("usedPercent") if isinstance(entry.get(key), dict) else None
                if isinstance(used, (int, float)) and not isinstance(used, bool) and used >= 100:
                    return True
        return False

    def _refused_in_chat(self) -> bool:
        """A request of this quota period was turned down, whatever the percentage says."""
        from .quota_state import provider_ledger
        led = provider_ledger(self)
        hit, info = led.is_exhausted("codex") if led is not None else (False, {})
        return self.failure_category == "model_quota" or (hit and info.get("source") != "snapshot")

    def _sync_persisted_quota(self, reached: bool, keep: bool = False) -> None:
        """A fresh server snapshot is the authority: record the wall with its reset time, or lift it. `keep`: the limit of one model is used up
        while the account's own is not, so a refusal that was recorded stays true."""
        from .quota_state import provider_ledger
        led = provider_ledger(self)
        if led is None:
            return
        try:
            if reached:
                window = str(getattr(self, "_quota_exhausted_window", "") or "").strip()
                hint = str(getattr(self, "_quota_reset_hint", "") or "").strip()
                led.mark_exhausted(
                    "codex", reset_ts=float(self._quota_reset_at or 0.0), source="snapshot",
                    message_tr=(f"Codex {window.lower() + ' ' if window else ''}kotası tükendi"
                                + (f"; {hint} yenilenecek." if hint else ".")).replace("  ", " "))
            elif not (keep and self._refused_in_chat()):
                led.clear("codex")
        except Exception:
            pass

    def _quota(self, result):
        if not isinstance(result, dict):
            self.quotaChanged.emit("Abonelik kotası bilgisi sunulmadı")
            return
        limits = result.get("rateLimits") or {}
        if not isinstance(limits, dict):
            self.quotaChanged.emit("Abonelik kotası bilgisi sunulmadı")
            return
        primary = limits.get("primary") if isinstance(limits.get("primary"), dict) else {}
        secondary = limits.get("secondary") if isinstance(limits.get("secondary"), dict) else {}
        p_used = primary.get("usedPercent")
        s_used = secondary.get("usedPercent")
        p_ok = isinstance(p_used, (float, int)) and not isinstance(p_used, bool)
        s_ok = isinstance(s_used, (float, int)) and not isinstance(s_used, bool)
        if not p_ok and not s_ok:
            self.quotaChanged.emit("Abonelik kotası bilgisi sunulmadı")
            return

        full = (p_ok and p_used >= 100) or (s_ok and s_used >= 100)
        # The percentage is rounded: 99.6 reads as 100 while the server still says that usage is allowed. Its word counts,
        # unless a real request was refused since; that refusal stands until its reset.
        allowed = result.get("ordinaryUsageAllowed") is True and not (full and self._refused_in_chat())
        reached = (
            result.get("ordinaryUsageAllowed") is False
            or limits.get("rateLimitReachedType") == "rate_limit_reached"
            or (full and not allowed)
        )
        upsell = result.get("rateLimitUpsell") if isinstance(result.get("rateLimitUpsell"), dict) else {}
        exhausted_label = ""
        reset_ts = None
        if s_ok and s_used >= 100:
            exhausted_label = self._window_label(secondary.get("windowDurationMins")) or "Haftalık"
            reset_ts = secondary.get("resetsAt") or upsell.get("reset_at")
        elif p_ok and p_used >= 100:
            exhausted_label = self._window_label(primary.get("windowDurationMins")) or "Dönemlik"
            reset_ts = primary.get("resetsAt") or upsell.get("reset_at")
        elif reached:
            reset_ts = upsell.get("reset_at") or secondary.get("resetsAt") or primary.get("resetsAt")

        reset_str = self._format_reset_ts(reset_ts)
        # A failed turn marks failure_category='model_quota' and asks for this snapshot right away. When the
        # server says usage is allowed in every limit bucket, that verdict wins: otherwise Settings keeps showing
        # "Model kotası sınırlı" (and automations stay deferred) next to "%100 kalan" until the next Codex turn.
        if not reached and self.failure_category == "model_quota" and not self._any_limit_bucket_reached(result):
            self.failure_category = ""
        self._quota_reset_hint = reset_str if reached else ""
        self._quota_exhausted_window = exhausted_label if reached else ""
        self._quota_exhausted = bool(reached)
        try:
            self._quota_reset_at = float(reset_ts) if reached and reset_ts else 0.0
        except (TypeError, ValueError):
            self._quota_reset_at = 0.0
        self._sync_persisted_quota(bool(reached), keep=self._any_limit_bucket_reached(result))

        # Build concise remaining-percentage + reset-time summary for the compact account card
        rem_parts = []
        if p_ok:
            p_lbl = self._window_label(primary.get("windowDurationMins")) or "5 saat"
            p_rem = max(0, min(100, int(round(100 - float(p_used)))))
            p_rst = self._format_reset_ts(primary.get("resetsAt"))
            rem_parts.append(f"{p_lbl}: %{p_rem} kalan" + (f" (yenilenme: {p_rst} TSİ)" if p_rst else ""))
        if s_ok:
            s_lbl = self._window_label(secondary.get("windowDurationMins")) or "Haftalık"
            s_rem = max(0, min(100, int(round(100 - float(s_used)))))
            s_rst = self._format_reset_ts(secondary.get("resetsAt"))
            rem_parts.append(f"{s_lbl}: %{s_rem} kalan" + (f" (yenilenme: {s_rst} TSİ)" if s_rst else ""))
        self._quota_remaining_summary = " · ".join(rem_parts)

        if p_ok and s_ok:
            p_lbl = self._window_label(primary.get("windowDurationMins")) or "Kısa dönem"
            s_lbl = self._window_label(secondary.get("windowDurationMins")) or "Haftalık"
            text = f"Abonelik kotası: {p_lbl} %{p_used:g} · {s_lbl} %{s_used:g} kullanıldı"
        elif s_ok:
            s_lbl = self._window_label(secondary.get("windowDurationMins")) or "Haftalık"
            text = f"Abonelik kotası: {s_lbl} %{s_used:g} kullanıldı"
        else:
            text = f"Abonelik kotası: %{p_used:g} kullanıldı"

        if reached:
            suffix = f"limit doldu, yenilenme: {reset_str}" if reset_str else "limit doldu"
            text += f" ({suffix})"
        self.quotaChanged.emit(text)
        self.accountInfoChanged.emit()
        if self._connection_test_active:
            if reached:
                suffix = f" (yenilenme: {reset_str} TSİ)" if reset_str else ""
                self._finish_connection_test(
                    "quota_limited",
                    f"Kimlik ve bağlantı doğrulandı, ancak abonelik kotası doldu{suffix}.",
                )
            else:
                detail = f" · {self._quota_remaining_summary}" if self._quota_remaining_summary else ""
                self._finish_connection_test(
                    "ok",
                    f"Bağlantı ve kimlik doğrulandı · {self._last_models_count} model erişilebilir{detail} · 0 token kullanıldı.",
                )

    def set_dynamic_tool_handler(self, handler):
        """Register the host-side handler for `item/tool/call` requests on dynamic-tool threads."""
        self._dynamic_tool_handler = handler if callable(handler) else None

    def reply_tool_call(self, req_id, *, success: bool, content_items: list[dict]) -> bool:
        """Send a JSON-RPC 2.0 DynamicToolCallResponse back to Codex app-server."""
        if not self.ready or self._closing or self.process.state() != QProcess.ProcessState.Running:
            self._in_flight_tool_req_ids.discard(req_id)
            return False
        if req_id not in self._in_flight_tool_req_ids:
            return False
        self._in_flight_tool_req_ids.discard(req_id)
        safe_items = []
        for item in (content_items or []):
            if not isinstance(item, dict):
                continue
            itype = item.get("type")
            if itype == "inputText":
                safe_items.append({"type": "inputText", "text": str(item.get("text") or "")})
            elif itype == "inputImage" and isinstance(item.get("imageUrl"), str) and item["imageUrl"]:
                safe_items.append({"type": "inputImage", "imageUrl": item["imageUrl"]})
        if not safe_items:
            safe_items = [{"type": "inputText", "text": "Tamamlandı." if success else "Araç çalıştırılamadı."}]
        self._write({
            "id": req_id,
            "result": {
                "success": bool(success),
                "contentItems": safe_items,
            },
        })
        return True

    def compact_thread(self, scope="chat", callback=None) -> bool:
        """Trigger native Codex thread/compact/start on an idle scoped thread."""
        if not self.ready or not self.authenticated or self.busy:
            return False
        scope_key = str(scope or "chat").strip() or "chat"
        tid = self._threads.get(scope_key, "")
        if not tid:
            return False
        self._compacting_scopes[scope_key] = time.monotonic()

        def _done(res):
            self._compacting_scopes.pop(scope_key, None)
            if callable(callback):
                callback(res)

        self._request("thread/compact/start", {"threadId": tid}, _done, timeout=30, optional=True)
        return True

    def steer_turn(self, text: str, scope="chat", *, on_result=None) -> bool:
        """Send a native turn/steer guidance message to an active turn."""
        if not self.ready or not self.authenticated or not self.busy or not self.turn_id:
            return False
        scope_key = str(scope or "chat").strip() or "chat"
        tid = self._active_thread_id or self._threads.get(scope_key, "")
        clean = str(text or "").strip()
        if not tid or not clean or self._active_scope != scope_key:
            return False
        if isinstance(self._last_send_payload, dict):  # a silent turn that is sent again must carry this too
            self._last_send_payload["text"] = f"{self._last_send_payload.get('text') or ''}\n\nKullanıcının sonraki mesajı: {clean}"
        self._request(
            "turn/steer",
            {
                "threadId": tid,
                "expectedTurnId": self.turn_id,
                "input": [{"type": "text", "text": clean}],
            },
            on_result or (lambda _: None),
            timeout=15,
            optional=True,
        )
        return True

    @property
    def has_warm_conversation_history(self) -> bool:
        """True when an active Codex chat thread already holds prior completed turns."""
        return bool(self._threads.get("chat") and self._thread_completed_turns.get("chat", 0) > 0)

    def will_reuse_thread(self, *, scope="chat", model="", web_search_mode=None) -> bool:
        """True when the next turn for `scope` will continue an existing warm Codex thread."""
        scope_key = str(scope or "chat").strip() or "chat"
        if not self._threads.get(scope_key) or self._thread_completed_turns.get(scope_key, 0) <= 0:
            return False
        if model and self._thread_models.get(scope_key, "") != model:
            return False
        if web_search_mode is not None:
            ws = str(web_search_mode or "disabled").strip().lower()
            if ws not in ("disabled", "cached", "live"):
                ws = "disabled"
            if self._thread_ws_modes.get(scope_key, "") and self._thread_ws_modes.get(scope_key, "") != ws:
                return False
        return True

    def send(
        self,
        text,
        model="",
        image_url="",
        image_urls=None,
        *,
        scope="chat",
        reasoning_effort="",
        output_schema=None,
        dynamic_tools=None,
        developer_instructions="",
        base_instructions="",
        web_search_mode="disabled",
        turn_context="",
        recovery_context="",
        _is_fresh_retry=False,
    ):
        self.last_failure='';self.failure_category=''
        if not self.ready or not self.authenticated:
            self._fail("Sohbet için ChatGPT hesabınla giriş yap."); return
        if self.busy:
            return
        if not _is_fresh_retry:
            self._fresh_thread_retry_done = False
            self._last_send_payload = {
                "text": text,
                "model": model,
                "image_url": image_url,
                "image_urls": list(image_urls or []),
                "scope": scope,
                "reasoning_effort": reasoning_effort,
                "output_schema": output_schema,
                "dynamic_tools": list(dynamic_tools) if isinstance(dynamic_tools, (list, tuple)) else None,
                "developer_instructions": developer_instructions,
                "base_instructions": base_instructions,
                "web_search_mode": web_search_mode,
                "turn_context": turn_context,
                "recovery_context": recovery_context,
            }
        all_images = []
        for candidate in ([image_url] if image_url else []) + list(image_urls or []):
            if candidate and candidate not in all_images:
                all_images.append(candidate)
        all_images = all_images[:4]
        if all_images:
            from ..actions.portal import validate_vision_url
            for candidate in all_images:
                try:validate_vision_url(candidate)
                except ValueError:
                    self._fail("Görüntü biçimi veya boyutu geçersiz; modele gönderilmedi."); return
        scope_key = str(scope or "chat").strip() or "chat"
        dyn_list = list(dynamic_tools) if isinstance(dynamic_tools, (list, tuple)) and dynamic_tools else []
        dev_instr = str(developer_instructions or "").strip()
        base_instr = str(base_instructions or "").strip()
        turn_ctx = str(turn_context or "").strip()
        ws_mode = str(web_search_mode or "disabled").strip().lower()
        if ws_mode not in ("disabled", "cached", "live"):
            ws_mode = "disabled"
        tool_fp = hashlib.sha256(
            json.dumps({"tools": dyn_list, "dev": dev_instr, "base": base_instr, "ws": ws_mode}, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:24] if (dyn_list or dev_instr or base_instr or ws_mode != "disabled") else ""
        compact_ts = self._compacting_scopes.get(scope_key, 0.0)
        if compact_ts and (time.monotonic() - compact_ts) < 30.0:
            # Avoid colliding with an in-flight thread/compact/start: rotate cleanly to a fresh thread with recovery_context.
            self._compacting_scopes.pop(scope_key, None)
            self._threads.pop(scope_key, None)
            self._thread_models.pop(scope_key, None)
            self._thread_tool_fingerprints.pop(scope_key, None)
            self._thread_ws_modes.pop(scope_key, None)
            self._thread_completed_turns.pop(scope_key, None)
        existing_thread = self._threads.get(scope_key, "")
        existing_model = self._thread_models.get(scope_key, "")
        existing_fp = self._thread_tool_fingerprints.get(scope_key, "")
        self.busy = True
        self._active_scope = scope_key
        self._active_thread_id = existing_thread
        self._active_turn_has_dynamic_tools = bool(dyn_list)
        self._in_flight_tool_req_ids.clear()
        self._pending_turn_options = {
            "reasoning_effort": str(reasoning_effort or "").strip(),
            "output_schema": output_schema if isinstance(output_schema, dict) else None,
            "has_dynamic_tools": bool(dyn_list),
            "web_search_mode": ws_mode,
        }
        self.requested_model=model
        need_new_thread = (not existing_thread) or (model != existing_model) or (tool_fp != existing_fp)
        self._reused_existing_thread = not need_new_thread
        if (need_new_thread or not self._thread_completed_turns.get(scope_key)) and recovery_context:
            turn_ctx = '\n\n'.join(part for part in (turn_ctx, recovery_context) if part)
        if need_new_thread:
            self.configured_model=self.model_provider=''
        self.routed_model=''
        self.modelInfoChanged.emit()
        self._cancel_requested = False
        self._text = ""
        self._active_agent_item_id = ""
        self._needs_paragraph_sep = False
        self.statusChanged.emit("Yanıt hazırlanıyor…")
        turn_text = f"[TUR BAĞLAMI]\n{turn_ctx}\n\n[KULLANICI]\n{text}" if turn_ctx else text
        if need_new_thread:
            self.last_model = model
            self._thread_start_mono = time.monotonic()
            params = {
                "cwd": "/workspace",
                "ephemeral": True,
                "sandbox": "read-only",
                "approvalPolicy": "on-request",
                "approvalsReviewer": "user",
                "dynamicTools": dyn_list,
                "selectedCapabilityRoots": [],
                "allowProviderModelFallback": False,
                "config": {"web_search": ws_mode},
                "baseInstructions": base_instr or build_provider_system_prompt(VOICE_INSTRUCTIONS, allow_structured_tools=True),
            }
            if not dyn_list:
                # Preserve strict empty environments when no dynamicTools are active
                params["environments"] = []
            if dev_instr:
                params["developerInstructions"] = dev_instr
            if model:
                params["model"] = model
            self._request(
                "thread/start",
                params,
                lambda result: self._thread_started(result, turn_text, all_images, scope_key, tool_fp, ws_mode),
                timeout=40,
            )
        else:
            self.last_model = model
            self.last_thread_start_ms = 0
            self._turn(turn_text, all_images)

    def _thread_started(self, result, text, image_urls=None, scope="chat", tool_fp="", ws_mode="disabled"):
        thread = result.get("thread", {})
        if not thread.get("ephemeral") or not thread.get("id"):
            self._fail("Geçici sohbet sözleşmesi doğrulanamadı; bağlantı kapatıldı.")
            self.close(); return
        if self._thread_start_mono:
            self.last_thread_start_ms = round((time.monotonic() - self._thread_start_mono) * 1000)
        self._threads[scope] = thread["id"]
        self._thread_models[scope] = self.last_model
        self._thread_tool_fingerprints[scope] = tool_fp
        self._thread_ws_modes[scope] = ws_mode
        self._thread_completed_turns[scope] = 0
        self._active_thread_id = thread["id"]
        self.configured_model=self._model_label(result.get('model'))
        self.model_provider=self._model_label(result.get('modelProvider'))
        self.modelInfoChanged.emit()
        if self.configured_model and self.requested_model and self.configured_model!=self.requested_model:
            self._fail('Sağlayıcı seçilenden farklı model yapılandırdı; mesaj gönderilmedi. Model ayrıntılarını Ayarlar bölümünden incele.')
            self._threads.pop(scope, None)
            self._thread_models.pop(scope, None)
            self._thread_tool_fingerprints.pop(scope, None)
            self._thread_ws_modes.pop(scope, None)
            self._thread_completed_turns.pop(scope, None)
            self._active_thread_id = self._threads.get("chat", "")
            return
        if self._cancel_requested:
            self.busy = False
            self._active_turn_has_dynamic_tools = False
            self._active_scope = "chat"
            self._active_thread_id = self._threads.get("chat", "")
            self.completed.emit("interrupted")
            return
        self._turn(text, image_urls)

    def _turn(self, text, image_urls=None):
        items = [{"type": "text", "text": text}]
        urls = [image_urls] if isinstance(image_urls, str) and image_urls else list(image_urls or [])
        for img_url in urls[:4]:
            if img_url:
                items.append({"type": "image", "url": img_url})
        params = {
            "threadId": self._active_thread_id,
            **({'model': self.last_model} if self.last_model else {}),
            "input": items,
        }
        if not (self._pending_turn_options or {}).get("has_dynamic_tools"):
            params["environments"] = []
        effort = (self._pending_turn_options or {}).get("reasoning_effort") or ""
        if effort in ("none", "minimal", "low", "medium", "high", "xhigh"):
            params["effort"] = effort
        schema = (self._pending_turn_options or {}).get("output_schema")
        if isinstance(schema, dict) and schema:
            params["outputSchema"] = schema
        self._turn_started_mono = time.monotonic()
        self._got_first_delta = False
        self._got_turn_activity = False
        self._turn_alive = False
        self._active_agent_item_id = ""
        self._needs_paragraph_sep = False
        self.last_first_delta_ms = 0
        # A late answer about the thread that was given up must not replace the id of the turn that runs now.
        tid = params["threadId"]
        self._request("turn/start", params, lambda r: self._turn_started(r) if self._active_thread_id == tid else None, timeout=45)

    def _turn_started(self, result):
        self.turn_id = result.get("turn", {}).get("id", self.turn_id)
        if self._cancel_requested:
            self.cancel()

    def cancel(self):
        self._cancel_requested = True
        if self.turn_id and self.ready:
            tid = self._active_thread_id or self.thread_id
            self._request("turn/interrupt", {"threadId": tid, "turnId": self.turn_id}, lambda _: None)
            self.statusChanged.emit("Yanıt durduruluyor…")

    def reset_conversation(self, scope=""):
        if self.busy:
            return False
        target_scope = str(scope or "chat").strip() or "chat"
        self._threads.pop(target_scope, None)
        self._thread_models.pop(target_scope, None)
        self._thread_tool_fingerprints.pop(target_scope, None)
        self._thread_ws_modes.pop(target_scope, None)
        self._thread_completed_turns.pop(target_scope, None)
        if target_scope == "chat":
            self._active_thread_id = ""
        self.turn_id = ""
        return True

    def _request(self, method, params, callback, timeout=20, optional=False):
        self.sequence += 1
        self.pending[self.sequence] = (time.monotonic() + timeout, callback, method, optional)
        self._write({"id": self.sequence, "method": method, "params": params})

    def _write(self, data):
        if QThread.currentThread() is not self.thread():
            self._writeOnOwnerThread.emit(data)
            return
        if self.process.state() == QProcess.ProcessState.Running:
            written=self.process.write((json.dumps(data, ensure_ascii=False) + "\n").encode())
            if written>=0 and data.get('method')=='turn/start':
                items=data.get('params',{}).get('input',[])
                self.inputSubmitted.emit({'image':any(item.get('type')=='image' for item in items)})

    def _read(self):
        output = bytes(self.process.readAllStandardOutput())
        if self._closing:
            return
        self.buffer += output
        if len(self.buffer) > 2_000_000:
            self._abort("Codex yanıt sınırını aştı."); return
        if self.stage != "server":
            return
        while b"\n" in self.buffer:
            line, self.buffer = self.buffer.split(b"\n", 1)
            try:
                data = json.loads(line)
                if not isinstance(data, dict): raise ValueError
                self._dispatch(data)
            except (ValueError, KeyError, TypeError, AttributeError):
                self._abort("Codex protokol yanıtı geçersiz; bağlantı kapatıldı.")
                break
            if self._closing:
                break

    def _dispatch(self, data):
        if self.side is not None and self.side.takes(data):
            return  # the control engine's own conversation on this connection
        if "method" in data and "id" in data:
            method_req = data.get("method", "")
            req_id = data["id"]
            req_params = data.get("params") if isinstance(data.get("params"), dict) else {}
            active_tid = self._active_thread_id or self.thread_id
            # ONLY allow `item/tool/call` when dynamicTools are explicitly registered on the active turn
            # and a host security handler is bound. ALL other server requests (shell/patch/file/mcp/permissions)
            # remain unconditionally denied fail-closed with -32601!
            if (
                method_req == "item/tool/call"
                and self.busy
                and not self._cancel_requested
                and self._active_turn_has_dynamic_tools
                and callable(self._dynamic_tool_handler)
                and req_params.get("threadId") == active_tid  # one that does not say whose it is gets no answer either
                and (not self.turn_id or not req_params.get("turnId") or req_params.get("turnId") == self.turn_id)
            ):
                self._in_flight_tool_req_ids.add(req_id)
                self._got_turn_activity = True
                try:
                    self._dynamic_tool_handler(req_id, req_params)
                    self.toolCallRequested.emit(req_id, req_params)
                except Exception as exc:
                    self.reply_tool_call(
                        req_id,
                        success=False,
                        content_items=[{"type": "inputText", "text": f"Araç yönlendirme hatası: {type(exc).__name__}"}],
                    )
                return
            self._write({"id": req_id, "error": {"code": -32601, "message": "Yaver security gate: unauthorized server request denied."}})
            if self._fresh_thread_retry_done and method_req == "item/tool/call" and req_params.get("threadId") not in (None, "", active_tid):
                return  # a late request of the silent turn that was replaced; denied, and the new turn goes on
            self._fail("Model yetkisiz bir sistem/araç isteği gönderdi; güvenlik ilkesi gereği engellendi.")
            self.cancel()
            return
        if "id" in data:
            pending = self.pending.pop(data["id"], None)
            if pending:
                _, callback, method, optional = pending
                if "error" in data:
                    self._check_auth_error(data["error"])
                    if optional:
                        if method == "account/rateLimits/read":
                            self.quotaChanged.emit("Kota bilgisi alınamadı")
                            if self._connection_test_active and self.authenticated:
                                self._finish_connection_test(
                                    "ok",
                                    f"Bağlantı ve kimlik doğrulandı · {self._last_models_count} model erişilebilir (kota bilgisi alınamadı) · 0 token kullanıldı.",
                                )
                        elif method == "turn/steer":
                            callback(None)
                        elif method == "thread/compact/start":
                            callback(None)
                    elif method in {"initialize", "account/read"}:
                        self._abort(self._error_text(method, data["error"]))
                    else:
                        if method in {"account/login/start", "account/logout"}:
                            self._auth_switching = False
                            self.accountInfoChanged.emit()
                        self._fail(self._error_text(method, data["error"]))
                else:
                    callback(data.get("result", {}))
            return
        method, params = data.get("method"), data.get("params", {})
        active_tid = self._active_thread_id or self.thread_id
        if method and (method.startswith(('item/','turn/')) or method=='error'):
            if params.get('threadId') and params['threadId']!=active_tid:return
            if self.turn_id and params.get('turnId') and params['turnId']!=self.turn_id:return
            if method=='turn/completed' and self.turn_id and params.get('turn',{}).get('id') and params['turn']['id']!=self.turn_id:return
        if method=='model/rerouted':
            if self.busy and params.get('threadId')==active_tid and (not self.turn_id or params.get('turnId')==self.turn_id):
                self.routed_model=self._model_label(params.get('toModel'))
                self.modelInfoChanged.emit()
            return
        if method == "account/login/completed":
            self.login_id = ""
            self.loginReady.emit("")
            if params.get("success"):
                self._request("account/read", {"refreshToken": False}, self._account)
            else:
                self._auth_switching = False
                self.accountInfoChanged.emit()
                self._fail("ChatGPT girişi tamamlanmadı veya iptal edildi.")
        elif method == "account/updated":
            self._request("account/read", {"refreshToken": False}, self._account)
        elif method == "account/rateLimits/updated":
            rl = params.get("rateLimits") if isinstance(params, dict) else None
            if isinstance(rl, dict) and (isinstance(rl.get("primary"), dict) or isinstance(rl.get("secondary"), dict)):
                full = any(isinstance(used := (rl.get(k) or {}).get("usedPercent"), (int, float)) and used >= 100 for k in ("primary", "secondary"))
                if full and "ordinaryUsageAllowed" not in params and rl.get("rateLimitReachedType") != "rate_limit_reached":
                    # A notice after each turn that says 100 % but not whether usage is still allowed: only the full answer does.
                    self._request("account/rateLimits/read", {}, self._quota, optional=True)
                else:
                    self._quota(params)
        elif method == "item/agentMessage/delta" and self.busy:
            chunk = params.get("delta", "")
            if not isinstance(chunk,str):
                self._fail('Model geçersiz metin verisi döndürdü. İşlem tamamlanamadı.');return
            item_id = str(params.get("itemId") or "")
            if item_id and self._active_agent_item_id and item_id != self._active_agent_item_id:
                self._needs_paragraph_sep = True
            if item_id:
                self._active_agent_item_id = item_id
            if chunk and self._needs_paragraph_sep:
                if self._text.strip() and not self._text.endswith("\n") and not chunk.startswith("\n"):
                    chunk = "\n\n" + chunk
                self._needs_paragraph_sep = False
            if chunk and not self._got_first_delta:
                self._got_turn_activity = True
                self._got_first_delta = True
                if self._turn_started_mono:
                    self.last_first_delta_ms = round((time.monotonic() - self._turn_started_mono) * 1000)
            if len(self._text) + len(chunk) > 200_000:
                self.cancel(); self._fail("Yanıt çok uzun olduğu için durduruldu."); return
            self._text += chunk
            self.delta.emit(chunk)
        elif method == "thread/tokenUsage/updated":
            tu = params.get("tokenUsage") if isinstance(params.get("tokenUsage"), dict) else params
            last = tu.get("last") if isinstance(tu.get("last"), dict) else (tu.get("total") if isinstance(tu.get("total"), dict) else tu)
            if isinstance(last, dict):
                inp = int(last.get("inputTokens") or last.get("input_tokens") or 0)
                cached = int(last.get("cachedInputTokens") or last.get("cached_input_tokens") or 0)
                out = int(last.get("outputTokens") or last.get("output_tokens") or 0)
                tot = int(last.get("totalTokens") or last.get("total_tokens") or (inp + out))
                ctx_win = int(tu.get("modelContextWindow") or tu.get("model_context_window") or self.last_token_usage.get("model_context_window") or 0)
                self.last_token_usage = {
                    "input_tokens": inp,
                    "cached_input_tokens": cached,
                    "uncached_input_tokens": max(0, inp - cached),
                    "output_tokens": out,
                    "total_tokens": tot,
                    "model_context_window": ctx_win,
                }
        elif method == "turn/started":
            self.turn_id = params.get("turn", {}).get("id", "")
            if self._cancel_requested: self.cancel()
        elif method == "turn/completed":
            if not self.busy:return
            status = params.get("turn", {}).get("status", "failed")
            if status=='completed' and not self._text.strip():
                self._fail('Model boş yanıt döndürdü. İşlem tamamlanamadı.');return
            completed_scope = self._active_scope or "chat"
            if status=='failed':
                from .failure import model_failure
                raw_err = params.get('turn',{}).get('error') or {}
                self.failure_category,self.last_failure=model_failure(raw_err)
                if self.failure_category == 'model_quota':
                    self.last_failure = self._enrich_quota_message(self.last_failure)
                    from .quota_state import provider_ledger
                    _led = provider_ledger(self)
                    if _led is not None:
                        try:  # bounded until the rate-limit snapshot below refines or lifts it
                            _led.mark_exhausted('codex', reset_ts=float(self._quota_reset_at or 0.0),
                                                message_tr=self.last_failure, technical=str(raw_err)[:200],
                                                source='turn')
                        except Exception:
                            pass
                    if self.ready and self.authenticated:
                        self._request("account/rateLimits/read", {}, self._quota, optional=True)
                if self.failure_category in ('unknown', 'context_overflow', 'thread_state', 'malformed_response'):
                    # Never leave a poisoned or over-context thread handle behind for subsequent chats.
                    self._threads.pop(completed_scope, None)
                    self._thread_models.pop(completed_scope, None)
                    self._thread_tool_fingerprints.pop(completed_scope, None)
                    self._thread_ws_modes.pop(completed_scope, None)
                    self._thread_completed_turns.pop(completed_scope, None)
                    self._compacting_scopes.pop(completed_scope, None)
                    if (
                        self._reused_existing_thread
                        and not self._text.strip()
                        and not self._fresh_thread_retry_done
                        and not self._cancel_requested
                        and isinstance(self._last_send_payload, dict)
                    ):
                        self._resend_on_fresh_thread()
                        return
            if status == "completed" and self._threads.get(completed_scope):
                self._thread_completed_turns[completed_scope] = self._thread_completed_turns.get(completed_scope, 0) + 1
            self.busy = False
            self._active_turn_has_dynamic_tools = False
            self._in_flight_tool_req_ids.clear()
            self.turn_id = ""
            self._active_scope = "chat"
            self._active_thread_id = self._threads.get("chat", "")
            self.completed.emit(status)
            self.statusChanged.emit("ChatGPT bağlı" if status == "completed" else "Yanıt tamamlanmadı")
            if status == "failed":
                self._check_auth_error(params.get('turn', {}).get('error') or {})
                self.error.emit(self.last_failure)
        elif method == "item/started" and self.busy:
            item = params.get("item", {})
            itype = item.get("type", "")
            if itype != "userMessage":
                self._turn_alive = True
            if itype == "agentMessage":
                item_id = str(item.get("id") or "")
                if self._text.strip() and not self._text.endswith("\n"):
                    self._needs_paragraph_sep = True
                if item_id:
                    self._active_agent_item_id = item_id
            elif itype in ("dynamicToolCall", "webSearch"):
                self._got_turn_activity = True
                self.toolActivity.emit({
                    "phase": "started",
                    "type": itype,
                    "id": item.get("id", ""),
                    "tool": item.get("tool", ""),
                    "namespace": item.get("namespace") or "",
                    "query": item.get("query", ""),
                    "item": item,
                })
        elif method == "item/completed" and self.busy:
            item = params.get("item", {})
            itype = item.get("type", "")
            if itype in ("dynamicToolCall", "webSearch"):
                self.toolActivity.emit({
                    "phase": "completed",
                    "type": itype,
                    "id": item.get("id", ""),
                    "tool": item.get("tool", ""),
                    "namespace": item.get("namespace") or "",
                    "status": item.get("status", ""),
                    "item": item,
                })
            elif itype == "agentMessage" and not self._text:
                chunk = item.get("text", "")
                if not isinstance(chunk,str):
                    self._fail('Model geçersiz metin verisi döndürdü. İşlem tamamlanamadı.');return
                chunk=chunk[:200_000]
                self._text = chunk
                self.delta.emit(chunk)
        elif method == "error":
            self._check_auth_error(params.get('error') or {})
            if params.get("willRetry"):
                self.statusChanged.emit("Geçici ağ hatası; Codex yanıtı yeniden bağlamayı deniyor…")
            else:
                from .failure import model_failure
                self.failure_category,message=model_failure(params.get('error') or {})
                if self.failure_category == 'model_quota':
                    message = self._enrich_quota_message(message)
                self._fail(message)
        elif method == "configWarning":
            summary = params.get("summary", "")
            # An absent shell/bwrap in the inner filesystem is deliberate.
            if "bubblewrap on PATH" not in summary:
                self._abort("Codex uyumluluk denetimi başarısız: güvenlik yapılandırması uyarısı alındı.")

    def _check_auth_error(self, error):
        message = str(error.get('message', '')).lower()
        if '401' in message or 'invalid_grant' in message or 'token expired' in message:
            self.authenticated = False
            self.authenticatedChanged.emit(False)
            self.modelsChanged.emit([])
            self.statusChanged.emit('ChatGPT oturumu doğrulanamadı; yeniden giriş gerekli. Kayıtlı oturum otomatik silinmedi.')

    def _enrich_quota_message(self, base_message):
        if self._quota_reset_hint:
            win = f" ({self._quota_exhausted_window})" if self._quota_exhausted_window else ""
            return f"Yapay zekâ modelinin kullanım sınırına{win} ulaşıldı. Sınır {self._quota_reset_hint} itibarıyla yenilenecek."
        return base_message

    @staticmethod
    def _model_label(value):
        return value if isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,100}',value) else ''

    @staticmethod
    def _error_text(method, error):
        from .failure import model_failure
        return model_failure(error)[1]

    def _stderr(self):
        # Never persist raw child output; it can contain OAuth URLs or secrets.
        output = bytes(self.process.readAllStandardError()).lower()
        # Only map known local startup failures to fixed, non-sensitive text.
        if b"bwrap:" in output:
            self._startup_hint = "Bubblewrap izolasyonu başlatılamadı; kullanıcı ad alanı ve dosya erişim izinlerini kontrol et."
        elif b"error loading config" in output or b"failed to load configuration" in output:
            self._startup_hint = "Codex güvenlik yapılandırması yüklenemedi."

    def _resend_on_fresh_thread(self):
        """Send the same request once more in a new thread. Only for a turn that has done nothing yet."""
        self._fresh_thread_retry_done = True
        self.busy = False
        self._active_turn_has_dynamic_tools = False
        self._in_flight_tool_req_ids.clear()
        self.turn_id = ""
        self._active_thread_id = ""
        args = dict(self._last_send_payload)
        self.send(args.pop("text"), args.pop("model"), args.pop("image_url"), args.pop("image_urls"),
                  _is_fresh_retry=True, **args)

    def _retry_silent_turn(self, now):
        """The service accepted the turn and then sent nothing at all, not even that it is thinking (seen 2026-12-22:
        75 s of silence, then a failure, while the next request was answered in 3 s)."""
        if (self._got_turn_activity or self._turn_alive or self._cancel_requested or self._fresh_thread_retry_done
                or not (self.busy and self.turn_id and self._turn_started_mono) or not isinstance(self._last_send_payload, dict)
                or now - self._turn_started_mono < SILENT_TURN_S):
            return False
        scope = self._active_scope or "chat"
        self._request("turn/interrupt", {"threadId": self._active_thread_id or self.thread_id, "turnId": self.turn_id},
                      lambda _: None, optional=True)
        for known in (self._threads, self._thread_models, self._thread_tool_fingerprints, self._thread_ws_modes,
                      self._thread_completed_turns, self._compacting_scopes):
            known.pop(scope, None)  # late events of the silent thread are dropped by their thread id
        self.statusChanged.emit("ChatGPT sessiz kaldı; isteği yeniden gönderiyorum…")
        self._resend_on_fresh_thread()
        return True

    def _startup_timeout(self):
        self._abort("Codex süreç başlatma/sürüm kontrolü zaman aşımına uğradı. Bağlantıyı yeniden başlat.")

    def _timeouts(self):
        now = time.monotonic()
        for ident, (deadline, callback, method, optional) in list(self.pending.items()):
            if now > deadline:
                self.pending.pop(ident, None)
                if not optional:
                    self.failure_category='model_timeout'
                    self._abort('Yapay zekâ modeli zamanında yanıt vermedi. İşlem tamamlanamadı.', retryable=True)
                    return
                if method == "turn/steer":
                    callback(None)
        if self._retry_silent_turn(now):
            return
        effort = self._pending_turn_options.get("reasoning_effort")
        first_activity_limit = 120 if effort in ("high", "xhigh") else 75
        if (self.busy and self.turn_id and self._turn_started_mono and not self._got_turn_activity
                and not self._cancel_requested and now - self._turn_started_mono >= first_activity_limit):
            self.failure_category = "model_timeout"
            self.cancel()
            self._abort("Codex turu kabul etti ancak metin veya araç etkinliği bildirmedi. Yanıt zaman aşımına uğradı.",
                        retryable=True)

    def _process_error(self, _):
        if not self._closing:
            self._abort("Codex izole süreci başlatılamadı veya bağlantısı kesildi. Codex/Bubblewrap kurulumunu ve izinleri kontrol et.", retryable=self.stage == "server")

    def _finished(self, exit_code, exit_status):
        self._stderr()
        if self.stage == "identity" and not self._closing:
            self._read()
            if self._closing:
                return
            if exit_code or exit_status != QProcess.ExitStatus.NormalExit:
                self._abort(self._startup_hint or "Codex CLI kimliği izole süreçte doğrulanamadı.")
                return
            identity = self.buffer.decode(errors="replace").strip()
            if not re.fullmatch(r"codex-cli [0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?", identity):
                self._abort("Codex CLI sürüm bilgisi eksik veya bozuk; uyumluluk doğrulanamadı.")
                return
            self.codex_version = identity.removeprefix("codex-cli ")
            self.buffer = b""
            self.stage = "server"
            # Let queued disconnect/close handlers run before starting another process.
            self.server_start_timer.start(25)
            return
        if not self._closing:
            self._abort(self._startup_hint or "Codex App Server beklenmedik biçimde kapandı. Bağlantıyı yeniden başlat.", retryable=True)
            return
        self._reset_connection()

    def _reset_connection(self):
        self.startup_timer.stop()
        self.server_start_timer.stop()
        self.watchdog.stop()
        self.ready = False
        self.authenticated = False
        self.pending.clear()
        self._threads.clear()
        self._thread_models.clear()
        self._thread_tool_fingerprints.clear()
        self._thread_ws_modes.clear()
        self._thread_completed_turns.clear()
        self._active_turn_has_dynamic_tools = False
        self._in_flight_tool_req_ids.clear()
        self._active_scope = "chat"
        self._active_thread_id = ""
        self._pending_turn_options = {}
        self.login_id = self.turn_id = ""
        self._auth_switching = False
        self.last_model = self._text = ""
        self.account_email = self.account_name = self.account_avatar = ""
        self.account_plan = self.account_workspace = self.account_user_id = ""
        self._quota_reset_hint = self._quota_exhausted_window = ""
        self._quota_remaining_summary = ""
        self._quota_exhausted = False
        self._quota_reset_at = 0.0
        self.failure_category = ""
        self._last_models_count = 0
        self.buffer = b""
        if self.side is not None:
            self.side.forget()
        self._cancel_requested = False
        self.stage = "closed"
        if self.busy:
            self.busy = False
            self.completed.emit("interrupted")
        self.authenticatedChanged.emit(False)
        self.accountInfoChanged.emit()
        self.loginReady.emit("")
        self.modelsChanged.emit([])
        self.quotaChanged.emit("Kota bilgisi bağlantıdan sonra gösterilir")
        self.statusChanged.emit(self._connection_error or ("Bağlantı kapalı · anahtarlık oturumu korunuyor" if self.secret_socket else "Bağlantı kapalı · geçici oturum sonlandı"))

    def _abort(self, message, retryable=False):
        self._connection_error = message
        if self._connection_test_active:
            kind = "auth_error" if self.failure_category in ("auth", "model_auth") else "connection_error"
            self._finish_connection_test(kind, message)
        self._fail(message)
        self.close()
        if retryable:
            self.transportLost.emit()

    def quota_wall(self, raw_error, model=""):
        """The side conversation met the full quota: the turn ends as it would have in the chat."""
        from .quota_state import provider_ledger
        self.failure_category = 'model_quota'
        message = self._enrich_quota_message('Codex kotası doldu.')
        ledger = provider_ledger(self)
        if ledger is not None:
            ledger.mark_exhausted('codex', reset_ts=float(self._quota_reset_at or 0.0), message_tr=message, technical=str(raw_error)[:200], source='turn')
        self._fail(message)
        if self.ready and self.authenticated:
            self._request("account/rateLimits/read", {}, self._quota, optional=True)

    def _fail(self, message):
        self.last_failure=message
        if self.busy:
            self.busy = False
            self._active_turn_has_dynamic_tools = False
            self._in_flight_tool_req_ids.clear()
            self._active_scope = "chat"
            self._active_thread_id = self._threads.get("chat", "")
            self.completed.emit("failed")
        self.error.emit(message)
        self.statusChanged.emit(message)

    def close(self):
        self._closing = True
        self.startup_timer.stop()
        self.server_start_timer.stop()
        self.watchdog.stop()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.terminate()
            if not self.process.waitForFinished(1200):
                self.process.kill()
                self.process.waitForFinished(1200)
        if self.stage != "closed" or self.ready or self.pending:
            self._reset_connection()
